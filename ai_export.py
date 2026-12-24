"""Slice selection, frame mapping and de-identified PNG export (no Qt).

Only pixels leave this module: PNGs are built from the decoded array and carry
no metadata.  Patient tags, UIDs and paths stay in FrameRef on this computer.
"""
import re
import struct
import uuid
import zlib
from dataclasses import dataclass, field

import numpy as np

MAX_IMAGES = 100
SERIES_ID = "S01"      # the only series label a provider ever sees


class ExportError(Exception):
    """code: message key translated by the panel; info: format arguments."""

    def __init__(self, code, **info):
        super().__init__(f"{code} {info}" if info else code)
        self.code, self.info = code, info


@dataclass
class FrameRef:
    number: int            # 1-based position in the transmitted stack
    viewer_index: int      # 0-based position in the viewer's series
    slice_key: str         # same value as DicomPanel._slice_key()
    path: object
    sop_uid: str
    position: float = None  # mm along the slice normal


@dataclass
class Selection:
    frames: list
    series_uid: str
    width: int
    height: int
    pixel_spacing: tuple = None    # (row mm, column mm)
    slice_spacing: float = None    # mm, only when uniform
    warnings: list = field(default_factory=list)   # [(code, info), ...]


@dataclass
class AnalysisRequest:
    selection: Selection
    images: list                   # PNG bytes, in frame order
    window: tuple                  # (level, width), or MEDGEMMA_RGB
    purpose: str = ""
    model: str = ""                # id the API wants
    model_name: str = ""           # readable name when the id is not (LM Studio)
    language: str = "Korean"
    request_id: str = field(default_factory=lambda: "req-" + uuid.uuid4().hex[:12])
    series_id: str = SERIES_ID


def _geometry(ds):
    """(unit normal, position along it) or (None, None)."""
    try:
        iop = np.array([float(v) for v in ds.ImageOrientationPatient])
        ipp = np.array([float(v) for v in ds.ImagePositionPatient])
        n = np.cross(iop[:3], iop[3:])
        length = np.linalg.norm(n)
        if iop.size != 6 or ipp.size != 3 or not length > 0:
            return None, None
        n = n / length
        return n, float(np.dot(ipp, n))
    except Exception:
        return None, None


def build_selection(pairs, indices):
    """Validate the chosen slices and order them in space.

    pairs: DicomPanel.series, [(path, header), ...]; indices: viewer indices."""
    indices = sorted({i for i in indices if 0 <= i < len(pairs)})
    if not indices:
        raise ExportError("no_images")
    if len(indices) > MAX_IMAGES:
        raise ExportError("too_many", n=len(indices), max=MAX_IMAGES)

    normals, positions = [], []
    first = pairs[indices[0]][1]
    size = (int(getattr(first, "Rows", 0) or 0), int(getattr(first, "Columns", 0) or 0))
    if min(size) <= 0:
        raise ExportError("no_pixels", n=indices[0] + 1)
    for i in indices:
        ds = pairs[i][1]
        if str(getattr(ds, "Modality", "")).upper() != "CT":
            raise ExportError("not_ct", modality=str(getattr(ds, "Modality", "?")))
        if int(getattr(ds, "NumberOfFrames", 1) or 1) > 1:
            raise ExportError("multiframe")
        if int(getattr(ds, "SamplesPerPixel", 1) or 1) != 1:
            raise ExportError("color")
        if (int(getattr(ds, "Rows", 0) or 0), int(getattr(ds, "Columns", 0) or 0)) != size:
            raise ExportError("mixed_size")
        if str(getattr(ds, "BurnedInAnnotation", "")).upper() == "YES":
            raise ExportError("burned_in", n=i + 1)
        n, p = _geometry(ds)
        normals.append(n)
        positions.append(p)

    warnings = []
    known = [n for n in normals if n is not None]
    if known:
        if any(float(np.dot(known[0], n)) < 0.999 for n in known):
            raise ExportError("mixed_orientation")
        if abs(known[0][2]) < 0.8:          # allows about 35 degrees of tilt
            raise ExportError("not_axial")

    spacing = None
    if len(known) == len(indices):
        order = sorted(range(len(indices)), key=lambda k: (positions[k], indices[k]))
        gaps = np.diff([positions[k] for k in order])
        if len(gaps):
            typical = float(np.median(gaps))
            if (gaps < 0.01).any():
                warnings.append(("dup_position", {"n": int((gaps < 0.01).sum())}))
            if (abs(gaps - typical) > max(0.05, abs(typical) * 0.1)).any():
                warnings.append(("uneven_spacing",
                                 {"min": float(gaps.min()), "max": float(gaps.max())}))
            elif typical > 0.01:
                spacing = typical
    else:
        order = list(range(len(indices)))
        warnings.append(("no_geometry", {}))
    if len(indices) < len(pairs):
        warnings.append(("partial", {"n": len(indices), "total": len(pairs)}))

    frames = [FrameRef(num, indices[k], str(pairs[indices[k]][0]), pairs[indices[k]][0],
                       str(getattr(pairs[indices[k]][1], "SOPInstanceUID", "")),
                       positions[k])
              for num, k in enumerate(order, 1)]
    try:
        ps = tuple(float(v) for v in first.PixelSpacing)[:2]
    except Exception:
        ps = None
    return Selection(frames, str(getattr(first, "SeriesInstanceUID", "")),
                     size[1], size[0], ps, spacing, warnings)


