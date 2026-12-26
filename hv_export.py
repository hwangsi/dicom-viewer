"""Studies for use elsewhere: as a DICOM file-set (a folder with a DICOMDIR, as
on a CD), or as NIfTI volumes with a table of what they are.

No Qt and no database here; the parts that read and write images run in the
viewer's worker processes.  The library's own files are only read.

A plan is one study, from Library.export_plan():
    who         (patient name, patient ID, study date)
    subject     the subject number entered for it, or ''
    series      [{'uid', 'number', 'description', 'modality', 'files'}],
                files being [(path, size, SOP instance UID or None)]
    labels      {series UID: (number, description)}
"""

import csv
import functools
import glob
import io
import os
import re
import shutil
import struct
import time
import warnings

import pydicom
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.filebase import DicomBytesIO
from pydicom.filewriter import write_dataset, write_file_meta_info
from pydicom.uid import (
    ExplicitVRLittleEndian, ImplicitVRLittleEndian, MediaStorageDirectoryStorage, generate_uid,
)

import hv_collection as hvc
import hv_nifti
import hv_xlsx

DICOM, NIFTI = KINDS = ('dicom', 'nifti')
TABLE = 'series.csv'
_IMAGES_DIR = 'DICOM'
_DIRECTORY = 'DICOMDIR'
_BATCH = 8                          # files per worker task
_SPARE = 16 * 1024 * 1024           # left free on the disk
_CLUSTER = 32 * 1024                # what a file takes at least, on a USB stick
_CLEAR_WAITS = (0.2, 0.5, 1.0, 2.0, 3.0, 0)     # seconds between attempts to delete files in use


def in_the_way(folder, kind):
    """Whether something is in `folder` that an export would mix with.  A
    file-set may go to the top of a USB stick that holds other things."""
    try:
        names = [n for n in os.listdir(folder) if not hvc.is_clutter(n)]
    except FileNotFoundError:
        return False
    except NotADirectoryError:
        return True
    if kind == DICOM:
        return any(n.upper() in (_DIRECTORY, _IMAGES_DIR) for n in names)
    return bool([n for n in names if n != 'System Volume Information' and not n.startswith('$')])


def unfinished(kind, folder):
    """What is left in `folder` of an export that did not come to its end -> paths."""
    if kind == DICOM:                             # the directory is written last
        images = os.path.join(folder, _IMAGES_DIR)
        whole = os.path.lexists(os.path.join(folder, _DIRECTORY))
        return [images] if os.path.isdir(images) and not whole else []
    return [os.path.join(d, n) for d, _subdirs, names in os.walk(folder)
            for n in sorted(names) if hvc.is_part(n)]


def only(plans, words):
    """The plans with those of their series whose name has one of the words in
    it (comma-separated); studies without any are left out."""
    wanted = [w.strip().casefold() for w in words.split(',') if w.strip()]
    if not wanted:
        return plans
    out = []
    for plan in plans:
        series = [s for s in plan['series']
                  if any(w in s['description'].casefold() for w in wanted)]
        if series:
            out.append({**plan, 'series': series})
    return out


def totals(plans):
    """-> (studies, series, images, bytes)"""
    series = [s for p in plans for s in p['series']]
    files = [f for s in series for f in s['files']]
    return len(plans), len(series), len(files), sum(size or 0 for _p, size, _s in files)


