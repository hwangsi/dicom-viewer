"""Tests for hv_export and Library.export_studies: studies as a DICOM file-set
or as NIfTI volumes.  Made-up studies only."""

import csv
import errno
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pydicom                                                              # noqa: E402
from pydicom.dataset import Dataset, FileMetaDataset                        # noqa: E402
from pydicom.fileset import FileSet                                         # noqa: E402
from pydicom.uid import ExplicitVRLittleEndian, ImplicitVRLittleEndian      # noqa: E402

import hv_collection as hvc                                                 # noqa: E402
import hv_export as hve                                                     # noqa: E402
import hv_nifti                                                             # noqa: E402
from hv_dicom import _collect_dicom_candidates                              # noqa: E402
from hv_library import Library                                              # noqa: E402
from make_dicom import write_file, write_study                              # noqa: E402


def files_in(folder):
    return sorted(os.path.relpath(os.path.join(d, n), folder).replace(os.sep, '/')
                  for d, _s, names in os.walk(folder) for n in names)


def content(folder):
    out = {}
    for name in files_in(folder):
        with open(os.path.join(folder, name), 'rb') as f:
            out[name] = f.read()
    return out


class ExportCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvex-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data = os.path.join(self.tmp, 'reading')
        self.kim, self.kim_series = write_study(
            os.path.join(self.data, 'kim'), series=[(2, 'T2', 3), (9, 'Arterial phase', 12)],
            patient_name='김영희', patient_id='P/1', modality='MR', study_date='20261201')
        self.kim2, _ = write_study(
            os.path.join(self.data, 'kim2'), series=[(1, 'T1 post', 4)], modality='MR',
            patient_name='김영희', patient_id='P/1', study_date='20261220')
        self.lee, _ = write_study(
            os.path.join(self.data, 'lee'), series=[(1, 'Scout', 1), (2, 'Lung', 5)],
            patient_name='LEE^CHULSOO', patient_id='P2', study_date='20261211')
        self.out = os.path.join(self.tmp, 'out')
        self.lib = Library(os.path.join(self.tmp, 'db', 'library.db'))
        self.addCleanup(self.lib.close)
        self.root = self.scan(self.data)

    def scan(self, folder):
        rid = self.lib.add_root(folder)[0]
        self.lib.scan_root(rid)
        return rid

    def plans(self, *uids, root=None):
        return [self.lib.export_plan(u, root or self.root)
                for u in uids or (self.kim, self.lee, self.kim2)]

    def export(self, kind, plans=None, **how):
        return self.lib.export_studies(kind, self.out, self.plans() if plans is None else plans,
                                       **how)

    def assertClean(self):
        """No half-written files, and no folders for the workers to look into."""
        self.assertFalse([n for n in files_in(self.tmp) if n.endswith('.part')])


class Plans(ExportCase):
    def test_plan(self):
        plan, = self.plans(self.kim)
        self.assertEqual((plan['who'], plan['source'], plan['subject']),
                         (('김영희', 'P/1', '20261201'), self.root, ''))
        self.assertEqual([(s['uid'], s['number'], s['description'], len(s['files']))
                          for s in plan['series']],
                         [(self.kim_series[0], 2, 'T2', 3), (self.kim_series[1], 9, 'Arterial phase', 12)])
        self.assertEqual(hve.totals([plan])[:3], (1, 2, 15))
        self.assertEqual(hve.totals([plan])[3], sum(
            os.path.getsize(p) for s in plan['series'] for p, _z, _s in s['files']))

    def test_not_there(self):
        self.assertIsNone(self.lib.export_plan('1.2.3', self.root))
        other = self.scan(tempfile.mkdtemp(dir=self.tmp))
        self.assertIsNone(self.lib.export_plan(self.kim, other))

    def test_a_file_that_is_there_twice_goes_once(self):
        shutil.copytree(os.path.join(self.data, 'kim', 'S002'), os.path.join(self.data, 'kim', 'again'))
        self.lib.scan_root(self.root)
        self.assertEqual(hve.totals(self.plans(self.kim))[2], 15)

    def test_only_some_series(self):
        plans = self.plans()
        def left(words):
            return [s['description'] for p in hve.only(plans, words) for s in p['series']]
        self.assertEqual(left('ART, lung'), ['Arterial phase', 'Lung'])
        self.assertEqual(left('nothing like it'), [])
        self.assertEqual(len(left(' , ')), 5)
        self.assertEqual(len(hve.only(plans, 'lung')), 1)          # no study without series
        self.assertEqual(len(plans[0]['series']), 2)               # what was given is as it was


