"""Collections on disk: a folder of copied studies plus collection.json.

    HCC LI-RADS/                      one collection
        collection.json               name, purpose, and per study: status, star, memo, tags, fields
        홍길동_20260101_3fa9c1d2/      patient _ study date _ hash of the study UID
            0008_HBP20m_7b21e0aa/     series number _ description _ hash of the series UID
                9c41...e7.dcm         hash of the SOP instance UID

A collection only ever holds copies; the files they were made from are read and
nothing else.  File names follow from the SOP instance UID, so copying a study
again adds what is missing and nothing twice.  The folder can be moved to
another PC and opened there: collection.json carries what the user entered.

No Qt and no database here (hv_library keeps the index).
"""

import errno
import hashlib
import itertools
import json
import os
import re
import secrets
import shutil
import time
import unicodedata

MANIFEST = 'collection.json'
_FORMAT  = 'hwangviewer-collection'
# Collections that only take de-identified copies.  Under another format name,
# because v4.4.0 would copy originals into any collection it recognises; this
# one it takes for an ordinary folder, which it only reads.
_FORMAT_ANONYMOUS = 'hwangviewer-anonymized-collection'
_VERSION = 1

_PART         = '.hv-copy-'            # half-written copies; a dot file is never indexed
RUN           = secrets.token_hex(2)   # in the names of those this run of the program writes
_part_no      = itertools.count()
_HELD_WAITS   = (0.05, 0.1, 0.2, 0.4, 0.8)     # s, between tries when another program has a file open
_CHUNK        = 1 << 20
_SPACE_MARGIN = 200 * 1024 * 1024      # left free on the disk a collection is on

# Written as words so the file can be read, and edited, without this program.
_STATUS_WORDS = ('unread', 'active', 'done')

# What a collection is for, and what is entered for each of its studies then:
# one line, several, or one of the words given.  Kept per collection, unlike
# memo and tags: a study can be 'control' in one and a teaching case in another.
# The teaching fields are those of RSNA's MIRC teaching files.
PURPOSES = ('general', 'research', 'teaching')
LINE, TEXT = 'line', 'text'
FIELDS = {
    'research': {
        'subject': LINE, 'group': LINE, 'timepoint': LINE,
        'decision': ('include', 'exclude'), 'reason': LINE},
    'teaching': {
        'title': LINE, 'history': TEXT, 'findings': TEXT, 'diagnosis': LINE,
        'differential': TEXT, 'discussion': TEXT,
        'level': ('primary', 'intermediate', 'advanced'),
        'category': ('neuro', 'chest', 'cardiovascular', 'breast', 'gastrointestinal',
                     'genitourinary', 'musculoskeletal', 'pediatric', 'interventional',
                     'ultrasound', 'nuclear', 'other')},
}
FIELD_KINDS = {field: kind for fields in FIELDS.values() for field, kind in fields.items()}


# ─────────────────────────────────────────────────────────────
#  Names
# ─────────────────────────────────────────────────────────────
def _hash(text, n):
    return hashlib.sha1(str(text).encode('utf-8', 'replace')).hexdigest()[:n]


def safe_name(text, limit):
    """`text` as part of a file name on Windows ('' when nothing is left).

    Dots go too: 'CON.1' is the device CON to Windows, a trailing dot is
    dropped by it, and a leading one would hide the folder from the index."""
    s = unicodedata.normalize('NFC', str(text or ''))
    s = ''.join(' ' if (c in '<>:"/\\|?*.' or not c.isprintable()) else c for c in s)
    return re.sub(r'\s+', ' ', s).strip()[:limit].strip()


def collection_dir_name(name):
    s = safe_name(name, 40)
    if re.fullmatch(r'(?i)con|prn|aux|nul|com\d|lpt\d', s):
        s += '_'
    return s


def study_dir_name(patient_name, patient_id, study_date, study_uid):
    who = safe_name(patient_name, 24) or safe_name(patient_id, 24) or 'study'
    return '_'.join(x for x in (who, study_date, _hash(study_uid, 8)) if x)