def export(kind, folder, plans, run, is_cancelled=lambda: False, stop='', progress=None):
    """Write the studies to `folder` -> hv_collection.new_result() with
    'folder' and 'skipped' besides: [(plan, series UID, reason, images)].

    run(work, items, size, is_cancelled) yields (offset, work(batch)) for
    batches of `size` items; when it has ended no batch is being worked on.
    stop: a file that exists once is_cancelled() is true, for the workers.

    A file-set that was not finished is deleted again: it would look like the
    whole of the study to whoever gets it.  Volumes that are done stay.
    'left' has what another program does not let go: the user has to know.
    Nothing is written (error 'taken') where in_the_way() finds something."""
    res = hvc.new_result()
    res.update(kind=kind, folder=folder, skipped=[], studies=len(plans))
    made = not os.path.isdir(folder)
    try:
        if in_the_way(folder, kind):              # since the user was asked
            res['error'] = 'taken'
            return res
        os.makedirs(folder, exist_ok=True)
        (_export_dicom if kind == DICOM else _export_nifti)(
            folder, plans, run, is_cancelled, stop, progress or (lambda *_: None), res)
    except OSError as exc:
        res['error'] = hvc.stop_reason(exc)
        if res['error'] == 'space':
            res['need'] = res['need'] or totals(plans)[3]
            try:
                res['free'] = shutil.disk_usage(folder).free
            except OSError:
                pass
    if made:
        hvc.drop_empty_dirs(folder)
    res['left'] = [path for path in res['left'] if os.path.lexists(path)]
    return res


def _batches(run, work, items, size, is_cancelled):
    """run(), but ending with an OSError when a worker reports one; not before
    the other batches are done and have been yielded."""
    troubles = []
    for offset, (results, trouble) in run(work, items, size,
                                          lambda: bool(troubles) or is_cancelled()):
        if trouble:
            troubles.append(trouble)
        yield offset, results
    if troubles:
        raise OSError(*troubles[0])


# ─────────────────────────────────────────────────────────────
#  A DICOM file-set
# ─────────────────────────────────────────────────────────────
# What a directory record says about its file, by the kind of file.
_DATED = ('InstanceNumber', 'ContentDate', 'ContentTime')
_LABELLED = _DATED + ('ContentLabel', 'ContentDescription', 'ContentCreatorName')
_RECORDS = (                        # (in the name of the SOP class, type, elements)
    ('Presentation State', 'PRESENTATION', (
        'InstanceNumber', 'PresentationCreationDate', 'PresentationCreationTime', 'ContentLabel',
        'ContentDescription', 'ContentCreatorName', 'ReferencedSeriesSequence',
        'BlendingSequence')),
    ('Key Object', 'KEY OBJECT DOC', _DATED + ('ConceptNameCodeSequence',)),
    ('SR Storage', 'SR DOCUMENT', _DATED + (
        'CompletionFlag', 'VerificationFlag', 'VerificationDateTime', 'ConceptNameCodeSequence')),
    ('Procedure Log', 'SR DOCUMENT', _DATED + (
        'CompletionFlag', 'VerificationFlag', 'VerificationDateTime', 'ConceptNameCodeSequence')),
    ('Encapsulated', 'ENCAP DOC', _DATED + (
        'DocumentTitle', 'HL7InstanceIdentifier', 'ConceptNameCodeSequence',
        'MIMETypeOfEncapsulatedDocument')),
    ('Waveform', 'WAVEFORM', _DATED),
    ('Raw Data', 'RAW DATA', _DATED),
    ('Spectroscopy', 'SPECTROSCOPY', _DATED + (
        'ImageType', 'NumberOfFrames', 'Rows', 'Columns', 'DataPointRows', 'DataPointColumns')),
    ('Registration', 'REGISTRATION', _LABELLED),
    ('Fiducials', 'FIDUCIAL', _LABELLED),
    ('Real World Value', 'VALUE MAP', _LABELLED),
    ('Surface Segmentation', 'SURFACE', _LABELLED),
    ('RT Structure Set', 'RT STRUCTURE SET', (
        'InstanceNumber', 'StructureSetLabel', 'StructureSetDate', 'StructureSetTime')),
    ('RT Dose', 'RT DOSE', ('InstanceNumber', 'DoseSummationType')),
    ('RT Plan', 'RT PLAN', ('InstanceNumber', 'RTPlanLabel', 'RTPlanDate', 'RTPlanTime')),
    ('RT Ion Plan', 'RT PLAN', ('InstanceNumber', 'RTPlanLabel', 'RTPlanDate', 'RTPlanTime')),
)
_LEVELS = (                         # of a file's place: patient, study, series
    ('PatientName', 'PatientID', 'PatientBirthDate', 'PatientSex'),
    ('StudyDate', 'StudyTime', 'StudyDescription', 'StudyInstanceUID', 'StudyID',
     'AccessionNumber'),
    ('Modality', 'SeriesInstanceUID', 'SeriesNumber', 'SeriesDescription'))
