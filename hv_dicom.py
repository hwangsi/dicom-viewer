"""DICOM file helpers shared by the viewer and the study library.

Everything here is top-level and Qt-free: the read functions run inside
ProcessPoolExecutor workers (they must be picklable, and a worker that never
imports Qt starts faster and uses less memory) and inside the prefetch and
indexing threads.
"""

import math
import multiprocessing
import os
import re
import struct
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
        with open(path_str, 'rb') as f:
            ds = pydicom.dcmread(f, stop_before_pixels=True, force=True)
            if not _is_image_header(ds):
                return None
            if frame_count(ds) > 1:
                ds.pixels_at = f.tell()           # to read single frames from: see _read_frame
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


def _number(value):
    """A tag's value as a finite float, or None."""
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _transfer_syntax(ds):
    return pydicom.uid.UID(str(getattr(ds.file_meta, 'TransferSyntaxUID', '') or '1.2.840.10008.1.2'))


def frame_count(ds):
    return max(1, int(_number(ds.get('NumberOfFrames')) or 1)) if 'NumberOfFrames' in ds else 1


def is_video(ds):
    """MPEG-2, H.264 or H.265 inside a DICOM file: there is no decoder for these here."""
    return re.match(r'1\.2\.840\.10008\.1\.2\.4\.10\d', _transfer_syntax(ds)) is not None


def is_slow(ds):
    """Compressed in a way that takes long to decode, during which no other
    thread gets a turn: neither uncompressed nor the JPEG that hv_jpeg does."""
    return re.fullmatch(r'1\.2\.840\.10008\.1\.2(\.1|\.2|\.1\.99|\.4\.50|\.4\.51)?', _transfer_syntax(ds)) is None


# ─────────────────────────────────────────────────────────────
#  Multi-frame files
# ─────────────────────────────────────────────────────────────
class Frame:
    """The header of one frame of a multi-frame file.

    The viewer pages through a list of (path, header).  Such a file is in it
    once per frame, with one of these for a header: the frame's own values
    (position, scale, window...) where it has them, those of the file otherwise."""
    __slots__ = ('ds', 'frame', 'frames', 'own', 'source', 'clip', 'rate')

    def __init__(self, ds, frame, frames, own, source):
        self.ds = ds
        self.frame = frame              # from 0
        self.frames = frames
        self.own = own
        self.source = source            # for _read_pixel_array
        self.clip = False               # one image that moves, not a stack of slices
        self.rate = None                # frames per second, if the file says

    def __getattr__(self, name):        # only for what is not above
        if name.startswith('__'):
            raise AttributeError(name)
        return self.own[name] if name in self.own else getattr(self.ds, name)

    def __contains__(self, name):
        return name in self.own or name in self.ds

    def get(self, name, default=None):
        return self.own[name] if name in self.own else self.ds.get(name, default)

    def data_element(self, name):
        return None if name in self.own else self.ds.data_element(name)


# What the viewer uses of the functional groups of enhanced CT, MR and the like.
_FRAME_VALUES = (
    ('PlanePositionSequence', ('ImagePositionPatient',)),
    ('PlaneOrientationSequence', ('ImageOrientationPatient',)),
    ('PixelMeasuresSequence', ('PixelSpacing', 'SliceThickness')),
    ('FrameVOILUTSequence', ('WindowCenter', 'WindowWidth')),
    ('PixelValueTransformationSequence', ('RescaleSlope', 'RescaleIntercept')),
    ('MRDiffusionSequence', ('DiffusionBValue',)),
)


def _values_of_frame(own, shared):
    out = {}
    for sequence, names in _FRAME_VALUES:
        for groups in (own, shared):
            items = groups.get(sequence) if groups is not None else None
            if items:
                for name in names:
                    value = items[0].get(name)
                    if value is not None and value != '':
                        out[name] = value
                if (sequence == 'MRDiffusionSequence' and names[0] not in out
                        and str(items[0].get('DiffusionDirectionality', '')).upper() == 'NONE'):
                    out[names[0]] = 0.0
                break
    return out