class FileSets(ExportCase):
    def test_file_set(self):
        """Every file is listed, byte for byte the same, and can be found from
        the patient down."""
        before = content(self.data)
        res = self.export(hve.DICOM)
        self.assertEqual((res['new'], res['failed'], res['skipped'], res['error'], res['cancelled']),
                         (25, 0, [], None, False))
        self.assertEqual(content(self.data), before)
        names = files_in(self.out)
        self.assertEqual((names[-1], len(names)), ('DICOMDIR', 26))
        for name in names:
            for part in name.split('/'):
                self.assertRegex(part, r'\A[A-Z0-9_]{1,8}\Z')
        fs = FileSet(os.path.join(self.out, 'DICOMDIR'))
        self.assertEqual(len(fs), 25)
        originals = {pydicom.dcmread(os.path.join(self.data, n)).SOPInstanceUID: data
                     for n, data in before.items()}
        for instance in fs:
            with open(instance.path, 'rb') as f:
                self.assertEqual(f.read(), originals.pop(instance.SOPInstanceUID))
        self.assertEqual(originals, {})
        self.assertEqual(len(_collect_dicom_candidates(Path(self.out))), 25)       # our own viewer opens it
        ds = pydicom.dcmread(os.path.join(self.out, 'DICOMDIR'))
        kinds = [r.DirectoryRecordType for r in ds.DirectoryRecordSequence]
        self.assertEqual([kinds.count(k) for k in ('PATIENT', 'STUDY', 'SERIES', 'IMAGE')],
                         [2, 3, 5, 25])             # the two studies of one patient are together
        self.assertEqual([str(r.PatientName) for r in ds.DirectoryRecordSequence
                          if r.DirectoryRecordType == 'PATIENT'], ['김영희', 'LEE^CHULSOO'])
        self.assertClean()

    def test_offsets_by_hand(self):
        """Following the numbers in the file itself, as a PACS does."""
        self.export(hve.DICOM)
        ds = pydicom.dcmread(os.path.join(self.out, 'DICOMDIR'))
        records = {item.seq_item_tell: item for item in ds.DirectoryRecordSequence}

        def walk(offset, level):
            seen = []
            while offset:
                r = records[offset]
                self.assertEqual(r.DirectoryRecordType, ('PATIENT', 'STUDY', 'SERIES', 'IMAGE')[level])
                below = r.OffsetOfReferencedLowerLevelDirectoryEntity
                seen.append(walk(below, level + 1) if level < 3 else r.ReferencedFileID[-1])
                self.assertEqual(bool(below), level < 3)
                last, offset = offset, r.OffsetOfTheNextDirectoryRecord
            if level == 0:
                self.assertEqual(
                    last, ds.OffsetOfTheLastDirectoryRecordOfTheRootDirectoryEntity)
            return seen
        tree = walk(ds.OffsetOfTheFirstDirectoryRecordOfTheRootDirectoryEntity, 0)
        self.assertEqual([[[len(x) for x in study] for study in patient] for patient in tree],
                         [[[3, 12], [4]], [[1, 5]]])

    def odd_files(self):
        """A study of files that cannot go as they are."""
        folder, uid = os.path.join(self.data, 'odd'), pydicom.uid.generate_uid()
        series = pydicom.uid.generate_uid()
        for k in range(1, 7):
            write_file(os.path.join(folder, f'{k}.dcm'), study_uid=uid, series_uid=series,
                       instance_number=k, patient_id='')
        def change(k):
            path = os.path.join(folder, f'{k}.dcm')
            ds = pydicom.dcmread(path)
            return path, ds
        path, ds = change(1)                                   # implicit VR
        ds.file_meta.TransferSyntaxUID = ImplicitVRLittleEndian
        ds.save_as(path, implicit_vr=True, little_endian=True, enforce_file_format=True)
        path, ds = change(2)                                   # without the DICOM header
        ds.file_meta = FileMetaDataset()
        ds.preamble = None
        ds.save_as(path, implicit_vr=True, little_endian=True, enforce_file_format=False)
        path, ds = change(3)                                   # the manufacturer's own kind
        ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = '1.3.12.2.1107.5.9.1'
        ds.save_as(path)
        path, ds = change(4)                                   # no UID of its own
        del ds.SOPInstanceUID
        ds.save_as(path)
        self.lib.scan_root(self.root)
        return folder, uid

    def test_files_that_cannot_go_as_they_are(self):
        folder, uid = self.odd_files()
        res = self.export(hve.DICOM, self.plans(uid))
        self.assertEqual((res['new'], res['failed']), (4, 0))
        self.assertEqual(sorted((why, n) for _p, _s, why, n in res['skipped']),
                         [('nouid', 1), ('private', 1)])
        fs = FileSet(os.path.join(self.out, 'DICOMDIR'))
        self.assertEqual(len(fs), 4)
        for instance in fs:
            ds = instance.load()
            self.assertEqual(ds.file_meta.TransferSyntaxUID, ExplicitVRLittleEndian)
            source = pydicom.dcmread(os.path.join(folder, f'{ds.InstanceNumber}.dcm'), force=True)
            self.assertEqual(ds.PixelData, source.PixelData)
            self.assertEqual({k: v for k, v in ds.items() if k.group != 2}.keys(),
                             {k: v for k, v in source.items() if k.group != 2}.keys())
        ds = pydicom.dcmread(os.path.join(self.out, 'DICOMDIR'))
        self.assertTrue(ds.DirectoryRecordSequence[0].PatientID)    # may not be empty here

    def test_another_file_since_the_scan(self):
        """It may be another patient's."""
        plans = self.plans(self.lee)
        path = plans[0]['series'][0]['files'][0][0]
        write_file(path, study_uid='1.2.3', series_uid='1.2.4', patient_name='SOMEONE^ELSE')
        res = self.export(hve.DICOM, plans)
        self.assertEqual((res['new'], res['failed']), (5, 1))
        self.assertNotIn(b'SOMEONE', b''.join(content(self.out).values()))

    def test_missing_file(self):
        plans = self.plans(self.lee)
        os.remove(plans[0]['series'][1]['files'][2][0])
        res = self.export(hve.DICOM, plans)
        self.assertEqual((res['new'], res['failed'], res['error']), (5, 1, None))
        self.assertEqual(len(FileSet(os.path.join(self.out, 'DICOMDIR'))), 5)

    def test_onto_a_stick_with_other_things_on_it(self):
        os.makedirs(os.path.join(self.out, 'photos'))
        for name in ('photos/a.jpg', 'notes.txt'):
            with open(os.path.join(self.out, name), 'w') as f:
                f.write(name)
        self.assertFalse(hve.in_the_way(self.out, hve.DICOM))
        self.assertTrue(hve.in_the_way(self.out, hve.NIFTI))
        stop = iter([False] * 3 + [True] * 1000)
        res = self.export(hve.DICOM, is_cancelled=lambda: next(stop))
        self.assertTrue(res['cancelled'])
        self.assertEqual(files_in(self.out), ['notes.txt', 'photos/a.jpg'])
        self.assertEqual(self.export(hve.DICOM)['new'], 25)
        self.assertEqual(files_in(self.out)[-2:], ['notes.txt', 'photos/a.jpg'])

    def test_what_is_there_already_is_left_alone(self):
        """Also when it came after the user was asked."""
        for name in ('DICOM/PAT00001/other', 'DICOMDIR'):
            with self.subTest(name=name):
                shutil.rmtree(self.out, ignore_errors=True)
                os.makedirs(os.path.dirname(os.path.join(self.out, name)), exist_ok=True)
                with open(os.path.join(self.out, name), 'w') as f:
                    f.write("another patient's")
                for kind in hve.KINDS:
                    res = self.export(kind)
                    self.assertEqual((res['error'], res['new']), ('taken', 0))
                    self.assertEqual(files_in(self.out), [name])

    def test_stopped_or_failed_leaves_nothing(self):
        stop = iter([False] * 2 + [True] * 1000)
        res = self.export(hve.DICOM, is_cancelled=lambda: next(stop))
        self.assertTrue(res['cancelled'])
        self.assertFalse(os.path.exists(self.out))
        real, done = hvc.copy_file, []

        def full(*args):
            done.append(1)
            if len(done) > 5:
                raise OSError(errno.ENOSPC, "No space left on device", 'C:\\HONG^GILDONG')
            return real(*args)
        with mock.patch.object(hvc, 'copy_file', full):
            res = self.export(hve.DICOM)
        self.assertEqual(res['error'], 'space')
        self.assertFalse(os.path.exists(self.out))
        with mock.patch.object(hvc, 'copy_file', side_effect=PermissionError(13, "Access denied", 'x')):
            res = self.export(hve.DICOM)
        self.assertEqual(res['error'], "Access denied")
        self.assertFalse(os.path.exists(self.out))

    def test_what_cannot_be_deleted_is_reported(self):
        """On Windows, a file that another program holds open for long."""
        real, copy, tries, copied = shutil.rmtree, hvc.copy_file, [], []

        def held(path, **kwargs):
            tries.extend([path] if path.startswith(self.out) else [])
            if len(tries) > busy or not path.startswith(self.out):
                real(path, **kwargs)

        def refused(*args):
            copied.append(args)
            if len(copied) > 5:
                raise PermissionError(13, "Access denied")
            return copy(*args)
        for busy, left in ((3, []), (1000, [os.path.join(self.out, 'DICOM')])):
            for how in ('error', 'cancelled'):
                with self.subTest(busy=busy, how=how):
                    tries.clear(), copied.clear()
                    stop = iter([False] * 3 + [True] * 1000)
                    with mock.patch.object(shutil, 'rmtree', held), \
                            mock.patch.object(hve.time, 'sleep'), \
                            mock.patch.object(hvc, 'copy_file', refused if how == 'error' else copy):
                        res = self.export(hve.DICOM, is_cancelled=(
                            lambda: next(stop)) if how == 'cancelled' else lambda: False)
                    self.assertTrue(res[how])
                    self.assertEqual(res['left'], left)
                    self.assertEqual(os.path.exists(self.out), bool(left))
                    shutil.rmtree(self.out, ignore_errors=True)
        # Nothing but empty folders: these go, and there is nothing to say.
        tries.clear()
        with mock.patch.object(shutil, 'rmtree', held), mock.patch.object(hve.time, 'sleep'), \
                mock.patch.object(hvc, 'copy_file', side_effect=PermissionError(13, "Access denied")):
            res = self.export(hve.DICOM)
        self.assertEqual((res['left'], os.path.exists(self.out)), ([], False))

    def test_what_ended_with_the_program_is_told_the_next_time(self):
        images, temp = os.path.join(self.out, 'DICOM'), []

        def write(kind, folder, _plans, _run, _cancelled, stop, _progress):
            temp.append(os.path.dirname(stop))
            self.assertEqual(self.lib.unfinished_exports(), [])        # it is at work
            os.makedirs(images)
            open(os.path.join(images, 'IMG00001' if kind == hve.DICOM else hvc.part_name('')), 'w').close()
            if how == 'whole':                                         # just before the end
                if kind == hve.DICOM:
                    open(os.path.join(folder, 'DICOMDIR'), 'w').close()
                else:
                    shutil.rmtree(images)
            if how in ('killed', 'whole'):
                raise KeyboardInterrupt
            return {**hvc.new_result(), 'left': [images] if how == 'held' else []}
        for kind in hve.KINDS:
            for how, told in (('killed', 1), ('held', 1), ('whole', 0), ('done', 0)):
                with self.subTest(kind=kind, how=how):
                    # (that it is at work is to be seen at once, not when a thread gets to it)
                    with mock.patch.object(hve, 'export', write), \
                            mock.patch.object(threading, 'Thread'):
                        try:
                            self.export(kind)
                        except KeyboardInterrupt:
                            pass
                    left = self.lib.unfinished_exports()
                    self.assertEqual(len(left), told)
                    self.assertTrue(all(p.startswith(images) for p in left))
                    self.assertEqual(self.lib.unfinished_exports(), [])         # once
                    shutil.rmtree(self.out)
        self.assertFalse([t for t in temp if os.path.exists(t)])
        # Without a chance to tidy up: the folder in Temp goes too, but nothing else would.
        stale = tempfile.mkdtemp(prefix='hv-export-')
        self.addCleanup(shutil.rmtree, stale, ignore_errors=True)
        for tmp in (stale, self.data):
            self.lib.set_setting('exports', json.dumps([{'kind': 'dicom', 'folder': self.out, 'tmp': tmp}]))
            self.assertEqual(self.lib.unfinished_exports(), [])
        self.assertEqual((os.path.exists(stale), os.path.exists(self.data)), (False, True))
        for text in ('', '{', 'null', '[1]', '[{"kind": "dicom"}]', '{"a": 1}'):
            self.lib.set_setting('exports', text)
            self.assertEqual(self.lib.unfinished_exports(), [])
        # Told while the program ran: not again.
        self.lib.set_setting('exports', json.dumps([{'kind': 'dicom', 'folder': self.out, 'tmp': 'x'}]))
        os.makedirs(images)
        self.lib.export_told(self.out)
        self.assertEqual(self.lib.unfinished_exports(), [])

    def test_no_room(self):
        usage = shutil.disk_usage(self.tmp)
        with mock.patch.object(shutil, 'disk_usage', return_value=usage._replace(free=1000)):
            res = self.export(hve.DICOM)
        self.assertEqual((res['error'], res['free']), ('space', 1000))
        self.assertGreater(res['need'], 25 * 8192)
        self.assertFalse(os.path.exists(self.out))

    def test_nothing_to_list(self):
        folder, uid = self.odd_files()
        for k in (1, 2, 5, 6):
            os.remove(os.path.join(folder, f'{k}.dcm'))
        self.lib.scan_root(self.root)
        res = self.export(hve.DICOM, self.plans(uid))
        self.assertEqual((res['new'], len(res['skipped'])), (0, 2))
        self.assertFalse(os.path.exists(self.out))