_OPTIONAL = frozenset(('PatientBirthDate', 'PatientSex', 'SeriesDescription'))


def _record(ds, keys, invented=()):
    """The elements of a directory record, encoded, in the characters of the
    file they are from.  invented: values for elements that must not be empty,
    (key, value), used when the file has none."""
    out = Dataset()
    invented = dict(invented)
    for key in ('SpecificCharacterSet', *keys):
        if key in ds and (not ds[key].is_empty or key not in _OPTIONAL):
            out[key] = ds[key]
        if key in invented and (key not in out or out[key].is_empty):
            setattr(out, key, invented[key])
        elif key not in out and key in ('PatientName', 'StudyDescription', 'AccessionNumber',
                                        'StudyDate', 'StudyTime'):
            setattr(out, key, '')
    fp = DicomBytesIO()
    fp.is_little_endian, fp.is_implicit_VR = True, False
    write_dataset(fp, out)
    return fp.getvalue()


def _directory_entry(ds, syntax, place):
    """-> (type of the last record, its SOP class, SOP instance and transfer
    syntax, the encoded elements of the four records of this file)"""
    numbers = [int(re.sub(r'\D', '', part)) for part in place]
    name = ds.SOPClassUID.name
    kind, keys = next(((t, k) for part, t, k in _RECORDS if part in name),
                      ('IMAGE', ('InstanceNumber',)))
    patient, study, series = _LEVELS
    return (kind, str(ds.SOPClassUID), str(ds.SOPInstanceUID), str(syntax), (
        _record(ds, patient, [('PatientID', place[0])]),
        _record(ds, study, [('StudyID', str(numbers[1]))]),
        _record(ds, series, [('Modality', 'OT'), ('SeriesNumber', numbers[2])]),
        _record(ds, keys, [('InstanceNumber', numbers[3])])))


def _reencode(ds, syntax, folder, name, run):
    """Write a file anew, with the 128 bytes and the header that make it a
    DICOM file -> whether what was written reads back the same."""
    old = getattr(ds, 'file_meta', None) or FileMetaDataset()
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = ds.SOPClassUID
    meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
    meta.TransferSyntaxUID = syntax
    if 'SourceApplicationEntityTitle' in old:
        meta.SourceApplicationEntityTitle = old.SourceApplicationEntityTitle
    ds.file_meta, ds.preamble = meta, b'\0' * 128
    pixels, tags = ds.get('PixelData'), {t for t in ds.keys() if t.element}
    tmp = hvc.part_name(folder, run)
    try:
        try:
            ds.save_as(tmp, implicit_vr=syntax.is_implicit_VR, little_endian=syntax.is_little_endian,
                       enforce_file_format=True)
            back = hvc.when_free(pydicom.dcmread, tmp)
            same = (back.SOPInstanceUID == ds.SOPInstanceUID and back.get('PixelData') == pixels
                    and tags <= set(back.keys()))
        except OSError:
            raise
        except Exception:                         # a value that cannot be written as it is
            return False
        if same:
            hvc.when_free(os.replace, tmp, os.path.join(folder, name))
        return same
    finally:
        hvc.remove_quietly(tmp)