def images_of(path, ds):
    """What there is to page through in one file: [(path, header), ...]."""
    try:
        frames = _frames_of(ds)
    except Exception:
        frames = None                   # a header that makes no sense: at least the first image
    return [(path, f) for f in frames] if frames else [(path, ds)]


def _frames_of(ds):
    n = frame_count(ds)
    groups = ds.get('PerFrameFunctionalGroupsSequence') or ()
    if (n < 2 and not groups) or is_video(ds):
        return None
    shared = (ds.get('SharedFunctionalGroupsSequence') or (None,))[0]
    source = _pixel_source(ds)
    common = _values_of_frame(None, shared)
    frames = [Frame(ds, i, n, _values_of_frame(groups[i], shared) if i < len(groups) else common, source)
              for i in range(n)]
    kinds = {(tuple(f.own.get('ImagePositionPatient') or ()), f.own.get('DiffusionBValue')) for f in frames}
    if n > 1 and len(kinds) < 2:
        rate = frame_rate(ds)
        for f in frames:
            f.clip, f.rate = True, rate
    return frames


def is_clip(ds):
    return isinstance(ds, Frame) and ds.clip


def image_starts(images):
    """Where each image begins in such a list; a clip counts as one image."""
    return [i for i, (_path, ds) in enumerate(images) if not is_clip(ds) or ds.frame == 0]


def image_key(image):
    """Text that names one image or frame."""
    path, ds = image
    return f"{path}#{ds.frame}" if isinstance(ds, Frame) else str(path)


def frame_rate(ds):
    """Frames per second at which a clip is meant to be seen, or None if the file does not say."""
    times = ds.get('FrameTimeVector')
    if times is not None:
        times = [t for t in map(_number, times if hasattr(times, '__iter__') else [times]) if t]
        times = sum(times) / len(times) if times else None
    for value, period in ((ds.get('RecommendedDisplayFrameRate'), False), (ds.get('CineRate'), False),
                          (ds.get('FrameTime'), True), (times, True)):
        value = _number(value)
        if value and value > 0:
            rate = 1000.0 / value if period else value
            if 0.1 <= rate <= 1000:
                return rate
    return None


# ─────────────────────────────────────────────────────────────
#  Pixels
# ─────────────────────────────────────────────────────────────
def is_colour(ds):
    kind = str(ds.get('PhotometricInterpretation', '') or '').upper()
    return 'PALETTE' in kind or (_number(ds.get('SamplesPerPixel')) or 1) >= 3


def _palette(ds):
    """(first value, uint8 table of n x 3) of a PALETTE COLOR image, None for others."""
    if 'PALETTE' not in str(ds.get('PhotometricInterpretation', '')).upper():
        return None
    from pydicom.pixels import apply_color_lut
    n, first = (int(v) for v in ds.RedPaletteColorLookupTableDescriptor[:2])
    table = apply_color_lut(first + np.arange(n or 65536, dtype=np.int32), ds)
    if table.dtype != np.uint8:
        table = (table >> 8 if table.max() > 255 else table).astype(np.uint8)
    return first, table


def _pixel_source(ds):
    """What it takes to read single frames without going through the header
    again, which takes seconds when that describes thousands of frames."""
    from pydicom.pixels.utils import as_pixel_options
    options = as_pixel_options(ds)
    try:
        palette = _palette(ds)
    except Exception:
        palette = None                  # (shown in grey)
    return {'syntax': str(_transfer_syntax(ds)), 'at': getattr(ds, 'pixels_at', None),
            'options': options, 'palette': palette, 'rescale': _rescale(ds)}


def _rescale(ds):
    slope, intercept = _number(ds.get('RescaleSlope')), _number(ds.get('RescaleIntercept'))
    return 1.0 if slope is None else slope, intercept or 0.0