def series_dir_name(number, description, series_uid):
    num = '' if number is None else f"{number:04d}"
    return '_'.join(x for x in (num, safe_name(description, 20), _hash(series_uid, 8)) if x)


def file_name(sop_uid):
    return _hash(sop_uid, 20) + '.dcm'


def synced_folder(path):
    """Whether `path` is kept in sync with a cloud service.  Windows often puts
    Documents inside OneDrive; copies of patient images would be uploaded."""
    p = os.path.normcase(os.path.abspath(path)).rstrip('\\/') + os.sep
    for var in ('OneDrive', 'OneDriveCommercial', 'OneDriveConsumer'):
        base = os.environ.get(var)
        if base and p.startswith(os.path.normcase(os.path.abspath(base)).rstrip('\\/') + os.sep):
            return True
    parts = [x.casefold() for x in re.split(r'[\\/]+', p) if x]
    return any(x.startswith(('onedrive', 'dropbox', 'google drive', 'googledrive',
                             'iclouddrive', 'icloud drive', 'com~apple~clouddocs'))
               for x in parts)


# ─────────────────────────────────────────────────────────────
#  collection.json
# ─────────────────────────────────────────────────────────────
class DamagedManifest(ValueError):
    pass


def set_of(ctype):
    """The set id of an anonymised collection ('anonymized:<id>'), else ''."""
    kind, _sep, set_id = str(ctype or '').partition(':')
    return set_id if kind == 'anonymized' else ''


def new_manifest(name, ctype='general', purpose=None):
    return {'format': _FORMAT_ANONYMOUS if set_of(ctype) else _FORMAT,
            'version': _VERSION, 'name': name, 'type': ctype,
            **({'purpose': purpose} if purpose else {}),
            'created': time.strftime('%Y-%m-%dT%H:%M:%S'), 'studies': {}}


def purpose_of(man):
    """What the collection is for, '' where the file does not say (v4.5)."""
    purpose = man.get('purpose')
    return purpose if isinstance(purpose, str) else ''


def load_manifest(folder):
    """-> (contents, digest), or (None, '') when the folder has none.

    Raises OSError when it cannot be read and DamagedManifest when it is not
    what it should be, so that neither is mistaken for 'no manifest' and
    written over."""
    try:
        with open(os.path.join(folder, MANIFEST), 'rb') as f:
            raw = f.read()
    except FileNotFoundError:
        return None, ''
    try:
        data = json.loads(raw.decode('utf-8-sig'))
        anonymous = bool(set_of(data.get('type')))
        if data['format'] != (_FORMAT_ANONYMOUS if anonymous else _FORMAT):
            raise ValueError
        studies = data.setdefault('studies', {})
        if not isinstance(studies, dict) or not all(
                isinstance(e, dict) for e in studies.values()):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise DamagedManifest(MANIFEST) from None
    return data, hashlib.sha1(raw).hexdigest()


def save_manifest(folder, data):
    """Replace collection.json in one step -> digest of what was written."""
    raw = json.dumps(data, ensure_ascii=False, indent=1).encode('utf-8')
    path = os.path.join(folder, MANIFEST)
    tmp = os.path.join(folder, f"{_PART}{RUN}.json")
    try:
        with open(tmp, 'wb') as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        when_free(os.replace, tmp, path)
    except OSError:
        remove_quietly(tmp)             # or the next one written takes its place
        raise
    return hashlib.sha1(raw).hexdigest()


def set_manifest_aside(folder):
    """Keep a damaged collection.json under another name."""
    path = os.path.join(folder, MANIFEST)
    os.replace(path, f"{path}.damaged-{time.strftime('%Y%m%d-%H%M%S')}")


def is_collection(folder):
    try:
        return load_manifest(folder)[0] is not None
    except (OSError, ValueError):
        return False