def _one_file(job, src, sop, place):
    """-> ('new', directory entry), or (what is wrong, None).  OSError only for
    trouble on the side of the copies.

    A file is copied as it is, unless it is in implicit VR, which media are
    not to have, or lacks the header of a DICOM file."""
    try:
        ds = pydicom.dcmread(src, stop_before_pixels=True, force=True)
        if not all(ds.get(key) for key in ('SOPClassUID', 'SOPInstanceUID', 'SeriesInstanceUID',
                                           'StudyInstanceUID')):
            return 'nouid', None
        if sop and ds.SOPInstanceUID != sop:      # another file since the library read it
            return 'failed', None
        if ds.SOPClassUID.is_private:
            return 'private', None
        syntax = getattr(getattr(ds, 'file_meta', None), 'TransferSyntaxUID', None)
        whole = bool(ds.preamble and syntax and ds.file_meta.get('MediaStorageSOPInstanceUID'))
        again = None
        if not whole or syntax == ImplicitVRLittleEndian:
            again = pydicom.dcmread(src, force=True)
    except Exception:
        return 'failed', None
    folder, name = os.path.join(job['folder'], *place[:-1]), place[-1]
    os.makedirs(folder, exist_ok=True)
    to = ExplicitVRLittleEndian if syntax in (None, ImplicitVRLittleEndian) else syntax
    if again is not None and _reencode(again, to, folder, name, job['run']):
        syntax = to
    elif whole:
        try:
            hvc.copy_file(src, folder, name, job['run'])
        except hvc.SourceError:
            return 'failed', None
    else:
        return 'failed', None
    try:
        return 'new', _directory_entry(ds, syntax, place)
    except Exception:
        hvc.remove_quietly(os.path.join(folder, name))
        return 'failed', None


def copy_files(job, items):
    """One worker task.  items: (path, SOP instance UID or None, its place
    below job['folder'] as four names).
    -> ([(outcome, directory entry or None)], None or (errno, text) of the
    trouble that ended it early).  The error's own text holds the path."""
    out = []
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')           # pydicom quotes values in its warnings
        for path, sop, place in items:
            try:
                out.append(_one_file(job, path, sop, place))
            except OSError as exc:
                return out, (exc.errno, exc.strerror or type(exc).__name__)
    return out, None


def _places(plans):
    """-> [(plan, series UID, path, SOP instance UID, place)].  File IDs on
    media: up to 8 characters each, capitals, digits and _, no extension."""
    out, patients = [], {}
    for plan in plans:
        name, pid, _day = plan['who']
        key = (pid, name) if pid or name else plan['study_uid']
        patient, studies = patients.setdefault(key, (f'PAT{len(patients) + 1:05d}', []))
        studies.append(plan)
        for e, series in enumerate(plan['series'], 1):
            for i, (path, _size, sop) in enumerate(series['files'], 1):
                out.append((plan, series['uid'], path, sop, (
                    patient, f'STU{len(studies):05d}', f'SER{e:05d}', f'IMG{i:05d}')))
    return out


def _export_dicom(folder, plans, run, is_cancelled, stop, progress, res):
    files = _places(plans)
    res['need'] = sum(max(size or 0, _CLUSTER) for p in plans for s in p['series']
                      for _path, size, _sop in s['files'])
    res['free'] = shutil.disk_usage(folder).free
    if res['need'] + _SPARE > res['free']:
        res['error'] = 'space'
        return
    target = os.path.join(folder, _IMAGES_DIR)
    os.mkdir(target)                              # from here on what is in it is ours
    whole = False
    try:
        whole = _fill(folder, target, files, run, is_cancelled, progress, res)
    finally:
        if not whole:
            for wait in _CLEAR_WAITS:             # a virus scanner may be reading them
                shutil.rmtree(target, ignore_errors=True)
                if not os.path.lexists(target):
                    break
                time.sleep(wait)
            else:
                res['left'].append(target)