def _read_frame(path_str, frame, source):
    """One frame as it is stored (in RGB if it is in colour)."""
    if source['at'] is not None:
        from pydicom.pixels import get_decoder
        syntax = pydicom.uid.UID(source['syntax'])
        with open(path_str, 'rb') as f:
            f.seek(source['at'])                  # (in a deflated file there is something else)
            head, order = f.read(12), '<' if syntax.is_little_endian else '>'
            if len(head) == 12 and struct.unpack(order + 'HH', head[:4]) == (0x7FE0, 0x0010):
                options = dict(source['options'], pixel_keyword='PixelData')
                if syntax.is_implicit_VR:
                    f.seek(source['at'] + 8)
                else:
                    options['pixel_vr'] = head[4:6].decode('ascii')
                return get_decoder(syntax).as_array(f, index=frame, **options)[0]
    from pydicom.pixels import pixel_array
    return pixel_array(pydicom.dcmread(path_str, force=True), index=frame)


def _as_shown(arr, options, palette, rescale):
    """Decoded pixels of one image -> what _read_pixel_array returns."""
    if palette is not None:
        first, table = palette
        return table[np.clip(arr.astype(np.int64) - first, 0, len(table) - 1)]
    if arr.ndim == 3:
        if 'PARTIAL' not in str(options.get('photometric_interpretation', '')).upper():
            arr = arr[..., :3]
            if arr.dtype != np.uint8:
                arr = (arr >> max(0, int(options.get('bits_stored') or 8) - 8)).astype(np.uint8)
            return np.ascontiguousarray(arr)
        arr = arr[..., 0]              # a kind of colour that pydicom leaves as it is: how bright it is
    slope, intercept = rescale
    return arr.astype(np.float32) * slope + intercept


def _pixel_args(image):
    """The arguments of _read_pixel_array for a (path, header)."""
    path, ds = image
    if not isinstance(ds, Frame):
        return (str(path),)
    own = _rescale(ds) if 'RescaleSlope' in ds.own else None
    return str(path), ds.frame, ds.source, own


def _read_pixel_array(path_str: str, frame=None, source=None, rescale=None):
    """Decode one image -> float32 (rows, columns) with the rescale applied, or
    uint8 (rows, columns, 3) if it is in colour; None if it cannot be read.

    Of a multi-frame file only the one frame is read and decoded."""
    try:
        if source is None:
            ds = pydicom.dcmread(path_str, force=True)
            source = _pixel_source(ds)
            if frame is None and source['options']['number_of_frames'] < 2:
                arr = ds.pixel_array
            else:
                from pydicom.pixels import pixel_array
                arr = pixel_array(ds, index=frame or 0)
        else:
            arr = _read_frame(path_str, frame, source)
        return _as_shown(arr, source['options'], source['palette'], rescale or source['rescale'])
    except Exception:
        return None


def luminance(arr):
    """A colour image in shades of grey; others as they are."""
    if arr is None or arr.ndim != 3:
        return arr
    return (arr[..., 0] * np.float32(0.299) + arr[..., 1] * np.float32(0.587)
            + arr[..., 2] * np.float32(0.114))


AS_STORED = 127.5, 255.0        # the window (center, width) that leaves 8-bit values as they are


def header_window(ds):
    """(center, width) to begin with according to the header, or None."""
    if is_colour(ds):
        return AS_STORED
    try:
        center, width = ds.WindowCenter, ds.WindowWidth
        if hasattr(center, '__iter__'):
            center, width = center[0], width[0]
        return float(center), float(width)
    except Exception:
        pass
    if str(ds.get('Modality', '')) in ('US', 'IVUS') and _number(ds.get('BitsStored')) == 8:
        return AS_STORED                # made for a screen, as the colour ones are
    return None


def windowed(arr, center, width):
    """Pixels -> what is on the screen: uint8, with or without colours."""
    lo, hi = center - width / 2, center + width / 2
    if arr.ndim == 3:
        if (center, width) == AS_STORED:
            return arr
        table = np.rint((np.clip(np.arange(256), lo, hi) - lo) / (hi - lo) * 255).astype(np.uint8)
        return table[arr]
    return ((np.clip(arr, lo, hi) - lo) / (hi - lo) * 255).astype(np.uint8)


