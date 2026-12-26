"""Local study library: a SQLite index of the DICOM studies in registered folders.

Qt-free, so it can be tested without a display and its header reader can run
in the viewer's worker processes.

How it is put together
  * A *root* is a folder the user registered.  Its files are indexed where
    they are and never modified, moved or deleted.
  * A *collection* is a root too (kind 'collection'), but one this program
    made: it holds copies of studies (hv_collection).  It may lie inside a
    registered folder; scanning that folder leaves it out.  One that only takes
    de-identified copies has the kind 'anonymized': v4.4.0, which knows nothing
    of them, treats that as a folder and does not copy originals into it.
  * `file` has one row per file path (not per SOP instance), so the same study
    may sit in several roots.  Files that turned out not to be DICOM are kept
    too (series_uid NULL) so a rescan does not read them again.
  * `study`, `series`, `file` and `study_root` are a cache: a rescan rebuilds
    them.  What the user entered (status, star, memo, tags) is in `study_user`,
    keyed by StudyInstanceUID, and survives a rebuild.
  * `study_fields` holds what was entered in the fields of a research or a
    teaching collection (hv_collection.FIELDS), per collection and study.  Like
    status and memo it is in collection.json as well; sync_collection keeps the
    two in step.
  * `anon_set` and `anon_study` say which patient is which number in the
    collections of de-identified copies (hv_anonymize).  They are nowhere else:
    not in the collection's folder, and no rescan can bring them back.
  * Saved filters of the study list are in `meta` (see Library.filters).
  * A rescan only reads files whose size or modification time changed.

One connection per thread.  The scanner thread does the bulk writes in short
transactions; the GUI thread reads and writes the small user edits.
"""

import contextlib
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import warnings
from collections import deque
from concurrent.futures import wait
from datetime import datetime

from hv_dicom import pydicom, _is_image_header, _NON_DICOM_EXTS, _NON_DICOM_NAMES, _tag
import hv_anonymize as hva
import hv_collection as hvc
import hv_export as hve

SCHEMA_VERSION = 2      # 2: study_root.subdir
# Versions whose file, series and study tables are laid out as they are now.
# The index of such a file can be taken over on import (study_root is worked
# out again here, so its missing subdir column in version 1 does not matter).
_IMPORTABLE_VERSIONS = ('1', '2')

# A library file with this name next to the program is used instead of the
# per-user one, so the program, its library and (optionally) the DICOM folders
# can travel together on a removable drive.
PORTABLE_NAME = 'HwangViewer-library.db'

STATUS_UNREAD = 0      # never opened
STATUS_ACTIVE = 1      # opened, not finished
STATUS_DONE   = 2

_BATCH          = 32     # files per worker task: short, so a study the user opens is not kept waiting
_EXPORT_TMP, _ALIVE = 'hv-export-', 'alive'     # its folder in Temp; the file that shows it is at work
_POOL_MIN_FILES = 64     # fewer changed files than this are read in the scanning thread
_ANON_BATCH     = 8      # files per worker task when making de-identified copies
_FLUSH_EVERY    = 400    # rows per write transaction (keeps the write lock short)
_NOTIFY_EVERY   = 2000   # files between "the list changed" notifications during a long scan

_INDEX_TABLES = ('file', 'series', 'study', 'study_root')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS root(
    id        INTEGER PRIMARY KEY,
    kind      TEXT    NOT NULL DEFAULT 'folder',
    path      TEXT    NOT NULL UNIQUE,
    name      TEXT    NOT NULL,
    ctype     TEXT,
    added_at  REAL,
    last_scan REAL,
    n_files   INTEGER NOT NULL DEFAULT 0,
    rel       TEXT,
    purpose   TEXT);
CREATE TABLE IF NOT EXISTS study_user(
    study_uid TEXT PRIMARY KEY,
    status    INTEGER NOT NULL DEFAULT 0,
    flagged   INTEGER NOT NULL DEFAULT 0,
    comment   TEXT    NOT NULL DEFAULT '',
    tags      TEXT    NOT NULL DEFAULT '',
    opened_at REAL);
CREATE TABLE IF NOT EXISTS study(
    study_uid    TEXT PRIMARY KEY,
    patient_name TEXT, patient_id TEXT, birth_date TEXT, sex TEXT, age TEXT,
    study_date   TEXT, study_time TEXT, description TEXT, accession TEXT,
    institution  TEXT, referring TEXT, added_at REAL);
CREATE TABLE IF NOT EXISTS series(
    series_uid  TEXT PRIMARY KEY,
    study_uid   TEXT NOT NULL,
    number      INTEGER, description TEXT, modality TEXT, body_part TEXT);
CREATE INDEX IF NOT EXISTS series_study ON series(study_uid);
CREATE TABLE IF NOT EXISTS file(
    id              INTEGER PRIMARY KEY,
    root_id         INTEGER NOT NULL,
    relpath         TEXT    NOT NULL,
    size            INTEGER,
    mtime_ns        INTEGER,
    sop_uid         TEXT,
    series_uid      TEXT,
    instance_number INTEGER,
    UNIQUE(root_id, relpath));
CREATE INDEX IF NOT EXISTS file_series ON file(series_uid, root_id);
CREATE TABLE IF NOT EXISTS study_root(
    study_uid TEXT    NOT NULL,
    root_id   INTEGER NOT NULL,
    n_files   INTEGER NOT NULL,
    subdir    TEXT    NOT NULL DEFAULT '',
    PRIMARY KEY(study_uid, root_id));
CREATE TABLE IF NOT EXISTS study_fields(
    root_id   INTEGER NOT NULL,
    study_uid TEXT    NOT NULL,
    data      TEXT    NOT NULL,
    PRIMARY KEY(root_id, study_uid));