def _fill(folder, target, files, run, is_cancelled, progress, res):
    """Copy the files and list them -> whether the file-set is whole."""
    job = {'folder': target, 'run': hvc.RUN}
    entries, left_out, seen = [], {}, 0
    progress(0, len(files))
    for offset, outcomes in _batches(run, functools.partial(copy_files, job),
                                     [f[2:] for f in files], _BATCH, is_cancelled):
        for (plan, series, _path, _sop, place), (what, entry) in zip(files[offset:], outcomes):
            if entry is not None:
                res['new'] += 1
                entries.append((place, entry))
            elif what == 'failed':
                res['failed'] += 1
            else:
                key = (id(plan), series, what)
                left_out.setdefault(key, [plan, series, what, 0])[3] += 1
        seen += len(outcomes)
        progress(seen, len(files))
    res['skipped'] = [tuple(x) for x in left_out.values()]
    if seen < len(files):
        res['cancelled'] = True
        return False
    if entries:
        entries.sort(key=lambda x: x[0])          # the studies of one patient together
        write_directory(os.path.join(folder, _DIRECTORY), entries)
    return bool(entries)


def _element(number, vr, value):
    """One element of group 0004, explicit VR little endian."""
    if isinstance(value, str):
        value = value.encode('ascii')
        if len(value) % 2:
            value += b'\0' if vr == 'UI' else b' '
    else:
        value = struct.pack('<L' if vr == 'UL' else '<H', value)
    return struct.pack('<HH2sH', 4, number, vr.encode(), len(value)) + value


def write_directory(path, entries):
    """Write a DICOMDIR.  entries: [(place, _directory_entry())], sorted by
    place, a file's place being its patient, study, series and own name."""
    # The records, each with the numbers of the next one of its level and of
    # the first one of the level below it.
    records, before = [], ()                      # [type etc., elements, next, lower]
    last = [None] * 5                             # the latest record of each level
    for place, (kind, sop_class, sop, syntax, parts) in entries:
        same = 0
        while same < 3 and before[:same + 1] == place[:same + 1]:
            same += 1
        for level in range(same, 4):
            n = len(records)
            about = _element(0x1430, 'CS', ('PATIENT', 'STUDY', 'SERIES', kind)[level])
            if level == 3:
                about += (_element(0x1500, 'CS', '\\'.join((_IMAGES_DIR, *place)))
                          + _element(0x1510, 'UI', sop_class) + _element(0x1511, 'UI', sop)
                          + _element(0x1512, 'UI', syntax))
            records.append([about, parts[level], None, None])
            if last[level] is not None:
                records[last[level]][2] = n
            elif level:
                records[last[level - 1]][3] = n
            else:
                first = n
            last[level], last[level + 1] = n, None
        before = place

    head = io.BytesIO()
    fp = DicomBytesIO()
    fp.is_little_endian, fp.is_implicit_VR = True, False
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = MediaStorageDirectoryStorage
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    write_file_meta_info(fp, meta, enforce_standard=True)
    head.write(b'\0' * 128 + b'DICM' + fp.getvalue())
    head.write(_element(0x1130, 'CS', 'HWANGVIEWER'))
    fixed = 12                                    # an element with a 4-byte value
    start = head.tell() + 2 * fixed + 10 + 12     # + consistency flag, head of the sequence
    offsets, at = [], start
    for about, elements, _next, _lower in records:
        offsets.append(at)
        at += 8 + 2 * fixed + 10 + len(about) + len(elements)
    head.write(_element(0x1200, 'UL', offsets[first]))
    head.write(_element(0x1202, 'UL', offsets[last[0]]))
    head.write(_element(0x1212, 'US', 0))
    head.write(struct.pack('<HH2sHL', 4, 0x1220, b'SQ', 0, at - start))
    tmp = hvc.part_name(os.path.dirname(path))
    try:
        with open(tmp, 'wb') as f:
            f.write(head.getvalue())
            for about, elements, following, lower in records:
                body = (_element(0x1400, 'UL', 0 if following is None else offsets[following])
                        + _element(0x1410, 'US', 0xFFFF)
                        + _element(0x1420, 'UL', 0 if lower is None else offsets[lower])
                        + about + elements)
                f.write(struct.pack('<HHL', 0xFFFE, 0xE000, len(body)) + body)
        hvc.when_free(os.replace, tmp, path)
    finally:
        hvc.remove_quietly(tmp)