class Volumes(ExportCase):
    def table(self):
        with open(os.path.join(self.out, hve.TABLE), encoding='utf-8-sig', newline='') as f:
            return list(csv.DictReader(f))

    def test_volumes_and_their_table(self):
        res = self.export(hve.NIFTI)
        self.assertEqual((res['new'], res['failed'], res['error']), (4, 0, None))
        self.assertEqual([(p['study_uid'], why, n) for p, _s, why, n in res['skipped']],
                         [(self.lee, 'single', 1)])
        self.assertEqual(files_in(self.out), [
            'P2_20261211/0002_Lung.nii.gz', 'P_1_20261201/0002_T2.nii.gz',
            'P_1_20261201/0009_Arterial_phase.nii.gz', 'P_1_20261220/0001_T1_post.nii.gz',
            'series.csv'])
        rows = self.table()
        self.assertEqual([(r['folder'], r['study_date'], r['file'], r['left_out']) for r in rows], [
            ('P2_20261211', '20261211', '', 'single (1 images)'),
            ('P2_20261211', '20261211', '0002_Lung.nii.gz', ''),
            ('P_1_20261201', '20261201', '0002_T2.nii.gz', ''),
            ('P_1_20261201', '20261201', '0009_Arterial_phase.nii.gz', ''),
            ('P_1_20261220', '20261220', '0001_T1_post.nii.gz', '')])
        everything = b''.join(content(self.out).values()) + ' '.join(files_in(self.out)).encode()
        for name in ('김영희', 'LEE', 'CHULSOO'):
            self.assertNotIn(name.encode(), everything)
        self.assertClean()

    def test_named_after_the_subject_number(self):
        rid = self.lib.create_collection('Trial', os.path.join(self.tmp, 'home'), purpose='research')
        self.lib.copy_into(rid, [self.lib.copy_plan(rid, self.lee, self.root)])
        self.lib.scan_root(rid)
        self.lib.set_fields(rid, [self.lee], {'subject': 'HCC 007'})
        self.export(hve.NIFTI, self.plans(self.lee, root=rid))
        self.assertIn('HCC_007_20261211/0002_Lung.nii.gz', files_in(self.out))

    def test_names_that_would_be_the_same(self):
        def plan(pid, series, subject=''):
            return {'who': ('X', pid, '20260101'), 'subject': subject,
                    'series': [{'number': n, 'description': d} for n, d in series]}
        plans = [plan('가나', [(3, 'x'), (3, 'x e1'), (None, 'ＡＢ')]), plan('a.b', [(1, '../../etc')]),
                 plan('A.B', [(1, 'CON:<>')]), plan('', [])]
        found = hve.volume_names(plans)
        self.assertEqual([(folder, stems) for _p, folder, stems in found], [
            ('study_20260101', ['0003_x', '0003-2_x_e1', '0000']),
            ('a.b_20260101', ['0001_etc']), ('A.B_20260101-2', ['0001_CON']),
            ('study_20260101-2', [])])

    def test_a_table_is_not_a_program(self):
        """Excel would run a cell that begins with =."""
        folder = os.path.join(self.data, 'bad')
        uid, _ = write_study(folder, series=[(1, '=HYPERLINK("x")', 3)], patient_id='=1+1')
        self.lib.scan_root(self.root)
        self.export(hve.NIFTI, self.plans(uid))
        self.assertEqual(self.table()[0]['series_description'], '\'=HYPERLINK("x")')

    def test_stopping_keeps_what_is_done(self):
        real, stop = hv_nifti._one_series, threading.Event()

        def then_stop(paths, base, job):
            if 'Arterial' in base:
                stop.set()
                end = time.time() + 10
                while not os.path.exists(job['stop']) and time.time() < end:
                    time.sleep(0.01)
            return real(paths, base, job)
        with mock.patch.object(hv_nifti, '_one_series', then_stop):
            res = self.export(hve.NIFTI, is_cancelled=stop.is_set)
        self.assertEqual((res['cancelled'], res['new']), (True, 1))
        self.assertEqual(files_in(self.out), ['P_1_20261201/0002_T2.nii.gz', 'series.csv'])
        self.assertEqual([r['file'] for r in self.table()], ['0002_T2.nii.gz'])

    def test_progress_within_one_long_series(self):
        folder, told = os.path.join(self.data, 'long'), []
        uid, _ = write_study(folder, series=[(1, 'Thin', 12)], patient_id='L1')
        self.lib.scan_root(self.root)
        read = hv_nifti._Reader.__call__

        def slowly(reader, im):
            time.sleep(0.1)
            return read(reader, im)
        with mock.patch.object(hv_nifti._Reader, '__call__', slowly):
            res = self.export(hve.NIFTI, self.plans(uid), progress=lambda *x: told.append(x))
        self.assertEqual((res['new'], told[0], told[-1]), (1, (0, 12), (12, 12)))
        self.assertGreater(len(told), 3)
        self.assertEqual(told, sorted(set(told)))                  # never back, nothing twice

    def test_stopped_before_anything_was_made(self):
        plans = hve.only(self.plans(self.lee), 'scout') + self.plans(self.kim)
        stop = threading.Event()
        res = self.export(hve.NIFTI, plans, is_cancelled=stop.is_set,
                          progress=lambda done, _total: done and stop.set())
        self.assertEqual((res['cancelled'], res['new'], len(res['skipped'])), (True, 0, 1))
        self.assertFalse(os.path.exists(self.out))

    def test_disk_full(self):
        def full(path, *_args):
            raise OSError(errno.ENOSPC, "No space left on device", path)
        with mock.patch.object(hv_nifti, '_write', full):
            res = self.export(hve.NIFTI)
        self.assertEqual((res['error'], res['new']), ('space', 0))
        self.assertGreater(res['need'], 0)
        self.assertFalse(os.path.exists(self.out))

    def test_nothing_made(self):
        plans = hve.only(self.plans(), 'scout')
        res = self.export(hve.NIFTI, plans)
        self.assertEqual((res['new'], len(res['skipped'])), (0, 1))
        self.assertEqual(files_in(self.out), ['series.csv'])       # which says why