def _thumbnail(path_str: str, *of_frame):
    """Thumbnail source -> (w, h, bytes) or None: three bytes per pixel if the
    image is in colour, else one.  of_frame: see _pixel_args; without it, the
    middle of a multi-frame file is looked up.

    Runs in a worker process, so it stops at raw bytes; the QPixmap is built on
    the GUI thread (hv_library_ui.as_image)."""
    try:
        if not of_frame:
            found = _read_dicom_header(path_str)
            images = images_of(path_str, found[1]) if found else []
            if len(images) > 1:
                path_str, *of_frame = _pixel_args(images[len(images) // 2])
        arr = _read_pixel_array(path_str, *of_frame)
        if arr is None:
            return None
        if arr.ndim == 2:
            # auto W/L (5-95 percentile)
            p5, p95 = np.percentile(arr, [5, 95])
            arr = windowed(arr, (p5 + p95) / 2.0, max(1.0, float(p95 - p5)))
        arr = np.ascontiguousarray(arr)
        return arr.shape[1], arr.shape[0], arr.tobytes()
    except Exception:
        return None


# ─────────────────────────────────────────────────────────────
#  Distances
# ─────────────────────────────────────────────────────────────
def scale_between(ds, p1, p2):
    """(mm per row, mm per column) that hold between two points (row, column)
    of an image, or (None, None) if that is not certain."""
    regions = ds.get('SequenceOfUltrasoundRegions')
    if regions:
        return _ultrasound_scale(regions, p1, p2, _number(ds.get('Rows')), _number(ds.get('Columns')))
    spacing = ds.get('PixelSpacing')
    if spacing is not None and not isinstance(spacing, (str, bytes)) and hasattr(spacing, '__len__') \
            and len(spacing) == 2:
        row, col = map(_number, spacing)
        if row and col and row > 0 and col > 0:
            return row, col
    return None, None


def _ultrasound_scale(regions, p1, p2, rows, columns):
    """An ultrasound image is a screen: the picture, a colour bar, perhaps a
    second picture or a spectrum, each in a region with a scale of its own.
    There is a distance only between two points of one two-dimensional region
    in centimetres.  Where regions overlap, the pixels are those of the regions
    with priority; these have to agree.  Regions that reach out of the image are
    those of a larger one: it was made smaller or cut when it was sent on, and
    nobody changed them."""
    touched = {False: [], True: []}                # by "low priority"
    for r in regions:
        box = [_number(r.get(f'RegionLocation{k}')) for k in ('MinX0', 'MinY0', 'MaxX1', 'MaxY1')]
        if None in box:
            continue
        x0, y0, x1, y1 = box
        if not (rows and columns and x1 <= columns and y1 <= rows):
            return None, None
        inside = [y0 <= row <= y1 + 1 and x0 <= col <= x1 + 1 for row, col in (p1, p2)]
        if not any(inside):
            continue
        scale = None
        if (_number(r.get('RegionSpatialFormat')) == 1                    # 2D, not M-mode or a spectrum
                and _number(r.get('PhysicalUnitsXDirection')) == 3
                and _number(r.get('PhysicalUnitsYDirection')) == 3):      # cm
            dy, dx = _number(r.get('PhysicalDeltaY')), _number(r.get('PhysicalDeltaX'))
            if dy and dx:
                scale = abs(dy) * 10, abs(dx) * 10
        touched[bool(int(_number(r.get('RegionFlags')) or 0) & 1)].append((all(inside), scale))
    for found in (touched[False], touched[True]):
        if found:
            scales = [scale for _both, scale in found]
            if (any(both for both, _scale in found) and None not in scales
                    and np.allclose(scales, scales[0], rtol=1e-3, atol=0)):
                return scales[0]
            break
    return None, None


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
