"""DICOM file helpers shared by the viewer and the study library.

Everything here is top-level and Qt-free: the read functions run inside
ProcessPoolExecutor workers (they must be picklable, and a worker that never
imports Qt starts faster and uses less memory) and inside the prefetch and
indexing threads.
"""

import multiprocessing
import os
import threading
from datetime import datetime
from pathlib import Path

import numpy as np

try:
    import pydicom
    PYDICOM_OK = True
except ImportError:
    pydicom = None
    PYDICOM_OK = False


# ─────────────────────────────────────────────────────────────
#  Worker processes
# ─────────────────────────────────────────────────────────────
def _end_with_parent():
    """Initializer of the workers: end when the program has ended.

    A program that is ended by force (task manager, crash) cannot send its
    workers home.  They would wait for work for ever, and with them the EXE
    would stay locked and its unpacked copy in Temp."""
    parent = multiprocessing.parent_process()
    if parent is None:
        return

    def wait():
        parent.join()
        os._exit(1)          # also in the middle of a file: nobody is left to tell
    threading.Thread(target=wait, name="parent-watch", daemon=True).start()


# ─────────────────────────────────────────────────────────────
#  File reading
# ─────────────────────────────────────────────────────────────
_MEDIA_STORAGE_DIRECTORY = '1.2.840.10008.1.3.10'   # DICOMDIR SOP Class


def _is_image_header(ds):
    """True for a real DICOM image header.

    dcmread(force=True) "succeeds" on almost any file, so without this check the
    viewer.exe / *.dll / autorun.inf / html files that PACS CDs and USB exports
    ship with end up as a bogus 'unknown' series.  DICOMDIR is rejected too.
    """
    sop = str(getattr(ds, 'SOPClassUID', '') or '')
    if not sop:
        meta = getattr(ds, 'file_meta', None)
        if meta is not None:
            sop = str(getattr(meta, 'MediaStorageSOPClassUID', '') or '')
    if sop == _MEDIA_STORAGE_DIRECTORY:
        return False
    if getattr(ds, 'SeriesInstanceUID', None):
        return True
    return 'Rows' in ds and 'Columns' in ds


def _read_dicom_header(path_str: str):
    """Header-only read of one file -> (path_str, ds) or None."""
    try:
        ds = pydicom.dcmread(path_str, stop_before_pixels=True, force=True)
        if not _is_image_header(ds):
            return None
        _ = str(getattr(ds, 'SeriesInstanceUID', None) or '')
        return (path_str, ds)
    except Exception:
        return None


def _read_dicom_headers(path_strs):
    """Batch of header reads -> (n_attempted, [(path_str, ds), ...]).

    One task per batch instead of per file keeps the inter-process round trips
    (expensive on Windows) low."""
    out = []
    for s in path_strs:
        r = _read_dicom_header(s)
        if r:
            out.append(r)
    return len(path_strs), out


def _read_pixel_array(path_str: str):
    """Decode one file -> float32 array with RescaleSlope/Intercept applied, or None."""
    try:
        ds  = pydicom.dcmread(path_str, force=True)
        arr = ds.pixel_array.astype(np.float32)
        slope     = float(getattr(ds, 'RescaleSlope',     1))
        intercept = float(getattr(ds, 'RescaleIntercept', 0))
        return arr * slope + intercept
    except Exception:
        return None