def selection_is_current(selection, series_list):
    """True while every selected file is still the same image in the open study.

    Paths alone are not enough: D:\\ is reused by the next CD."""
    for _label, pairs in series_list:
        if not pairs or str(getattr(pairs[0][1], "SeriesInstanceUID", "")) != selection.series_uid:
            continue
        uids = {str(p): str(getattr(ds, "SOPInstanceUID", "")) for p, ds in pairs}
        return all(uids.get(f.slice_key) == f.sop_uid for f in selection.frames)
    return False


def _chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data)))


def encode_png(pixels):
    """uint8 array (h, w) or (h, w, 3) -> PNG bytes with IHDR, IDAT, IEND only."""
    h, w = pixels.shape[:2]
    data = pixels.reshape(h, -1)
    rows = np.zeros((h, data.shape[1] + 1), np.uint8)   # column 0 is filter type 0
    rows[:, 1:] = data
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8,
                                          0 if pixels.ndim == 2 else 2, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(rows.tobytes(), 6))
            + _chunk(b"IEND", b""))


def apply_window(arr, level, width):
    """Same mapping as DicomPanel._apply_wl()."""
    width = max(1.0, float(width))
    lo = level - width / 2
    return ((np.clip(arr, lo, lo + width) - lo) / width * 255).astype(np.uint8)


# (level, width) per colour channel, as Google's CT example for MedGemma encodes
# slices: R -1024..1024 HU, G -135..215 HU, B 0..80 HU.
MEDGEMMA_RGB = ((0, 2048), (40, 350), (40, 80))


def is_rgb(window):
    return isinstance(window[0], tuple)


def render(arr, window):
    if is_rgb(window):
        return np.stack([apply_window(arr, *w) for w in window], axis=-1)
    return apply_window(arr, *window)


def export_images(selection, window, read_pixels, cancelled=lambda: False, progress=None):
    """Decode, window and encode every frame.  Returns None when cancelled."""
    images = []
    for f in selection.frames:
        if cancelled():
            return None
        arr = read_pixels(str(f.path))
        if arr is None or arr.shape != (selection.height, selection.width):
            raise ExportError("no_pixels", n=f.viewer_index + 1)
        images.append(encode_png(render(arr, window)))
        if progress:
            progress(f.number, len(selection.frames))
    return images


_ID_TAGS = ("PatientName", "PatientID", "OtherPatientIDs", "PatientBirthDate",
            "AccessionNumber", "StudyID", "ReferringPhysicianName",
            "PerformingPhysicianName", "OperatorsName", "InstitutionName")


def find_identifiers(text, ds):
    """Parts of free text that match this study's identifying tags, or that look
    like a resident number, a full date or another long number."""
    hits = set()
    low = text.lower()
    for tag in _ID_TAGS:
        value = str(getattr(ds, tag, "") or "")
        for part in {value, *re.split(r"[\^=,\s]+", value)}:
            part = part.strip().lower()
            if not part:
                continue
            if part.isascii():
                if len(part) >= 3 and re.search(
                        rf"(?<![a-z0-9]){re.escape(part)}(?![a-z0-9])", low):
                    hits.add(part)
            elif len(part) >= 2 and part in low:
                hits.add(part)
    hits.update(re.findall(r"\d{6}\s*-\s*\d{7}|\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{7,}", text))
    return sorted(hits)