class WithWorkers(ExportCase):
    """In the worker processes, as in the program."""

    def test_same_result(self):
        for kind in hve.KINDS:
            with self.subTest(kind=kind):
                here = self.export(kind)
                alone = content(self.out)
                shutil.rmtree(self.out)
                with ProcessPoolExecutor(2) as pool:
                    there = self.export(kind, get_executor=lambda: pool)
                self.assertEqual((here['new'], here['failed']), (there['new'], there['failed']))
                together = content(self.out)
                self.assertEqual(alone.keys(), together.keys())
                for name in alone:
                    if name != 'DICOMDIR':                          # has a new UID each time
                        self.assertEqual(alone[name], together[name], name)
                shutil.rmtree(self.out)
                self.assertClean()

    def test_half_of_the_workers_stay_free(self):
        """A series can take a minute: opening a study must not wait for it."""
        lock, now, most = threading.Lock(), [0], [0]
        real = hv_nifti.convert_series

        def counted(job, items):
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
            time.sleep(0.05)
            try:
                return real(job, items)
            finally:
                with lock:
                    now[0] -= 1
        with ThreadPoolExecutor(6) as pool, mock.patch.object(hv_nifti, 'convert_series', counted):
            res = self.export(hve.NIFTI, self.plans() * 3, get_executor=lambda: pool)
        self.assertEqual(res['new'], 12)
        self.assertEqual(most[0], 3)

    def test_nobody_writes_after_the_end(self):
        """Stopped in the middle: what the workers had begun is over."""
        stop = threading.Event()
        with ProcessPoolExecutor(2) as pool:
            res = self.export(hve.DICOM, get_executor=lambda: pool, is_cancelled=stop.is_set,
                              progress=lambda done, _total: done and stop.set())
            self.assertTrue(res['cancelled'])
            self.assertFalse(os.path.exists(self.out))
            time.sleep(0.3)
            self.assertFalse(os.path.exists(self.out))

    def test_broken_pool(self):
        class Broken:
            _max_workers = 2

            def submit(self, *_args):
                raise RuntimeError('cannot schedule new futures after shutdown')
        for kind, n in ((hve.DICOM, 25), (hve.NIFTI, 4)):
            res = self.export(kind, get_executor=Broken, discard_executor=lambda _ex: None)
            self.assertEqual((res['new'], res['error']), (n, None))
            shutil.rmtree(self.out)