def _thumbnail_gray8(path_str: str):
    """Thumbnail source for one slice -> (w, h, Grayscale8 bytes) or None.

    Runs in a worker process, so it stops at raw bytes; the QPixmap is built on
    the GUI thread (_gray8_to_pixmap)."""
    arr = _read_pixel_array(path_str)
    if arr is None:
        return None
    try:
        # multi-channel / multi-frame: same reduction as DicomPanel._render
        if arr.ndim == 3:
            if arr.shape[2] in (3, 4):
                arr = (arr[..., 0] * 0.299
                       + arr[..., 1] * 0.587
                       + arr[..., 2] * 0.114)
            else:
                arr = arr[arr.shape[0] // 2]
        elif arr.ndim == 4:
            f0 = arr[arr.shape[0] // 2]
            if f0.ndim == 3 and f0.shape[2] in (3, 4):
                arr = (f0[..., 0] * 0.299
                       + f0[..., 1] * 0.587
                       + f0[..., 2] * 0.114)
            else:
                arr = f0[f0.shape[0] // 2] if f0.ndim == 3 else f0
        elif arr.ndim != 2:
            return None

        # auto W/L (5-95 percentile)
        p5, p95 = np.percentile(arr, [5, 95])
        wl = (p5 + p95) / 2.0
        ww = max(1.0, float(p95 - p5))
        lo = wl - ww / 2.0
        hi = wl + ww / 2.0
        arr8 = ((np.clip(arr, lo, hi) - lo) / (hi - lo) * 255).astype(np.uint8)
        arr8 = np.ascontiguousarray(arr8)
        h, w = arr8.shape
        return (w, h, arr8.tobytes())
    except Exception:
        return None


# Files that are never DICOM.  Skipping them up front matters on PACS CDs/USB
# exports, which carry a whole Windows viewer program next to the images.
_NON_DICOM_EXTS = frozenset({
    '.exe', '.dll', '.ocx', '.sys', '.msi', '.cab', '.inf', '.ini', '.cfg',
    '.config', '.manifest', '.bat', '.cmd', '.ps1', '.vbs', '.lnk', '.reg',
    '.htm', '.html', '.xhtml', '.js', '.css', '.xml', '.xsl', '.xslt', '.json',
    '.txt', '.log', '.rtf', '.pdf', '.doc', '.docx', '.chm', '.hlp', '.md',
    '.jpg', '.jpeg', '.png', '.gif', '.bmp', '.ico', '.tif', '.tiff', '.svg',
    '.zip', '.7z', '.rar', '.gz', '.db', '.mdb', '.sqlite', '.jar', '.class',
    '.mp4', '.avi', '.wmv', '.wav', '.mp3', '.swf', '.py', '.pyc',
})
# DICOMDIR is only an index (and can be several MB to parse); the rest is OS clutter.
_NON_DICOM_NAMES = frozenset({'dicomdir', 'thumbs.db', 'desktop.ini', 'autorun.inf'})


def _collect_dicom_candidates(p: Path):
    """Files to header-scan under p.

    *.dcm files win if there are any, otherwise every file that is not obviously
    something else.  Extensions are compared case-insensitively in a single walk:
    the old rglob("*.dcm") + rglob("*.DCM") matched every file twice on Windows,
    whose glob ignores case, doubling the scan and every slice in the stack."""
    if p.is_file():
        return [p]
    dcm, other = [], []
    for root, _dirs, files in os.walk(p):
        for name in files:
            if name.startswith('.'):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext == '.dcm':
                dcm.append(Path(root, name))
            elif ext not in _NON_DICOM_EXTS and name.lower() not in _NON_DICOM_NAMES:
                other.append(Path(root, name))
    return sorted(dcm) if dcm else sorted(other)


# ─────────────────────────────────────────────────────────────
#  Tag values -> display text
# ─────────────────────────────────────────────────────────────
def _dicom_text(value, default=''):
    s = str(value).strip()
    if not s:
        return default

    candidates = [s]
    # Recover Korean text if pydicom had to decode bytes with a fallback charset.
    for src_enc in ('latin1', 'cp1252'):
        try:
            raw = s.encode(src_enc)
        except Exception:
            continue
        for dst_enc in ('cp949', 'euc-kr', 'utf-8'):
            try:
                cand = raw.decode(dst_enc).strip()
            except Exception:
                continue
            if cand and cand not in candidates:
                candidates.append(cand)

    def score(text):
        bad = text.count('\ufffd') * 8 + text.count('?') * 3
        bad += sum(1 for ch in text if ord(ch) < 32 and ch not in '\t\n\r')
        has_hangul = any('\uac00' <= ch <= '\ud7a3' for ch in text)
        return (bad, 0 if has_hangul else 1)

    return min(candidates, key=score) or default


def _decode_dicom_bytes(raw, default=''):
    if isinstance(raw, str):
        return _dicom_text(raw, default)
    if not isinstance(raw, (bytes, bytearray)):
        return default
    for enc in ('utf-8', 'cp949', 'euc-kr', 'latin1'):
        try:
            text = bytes(raw).decode(enc).strip()
        except Exception:
            continue
        if text:
            return _dicom_text(text, default)
    return default


def _tag(ds, attr, default=''):
    try:
        raw_text = ''
        if hasattr(ds, 'data_element'):
            elem = ds.data_element(attr)
            if elem is not None:
                raw_value = elem.value
                if hasattr(raw_value, 'original_string'):
                    raw_text = _decode_dicom_bytes(raw_value.original_string, default)
                elif isinstance(raw_value, (bytes, bytearray)):
                    raw_text = _decode_dicom_bytes(raw_value, default)
        v = getattr(ds, attr, default)
        if v is None:
            return raw_text or default
        if isinstance(v, (list, tuple)) or v.__class__.__name__ == 'MultiValue':
            v = v[0]
        text = _dicom_text(v, default)
        if raw_text and (text == default or text.count('?') > raw_text.count('?')):
            return raw_text
        return text
    except Exception:
        return default


def _fmt_date(raw):
    try:
        return datetime.strptime(raw, '%Y%m%d').strftime('%Y-%m-%d')
    except Exception:
        return raw