# ─────────────────────────────────────────────────────────────
#  NIfTI volumes
# ─────────────────────────────────────────────────────────────
def _plain(text, limit):
    """`text` for a file name that every analysis program can open."""
    return re.sub(r'[^A-Za-z0-9.-]+', '_', str(text or ''))[:limit].strip('_.-')


def _free_name(name, taken):
    n, out = 2, name
    while out.casefold() in taken:
        out, n = f'{name}-{n}', n + 1
    taken.add(out.casefold())
    return out


def volume_names(plans):
    """-> [(plan, name of its folder, [name of each series' files])].  Folders
    are named after the subject number or else the patient ID, never after the
    patient, and the study date."""
    out, folders = [], set()
    for plan in plans:
        _name, pid, day = plan['who']
        who = _plain(plan['subject'], 40) or _plain(pid, 40) or 'study'
        folder = _free_name('_'.join(x for x in (who, day) if x), folders)
        numbers, stems = set(), []
        for s in plan['series']:
            # The number is made unique, not the whole name: a volume of one
            # series, "0003_x_e1", must not be another one's "0003" + "x_e1".
            number = _free_name('0000' if s['number'] is None else f"{s['number']:04d}", numbers)
            stems.append('_'.join(x for x in (number, _plain(s['description'], 40)) if x))
        out.append((plan, folder, stems))
    return out


def pace_files(stop):
    """Beginning of the paths where workers write how far they are in a series."""
    return os.path.join(os.path.dirname(stop), 'pace-')


def under_way(stop):
    """How many files of the series that are not finished are done."""
    n = 0
    for path in glob.glob(glob.escape(pace_files(stop)) + '*'):
        try:
            with open(path) as f:
                n += int(f.read() or 0)
        except (OSError, ValueError):
            pass
    return n


def _export_nifti(folder, plans, run, is_cancelled, stop, progress, res):
    items, where = [], []
    for plan, name, stems in volume_names(plans):
        os.makedirs(os.path.join(folder, name), exist_ok=True)
        for s, stem in zip(plan['series'], stems):
            items.append(([path for path, _size, _sop in s['files']],
                          os.path.join(folder, name, stem)))
            where.append((plan, name, s))
    total = sum(len(paths) for paths, _base in items)
    job = {'stop': stop, 'run': hvc.RUN, 'pace': pace_files(stop) if stop else ''}
    done = images = 0
    table = []
    progress(0, total)
    try:
        for offset, results in _batches(run, functools.partial(hv_nifti.convert_series, job),
                                        items, 1, is_cancelled):
            for (plan, name, s), (rows, left) in zip(where[offset:], results):
                day = plan['who'][2]
                first = {'folder': name, 'study_date': day}
                table += [((name, offset, k), {**first, **row}) for k, row in enumerate(rows)]
                table += [((name, offset, len(rows) + k), {
                    **first, 'modality': s['modality'], 'series_number': s['number'],
                    'series_description': s['description'],
                    'left_out': f'{reason} ({n} images)'}) for k, (reason, n) in enumerate(left)]
                res['new'] += len(rows)
                res['skipped'] += [(plan, s['uid'], reason, n) for reason, n in left]
                done += 1
                images += len(s['files'])
            progress(images, total)
        if done < len(items):
            res['cancelled'] = True
    finally:
        for name in {name for _plan, name, _s in where}:
            res['left'] += hvc.drop_parts(os.path.join(folder, name))
            hvc.drop_empty_dirs(os.path.join(folder, name))
        if res['new'] or (table and done == len(items)):      # else there is nothing to describe
            _write_table(os.path.join(folder, TABLE), [row for _k, row in sorted(
                table, key=lambda x: x[0])])


def _write_table(path, rows):
    columns = ('folder', 'study_date', *hv_nifti.COLUMNS, 'left_out')
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:      # Excel needs the mark
        out = csv.writer(f)
        out.writerow(columns)
        out.writerows([hv_xlsx.csv_cell(row.get(c, '')) for c in columns] for row in rows)