def collections_in(folder):
    """What a folder the user points at stands for -> (collections, whether
    there is anything else in it worth registering).

    The folder itself when it is a collection; otherwise the collections
    directly inside it, which is how they are kept.  Only the first few hundred
    entries are looked at: this runs while the user waits, and a network folder
    with thousands of patients is not where collections are kept."""
    if is_collection(folder):
        return [folder], False
    found, others = [], False
    try:
        with os.scandir(folder) as it:
            for n, e in enumerate(it):
                if n >= 300:
                    others = True
                    break
                if e.name.startswith('.'):
                    continue
                if e.is_dir(follow_symlinks=False) and is_collection(e.path):
                    found.append(e.path)
                elif not is_clutter(e.name):
                    others = True
    except OSError:
        return [], True
    return sorted(found), others or not found


def entry_dir(entry):
    """The study's folder name from its entry, or '' if that is not the name of
    a folder directly in the collection (the file can be edited by hand)."""
    d = entry.get('dir')
    plain = isinstance(d, str) and d not in ('', '.', '..') and not re.search(r'[\\/:]', d)
    return d if plain else ''


NO_ENTRY = (0, 0, '', '', None)      # status, star, memo, tags, open time of an untouched study


def has_user_part(entry):
    """False for a study that was only copied in: that says nothing about its
    memo, while an empty memo does."""
    return any(k in entry for k in ('status', 'flagged', 'memo', 'tags', 'opened'))


def entry_to_user(entry):
    """(status, flagged, memo, tags, opened_at) from a study's entry."""
    word = entry.get('status')
    tags = entry.get('tags') or []
    opened = entry.get('opened')
    return (_STATUS_WORDS.index(word) if word in _STATUS_WORDS else 0,
            1 if entry.get('flagged') else 0,
            str(entry.get('memo') or ''),
            ', '.join(str(t) for t in tags) if isinstance(tags, list) else str(tags),
            opened if isinstance(opened, (int, float)) and not isinstance(opened, bool) else None)


def user_to_entry(entry, user):
    """Write (status, flagged, memo, tags, opened_at) into a study's entry."""
    status, flagged, memo, tags, opened = user
    entry['status'] = _STATUS_WORDS[status] if 0 <= status < len(_STATUS_WORDS) else 'unread'
    entry['flagged'] = bool(flagged)
    entry['memo'] = memo
    entry['tags'] = [t.strip() for t in tags.split(',') if t.strip()]
    entry['opened'] = opened


def merge_user(base, mine, theirs):
    """One study's (status, flagged, memo, tags, opened_at) when it may have
    been edited both here and in the collection's file since the two agreed on
    `base` (None if they never did).

    The side that changed something wins.  Where both did, nothing typed is
    lost: both memos, and the tags of both less those either side removed."""
    base = base or NO_ENTRY
    out = []
    for field, b, m, t in zip(('status', 'flagged', 'memo', 'tags', 'opened'), base, mine, theirs):
        if m == t or t == b:
            out.append(m)
        elif m == b:
            out.append(t)
        elif field == 'memo':
            out.append(t if m in t else m if t in m else f"{m}\n{t}")
        elif field == 'tags':
            bs, ms, ts = ([x.strip() for x in s.split(',') if x.strip()] for s in (b, m, t))
            out.append(', '.join(x for x in dict.fromkeys(ms + ts)
                                 if x not in bs or (x in ms and x in ts)))
        else:
            out.append(max(x for x in (m, t) if x is not None))
    return tuple(out)


def fields_of(entry):
    """{field: text} from a study's entry; None where it has no fields at all,
    which does not mean that they were emptied."""
    fields = entry.get('fields')
    if not isinstance(fields, dict):
        return None
    return {k: v for k, v in fields.items() if isinstance(v, str) and v}