class OtherKinds(ExportCase):
    def test_a_report_among_the_images(self):
        ds = Dataset()
        ds.file_meta = FileMetaDataset()
        ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = '1.2.840.10008.5.1.4.1.1.88.11'
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = pydicom.uid.generate_uid()
        ds.StudyInstanceUID, ds.SeriesInstanceUID = self.lee, pydicom.uid.generate_uid()
        ds.PatientName, ds.PatientID, ds.StudyDate = 'LEE^CHULSOO', 'P2', '20261211'
        ds.Modality, ds.SeriesNumber, ds.InstanceNumber = 'SR', 90, 1
        ds.CompletionFlag, ds.VerificationFlag = 'COMPLETE', 'UNVERIFIED'
        ds.ContentDate, ds.ContentTime = '20261211', '120000'
        path = os.path.join(self.tmp, 'report.dcm')
        ds.save_as(path, enforce_file_format=True)
        plan, = self.plans(self.lee)
        plan['series'].append({'uid': ds.SeriesInstanceUID, 'number': 90, 'description': 'Report',
                               'modality': 'SR', 'files': [(path, 1, ds.SOPInstanceUID)]})
        self.assertEqual(self.export(hve.DICOM, [plan])['new'], 7)
        listed = pydicom.dcmread(os.path.join(self.out, 'DICOMDIR')).DirectoryRecordSequence
        record, = [r for r in listed if r.DirectoryRecordType == 'SR DOCUMENT']
        self.assertEqual((record.CompletionFlag, record.VerificationFlag), ('COMPLETE', 'UNVERIFIED'))
        shutil.rmtree(self.out)
        res = self.export(hve.NIFTI, [plan])
        self.assertEqual({why for _p, _s, why, _n in res['skipped']}, {'single', 'noimage'})


if __name__ == '__main__':
    unittest.main()