CREATE TABLE IF NOT EXISTS anon_set(
    set_id TEXT PRIMARY KEY,
    prefix TEXT NOT NULL,
    dates  TEXT NOT NULL,
    secret TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS anon_study(
    set_id       TEXT NOT NULL,
    study_uid    TEXT NOT NULL,
    new_uid      TEXT NOT NULL,
    code         TEXT NOT NULL,
    days         INTEGER,
    patient_id   TEXT, patient_name TEXT, birth_date TEXT,
    study_date   TEXT, description  TEXT, accession  TEXT,
    PRIMARY KEY(set_id, study_uid));
"""

_UPSERT_STUDY = """
INSERT INTO study(study_uid, patient_name, patient_id, birth_date, sex, age, study_date,
                  study_time, description, accession, institution, referring, added_at)
VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(study_uid) DO UPDATE SET
    patient_name=excluded.patient_name, patient_id=excluded.patient_id,
    birth_date=excluded.birth_date, sex=excluded.sex, age=excluded.age,
    study_date=excluded.study_date, study_time=excluded.study_time,
    description=excluded.description, accession=excluded.accession,
    institution=excluded.institution, referring=excluded.referring
"""
_UPSERT_SERIES = """
INSERT INTO series(series_uid, study_uid, number, description, modality, body_part)
VALUES(?, ?, ?, ?, ?, ?)
ON CONFLICT(series_uid) DO UPDATE SET
    study_uid=excluded.study_uid, number=excluded.number,
    description=excluded.description, modality=excluded.modality,
    body_part=excluded.body_part
"""
_UPSERT_FILE = """
INSERT INTO file(root_id, relpath, size, mtime_ns, sop_uid, series_uid, instance_number)
VALUES(?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(root_id, relpath) DO UPDATE SET
    size=excluded.size, mtime_ns=excluded.mtime_ns, sop_uid=excluded.sop_uid,
    series_uid=excluded.series_uid, instance_number=excluded.instance_number
"""
# For (study UID, folder id).  CROSS JOIN makes SQLite begin with the study: left
# to itself it goes through every file of the folder, for each study again.
_FILES_OF_STUDY = ("FROM series se CROSS JOIN file f ON f.series_uid = se.series_uid "
                   "WHERE se.study_uid=? AND f.root_id=?")


# ─────────────────────────────────────────────────────────────
#  Header reading (top-level: runs in the viewer's worker processes)
# ─────────────────────────────────────────────────────────────
_INDEX_TAGS = [
    'SOPClassUID', 'SOPInstanceUID', 'StudyInstanceUID', 'SeriesInstanceUID',
    'PatientName', 'PatientID', 'PatientBirthDate', 'PatientSex', 'PatientAge',
    'StudyDate', 'StudyTime', 'StudyDescription', 'AccessionNumber',
    'InstitutionName', 'ReferringPhysicianName',
    'Modality', 'SeriesNumber', 'SeriesDescription', 'BodyPartExamined',
    'InstanceNumber', 'Rows', 'Columns',
]


def _digits(text, n):
    d = ''.join(c for c in str(text) if c.isdigit())
    return d[:n] if len(d) >= n else ''


def _int(text):
    try:
        return int(float(str(text).strip()))
    except Exception:
        return None


def _person_name(text):
    """'HONG^GIL DONG^^^' -> 'HONG GIL DONG'.  Of several '='-separated
    representations the Hangul one is used if there is one."""
    groups = [g for g in str(text or '').split('=') if g.strip('^ ')]
    if not groups:
        return ''
    pick = next((g for g in groups if any('\uac00' <= c <= '\ud7a3' for c in g)), groups[0])
    return ' '.join(p.strip() for p in pick.split('^') if p.strip())


def _age_text(age, birth, study_date):
    """'058Y' -> '58', '006M' -> '6M'; from the two dates when the tag is empty."""
    a = str(age or '').strip().upper()
    if len(a) >= 2 and a[:-1].isdigit() and a[-1] in 'YMWD':
        n = int(a[:-1])
        return str(n) if a[-1] == 'Y' else f"{n}{a[-1]}"
    if a.isdigit():
        return str(int(a))
    try:
        b = datetime.strptime(birth, '%Y%m%d')
        s = datetime.strptime(study_date, '%Y%m%d')
        years = s.year - b.year - ((s.month, s.day) < (b.month, b.day))
        return str(years) if 0 <= years < 130 else ''
    except Exception:
        return ''


def read_index_record(path_str):
    """The handful of tags the study list needs from one file, or None if it
    is not a DICOM image."""
    try:
        ds = pydicom.dcmread(path_str, stop_before_pixels=True, force=True,
                             specific_tags=_INDEX_TAGS)
        if not _is_image_header(ds):
            return None
        birth = _digits(_tag(ds, 'PatientBirthDate'), 8)
        study_date = _digits(_tag(ds, 'StudyDate'), 8)
        return {
            'study_uid':       _tag(ds, 'StudyInstanceUID'),      # '' = has none: _SyntheticIds
            'series_uid':      _tag(ds, 'SeriesInstanceUID'),
            'sop_uid':         _tag(ds, 'SOPInstanceUID') or None,
            'patient_name':    _person_name(_tag(ds, 'PatientName')),
            'patient_id':      _tag(ds, 'PatientID'),
            'birth_date':      birth,
            'sex':             _tag(ds, 'PatientSex').upper()[:1],
            'age':             _age_text(_tag(ds, 'PatientAge'), birth, study_date),
            'study_date':      study_date,
            'study_time':      _digits(_tag(ds, 'StudyTime'), 6),
            'description':     _tag(ds, 'StudyDescription'),
            'accession':       _tag(ds, 'AccessionNumber'),
            'institution':     _tag(ds, 'InstitutionName'),
            'referring':       _person_name(_tag(ds, 'ReferringPhysicianName')),
            'modality':        _tag(ds, 'Modality').upper(),
            'series_number':   _int(_tag(ds, 'SeriesNumber')),
            'series_desc':     _tag(ds, 'SeriesDescription'),
            'body_part':       _tag(ds, 'BodyPartExamined'),
            'instance_number': _int(_tag(ds, 'InstanceNumber')),
        }
    except Exception:
        return None


def read_index_records(path_strs):
    """One worker task: records in the same order as the paths (None = not DICOM)."""
    return [read_index_record(s) for s in path_strs]


# ─────────────────────────────────────────────────────────────
#  Folder walk and batched reading
# ─────────────────────────────────────────────────────────────
def _walk_candidates(root, is_cancelled, leave_out=(), parts=None):
    """{relpath: (size, mtime_ns)} of the files under root worth a header read.

    Same rules as opening a folder in the viewer (skip dot files and the
    obvious non-DICOM extensions), except that '*.dcm wins' is decided per
    directory: a registered folder holds many studies and some of them may use
    extension-less file names.  size and mtime come from the directory listing,
    so an unchanged tree costs no per-file system call on Windows.
    leave_out: folders (normcase'd paths) that are indexed on their own.
    parts: a list that gets the paths of half-written copies."""
    out = {}
    stack = [(root, '')]
    while stack:
        if is_cancelled():
            break
        folder, rel = stack.pop()
        dcm, other = [], []
        try:
            with os.scandir(folder) as it:
                for e in it:
                    name = e.name
                    if name.startswith('.'):
                        if parts is not None and hvc.is_part(name):
                            parts.append(e.path)
                        continue
                    sub = f"{rel}/{name}" if rel else name
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if not leave_out or os.path.normcase(e.path) not in leave_out:
                                stack.append((e.path, sub))
                            continue
                        if not e.is_file():
                            continue
                        st = e.stat()
                    except OSError:
                        continue
                    ext = os.path.splitext(name)[1].lower()
                    if ext == '.dcm':
                        dcm.append((sub, st))
                    elif ext not in _NON_DICOM_EXTS and name.lower() not in _NON_DICOM_NAMES:
                        other.append((sub, st))
        except OSError:
            continue
        for sub, st in (dcm or other):
            out[sub] = (st.st_size, st.st_mtime_ns)
    return out


def _abs(root, rel):
    return os.path.join(root, *rel.split('/'))


def _read_in_batches(paths, get_executor, discard_executor, is_cancelled, on_error=None,
                     work=read_index_records, size=_BATCH, settle=False, least=_POOL_MIN_FILES,
                     half=False):
    """Yield (offset, work(slice)) for consecutive slices of paths, in order.

    With an executor only a few batches are in flight at a time, so whatever
    else the viewer submits (opening a study) gets a worker within one batch.
    If the executor fails or is shut down, on_error(exception) is called and
    the rest is read in this thread.
    least: with fewer paths than this the executor is not worth asking.
    half: leave half of the workers alone, for batches that take long.
    settle: for work that writes.  A batch that a worker has begun cannot be
    called back, so before this ends early, for whatever reason, it waits for
    those, and yields what they did as well."""
    chunks = [(i, paths[i:i + size]) for i in range(0, len(paths), size)]
    rest = range(len(chunks))
    if get_executor is not None and len(paths) >= least:
        pending = deque()      # (chunk index, future), oldest first
        nxt = 0
        ex = None

        def call_back():
            """Cancel what is pending -> what had been begun, as {chunk index: result}."""
            begun = [(k, fut) for k, fut in pending if not fut.cancel()]
            pending.clear()
            if not settle:
                return {}
            wait([fut for _k, fut in begun])
            return {k: fut.result() for k, fut in begun if fut.exception() is None}

        finished = {}
        try:
            while nxt < len(chunks) or pending:
                if is_cancelled():
                    rest = ()
                    finished = call_back()
                    break
                ex = get_executor()
                window = max(2, getattr(ex, '_max_workers', 4)) // (2 if half else 1)
                while nxt < len(chunks) and len(pending) < window:
                    pending.append((nxt, ex.submit(work, chunks[nxt][1])))
                    nxt += 1
                k, fut = pending[0]
                recs = fut.result()
                pending.popleft()
                yield chunks[k][0], recs
            else:
                return
        except Exception as exc:
            if on_error is not None:
                on_error(exc)
            if discard_executor is not None and ex is not None:
                try:
                    discard_executor(ex)
                except Exception:
                    pass
            first = pending[0][0] if pending else nxt
            finished = call_back()
            rest = [k for k in range(first, len(chunks)) if k not in finished]
        finally:
            call_back()                         # closed by the caller
        for k, recs in finished.items():
            yield chunks[k][0], recs
    for k in rest:
        if is_cancelled():
            return
        yield chunks[k][0], work(chunks[k][1])


@contextlib.contextmanager
def _watched(is_cancelled, stop_file, meanwhile):
    """While work goes on that takes the workers minutes: somebody has to tell
    them that the user wants to stop, by a file, and to see to it that they are
    not taken for idle and sent home.  meanwhile() is called every now and then."""
    over = threading.Event()

    def watch():
        while not over.wait(0.3):
            if is_cancelled():
                open(stop_file, 'w').close()
            meanwhile()
    watcher = threading.Thread(target=watch, name="watch-workers", daemon=True)
    watcher.start()
    try:
        yield
    finally:
        over.set()
        watcher.join()


# ─────────────────────────────────────────────────────────────
#  Files without UIDs
# ─────────────────────────────────────────────────────────────
_OLD_IDS = ('x-study-', 'x-series-')        # up to v4.3: a hash of the absolute folder path


def _synthetic(uid):
    return uid.startswith(('x-', 'x2-'))


class _SyntheticIds:
    """Study and series IDs for files that carry none: each folder is one
    study (per patient ID) and one series.

    The ID is a hash of what is in the folder, not of where the folder is, so
    status, memo and tags survive a move.  Files that join a folder later get
    the ID its indexed files have.  In a collection, where the layout is not
    the original one, collection.json remembers the IDs."""

    def __init__(self, conn, root_id, root_path, found, is_collection):
        self._conn, self._root_id, self._root = conn, root_id, root_path
        self._found = found
        self._folders = None         # folder -> its files, made when first needed
        self._ids = {}               # (folder, 'study', patient ID) / (folder, 'series', study) -> ID
        self._used = {}              # ID -> folder, for the IDs made in this scan
        self._listed_ids = None if is_collection else {}    # (study dir, series dir) -> IDs
        self._checked = set()
        self.renamed = {}            # ID up to v4.3 -> ID now

    def fill_in(self, rel, rec):
        folder, _slash, _name = rel.rpartition('/')
        listed_study, listed_series = self._listed(rel)
        if not rec['study_uid']:
            rec['study_uid'] = listed_study or self._id(
                folder, 'study', rec['patient_id'])
            if (folder, rec['patient_id']) not in self._checked:
                self._checked.add((folder, rec['patient_id']))
                where = os.path.dirname(_abs(self._root, rel))
                old = 'x-study-' + hvc._hash(f"{where}|{rec['patient_id']}", 24)
                self.renamed[old] = rec['study_uid']
        if not rec['series_uid']:
            rec['series_uid'] = listed_series or self._id(folder, 'series', rec['study_uid'])

    def _listed(self, rel):
        if self._listed_ids is None:
            # Read now, after the folder was listed: a study is entered in
            # collection.json before its first file is there.
            self._listed_ids = {}
            try:
                man, _digest = hvc.load_manifest(self._root)
            except (OSError, ValueError):
                man = None
            for uid, e in (man or {'studies': {}})['studies'].items():
                series = e.get('series')
                for sdir, suid in (series.items() if isinstance(series, dict) else ()):
                    self._listed_ids[(hvc.entry_dir(e), sdir)] = (uid, suid)
        return self._listed_ids.get(tuple(rel.split('/')[:2]), (None, None))

    def _id(self, folder, what, within):
        key = (folder, what, within)
        if key not in self._ids:
            for series, study, patient_id in self._indexed(folder):
                if study.startswith('x2-'):
                    self._ids.setdefault((folder, 'study', patient_id or ''), study)
                if series.startswith('x2-'):
                    self._ids.setdefault((folder, 'series', study), series)
        if key not in self._ids:
            sig = self._signature(folder)
            uid = f"x2-{what}-" + hvc._hash(f"{sig}|{within}", 24)
            if self._elsewhere(uid, what, folder):
                # The same files twice in one registered folder: two studies,
                # as it was, rather than one with every image double.
                uid = f"x2-{what}-" + hvc._hash(f"{sig}|{within}|{folder}", 24)
            self._ids[key] = uid
            self._used[uid] = folder
        return self._ids[key]

    def _indexed(self, folder):
        """(series, study, patient ID) of the indexed files directly in folder."""
        lo, hi = (folder + '/', folder + '0') if folder else ('', '\U0010ffff')   # '0' follows '/'
        return self._conn.execute(
            "SELECT DISTINCT f.series_uid, se.study_uid, st.patient_id FROM file f "
            "JOIN series se ON se.series_uid = f.series_uid "
            "JOIN study st ON st.study_uid = se.study_uid "
            "WHERE f.root_id=? AND f.relpath>? AND f.relpath<? "
            "AND instr(substr(f.relpath, ?), '/')=0 ORDER BY f.series_uid",
            (self._root_id, lo, hi, len(lo) + 1)).fetchall()

    def _elsewhere(self, uid, what, folder):
        if self._used.get(uid, folder) != folder:
            return True
        col = 'se.study_uid' if what == 'study' else 'f.series_uid'
        rel = self._conn.execute(
            "SELECT MIN(f.relpath) FROM file f JOIN series se ON se.series_uid = f.series_uid "
            f"WHERE f.root_id=? AND {col}=?", (self._root_id, uid)).fetchone()[0]
        return rel is not None and rel.rpartition('/')[0] != folder

    def _signature(self, folder):
        """Number and sizes of the folder's files, and the content of the
        first, the middle and the last one.  Not the first alone: stripped
        data sets start with blank slices that are the same in every case."""
        if self._folders is None:
            self._folders = {}
            for rel in sorted(self._found):
                self._folders.setdefault(rel.rpartition('/')[0], []).append(rel)
        rels = self._folders.get(folder, [])
        sha = hashlib.sha1(repr([self._found[r][0] for r in rels]).encode())
        for k in sorted({0, len(rels) // 2, len(rels) - 1} if rels else ()):
            try:
                with open(_abs(self._root, rels[k]), 'rb') as f:
                    sha.update(hashlib.sha1(f.read(8 << 20)).digest())
            except OSError:
                sha.update(b'?')
        return sha.hexdigest()


# ─────────────────────────────────────────────────────────────
#  Paths
# ─────────────────────────────────────────────────────────────
def _common_dir(lo, hi):
    """The folder that holds every path sorting between lo and hi ('' = the
    top).  The first and the last path of a sorted set share exactly the prefix
    that all of them share, so two paths are enough."""
    n = 0
    for a, b in zip(lo, hi):
        if a != b:
            break
        n += 1
    cut = lo.rfind('/', 0, n)
    return lo[:cut] if cut > 0 else ''


def _norm_path(path):
    return os.path.normpath(os.path.abspath(os.path.expanduser(str(path))))


def _is_inside(child, parent):
    c, p = os.path.normcase(child), os.path.normcase(parent)
    return c != p and c.startswith(p.rstrip('\\/') + os.sep)


def _rel_to(path, home):
    """`path` relative to the folder `home`, with '/' separators; '' when it
    is on another drive (no relative path exists)."""
    drive = os.path.splitdrive(os.path.normcase(path))[0]
    if drive != os.path.splitdrive(os.path.normcase(home))[0]:
        return ''
    try:
        return os.path.relpath(path, home).replace(os.sep, '/')
    except ValueError:
        return ''


def _from_rel(home, rel):
    return os.path.normpath(os.path.join(home, rel.replace('/', os.sep)))


def _holds(folder, samples):
    """Whether `folder` holds the indexed files in `samples` (relpath, size):
    most of them must be there with the size the index remembers."""
    hits = 0
    for rel, size in samples:
        try:
            hits += os.path.getsize(_abs(folder, rel)) == size
        except OSError:
            pass
    return bool(samples) and hits * 2 > len(samples)


def _moved_with(home, rel, path, samples):
    """Where a folder registered as `path` is now, given that it was at `rel`
    from the library file and the library file is now in `home`.

    The new place is only believed when it holds files the index knows
    (`samples`), because a folder with the right name proves nothing: for
    rel '.' or '..' one always exists.  A folder that was never indexed is
    followed only by name, and only below the library file's folder.
    A folder beside or above the library file (rel starts with '..') keeps its
    old place while that still exists."""
    if not rel:
        return path
    cand = _from_rel(home, rel)
    if os.path.normcase(cand) == os.path.normcase(path) or not os.path.isdir(cand):
        return path
    outside = rel == '.' or rel.startswith('..')
    if outside and os.path.isdir(path):
        return path
    if samples:
        return cand if _holds(cand, samples) else path
    return path if outside else cand


def _overlaps(path, kind, others):
    """Whether a root of this kind at `path` would share files with one of
    `others` [(path, kind)]: the same folder, or one inside the other.  Only a
    collection may lie inside a registered folder."""
    p = os.path.normcase(path)
    return any(p == os.path.normcase(o)
               or _is_inside(path, o) and not (kind != 'folder' and okind == 'folder')
               or _is_inside(o, path) and okind == 'folder'
               for o, okind in others)


_SAMPLES_SQL = ("SELECT relpath, size FROM file WHERE root_id=? AND series_uid IS NOT NULL "
                "ORDER BY id LIMIT 8")


# ─────────────────────────────────────────────────────────────
#  Library
# ─────────────────────────────────────────────────────────────
def _kind_of(ctype):
    return 'anonymized' if hvc.set_of(ctype) else 'collection'


class NoLinkingKey(Exception):
    """A collection of de-identified copies made in another library: without
    its linking table a patient would get a second number here."""


def anon_prefix(text):
    """What comes before the number of a de-identified patient: 'HCC' -> HCC-001."""
    return re.sub(r'[^A-Z0-9_-]', '', str(text).upper()).strip('-_')[:12]


_NOBODY = frozenset(('', 'anonymous', 'anonymized', 'anonymised', 'anon', 'unknown', 'none',
                     'noname', 'no name', 'patient', 'test'))


def _look_for_identity(plan):
    """{field: [words]} of the texts to be carried to a de-identified copy in
    which something was found that may say who the patient is.  All of them,
    with no words, when the originals cannot be read to know what to look for."""
    texts = {f: text for f, text in plan['fields'].items()
             if not (isinstance(hvc.FIELD_KINDS.get(f), tuple) and text in hvc.FIELD_KINDS[f])}
    known, read = set(), 0
    for path in {f['series']: f['path'] for f in plan['files']}.values() if texts else ():
        try:                                   # one of each series: operators change
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')         # pydicom quotes values in its warnings
                known |= hva.text_identifiers(pydicom.dcmread(path, stop_before_pixels=True, force=True))
            read += 1
        except Exception:
            continue
    if not read:
        return dict.fromkeys(texts, [])
    found = {f: hva.found_in_text(text, known - _NOBODY) for f, text in texts.items()}
    return {f: words for f, words in found.items() if words}


def _same_patient(a, b):
    """Whether two (patient ID, name, birth date) are one patient.

    When in doubt they are not: a number given to two people would be worse
    than two numbers for one.  The same ID with another name and birth date is
    a patient of another hospital."""
    (id_a, name_a, born_a), (id_b, name_b, born_b) = (
        [str(x or '').strip().casefold() for x in p] for p in (a, b))
    id_a, id_b = ('' if x in _NOBODY or not x.strip('0') else x for x in (id_a, id_b))
    name_a, name_b = ('' if x in _NOBODY else x for x in (name_a, name_b))
    if id_a != id_b:
        return False
    same_name = bool(name_a) and name_a == name_b
    same_birth = bool(born_a) and born_a == born_b
    if not id_a:
        return same_name and same_birth
    return same_name or same_birth or not (name_a and name_b or born_a and born_b)


class _Progress:
    """How far an export is: the images of the series that are finished and, from
    another thread, those done of the series under way.  It never goes back."""

    def __init__(self, tell):
        self._tell = tell or (lambda *_: None)
        self._lock = threading.Lock()
        self._finished = self._total = 0
        self._told = (-1, 0)

    def __call__(self, finished, total):
        self._finished, self._total = finished, total
        self.with_unfinished(0)

    def with_unfinished(self, n):
        with self._lock:
            now = min(self._finished + n, self._total), self._total
            if now[0] > self._told[0] and self._total:
                self._told = now
                self._tell(*now)


class Library:
    def __init__(self, db_path, set_aside=True):
        """set_aside=False: a file that is not a usable index raises instead
        of being moved out of the way and replaced by an empty one."""
        self.db_path = str(db_path)
        self._local = threading.local()
        self._online = {}                 # root id -> bool, as last seen
        self._manifest_lock = threading.RLock()     # one writer of collection.json at a time
        self._home = os.path.dirname(_norm_path(self.db_path))
        folder = os.path.dirname(self.db_path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        try:
            self._init_schema()
        except sqlite3.OperationalError:
            # Locked, read-only, no access: the file itself may be fine.
            self.close()
            raise
        except sqlite3.DatabaseError:
            # Unreadable file: keep it aside and start a new index.  The DICOM
            # files are untouched, so a rescan brings the list back.
            self.close()
            if not set_aside:
                raise
            self._set_aside()
            self._init_schema()
        try:
            self._follow_moved_roots()
        except (sqlite3.Error, OSError):
            pass

    # ── connection ────────────────────────────────────────────
    def _conn(self):
        c = getattr(self._local, 'conn', None)
        if c is None:
            c = sqlite3.connect(self.db_path, timeout=15.0)
            try:
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("PRAGMA synchronous=NORMAL")
            except sqlite3.Error:
                c.close()      # or the file stays locked on Windows
                raise
            self._local.conn = c
        return c

    def close(self):
        """Close the calling thread's connection."""
        c = getattr(self._local, 'conn', None)
        if c is not None:
            try:
                c.close()
            except Exception:
                pass
            self._local.conn = None

    def _set_aside(self):
        stamp = time.strftime('%Y%m%d-%H%M%S')
        for suffix in ('', '-wal', '-shm'):
            src = self.db_path + suffix
            if os.path.exists(src):
                try:
                    os.replace(src, f"{self.db_path}.damaged-{stamp}{suffix}")
                except OSError:
                    pass

    def _init_schema(self):
        conn = self._conn()
        with conn:
            conn.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
            row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            old = None if row is None else str(row[0])
            if old is not None and old != str(SCHEMA_VERSION) and not (
                    old == '1' and self._upgrade_from_1(conn)):
                # The index tables are a cache: drop them and let a rescan
                # refill them.  root and study_user are kept.
                for t in _INDEX_TABLES:
                    conn.execute(f"DROP TABLE IF EXISTS {t}")
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='root'").fetchone():
                    conn.execute("UPDATE root SET last_scan=NULL, n_files=0")
            conn.executescript(_SCHEMA)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(root)")}
            for col in ('rel', 'purpose'):       # index made before v4.3, v4.6
                if col not in cols:
                    conn.execute(f"ALTER TABLE root ADD COLUMN {col} TEXT")
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
                         (str(SCHEMA_VERSION),))

    def _upgrade_from_1(self, conn):
        """Version 1 had no study_root.subdir.  It follows from the file rows,
        so no file has to be read again.  False = could not, start over."""
        try:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(study_root)")]
            if not cols:
                return False
            if 'subdir' not in cols:
                conn.execute("ALTER TABLE study_root ADD COLUMN subdir TEXT NOT NULL DEFAULT ''")
            for (rid,) in conn.execute("SELECT id FROM root").fetchall():
                self._summarise_root(conn, rid)
            return True
        except sqlite3.Error:
            return False

    def _follow_moved_roots(self):
        """Each folder is stored with its path relative to the library file
        (root.rel).  When the file has been moved together with its folders
        (a USB stick with another drive letter, a copied directory), point the
        folders at where they are now.  Nothing is read from disk unless a
        stored path and its relative path disagree."""
        conn = self._conn()
        rows = conn.execute("SELECT id, path, rel, kind FROM root").fetchall()
        now = {rid: (path, kind) for rid, path, _rel, kind in rows}
        updates, moves = [], []
        for rid, path, rel, kind in rows:
            if rel is None:                       # not recorded yet
                updates.append((path, _rel_to(path, self._home), rid))
                continue
            if not rel or os.path.normcase(_from_rel(self._home, rel)) == os.path.normcase(path):
                continue
            new = _moved_with(self._home, rel, path,
                              conn.execute(_SAMPLES_SQL, (rid,)).fetchall())
            if new == path or _overlaps(new, kind, [o for r, o in now.items() if r != rid]):
                continue        # not moved (or not here yet): the hint stays for next time
            now[rid] = (new, kind)
            updates.append((new, rel, rid))
            moves.append((path, new))
        if updates:
            with conn:
                conn.executemany("UPDATE root SET path=?, rel=? WHERE id=?", updates)
        if moves and self._stored_filters():
            self._put_filters(self._filters_moved(self._stored_filters(), moves))

    # ── roots ─────────────────────────────────────────────────
    def roots(self):
        conn = self._conn()
        n_studies = dict(conn.execute(
            "SELECT root_id, COUNT(*) FROM study_root GROUP BY root_id"))
        out = []
        for rid, kind, path, name, ctype, purpose, last_scan, n_files in conn.execute(
                "SELECT id, kind, path, name, ctype, purpose, last_scan, n_files FROM root "
                "ORDER BY name COLLATE NOCASE, id"):
            out.append({'id': rid, 'kind': kind, 'path': path, 'name': name,
                        'ctype': ctype, 'purpose': purpose or 'general',
                        'last_scan': last_scan, 'n_files': n_files,
                        'n_studies': n_studies.get(rid, 0),
                        'online': self._online.get(rid, True)})
        return out

    def add_root(self, path, kind='folder', name=None, ctype=None):
        """Register a folder -> (root id, outcome, detail).

        outcome: 'added'; 'exists' (already registered); 'inside' (it lies
        within a registered folder, whose name is the detail; nothing added);
        'merged' (registered folders inside it were folded into it, detail =
        how many).  Folders never overlap, so no file is indexed twice; a
        collection inside a folder stays one, and the folder's scan skips it."""
        path = _norm_path(path)
        conn = self._conn()
        inner = []
        for rid, rkind, rpath, rname in conn.execute(
                "SELECT id, kind, path, name FROM root").fetchall():
            if os.path.normcase(rpath) == os.path.normcase(path):
                return rid, 'exists', rname
            if _is_inside(path, rpath) and not (kind != 'folder' and rkind == 'folder'):
                return rid, 'inside', rname
            if _is_inside(rpath, path) and rkind == 'folder':
                inner.append((rid, rpath))
        if not name:
            name = os.path.basename(path) or path
        with conn:
            new_id = conn.execute(
                "INSERT INTO root(kind, path, name, ctype, added_at, rel) "
                "VALUES(?, ?, ?, ?, ?, ?)",
                (kind, path, name, ctype, time.time(), _rel_to(path, self._home))).lastrowid
            for rid, rpath in inner:
                prefix = os.path.relpath(rpath, path).replace(os.sep, '/')
                conn.execute("UPDATE OR REPLACE file SET root_id=?, relpath=? || '/' || relpath "
                             "WHERE root_id=?", (new_id, prefix, rid))
                conn.execute("DELETE FROM study_root WHERE root_id=?", (rid,))
                conn.execute("DELETE FROM root WHERE id=?", (rid,))
                self._online.pop(rid, None)
            if inner:
                self._summarise_root(conn, new_id)
        return new_id, ('merged' if inner else 'added'), len(inner)

    def rename_root(self, root_id, name):
        name = str(name).strip()
        if name:
            conn = self._conn()
            with conn:
                conn.execute("UPDATE root SET name=? WHERE id=?", (name, root_id))

    def remove_root(self, root_id):
        """Forget a folder.  Only index rows are deleted, never files."""
        conn = self._conn()
        with conn:
            conn.execute("DELETE FROM file WHERE root_id=?", (root_id,))
            conn.execute("DELETE FROM study_root WHERE root_id=?", (root_id,))
            conn.execute("DELETE FROM study_fields WHERE root_id=?", (root_id,))   # ids are used again
            conn.execute("DELETE FROM root WHERE id=?", (root_id,))
            conn.execute("DELETE FROM meta WHERE key IN (?, ?, ?)",
                         (f"manifest:{root_id}", f"entries:{root_id}", f"parts:{root_id}"))
            self._prune(conn)
        self._online.pop(root_id, None)

    def refresh_online(self):
        """Check which folders are reachable.  Can block on a dead network
        drive, so call it from a background thread."""
        rows = self._conn().execute("SELECT id, path FROM root").fetchall()
        for rid, path in rows:
            self._online[rid] = os.path.isdir(path)

    def root_online(self, root_id):
        return self._online.get(root_id, True)

    def check_root(self, root_id):
        """Look at one folder now -> whether it is reachable."""
        path = self.root_path(root_id)
        online = bool(path) and os.path.isdir(path)
        self._online[root_id] = online
        return online

    # ── scanning ──────────────────────────────────────────────
    def scan_root(self, root_id, progress=None, cancel=None,
                  get_executor=None, discard_executor=None):
        """Bring one folder's index up to date.

        progress(done, total, committed) is called from this thread: total is
        0 while the folder is being listed; committed says the visible study
        list changed.  Returns a dict of counts."""
        t0 = time.monotonic()
        res = {'root_id': root_id, 'missing': False, 'offline': False, 'cancelled': False,
               'files': 0, 'read': 0, 'added': 0, 'removed': 0, 'seconds': 0.0,
               'pool_error': None}
        conn = self._conn()
        row = conn.execute("SELECT path, kind FROM root WHERE id=?", (root_id,)).fetchone()
        if row is None:
            res['missing'] = True
            return res
        root_path, is_collection = row[0], row[1] != 'folder'
        online = os.path.isdir(root_path)
        self._online[root_id] = online
        if not online:
            # Unplugged drive: keep the rows, the list shows them as offline.
            res['offline'] = True
            return res

        is_cancelled = cancel.is_set if cancel is not None else (lambda: False)
        if progress:
            progress(0, 0, False)
        parts = [] if is_collection else None        # nothing is ever deleted in a folder
        found = _walk_candidates(root_path, is_cancelled, {
            os.path.normcase(p) for (p,) in conn.execute(
                "SELECT path FROM root WHERE kind<>'folder'") if _is_inside(p, root_path)}, parts)
        if is_cancelled():
            res['cancelled'] = True
            return res
        if is_collection:
            self._drop_parts(root_id, root_path, parts)

        known = {rel: (fid, size, mt) for fid, rel, size, mt in conn.execute(
            "SELECT id, relpath, size, mtime_ns FROM file WHERE root_id=?", (root_id,))}
        gone = [known[rel][0] for rel in known if rel not in found]
        # Files indexed up to v4.3 with an ID made from the folder's path are
        # read once more, for one that survives a move.
        old_ids = {} if is_collection else dict(conn.execute(
            "SELECT f.relpath, se.study_uid FROM file f "
            "JOIN series se ON se.series_uid = f.series_uid WHERE f.root_id=? "
            "AND (f.series_uid LIKE 'x-series-%' OR se.study_uid LIKE 'x-study-%')", (root_id,)))
        todo = sorted(rel for rel, sig in found.items()
                      if rel not in known or known[rel][1:] != sig or rel in old_ids)
        synthetic = _SyntheticIds(conn, root_id, root_path, found, is_collection)
        res['files'], res['removed'] = len(found), len(gone)

        if gone:
            with conn:
                conn.executemany("DELETE FROM file WHERE id=?", [(i,) for i in gone])

        total = len(todo)
        done = since_notify = 0
        now = time.time()
        seen_studies, seen_series = set(), set()
        studies, series, files = [], [], []

        def flush():
            with conn:
                conn.executemany(_UPSERT_STUDY, studies)
                conn.executemany(_UPSERT_SERIES, series)
                conn.executemany(_UPSERT_FILE, files)
            del studies[:], series[:], files[:]

        def pool_failed(exc):
            res['pool_error'] = repr(exc)

        paths = [_abs(root_path, rel) for rel in todo]
        for offset, recs in _read_in_batches(paths, get_executor, discard_executor,
                                             is_cancelled, pool_failed):
            for k, r in enumerate(recs):
                rel = todo[offset + k]
                size, mt = found[rel]
                if r is None:
                    files.append((root_id, rel, size, mt, None, None, None))
                    continue
                if not (r['study_uid'] and r['series_uid']):
                    synthetic.fill_in(rel, r)
                if rel in old_ids and old_ids[rel] != r['study_uid']:
                    synthetic.renamed[old_ids[rel]] = r['study_uid']
                if r['study_uid'] not in seen_studies:
                    seen_studies.add(r['study_uid'])
                    studies.append((r['study_uid'], r['patient_name'], r['patient_id'],
                                    r['birth_date'], r['sex'], r['age'], r['study_date'],
                                    r['study_time'], r['description'], r['accession'],
                                    r['institution'], r['referring'], now))
                if r['series_uid'] not in seen_series:
                    seen_series.add(r['series_uid'])
                    series.append((r['series_uid'], r['study_uid'], r['series_number'],
                                   r['series_desc'], r['modality'], r['body_part']))
                files.append((root_id, rel, size, mt, r['sop_uid'], r['series_uid'],
                              r['instance_number']))
                res['added'] += rel not in old_ids
            done += len(recs)
            since_notify += len(recs)
            committed = False
            if len(files) >= _FLUSH_EVERY:
                flush()
                if since_notify >= _NOTIFY_EVERY:
                    with conn:
                        self._summarise_root(conn, root_id)
                    since_notify, committed = 0, True
            if progress:
                progress(done, total, committed)

        res['read'] = done
        res['cancelled'] = is_cancelled()
        flush()
        with conn:
            for old, new in synthetic.renamed.items():
                self._move_user_entry(conn, old, new)
            self._summarise_root(conn, root_id)
            self._prune(conn)
            if not res['cancelled']:
                conn.execute("UPDATE root SET last_scan=? WHERE id=?", (time.time(), root_id))
        if is_collection and not res['cancelled']:
            self.sync_collection(root_id)
        res['seconds'] = time.monotonic() - t0
        return res

    @staticmethod
    def _summarise_root(conn, root_id):
        """Recount which studies this folder holds, and where in it."""
        rows = conn.execute(
            "SELECT se.study_uid, COUNT(*), MIN(f.relpath), MAX(f.relpath) FROM file f "
            "JOIN series se ON se.series_uid = f.series_uid "
            "WHERE f.root_id=? GROUP BY se.study_uid", (root_id,)).fetchall()
        conn.execute("DELETE FROM study_root WHERE root_id=?", (root_id,))
        conn.executemany(
            "INSERT INTO study_root(study_uid, root_id, n_files, subdir) VALUES(?, ?, ?, ?)",
            [(uid, root_id, n, _common_dir(lo, hi)) for uid, n, lo, hi in rows])
        conn.execute(
            "UPDATE root SET n_files=(SELECT COUNT(*) FROM file WHERE root_id=? "
            "AND series_uid IS NOT NULL) WHERE id=?", (root_id, root_id))

    @staticmethod
    def _prune(conn):
        """Drop series and studies that no longer have a file anywhere."""
        conn.execute("DELETE FROM series WHERE series_uid NOT IN "
                     "(SELECT DISTINCT series_uid FROM file WHERE series_uid IS NOT NULL)")
        conn.execute("DELETE FROM study WHERE study_uid NOT IN "
                     "(SELECT DISTINCT study_uid FROM series)")
        conn.execute("DELETE FROM study_root WHERE study_uid NOT IN "
                     "(SELECT study_uid FROM study)")

    # ── queries ───────────────────────────────────────────────
    def studies(self):
        """Every study that has files in at least one folder, as dicts.

        locations is [(root id, file count)]; subdirs maps a root id to the
        folder below that root which holds the study's files ('' = the root
        itself, '/'-separated); fields maps a collection's id to what was
        entered for the study there, {field: text}."""
        conn = self._conn()
        locations, subdirs, fields = {}, {}, {}
        for rid, uid, data in conn.execute("SELECT root_id, study_uid, data FROM study_fields"):
            fields.setdefault(uid, {})[rid] = json.loads(data)
        for uid, rid, n, sub in conn.execute(
                "SELECT study_uid, root_id, n_files, subdir FROM study_root"):
            locations.setdefault(uid, []).append((rid, n))
            subdirs.setdefault(uid, {})[rid] = sub or ''
        out = []
        for (uid, name, pid, birth, sex, age, date, tm, desc, acc, inst, added,
             status, flagged, comment, tags, opened, n_series, mods) in conn.execute(
                "SELECT st.study_uid, st.patient_name, st.patient_id, st.birth_date, st.sex, "
                "       st.age, st.study_date, st.study_time, st.description, st.accession, "
                "       st.institution, st.added_at, "
                "       COALESCE(u.status, 0), COALESCE(u.flagged, 0), COALESCE(u.comment, ''), "
                "       COALESCE(u.tags, ''), u.opened_at, a.n_series, a.mods "
                "FROM study st "
                "LEFT JOIN study_user u ON u.study_uid = st.study_uid "
                "LEFT JOIN (SELECT study_uid, COUNT(*) AS n_series, "
                "                  GROUP_CONCAT(DISTINCT modality) AS mods "
                "           FROM series GROUP BY study_uid) a ON a.study_uid = st.study_uid"):
            locs = locations.get(uid)
            if not locs:
                continue
            out.append({
                'study_uid': uid, 'patient_name': name or '', 'patient_id': pid or '',
                'birth_date': birth or '', 'sex': sex or '', 'age': age or '',
                'study_date': date or '', 'study_time': tm or '',
                'description': desc or '', 'accession': acc or '',
                'institution': inst or '', 'added_at': added,
                'status': status, 'flagged': bool(flagged), 'comment': comment,
                'tags': tags, 'opened_at': opened,
                'n_series': n_series or 0,
                'modalities': sorted(m for m in (mods or '').split(',') if m),
                'locations': locs,
                'subdirs': subdirs.get(uid, {}),
                'fields': fields.get(uid, {}),
                'n_images': max(n for _rid, n in locs),
            })
        return out

    def pick_root(self, locations, prefer=None):
        """The folder to open a study from: the preferred one if the study is
        there and reachable, otherwise the reachable one with the most files.
        None when every location is offline."""
        online = [(rid, n) for rid, n in locations if self.root_online(rid)]
        if not online:
            return None
        if prefer is not None and any(rid == prefer for rid, _n in online):
            return prefer
        return max(online, key=lambda x: x[1])[0]

    def root_path(self, root_id):
        row = self._conn().execute("SELECT path FROM root WHERE id=?", (root_id,)).fetchone()
        return row[0] if row else None

    def series_of(self, study_uid, root_id):
        """Series of a study as stored in one folder, in series-number order:
        dicts with series_uid, number, description, modality, n_images and
        mid_path (the middle file, for a thumbnail)."""
        root = self.root_path(root_id)
        if root is None:
            return []
        out, cur = [], None
        for suid, num, desc, mod, rel in self._conn().execute(
                "SELECT se.series_uid, se.number, se.description, se.modality, f.relpath "
                f"{_FILES_OF_STUDY} "
                "ORDER BY se.number IS NULL, se.number, se.series_uid, "
                "         f.instance_number IS NULL, f.instance_number, f.relpath",
                (study_uid, root_id)):
            if cur is None or cur['series_uid'] != suid:
                cur = {'series_uid': suid, 'number': num, 'description': desc or '',
                       'modality': mod or '', '_rels': []}
                out.append(cur)
            cur['_rels'].append(rel)
        for s in out:
            rels = s.pop('_rels')
            s['n_images'] = len(rels)
            s['mid_path'] = _abs(root, rels[len(rels) // 2])
        return out

    def study_files(self, study_uid, root_id):
        """Absolute paths of a study's files in one folder, sorted, with a
        second copy of the same SOP instance left out."""
        root = self.root_path(root_id)
        if root is None:
            return []
        seen, out = set(), []
        for rel, sop in self._conn().execute(
                f"SELECT f.relpath, f.sop_uid {_FILES_OF_STUDY} ORDER BY f.relpath",
                (study_uid, root_id)):
            if sop:
                if sop in seen:
                    continue
                seen.add(sop)
            out.append(_abs(root, rel))
        return out

    # ── what the user entered ─────────────────────────────────
    def _set_user(self, study_uids, column, value):
        if column not in ('status', 'flagged', 'comment', 'tags'):
            raise ValueError(column)
        conn = self._conn()
        with conn:
            conn.executemany(
                f"INSERT INTO study_user(study_uid, {column}) VALUES(?, ?) "
                f"ON CONFLICT(study_uid) DO UPDATE SET {column}=excluded.{column}",
                [(u, value) for u in study_uids])

    def set_status(self, study_uids, status):
        self._set_user(study_uids, 'status', int(status))

    def set_flagged(self, study_uids, flagged):
        self._set_user(study_uids, 'flagged', 1 if flagged else 0)

    def set_comment(self, study_uid, text):
        self._set_user([study_uid], 'comment', str(text))

    def set_tags(self, study_uid, text):
        """Store comma-separated tags, tidied (trimmed, no repeats); returns
        the stored text."""
        tags = [t.strip() for t in str(text).replace(';', ',').split(',')]
        stored = ', '.join(dict.fromkeys(t for t in tags if t))
        self._set_user([study_uid], 'tags', stored)
        return stored

    @staticmethod
    def _fields(conn, root_id, study_uid):
        row = conn.execute("SELECT data FROM study_fields WHERE root_id=? AND study_uid=?",
                           (root_id, study_uid)).fetchone()
        return None if row is None else json.loads(row[0])

    @staticmethod
    def _store_fields(conn, root_id, study_uid, fields):
        conn.execute("INSERT OR REPLACE INTO study_fields(root_id, study_uid, data) "
                     "VALUES(?, ?, ?)", (root_id, study_uid, json.dumps(fields, ensure_ascii=False)))

    def set_fields(self, root_id, study_uids, changes):
        """Enter {field: text} for studies in a collection; '' empties a field,
        and those not named stay as they are."""
        conn = self._conn()
        with conn:
            conn.execute("BEGIN IMMEDIATE")      # sync_collection may be taking in others
            for uid in study_uids:
                now = {**(self._fields(conn, root_id, uid) or {}), **changes}
                self._store_fields(conn, root_id, uid, {k: v for k, v in now.items() if v})

    def purposes_entered(self, root_id, study_uids):
        """For which purposes something is entered for these studies in a
        collection that copies for the same purpose would get."""
        conn = self._conn()
        used = set()
        for uid in study_uids:
            used.update(self._fields(conn, root_id, uid) or ())
        return {p for p, fields in hvc.FIELDS.items() if used & fields.keys() - {'subject'}}

    def unwritten_fields(self, root_id):
        """How many studies have something in their fields that has not reached
        collection.json, going by what this library last wrote or read there."""
        base = json.loads(self.setting(f"entries:{root_id}", '{}')).get('fields', {})
        return sum(json.loads(data) != base.get(uid, {}) for uid, data in self._conn().execute(
            "SELECT f.study_uid, f.data FROM study_fields f JOIN study_root sr "
            "ON sr.study_uid = f.study_uid AND sr.root_id = f.root_id WHERE f.root_id=?",
            (root_id,)))

    def set_purpose(self, root_id, purpose):
        """Say what a collection is for (hv_collection.PURPOSES).  What was
        entered in the fields of another purpose stays, and is back with it."""
        conn = self._conn()
        with conn:
            conn.execute("UPDATE root SET purpose=? WHERE id=? AND kind<>'folder'",
                         (purpose, root_id))

    def mark_opened(self, study_uid):
        """Record the open time; an unread study becomes 'in progress'."""
        conn = self._conn()
        with conn:
            conn.execute(
                "INSERT INTO study_user(study_uid, status, opened_at) VALUES(?, ?, ?) "
                "ON CONFLICT(study_uid) DO UPDATE SET opened_at=excluded.opened_at, "
                "status=CASE WHEN status=? THEN ? ELSE status END",
                (study_uid, STATUS_ACTIVE, time.time(), STATUS_UNREAD, STATUS_ACTIVE))

    # ── small settings ────────────────────────────────────────
    def setting(self, key, default=''):
        row = self._conn().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return default if row is None else row[0]

    def set_setting(self, key, value):
        conn = self._conn()
        with conn:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, str(value)))

    # ── saved filters ─────────────────────────────────────────
    # In meta, as a list of {'name', 'quick' or 'path', 'text', 'days', 'mods'}.
    # A folder is kept by its path: ids are used again, and a folder that is
    # taken off the list and added again, or absorbed by one above it, is still
    # the one the filter was made for.
    def _stored_filters(self, conn=None):
        """conn: of another library."""
        row = (conn or self._conn()).execute(
            "SELECT value FROM meta WHERE key='filters'").fetchone()
        try:
            return [f for f in json.loads(row[0] if row else '[]')
                    if isinstance(f, dict) and f.get('name')]
        except (ValueError, TypeError):
            return []

    def filters(self):
        """Saved filters as dicts: name, view (of the list; None while its
        folder is not registered), text, days (None = any), mods (a set)."""
        roots = self._conn().execute("SELECT id, path, kind FROM root").fetchall()

        def view(f):
            path = f.get('path')
            if not path:
                return ('quick', f.get('quick') or 'all')
            for rid, root, _kind in roots:
                if os.path.normcase(root) == os.path.normcase(path):
                    return ('root', rid)
            for rid, root, kind in roots:
                if kind == 'folder' and _is_inside(path, root):
                    return ('dir', rid, os.path.relpath(path, root).replace(os.sep, '/'))
            return None
        return [{'name': f['name'], 'view': view(f), 'text': str(f.get('text') or ''),
                 'days': f['days'] if isinstance(f.get('days'), int) else None,
                 'mods': frozenset(f.get('mods') or ())}
                for f in self._stored_filters()]

    def save_filter(self, name, view, text='', days=None, mods=()):
        """Keep a filter under a name, instead of one that has it already."""
        new = {'name': name, 'text': text, 'days': days, 'mods': sorted(mods)}
        if view[0] == 'quick':
            new['quick'] = view[1]
        else:
            new['path'] = os.path.join(self.root_path(view[1]), *(
                view[2].split('/') if view[0] == 'dir' else ()))
        stored = self._stored_filters()
        if any(f['name'] == name for f in stored):
            self._put_filters(new if f['name'] == name else f for f in stored)
        else:
            self._put_filters(stored + [new])

    def rename_filter(self, name, new):
        """-> whether it was; another filter may have that name."""
        stored = self._stored_filters()
        if any(f['name'] == new for f in stored):
            return False
        self._put_filters({**f, 'name': new} if f['name'] == name else f for f in stored)
        return True

    def delete_filter(self, name):
        self._put_filters(f for f in self._stored_filters() if f['name'] != name)

    def _put_filters(self, filters):
        self.set_setting('filters', json.dumps(list(filters), ensure_ascii=False))

    @staticmethod
    def _filters_moved(filters, moves):
        """filters with the folders at where they are now; moves: [(old, new)]"""
        out = []
        for f in filters:
            for old, new in moves:
                path = f.get('path')
                if path and (os.path.normcase(path) == os.path.normcase(old)
                             or _is_inside(path, old)):
                    f = {**f, 'path': os.path.normpath(
                        os.path.join(new, os.path.relpath(path, old)))}
                    break
            out.append(f)
        return out

    # ── collections ───────────────────────────────────────────
    def create_collection(self, name, home, ctype='general', purpose='general'):
        """Make an empty collection, a new folder below `home` -> its root id.
        purpose: which fields its studies have (hv_collection.FIELDS).

        Raises FileExistsError when a folder of that name is in use, ValueError
        for a name no folder can have or a place inside another collection,
        OSError when the folder cannot be made."""
        name = str(name).strip()
        folder_name = hvc.collection_dir_name(name)
        if not folder_name:
            raise ValueError("name")
        folder = os.path.join(_norm_path(home), folder_name)
        for (path,) in self._conn().execute("SELECT path FROM root WHERE kind<>'folder'"):
            if _is_inside(folder, path):
                raise ValueError("inside a collection")
        if os.path.lexists(folder) and not (os.path.isdir(folder) and not os.listdir(folder)):
            raise FileExistsError(errno.EEXIST, "folder exists")
        os.makedirs(folder, exist_ok=True)
        digest = hvc.save_manifest(folder, hvc.new_manifest(name, ctype, purpose))
        rid, _outcome, _detail = self.add_root(folder, kind=_kind_of(ctype), name=name, ctype=ctype)
        self.set_purpose(rid, purpose)
        self._online[rid] = True
        self.set_setting(f"manifest:{rid}", digest)
        return rid

    def create_anonymous(self, name, home, prefix, dates=hva.SHIFT, purpose='general'):
        """Make a collection that only takes de-identified copies -> its root id.
        Patients become <prefix>-001, -002, ...  Raises as create_collection.

        Which patient is which number stays in this library (anon_study), as
        does the secret the new UIDs are made with.  collection.json only names
        the set."""
        prefix = anon_prefix(prefix)
        if not prefix or dates not in (hva.SHIFT, hva.REMOVE):
            raise ValueError("prefix")
        set_id = secrets.token_hex(8)
        conn = self._conn()
        with conn:
            conn.execute("INSERT INTO anon_set(set_id, prefix, dates, secret) VALUES(?, ?, ?, ?)",
                         (set_id, prefix, dates, secrets.token_hex(32)))
        try:
            return self.create_collection(name, home, f"anonymized:{set_id}", purpose)
        except BaseException:
            with conn:
                conn.execute("DELETE FROM anon_set WHERE set_id=?", (set_id,))
            raise

    def adopt_collection(self, folder):
        """List a collection that exists on disk (made on another PC, or taken
        off the list before) -> as add_root.  Its entries come in with the scan."""
        man, _digest = hvc.load_manifest(folder)
        if man is None:
            raise ValueError("not a collection")
        name = str(man.get('name') or '').strip() or os.path.basename(_norm_path(folder))
        ctype = str(man.get('type') or 'general')
        rid, outcome, detail = self.add_root(folder, kind=_kind_of(ctype), name=name, ctype=ctype)
        if outcome == 'exists':
            conn = self._conn()
            with conn:            # it had been registered as an ordinary folder
                if conn.execute("UPDATE root SET kind=?, name=?, ctype=? WHERE id=? AND kind='folder'",
                                (_kind_of(ctype), name, ctype, rid)).rowcount:
                    outcome, detail = 'added', 0
        if outcome == 'added' and hvc.purpose_of(man):
            self.set_purpose(rid, hvc.purpose_of(man))
        return rid, outcome, detail

    def folders_around(self, path):
        """Registered folders that `path` lies in: they need a scan when a
        collection there comes or goes."""
        path = _norm_path(path)
        return [rid for rid, p in self._conn().execute(
            "SELECT id, path FROM root WHERE kind='folder'") if _is_inside(path, p)]

    def _collection_path(self, root_id):
        row = self._conn().execute("SELECT path FROM root WHERE id=? AND kind<>'folder'",
                                   (root_id,)).fetchone()
        if row is None:
            raise ValueError("not a collection")
        return row[0]

    def copy_plan(self, root_id, study_uid, source_id, fields_from=None):
        """What copying a study from the folder `source_id` into a collection
        takes, or None if it has no files there: for hv_collection.copy_studies,
        or for hv_anonymize.anonymize_studies when the collection only takes
        de-identified copies (the plan then has a 'secret').
        fields_from: the collection to take the study's fields from, for
        de-identified copies; see _carry_fields.

        Raises NoLinkingKey when it does but was made in another library."""
        target, source = self._collection_path(root_id), self.root_path(source_id)
        conn = self._conn()
        info = conn.execute("SELECT patient_name, patient_id, study_date FROM study "
                            "WHERE study_uid=?", (study_uid,)).fetchone()
        if source is None or info is None:
            return None
        key = self._anon_key(root_id)
        files, series, labels, seen = [], {}, {}, set()
        for rel, size, sop, suid, number, desc in conn.execute(
                "SELECT f.relpath, f.size, f.sop_uid, se.series_uid, se.number, se.description "
                f"{_FILES_OF_STUDY} "
                "ORDER BY se.number IS NULL, se.number, se.series_uid, "
                "         f.instance_number IS NULL, f.instance_number, f.relpath",
                (study_uid, source_id)):
            if sop and sop in seen:
                continue
            seen.add(sop)
            file = {'path': _abs(source, rel), 'size': size, 'sop': sop}
            if key is None:
                file['dir'] = hvc.series_dir_name(number, desc, suid)
                if _synthetic(suid) or _synthetic(study_uid):
                    series[file['dir']] = suid
            else:
                labels[suid] = (number, desc or '')
                file.update(series=suid, source_sop=sop,
                            sop=hva.new_uid(key['secret'], sop) if sop else None)
            files.append(file)
        if not files:
            return None
        uid = study_uid if key is None else hva.new_uid(key['secret'], study_uid)
        have = conn.execute(
            f"SELECT f.sop_uid, f.relpath {_FILES_OF_STUDY} AND f.sop_uid IS NOT NULL",
            (uid, root_id)).fetchall()
        folder = ''
        try:
            man, _digest = hvc.load_manifest(target)
            folder = hvc.entry_dir((man or {'studies': {}})['studies'].get(uid) or {})
        except (OSError, ValueError):
            pass
        plan = {'study_uid': uid, 'files': files, 'series': series,
                'have': [(sop, _abs(target, rel)) for sop, rel in have]}
        if key is None:
            plan['dir'] = folder or hvc.study_dir_name(*info, study_uid)
        else:              # a new study's folder is named after its number: start_anonymous
            plan.update(dir=folder, source_uid=study_uid, secret=key['secret'],
                        labels=labels, who=info,
                        fields=self._fields_to_carry(root_id, study_uid, fields_from))
        return plan

    def copy_into(self, root_id, plans, is_cancelled=lambda: False, progress=None,
                  get_executor=None, discard_executor=None):
        """Copy studies into a collection as copy_plan laid it out -> the result
        of hv_collection.copy_studies or hv_anonymize.anonymize_studies, the
        latter with that of _carry_fields as 'carried' and 'held_back'."""
        folder = self._collection_path(root_id)

        def run(work, items, stop, long):
            how = dict(size=1, least=1, half=True) if long else dict(size=_ANON_BATCH)
            return _read_in_batches(items, get_executor, discard_executor, stop,
                                    work=work, settle=True, **how)
        if self._anon_key(root_id) is None:
            res = hvc.copy_studies(folder, plans, lambda p: self.register_copy(root_id, p),
                                   is_cancelled, progress)
        else:
            def go(stop_file=''):
                return hva.anonymize_studies(
                    folder, plans, lambda p: self.start_anonymous(root_id, p),
                    lambda p: self.undo_anonymous(root_id, p), run, is_cancelled, progress, stop_file)
            if any('reviewed' in p for p in plans):              # clips: these take long
                with tempfile.TemporaryDirectory(prefix='hv-copy-', ignore_cleanup_errors=True) as tmp:
                    stop_file = os.path.join(tmp, 'stop')
                    with _watched(is_cancelled, stop_file, get_executor or (lambda: None)):
                        res = go(stop_file)
            else:
                res = go()
            res['carried'], res['held_back'] = self._carry_fields(root_id, folder, plans)
        if res['left']:
            known = json.loads(self.setting(f"parts:{root_id}", '[]'))
            self.set_setting(f"parts:{root_id}", json.dumps(
                known + [os.path.relpath(p, folder) for p in res['left']]))
        return res

    # ── export of studies ─────────────────────────────────────
    def export_plan(self, study_uid, source_id):
        """What hv_export.export needs to know about a study, as it is in one
        folder or collection; None if it has no files there."""
        source, conn = self.root_path(source_id), self._conn()
        info = conn.execute("SELECT patient_name, patient_id, study_date FROM study "
                            "WHERE study_uid=?", (study_uid,)).fetchone()
        if source is None or info is None:
            return None
        series, seen = {}, set()
        for rel, size, sop, uid, number, desc, modality in conn.execute(
                "SELECT f.relpath, f.size, f.sop_uid, se.series_uid, se.number, se.description, "
                "       se.modality "
                f"{_FILES_OF_STUDY} "
                "ORDER BY se.number IS NULL, se.number, se.series_uid, "
                "         f.instance_number IS NULL, f.instance_number, f.relpath",
                (study_uid, source_id)):
            if sop and sop in seen:
                continue
            seen.add(sop)
            series.setdefault(uid, {
                'uid': uid, 'number': number, 'description': desc or '',
                'modality': modality or '', 'files': []})['files'].append(
                    (_abs(source, rel), size, sop))
        if not series:
            return None
        return {'study_uid': study_uid, 'source': source_id,
                'who': tuple(x or '' for x in info),
                'subject': (self._fields(conn, source_id, study_uid) or {}).get('subject', ''),
                'series': list(series.values()),
                'labels': {s['uid']: (s['number'], s['description']) for s in series.values()}}

    def export_studies(self, kind, folder, plans, is_cancelled=lambda: False, progress=None,
                       get_executor=None, discard_executor=None):
        """Write studies to a folder -> the result of hv_export.export."""
        def run(work, items, size, stop):
            return _read_in_batches(items, get_executor, discard_executor, stop, work=work,
                                    size=size, settle=True, half=kind == hve.NIFTI,
                                    least=2 if kind == hve.NIFTI else _POOL_MIN_FILES)
        tmp_dir = tempfile.mkdtemp(prefix=_EXPORT_TMP)
        stop_file = os.path.join(tmp_dir, 'stop')
        so_far = _Progress(progress)

        def at_work():
            try:
                open(os.path.join(tmp_dir, _ALIVE), 'w').close()
            except OSError:
                pass

        def meanwhile():
            at_work()
            if kind == hve.NIFTI:                 # one series can take minutes
                so_far.with_unfinished(hve.under_way(stop_file))
                if get_executor is not None and not is_cancelled():
                    get_executor()
        note = {'kind': kind, 'folder': folder, 'tmp': tmp_dir}
        at_work()                                 # before another window can read the note
        self._put_exports([*self._exports(), note])
        left = True
        try:
            with _watched(is_cancelled, stop_file, meanwhile):
                res = hve.export(kind, folder, plans, run, is_cancelled, stop_file, so_far)
            left = res['left']
            return res
        finally:
            if not left:
                self._put_exports([x for x in self._exports() if x != note])
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # Exports under way are written down (in meta), and crossed out when nothing
    # unfinished is left of them or the user has been told.  What is still there
    # when the program starts ended with the program: patient images must not
    # stay somewhere without anybody knowing.
    def _exports(self):
        try:
            notes = json.loads(self.setting('exports', '[]'))
            return [x for x in notes if x['kind'] in hve.KINDS and x['folder'] and x['tmp']]
        except (ValueError, TypeError, KeyError):
            return []

    def _put_exports(self, notes):
        try:
            self.set_setting('exports', json.dumps(notes))
        except sqlite3.OperationalError:          # an index that cannot be written to
            pass

    def export_told(self, folder):
        """The user knows what is left of an export to this folder."""
        self._put_exports([x for x in self._exports() if x['folder'] != folder])

    def unfinished_exports(self):
        """What exports left behind that ended with the program -> paths.  Each
        is told once.  One that another window is still at is left alone."""
        notes, busy, found = self._exports(), [], []
        for note in notes:
            tmp = note['tmp']
            try:
                if time.time() - os.path.getmtime(os.path.join(tmp, _ALIVE)) < 10:
                    busy.append(note)
                    continue
            except OSError:
                pass
            if (os.path.basename(tmp).startswith(_EXPORT_TMP)
                    and os.path.dirname(tmp) == tempfile.gettempdir()):
                shutil.rmtree(tmp, ignore_errors=True)
            found += hve.unfinished(note['kind'], note['folder'])
        if notes:
            self._put_exports(busy)
        return found

    def _drop_parts(self, root_id, folder, found):
        """Delete half-written copies in a collection: those a copy job of this
        library had to leave behind, in this run of the program or an earlier
        one, and whatever else of the kind is a day old."""
        known = json.loads(self.setting(f"parts:{root_id}", '[]'))
        for rel in known:
            hvc.drop_leftover(os.path.join(folder, rel), over=True)
        for path in found:
            hvc.drop_leftover(path)
        left = [rel for rel in known if os.path.exists(os.path.join(folder, rel))]
        if left != known:
            self.set_setting(f"parts:{root_id}", json.dumps(left))

    # ── de-identified copies ──────────────────────────────────
    def _anon_key(self, root_id):
        """{'set_id', 'prefix', 'dates', 'secret'} of a collection of
        de-identified copies, None for any other."""
        row = self._conn().execute("SELECT ctype FROM root WHERE id=?", (root_id,)).fetchone()
        set_id = hvc.set_of(row[0]) if row else ''
        if not set_id:
            return None
        row = self._conn().execute("SELECT prefix, dates, secret FROM anon_set WHERE set_id=?",
                                   (set_id,)).fetchone()
        if row is None:
            raise NoLinkingKey(set_id)
        return {'set_id': set_id, 'prefix': row[0], 'dates': row[1],
                'secret': bytes.fromhex(row[2])}

    def start_anonymous(self, root_id, plan):
        """Before a study's first de-identified file: give its patient a number,
        the one they already have in this set if there is one, and make the
        study's folder.  Fills in plan['code'], ['days'] and ['dir']."""
        key = self._anon_key(root_id)
        uid = plan['source_uid']
        conn = self._conn()
        pname, pid, birth, sdate, desc, acc = (x or '' for x in conn.execute(
            "SELECT patient_name, patient_id, birth_date, study_date, description, accession "
            "FROM study WHERE study_uid=?", (uid,)).fetchone())
        with conn:
            rows = conn.execute("SELECT study_uid, code, days, patient_id, patient_name, birth_date "
                                "FROM anon_study WHERE set_id=?", (key['set_id'],)).fetchall()
            mine = next((r for r in rows if r[0] == uid), None)
            known = mine or next((r for r in rows if _same_patient((pid, pname, birth), r[3:])), None)
            if known:
                code, days = known[1:3]
            else:
                # Numbers in the folder count too: another PC may have added some.
                used = [r[1] for r in rows] + [c for (c,) in conn.execute(
                    "SELECT DISTINCT st.patient_id FROM study st JOIN study_root sr "
                    "ON sr.study_uid = st.study_uid WHERE sr.root_id=?", (root_id,))]
                numbers = [int(m[1]) for m in (re.fullmatch(
                    re.escape(key['prefix']) + r'-(\d{1,9})', c or '') for c in used) if m]
                code = f"{key['prefix']}-{max(numbers, default=0) + 1:03d}"
                # One to ten years back: no copy is dated in the future.
                days = (None if key['dates'] == hva.REMOVE else -(366 + secrets.randbelow(3287)))
            if mine is None:
                conn.execute(
                    "INSERT INTO anon_study(set_id, study_uid, new_uid, code, days, patient_id, "
                    "patient_name, birth_date, study_date, description, accession) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (key['set_id'], uid, plan['study_uid'], code, days, pid, pname, birth,
                     sdate, desc, acc))
        plan.update(code=code, days=days, fresh=mine is None)
        if not plan['dir']:
            plan['dir'] = hvc.study_dir_name(
                code, '', hva.shift_date(sdate, days) if days is not None else '',
                plan['study_uid'])
        os.makedirs(os.path.join(self._collection_path(root_id), plan['dir']), exist_ok=True)
        self.register_copy(root_id, plan)

    def undo_anonymous(self, root_id, plan):
        """None of a study's files can go in: take start_anonymous back, so
        that the number goes to the next patient."""
        if os.path.isdir(os.path.join(self._collection_path(root_id), plan['dir'])):
            return                                  # files from an earlier time
        self._drop_entry(root_id, plan['study_uid'])
        if plan['fresh']:
            conn = self._conn()
            with conn:
                conn.execute("DELETE FROM anon_study WHERE new_uid=?", (plan['study_uid'],))

    def _fields_to_carry(self, root_id, study_uid, source_id):
        """What was entered for a study in the collection `source_id`, as far as
        a collection of de-identified copies shows it: nothing goes along that
        nobody would see there."""
        conn = self._conn()
        purpose = conn.execute("SELECT purpose FROM root WHERE id=?", (root_id,)).fetchone()[0]
        fields = self._fields(conn, source_id, study_uid) or {}
        return {f: text for f, text in fields.items()
                if f in hvc.FIELDS.get(purpose, ()) and f != 'subject'
                and not (f == 'reason' and fields.get('decision') != 'exclude')}

    def _carry_fields(self, root_id, folder, plans):
        """Give de-identified copies what was entered for their originals ->
        (number of studies that got something, [(plan, field, words)] of what
        stays behind because of words that may say who the patient is).

        Once per study: a field that was emptied or rewritten in the copy must
        not be filled again when images are added to it."""
        plans = [p for p in plans if p['fields'] and p['dir']
                 and os.path.isdir(os.path.join(folder, p['dir']))]
        if not plans:
            return 0, []
        try:
            entries = (hvc.load_manifest(folder)[0] or {'studies': {}})['studies']
        except (OSError, ValueError):
            entries = {}
        conn = self._conn()
        carried, held_back = 0, []
        for plan in plans:
            uid = plan['study_uid']
            if (self._fields(conn, root_id, uid) is not None
                    or hvc.fields_of(entries.get(uid, {})) is not None):
                continue
            found = _look_for_identity(plan)
            if 'code' not in plan:                       # all its images were there already
                plan['code'] = (conn.execute("SELECT code FROM anon_study WHERE new_uid=?",
                                             (uid,)).fetchone() or ('',))[0]
            with conn:
                self._store_fields(conn, root_id, uid, {
                    f: text for f, text in plan['fields'].items() if f not in found})
            carried += len(found) < len(plan['fields'])
            held_back += [(plan, f, found[f]) for f in hvc.FIELD_KINDS if f in found]
        return carried, held_back

    def originals(self, root_id):
        """{study UID of a de-identified copy: the original's} for a collection."""
        row = self._conn().execute("SELECT ctype FROM root WHERE id=?", (root_id,)).fetchone()
        return dict(self._conn().execute("SELECT new_uid, study_uid FROM anon_study WHERE set_id=?",
                                         (hvc.set_of(row[0]) if row else '',)))

    def linking_table(self, root_id):
        """Who is who in a collection of de-identified copies: for each study in
        it (number, patient ID, name, birth date, study date, date in the copy,
        description, accession number, study UID, UID in the copy)."""
        key = self._anon_key(root_id)
        if key is None:
            return []
        return [(code, pid, name, birth, day, hva.shift_date(day, days) if days is not None else '',
                 desc, acc, uid, new) for code, pid, name, birth, day, days, desc, acc, uid, new
                in self._conn().execute(
                    "SELECT a.code, a.patient_id, a.patient_name, a.birth_date, a.study_date, "
                    "a.days, a.description, a.accession, a.study_uid, a.new_uid FROM anon_study a "
                    "JOIN study_root sr ON sr.study_uid = a.new_uid AND sr.root_id=? "
                    "WHERE a.set_id=? ORDER BY LENGTH(a.code), a.code, a.study_date",
                    (root_id, key['set_id']))]

    def register_copy(self, root_id, plan):
        """Enter a study in collection.json before its files arrive."""
        folder = self._collection_path(root_id)
        with self._manifest_lock:
            man, digest = self._load_or_replace(folder, root_id)
            entry = man['studies'].setdefault(
                plan['study_uid'], {'added': time.strftime('%Y-%m-%dT%H:%M:%S')})
            entry['dir'] = plan['dir']
            if plan['series']:
                entry['series'] = {**(entry.get('series') or {}), **plan['series']}
            mine = digest == self.setting(f"manifest:{root_id}")
            written = hvc.save_manifest(folder, man)
            if mine:            # else sync_collection still has to take in what others wrote
                self.set_setting(f"manifest:{root_id}", written)

    def _load_or_replace(self, folder, root_id):
        """collection.json, or a new one where there is none to go by."""
        try:
            man, digest = hvc.load_manifest(folder)
        except hvc.DamagedManifest:
            hvc.set_manifest_aside(folder)
            man, digest = None, ''
        if man is None:
            name, ctype, purpose = self._conn().execute(
                "SELECT name, ctype, purpose FROM root WHERE id=?", (root_id,)).fetchone()
            man = hvc.new_manifest(name, ctype or 'general', purpose)
        return man, digest

    def sync_collection(self, root_id):
        """Bring collection.json and this library into step -> whether it worked.

        What someone else wrote there (another PC, the collection's life
        before it was listed here) is taken in first; then the file gets what
        this library knows.  It is only written when that differs.
        A collection that cannot be reached catches up at its next scan."""
        conn = self._conn()
        try:
            folder = self._collection_path(root_id)
            if not os.path.isdir(folder):
                return False
            with self._manifest_lock:
                man, digest = self._load_or_replace(folder, root_id)
                if digest and digest != self.setting(f"manifest:{root_id}"):
                    self._take_in(root_id, man)
                    # Also when the file cannot be written below: a tag removed
                    # here must not come back at every scan.
                    self._agree(root_id, man, digest)
                before = json.dumps(man, sort_keys=True)
                man['name'], purpose = conn.execute(
                    "SELECT name, purpose FROM root WHERE id=?", (root_id,)).fetchone()
                if purpose:
                    man['purpose'] = purpose
                listed = dict(conn.execute(
                    "SELECT study_uid, subdir FROM study_root WHERE root_id=?", (root_id,)))
                for uid, sub in listed.items():
                    entry = man['studies'].setdefault(
                        uid, {'added': time.strftime('%Y-%m-%dT%H:%M:%S')})
                    if not hvc.entry_dir(entry) and sub:
                        entry['dir'] = sub.split('/')[0]
                    user = conn.execute(
                        "SELECT status, flagged, comment, tags, opened_at FROM study_user "
                        "WHERE study_uid=?", (uid,)).fetchone()
                    if user is not None:
                        hvc.user_to_entry(entry, user)
                    fields = self._fields(conn, root_id, uid)
                    if fields is not None:
                        hvc.fields_to_entry(entry, fields)
                for uid in [u for u in man['studies'] if u not in listed]:
                    sub = hvc.entry_dir(man['studies'][uid])
                    if not sub or not os.path.isdir(os.path.join(folder, sub)):
                        del man['studies'][uid]          # its copy is gone
                if not digest or json.dumps(man, sort_keys=True) != before:
                    self._agree(root_id, man, hvc.save_manifest(folder, man))
            return True
        except (OSError, ValueError):
            return False

    def _agree(self, root_id, man, digest):
        """Remember collection.json as it is now: the next change to it, or
        here, is told from what was the same on both sides."""
        base = {'name': man.get('name'), 'purpose': hvc.purpose_of(man),
                'studies': {uid: hvc.entry_to_user(e) for uid, e in man['studies'].items()
                            if hvc.has_user_part(e)},
                'fields': {uid: hvc.fields_of(e) for uid, e in man['studies'].items()
                           if hvc.fields_of(e) is not None}}
        conn = self._conn()
        with conn:
            conn.executemany("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", [
                (f"manifest:{root_id}", digest),
                (f"entries:{root_id}", json.dumps(base, ensure_ascii=False))])

    def _take_in(self, root_id, man):
        """Bring in what was changed in collection.json since _agree."""
        base = json.loads(self.setting(f"entries:{root_id}", '{}'))
        known, known_fields = base.get('studies', {}), base.get('fields', {})
        conn = self._conn()
        with conn:
            conn.execute("BEGIN IMMEDIATE")      # something may be typed here at this moment
            for uid, entry in man['studies'].items():
                theirs = hvc.fields_of(entry)
                if theirs is not None:
                    mine = self._fields(conn, root_id, uid) or {}
                    new = hvc.merge_fields(known_fields.get(uid), mine, theirs)
                    if new != mine:
                        self._store_fields(conn, root_id, uid, new)
                if not hvc.has_user_part(entry):
                    continue
                row = conn.execute("SELECT status, flagged, comment, tags, opened_at "
                                   "FROM study_user WHERE study_uid=?", (uid,)).fetchone()
                mine = row or hvc.NO_ENTRY
                new = hvc.merge_user(known.get(uid), mine, hvc.entry_to_user(entry))
                if new != mine:
                    conn.execute("INSERT OR REPLACE INTO study_user(study_uid, status, flagged, "
                                 "comment, tags, opened_at) VALUES(?, ?, ?, ?, ?, ?)", (uid,) + new)
            name = str(man.get('name') or '').strip()
            if name and name != base.get('name'):
                conn.execute("UPDATE root SET name=? WHERE id=?", (name, root_id))
            purpose = hvc.purpose_of(man)
            if purpose and purpose != base.get('purpose'):
                conn.execute("UPDATE root SET purpose=? WHERE id=?", (purpose, root_id))

    def trash_list(self, root_id, study_uid):
        """What to send to the recycle bin to take a study out of a collection:
        its folder when nothing else is in it, otherwise its files one by one."""
        folder = self._collection_path(root_id)
        conn = self._conn()
        rels = {rel for (rel,) in conn.execute(
            f"SELECT f.relpath {_FILES_OF_STUDY}", (study_uid, root_id))}
        row = conn.execute("SELECT subdir FROM study_root WHERE root_id=? AND study_uid=?",
                           (root_id, study_uid)).fetchone()
        sub = row[0] if row else ''
        if sub:
            top = _abs(folder, sub)
            on_disk = {os.path.relpath(os.path.join(d, n), folder).replace(os.sep, '/')
                       for d, _dirs, names in os.walk(top) for n in names
                       if not hvc.is_clutter(n)}
            if on_disk <= rels:
                return [top] if os.path.isdir(top) else []
        return [p for p in (_abs(folder, rel) for rel in sorted(rels)) if os.path.lexists(p)]

    def forget_copy(self, root_id, study_uid):
        """Drop a study's rows for a collection once its files are gone."""
        folder = self._collection_path(root_id)
        conn = self._conn()
        row = conn.execute("SELECT subdir FROM study_root WHERE root_id=? AND study_uid=?",
                           (root_id, study_uid)).fetchone()
        with conn:
            conn.execute("DELETE FROM file WHERE root_id=? AND series_uid IN "
                         "(SELECT series_uid FROM series WHERE study_uid=?)", (root_id, study_uid))
            self._summarise_root(conn, root_id)
            self._prune(conn)
        sub = row[0] if row else ''
        while sub:                                # folders this leaves empty
            try:
                os.rmdir(_abs(folder, sub))
            except FileNotFoundError:
                pass
            except OSError:
                break
            sub = sub.rpartition('/')[0]
        self._drop_entry(root_id, study_uid)

    def _drop_entry(self, root_id, study_uid):
        """Take a study out of collection.json."""
        folder = self._collection_path(root_id)
        try:
            with self._manifest_lock:
                man, digest = hvc.load_manifest(folder)
                if man is not None and man['studies'].pop(study_uid, None) is not None:
                    mine = digest == self.setting(f"manifest:{root_id}")
                    written = hvc.save_manifest(folder, man)
                    if mine:
                        self.set_setting(f"manifest:{root_id}", written)
        except (OSError, ValueError):
            pass

    # ── export / import ───────────────────────────────────────
    def export_to(self, dest_path):
        """Write a copy of the whole library (folder list, index, user entries)
        to `dest_path` as a single file and return its path.

        The copy records each folder relative to its own location, so when it
        is opened elsewhere the folders that travelled with it are found."""
        dest = _norm_path(dest_path)
        if os.path.normcase(dest) == os.path.normcase(_norm_path(self.db_path)):
            raise ValueError("that is the library in use")
        home = os.path.dirname(dest)
        os.makedirs(home, exist_ok=True)
        tmp = dest + '.tmp'
        sides = ('', '-wal', '-shm', '-journal')
        for suffix in sides:
            if os.path.exists(tmp + suffix):
                os.remove(tmp + suffix)
        try:
            dst = sqlite3.connect(tmp)
            try:
                self._conn().backup(dst)
                rows = dst.execute("SELECT id, path FROM root").fetchall()
                with dst:
                    dst.executemany("UPDATE root SET rel=? WHERE id=?",
                                    [(_rel_to(path, home), rid) for rid, path in rows])
                dst.execute("PRAGMA journal_mode=DELETE")      # one file, no -wal beside it
            finally:
                dst.close()
            for suffix in sides[1:]:
                if os.path.exists(dest + suffix):
                    os.remove(dest + suffix)
            os.replace(tmp, dest)
        except BaseException:
            for suffix in sides:                               # no half-written patient data left
                try:
                    os.remove(tmp + suffix)
                except OSError:
                    pass
            raise
        return dest

    def import_from(self, src_path):
        """Merge another library file into this one: its folders (found
        relative to that file when they moved with it), their index, and the
        user entries.  Nothing already here is removed.

        Returns {'roots': ids of the folders added, 'scan': ids of every
        folder it touched (scan them), 'entries': number of studies whose
        status/star/memo/tags or fields came in or changed}."""
        src_path = _norm_path(src_path)
        if os.path.normcase(src_path) == os.path.normcase(_norm_path(self.db_path)):
            raise ValueError("that is the library in use")
        if not os.path.isfile(src_path):
            raise FileNotFoundError(src_path)
        # Work on a private copy (with its -wal, where the newest entries may
        # still be): the source is not written to, no side files appear next
        # to it, and it may be on a read-only medium or a network share.
        tmp_dir = tempfile.mkdtemp(prefix='hv-import-')
        src = None
        try:
            copy = os.path.join(tmp_dir, 'library.db')
            shutil.copyfile(src_path, copy)
            if os.path.isfile(src_path + '-wal'):
                shutil.copyfile(src_path + '-wal', copy + '-wal')
            src = sqlite3.connect(copy)
            try:
                cols = {r[1] for r in src.execute("PRAGMA table_info(root)")}
                ok = 'path' in cols and src.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='study_user'").fetchone()
            except sqlite3.DatabaseError:
                ok = False
            if not ok:
                raise ValueError("not a library file")
            row = src.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            readable = row is not None and str(row[0]) in _IMPORTABLE_VERSIONS
            src_home = os.path.dirname(src_path)
            rel_col, purpose_col = (c if c in cols else 'NULL' for c in ('rel', 'purpose'))
            added, scan, entries, moves = [], [], set(), []
            for src_id, kind, path, name, ctype, rel, purpose in src.execute(
                    f"SELECT id, kind, path, name, ctype, {rel_col}, {purpose_col} "
                    "FROM root").fetchall():
                samples = src.execute(_SAMPLES_SQL, (src_id,)).fetchall() if readable else []
                now = _moved_with(src_home, rel, path, samples)
                moves.append((path, now))
                rid, outcome, _detail = self.add_root(now, kind=kind or 'folder',
                                                      name=name, ctype=ctype)
                if rid not in scan:
                    scan.append(rid)
                if outcome in ('added', 'merged'):
                    added.append(rid)
                if outcome == 'added' and readable:
                    self._copy_index(src, src_id, rid)
                if outcome in ('added', 'exists') and (kind or 'folder') != 'folder':
                    entries |= self._merge_fields(src, src_id, rid, purpose)
            entries |= self._merge_user_entries(src)
            self._merge_linking(src)
            self._merge_filters(src, moves)
        finally:
            if src is not None:
                src.close()
            shutil.rmtree(tmp_dir, ignore_errors=True)
        return {'roots': added, 'scan': scan, 'entries': len(entries)}

    def _copy_index(self, src, src_root, root_id):
        """Take over what `src` knows about one folder, so its studies are
        listed at once; the scan that follows only reads what changed."""
        mine = "SELECT DISTINCT series_uid FROM file WHERE root_id=? AND series_uid IS NOT NULL"
        series = src.execute(
            "SELECT series_uid, study_uid, number, description, modality, body_part "
            f"FROM series WHERE series_uid IN ({mine})", (src_root,)).fetchall()
        studies = src.execute(
            "SELECT study_uid, patient_name, patient_id, birth_date, sex, age, study_date, "
            "       study_time, description, accession, institution, referring FROM study "
            f"WHERE study_uid IN (SELECT study_uid FROM series WHERE series_uid IN ({mine}))",
            (src_root,)).fetchall()
        files = src.execute(
            "SELECT relpath, size, mtime_ns, sop_uid, series_uid, instance_number "
            "FROM file WHERE root_id=?", (src_root,)).fetchall()
        now = time.time()
        conn = self._conn()
        with conn:
            conn.executemany(
                "INSERT OR IGNORE INTO study(study_uid, patient_name, patient_id, birth_date, "
                "sex, age, study_date, study_time, description, accession, institution, "
                "referring, added_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [s + (now,) for s in studies])
            conn.executemany(
                "INSERT OR IGNORE INTO series(series_uid, study_uid, number, description, "
                "modality, body_part) VALUES(?, ?, ?, ?, ?, ?)", series)
            conn.executemany(_UPSERT_FILE, [(root_id,) + f for f in files])
            self._summarise_root(conn, root_id)

    def _merge_user_entries(self, src):
        rows = src.execute("SELECT study_uid, status, flagged, comment, tags, opened_at "
                           "FROM study_user").fetchall()
        conn = self._conn()
        with conn:
            return self._merge_entries(conn, rows)

    def _merge_fields(self, src, src_root, root_id, purpose):
        """Bring in what was entered in the fields of one collection -> the
        studies changed.  What is here already stays."""
        changed = set()
        conn = self._conn()
        with conn:
            conn.execute("UPDATE root SET purpose=? WHERE id=? AND purpose IS NULL",
                         (purpose, root_id))
            if src.execute("SELECT 1 FROM sqlite_master WHERE name='study_fields'").fetchone():
                for uid, data in src.execute("SELECT study_uid, data FROM study_fields "
                                             "WHERE root_id=?", (src_root,)).fetchall():
                    mine = self._fields(conn, root_id, uid) or {}
                    new = {**json.loads(data), **mine}
                    if new != mine:
                        self._store_fields(conn, root_id, uid, new)
                        changed.add(uid)
        return changed

    def _merge_filters(self, src, moves):
        """Bring in the saved filters that are not here yet, under another
        name if theirs is taken."""
        theirs, mine = self._stored_filters(src), self._stored_filters()
        for f in self._filters_moved(theirs, moves):
            if any({**x, 'name': ''} == {**f, 'name': ''} for x in mine):
                continue
            name, n = f['name'], 2
            while any(x['name'] == f['name'] for x in mine):
                f, n = {**f, 'name': f'{name} ({n})'}, n + 1
            mine.append(f)
        if theirs:
            self._put_filters(mine)

    def _merge_linking(self, src):
        """Bring in who is who in the collections of de-identified copies."""
        conn = self._conn()
        with conn:
            for table in ('anon_set', 'anon_study'):
                if src.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
                    conn.executemany(
                        f"INSERT OR IGNORE INTO {table}({', '.join(cols)}) "
                        f"VALUES({', '.join('?' * len(cols))})",
                        src.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall())

    @staticmethod
    def _merge_entries(conn, rows):
        """Bring in status, star, memo and tags -> the studies changed.
        Where both sides have an entry: the further status, a star from
        either, both tag lists, and the memo already here unless it is empty."""
        changed = set()
        for uid, status, flagged, comment, tags, opened in rows:
            comment, tags = comment or '', tags or ''
            cur = conn.execute(
                "SELECT status, flagged, comment, tags, opened_at FROM study_user "
                "WHERE study_uid=?", (uid,)).fetchone()
            if cur is None:
                new = (status or 0, flagged or 0, comment, tags, opened)
            else:
                both = [t.strip() for t in (cur[3] + ',' + tags).split(',')]
                new = (max(cur[0], status or 0), max(cur[1], flagged or 0),
                       cur[2] or comment,
                       ', '.join(dict.fromkeys(t for t in both if t)),
                       max((t for t in (cur[4], opened) if t is not None), default=None))
                if new == tuple(cur):
                    continue
            conn.execute(
                "INSERT OR REPLACE INTO study_user(study_uid, status, flagged, comment, "
                "tags, opened_at) VALUES(?, ?, ?, ?, ?, ?)", (uid,) + new)
            changed.add(uid)
        return changed

    @classmethod
    def _move_user_entry(cls, conn, old_uid, new_uid):
        row = conn.execute("SELECT status, flagged, comment, tags, opened_at FROM study_user "
                           "WHERE study_uid=?", (old_uid,)).fetchone()
        if row is not None and old_uid != new_uid:
            cls._merge_entries(conn, [(new_uid,) + tuple(row)])
            conn.execute("DELETE FROM study_user WHERE study_uid=?", (old_uid,))

    # ── maintenance ───────────────────────────────────────────
    def clear_index(self):
        """Empty the cache tables; folders and what the user entered stay.
        Rescan after."""
        conn = self._conn()
        with conn:
            for t in _INDEX_TABLES:
                conn.execute(f"DELETE FROM {t}")
            conn.execute("UPDATE root SET last_scan=NULL, n_files=0")

    def wipe(self):
        """Erase everything the library stored, user entries included, and
        shrink the file so the old content is gone from disk.  No scan may be
        running.  DICOM files are not touched."""
        conn = self._conn()
        with conn:
            for t in _INDEX_TABLES + ('root', 'study_user', 'study_fields',
                                      'anon_set', 'anon_study'):
                conn.execute(f"DELETE FROM {t}")
            conn.execute("DELETE FROM meta WHERE key<>'schema_version'")
        self._online.clear()
        try:
            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