def fields_to_entry(entry, fields):
    """Write {field: text} into a study's entry.  What is not text there was
    not written by this version, and stays."""
    old = entry.get('fields')
    other = {k: v for k, v in old.items() if not isinstance(v, str)} if isinstance(old, dict) else {}
    entry['fields'] = {**{k: fields[k] for k in FIELD_KINDS if k in fields},      # in this order
                       **other, **fields}


def merge_fields(base, mine, theirs):
    """As merge_user, for the fields.  Where both sides changed one, both texts
    are kept; of two choices, the one made here."""
    base, out = base or {}, {}
    for field in dict.fromkeys((*mine, *theirs)):
        b, m, t = (side.get(field, '') for side in (base, mine, theirs))
        kind = FIELD_KINDS.get(field, LINE)
        if m == t or t == b:
            new = m
        elif m == b:
            new = t
        elif isinstance(kind, tuple):
            new = m or t
        else:
            between = '\n' if kind == TEXT else ' / '
            new = t if m in t else m if t in m else m + between + t
        if new:
            out[field] = new
    return out


# ─────────────────────────────────────────────────────────────
#  Copying
# ─────────────────────────────────────────────────────────────
def remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass


def when_free(act, *args):
    """act(*args), tried again for a second and a half while access is refused.

    On Windows a file cannot be renamed, read or deleted while another program
    has it open and does not allow that; virus scanners, backup and sync
    clients open files that have just been written, for a moment."""
    for pause in _HELD_WAITS:
        try:
            return act(*args)
        except PermissionError:
            time.sleep(pause)
    return act(*args)


def part_name(folder, run=RUN):
    """Where a file is written before it gets its name.  run: RUN of the
    program itself; its worker processes have another one of their own.
    Hardly longer than the final name: Windows counts the whole path."""
    return os.path.join(folder, f"{_PART}{run}{os.getpid():x}-{next(_part_no):x}.part")


def drop_parts(folder):
    """Delete what this run of the program left half-written in `folder`
    -> the paths of what another program does not let go."""
    left = [os.path.join(d, n) for d, _subdirs, files in os.walk(folder) for n in files
            if n.startswith(_PART + RUN)]
    for pause in (*_HELD_WAITS, 0):
        for path in left:
            remove_quietly(path)
        left = [p for p in left if os.path.exists(p)]
        if not left:
            break
        time.sleep(pause)
    return left


def is_part(name):
    return name.startswith(_PART)


def drop_leftover(path, over=False):
    """Delete a half-written copy.  Unless it is known that the writing is over
    it has to be a day old: another PC may be copying into the folder."""
    try:
        if is_part(os.path.basename(path)) and (
                over or time.time() - os.path.getmtime(path) > 86400):
            os.remove(path)
    except OSError:
        pass


def drop_empty_dirs(folder):
    """Remove `folder` and the folders in it as far as they are empty."""
    for d, _subdirs, _files in os.walk(folder, topdown=False):
        try:
            os.rmdir(d)
        except OSError:
            pass


class SourceError(Exception):
    """This one file could not be read; the others may be fine."""


def copy_file(src, folder, name, run=RUN):
    """Copy src into folder under `name`, or under the hash of its content
    when name is None -> True if a file was added, False if it was there.

    The copy is written under a temporary name and renamed when it is
    complete: a file with its final name is always whole.  Attributes are not
    copied, or files from a CD would come out read-only.
    run: as for part_name.  SourceError when it is `src` that gives trouble."""
    tmp = part_name(folder, run)
    sha = hashlib.sha1()
    size = 0
    try:
        try:
            fin = open(src, 'rb')
        except OSError as exc:
            raise SourceError(str(exc.errno)) from None
        with fin, open(tmp, 'wb') as fout:
            while True:
                try:
                    chunk = fin.read(_CHUNK)
                except OSError as exc:
                    raise SourceError(str(exc.errno)) from None
                if not chunk:
                    break
                sha.update(chunk)
                size += len(chunk)
                fout.write(chunk)
            try:
                expected = os.fstat(fin.fileno()).st_size
            except OSError as exc:
                raise SourceError(str(exc.errno)) from None
        if size != expected or not size:
            raise SourceError('incomplete')
        final = os.path.join(folder, name or sha.hexdigest()[:20] + '.dcm')
        if os.path.exists(final):
            return False
        when_free(os.replace, tmp, final)
        return True
    finally:
        remove_quietly(tmp)


def is_clutter(name):
    """Files that come and go without anyone putting them there."""
    return (name.lower() in ('desktop.ini', 'thumbs.db', '.ds_store')
            or is_part(name))


def _present(plan, folder):
    """Copies of this study that are in the collection already -> (file names,
    SOP instance UIDs).  Looked up on disk, not in the index: files may have
    been deleted since the last scan."""
    names = set()
    for d, _subdirs, files in os.walk(folder):
        names.update(files)
        for n in files:
            if is_part(n):
                drop_leftover(os.path.join(d, n), over=n.startswith(_PART + RUN))
    return names, {sop for sop, path in plan['have'] if os.path.exists(path)}


def new_result():
    """What a copy job reports.  'error' is None, 'space' or the text of what
    stopped it; 'left' the half-written files that could not be deleted."""
    return {'new': 0, 'old': 0, 'failed': 0, 'cancelled': False, 'error': None,
            'need': 0, 'free': 0, 'left': []}


def missing_files(root, plans, res, is_cancelled):
    """-> [(plan, those of its files that are not in the collection yet)]."""
    todo = []
    for plan in plans:
        if is_cancelled():
            res['cancelled'] = True
            break
        names, sops = (_present(plan, os.path.join(root, plan['dir'])) if plan['dir']
                       else ((), ()))
        files = [f for f in plan['files']
                 if not (f['sop'] and (f['sop'] in sops or file_name(f['sop']) in names))]
        res['old'] += len(plan['files']) - len(files)
        res['need'] += sum(f['size'] or 0 for f in files)
        todo.append((plan, files))
    return todo


def has_room(root, res, total):
    res['free'] = shutil.disk_usage(root).free
    if total and res['need'] + _SPACE_MARGIN > res['free']:
        res['error'] = 'space'
    return not res['error']


def stop_reason(exc):
    """What stopped a copy on the collection's side: disk full, write-protected,
    unplugged.  strerror only: the exception's own text holds the path, and
    with it the patient's name."""
    return ('space' if exc.errno in (errno.ENOSPC, getattr(errno, 'EDQUOT', -1))
            else exc.strerror or type(exc).__name__)


def copy_studies(root, plans, register, is_cancelled=lambda: False, progress=None):
    """Copy the planned studies (Library.copy_plan) into the collection `root`.

    register(plan) is called before a study's first file is written, to enter
    it in collection.json.  Returns new_result() filled in.  What was copied
    until an error stays, and copying the same studies again completes them."""
    res = new_result()
    folders = []
    todo = missing_files(root, plans, res, is_cancelled)
    total = sum(len(files) for _p, files in todo)
    done = 0
    if progress:
        progress(0, total)
    try:
        if res['cancelled'] or not has_room(root, res, total):
            return res
        for plan, files in todo:
            if files:           # the folder first: an entry without one is taken for a leftover
                folders.append(os.path.join(root, plan['dir']))
                os.makedirs(folders[-1], exist_ok=True)
                register(plan)
            for f in files:
                if is_cancelled():
                    res['cancelled'] = True
                    return res
                folder = os.path.join(root, plan['dir'], f['dir'])
                os.makedirs(folder, exist_ok=True)
                try:
                    added = copy_file(f['path'], folder, file_name(f['sop']) if f['sop'] else None)
                    res['new' if added else 'old'] += 1
                except SourceError:
                    res['failed'] += 1
                done += 1
                if progress:
                    progress(done, total)
    except OSError as exc:
        res['error'] = stop_reason(exc)
    finally:
        for folder in folders:
            res['left'] += drop_parts(folder)
    return res
