"""DICOM series as NIfTI-1 volumes (.nii.gz), for analysis programs.

No Qt and no database here: convert_series() runs in the viewer's worker
processes.

A volume is only written when its geometry is certain: slices of one
orientation, evenly spaced along their normal, the same number of images at
every position.  A series, or a part of one, that is not like that is left out
with the reason (LEFT_OUT) rather than written with a wrong spacing.  The
voxels are the stored values; the rescale slope and intercept go into the
header, or are applied (as 32-bit floats) when they differ between slices.

Axes: i along the image rows, j up the image columns, k along the normal, so
that an axial series runs right to left, back to front and feet to head; the
same as dcm2niix, which the results were compared with.
"""

import gzip
import os
import re
import struct
import time
import warnings

import numpy as np
import pydicom
from pydicom.pixels import pixel_array

import hv_collection as hvc

# Why images are left out.
LEFT_OUT = ('unreadable', 'noimage', 'color', 'position', 'localizer', 'mosaic', 'single',
            'incomplete', 'gaps', 'tilt')

_SAME_PLACE = 0.01        # mm along the normal
_GZIP_LEVEL = 4           # a third of the time of 9, a few percent larger
_HEADER = struct.Struct('<i10s18sihcB8h3fhhhh8ffffhBBffffii80s24shh6f12f16s4s')

# What an image shows, where one series holds several kinds of the same slices.
_KINDS = {
    'M': 'mag', 'M_FFE': 'mag', 'M_SE': 'mag', 'M_IR': 'mag', 'MAGNITUDE': 'mag',
    'P': 'phase', 'PHASE': 'phase', 'PHASE MAP': 'phase', 'VELOCITY MAP': 'velocity',
    'R': 'real', 'REAL': 'real', 'I': 'imag', 'IMAGINARY': 'imag',
    'W': 'W', 'WATER': 'W', 'F': 'F', 'FAT': 'F',
    'IP': 'in', 'IN_PHASE': 'in', 'OP': 'opp', 'OPP_PHASE': 'opp', 'OUT_PHASE': 'opp',
    'FF': 'FF', 'FAT_FRACTION': 'FF', 'ADC': 'ADC', 'ADC_MAP': 'ADC', 'FA': 'FA', 'EADC': 'eADC',
    'T1 MAP': 'T1map', 'T2 MAP': 'T2map', 'T2_STAR MAP': 'T2starmap', 'R2_STAR MAP': 'R2starmap',
}


class _No(Exception):
    """These images do not make a volume; args[0] is one of LEFT_OUT."""


class Stopped(Exception):
    """The user stopped the export."""


# ─────────────────────────────────────────────────────────────
#  What the headers say
# ─────────────────────────────────────────────────────────────
class _Image:
    """One slice: a file, or one frame of a multi-frame file."""
    __slots__ = ('path', 'frame', 'shape', 'pos', 'row', 'col', 'spacing', 'thickness', 'slope',
                 'inter', 'pixels', 'number', 'kind', 'echo', 'type', 'b', 'grad', 'times',
                 'acquisition', 'stack', 'at', 'factor')


def _float(value):
    try:
        x = float(value)
        return x if np.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _floats(value, n):
    try:
        x = np.array([float(v) for v in value], dtype=float)
    except (TypeError, ValueError):
        return None
    return x if x.shape == (n,) and np.isfinite(x).all() else None


def _private(ds, group, creator, element, form):
    """Value of a private element that may have come without its type, as a
    list of numbers or None.  form: how such bytes are packed."""
    try:
        value = ds.private_block(group, creator)[element].value
    except (KeyError, ValueError):
        return None
    if isinstance(value, bytes):
        try:
            if form == 's':
                value = value.decode('ascii').strip('\0 ').split('\\')
            else:
                size = struct.calcsize(form)
                value = struct.unpack(f'<{len(value) // size}{form}', value[:len(value) // size * size])
        except (UnicodeDecodeError, struct.error):
            return None
    if isinstance(value, str) or not hasattr(value, '__len__'):
        value = [value]
    numbers = [_float(v) for v in value]
    return numbers if numbers and None not in numbers else None


def _diffusion(ds):
    """-> (b-value or None, gradient direction in patient coordinates or None)"""
    b = _float(ds.get('DiffusionBValue'))
    grad = _floats(ds.get('DiffusionGradientOrientation'), 3)
    if b is None:
        for where in ((0x0019, 'SIEMENS MR HEADER', 0x0C, 's'),
                      (0x2001, 'Philips Imaging DD 001', 0x03, 'f'),
                      (0x0043, 'GEMS_PARM_01', 0x39, 's'),
                      (0x0065, 'Image Private Header', 0x09, 'd')):
            found = _private(ds, *where)
            if found:
                b = found[0]
                if where[0] == 0x0043:
                    b %= 100000             # GE adds 10^9 to some
                break
    if b is None:                           # 'ep_b800t', 'b=800(...)'
        m = re.search(r'(?:^|[*_\s])b\s*=?\s*(\d+)',
                      f"{ds.get('SequenceName', '')} {ds.get('ImageComments', '')}", re.I)
        b = float(m[1]) if m else None
    if grad is None:
        grad = _private(ds, 0x0019, 'SIEMENS MR HEADER', 0x0E, 'd')
        if grad is None:
            parts = [_private(ds, 0x2005, 'Philips MR Imaging DD 001', e, 'f')
                     for e in (0xB0, 0xB1, 0xB2)]
            grad = [p[0] for p in parts] if None not in parts else None
        grad = _floats(grad, 3)
    if grad is not None and not np.any(grad):
        grad = None
    return b, grad


def _philips_factor(ds, slope):
    """What turns the values into those that can be compared between scans, or
    None.  Philips scales every series for display (the rescale slope) and
    keeps the scale of the signal itself in a private element."""
    found = _private(ds, 0x2005, 'Philips MR Imaging DD 001', 0x0E, 'f')
    return 1 / (found[0] * (slope or 1.0)) if found and found[0] else None


def _kind(values, component=''):
    """What an image shows, from the ImageType values after the first two."""
    found = [_KINDS[v] for v in (str(x).strip().upper() for x in values) if v in _KINDS]
    part = _KINDS.get(str(component or '').strip().upper())
    if part and part not in found:
        found.append(part)
    return tuple(dict.fromkeys(k for k in found if k != 'mag'))


def _ge_component(ds):
    """GE says in a private element whether an image is a magnitude or a phase."""
    found = _private(ds, 0x0043, 'GEMS_PARM_01', 0x2F, 'h')
    return {1: 'P', 2: 'R', 3: 'I'}.get(int(found[0]), '') if found else ''


def _place(im, pos, orient, spacing):
    pos, orient, spacing = _floats(pos, 3), _floats(orient, 6), _floats(spacing, 2)
    if pos is None or orient is None or spacing is None or min(spacing) <= 0:
        raise _No('position')
    row, col = orient[:3], orient[3:]
    if not (abs(np.linalg.norm(row) - 1) < 0.01 and abs(np.linalg.norm(col) - 1) < 0.01
            and abs(row @ col) < 0.01):
        raise _No('position')
    row = row / np.linalg.norm(row)
    col = col - (col @ row) * row
    im.pos, im.row, im.col, im.spacing = pos, row, col / np.linalg.norm(col), spacing


def _images_of(path, ds):
    """The slices of one file, from its header.  Raises _No."""
    if not ds.get('Rows') or not ds.get('Columns'):
        if ds.get('SOPClassUID') is None:
            raise _No('unreadable')
        raise _No('noimage')                  # a report, a presentation state, raw data
    if int(ds.get('SamplesPerPixel') or 1) != 1 or 'PALETTE' in str(
            ds.get('PhotometricInterpretation', '')).upper():
        raise _No('color')
    types = [str(v).strip().upper() for v in ds.get('ImageType') or ()]
    if 'LOCALIZER' in types:
        raise _No('localizer')
    if 'MOSAIC' in types or 'VFRAME' in types:          # Siemens, United Imaging
        raise _No('mosaic')
    shape = int(ds.Rows), int(ds.Columns)
    pixels = (int(ds.get('BitsAllocated') or 16), int(ds.get('BitsStored') or 16),
              int(ds.get('PixelRepresentation') or 0))
    number = int(_float(ds.get('InstanceNumber')) or 0)
    per_frame = ds.get('PerFrameFunctionalGroupsSequence')
    if not per_frame:
        if int(_float(ds.get('NumberOfFrames')) or 1) != 1:
            raise _No('position')             # frames without a place of their own
        im = _Image()
        im.path, im.frame, im.shape, im.pixels, im.number = path, None, shape, pixels, (number, 0)
        _place(im, ds.get('ImagePositionPatient'), ds.get('ImageOrientationPatient'),
               ds.get('PixelSpacing'))
        im.thickness = _float(ds.get('SliceThickness'))
        im.slope = _float(ds.get('RescaleSlope'))
        im.inter = _float(ds.get('RescaleIntercept')) or 0.0
        im.factor = _philips_factor(ds, im.slope)
        im.type = tuple(types)
        im.kind = _kind(types[2:], ds.get('ComplexImageComponent') or _ge_component(ds))
        im.echo = _float(ds.get('EchoTime'))
        im.b, im.grad = _diffusion(ds)
        im.acquisition = _float(ds.get('AcquisitionNumber'))
        im.stack = None
        im.times = (_float(ds.get('TemporalPositionIdentifier')), im.acquisition,
                    _float(ds.get('TriggerTime')),
                    str(ds.get('AcquisitionDate', '')) + str(ds.get('AcquisitionTime', '')),
                    str(ds.get('ContentTime', '')))
        return [im]

    out, shared = [], (ds.get('SharedFunctionalGroupsSequence') or [{}])[0]
    for n, own in enumerate(per_frame):
        def macro(name, own=own):
            for groups in (own, shared):
                items = groups.get(name)
                if items:
                    return items[0]
            return {}
        im = _Image()
        im.path, im.frame, im.shape, im.pixels, im.number = path, n, shape, pixels, (number, n)
        measures = macro('PixelMeasuresSequence')
        _place(im, macro('PlanePositionSequence').get('ImagePositionPatient'),
               macro('PlaneOrientationSequence').get('ImageOrientationPatient'),
               measures.get('PixelSpacing'))
        im.thickness = _float(measures.get('SliceThickness'))
        rescale = macro('PixelValueTransformationSequence')
        im.slope = _float(rescale.get('RescaleSlope'))
        im.inter = _float(rescale.get('RescaleIntercept')) or 0.0
        im.factor = None
        try:
            im.factor = _philips_factor(own.private_block(
                0x2005, 'Philips MR Imaging DD 005')[0x0F].value[0], im.slope)
        except (KeyError, IndexError, TypeError, AttributeError):
            pass                              # another manufacturer's
        what = macro('MRImageFrameTypeSequence') or macro('CTImageFrameTypeSequence')
        im.type = tuple(str(v).strip().upper() for v in what.get('FrameType') or types)
        im.kind = _kind(im.type[2:], what.get('ComplexImageComponent'))
        im.echo = _float(macro('MREchoSequence').get('EffectiveEchoTime'))
        diffusion = macro('MRDiffusionSequence')
        im.b = _float(diffusion.get('DiffusionBValue'))
        im.grad = _floats((diffusion.get('DiffusionGradientDirectionSequence') or [{}])[0]
                          .get('DiffusionGradientOrientation'), 3)
        if im.grad is not None and not np.any(im.grad):
            im.grad = None
        if im.b is None and str(diffusion.get('DiffusionDirectionality', '')).upper() == 'NONE':
            im.b = 0.0
        content = macro('FrameContentSequence')
        order = content.get('DimensionIndexValues')
        if order is not None:                 # the order meant, whatever that of the frames is
            im.number = (number, *([order] if isinstance(order, int) else map(int, order)), n)
        im.acquisition = _float(content.get('FrameAcquisitionNumber'))
        im.stack = str(content.get('StackID', '') or '')
        im.times = (_float(content.get('TemporalPositionIndex')), im.acquisition,
                    _float(macro('CardiacSynchronizationSequence').get('NominalCardiacTriggerDelayTime')),
                    str(content.get('FrameAcquisitionDateTime', '')),
                    str(content.get('FrameReferenceDateTime', '')))
        out.append(im)
    return out


# ─────────────────────────────────────────────────────────────
#  Slices into volumes
# ─────────────────────────────────────────────────────────────
def _split(images, key):
    """-> the images by key, in the order in which the keys first come."""
    parts = {}
    for im in images:
        parts.setdefault(key(im), []).append(im)
    return parts


def _same_geometry(images):
    """-> lists of images with one matrix, pixel size and orientation."""
    groups = []
    for im in images:
        for g in groups:
            f = g[0]
            if (im.shape == f.shape and np.allclose(im.spacing, f.spacing, rtol=1e-3, atol=1e-5)
                    and np.allclose(im.row, f.row, atol=2e-3) and np.allclose(im.col, f.col, atol=2e-3)):
                g.append(im)
                break
        else:
            groups.append([im])
    return groups


def _by_place(images):
    """-> [images at one place along the normal], in that order."""
    normal = np.cross(images[0].row, images[0].col)
    for im in images:
        im.at = float(im.pos @ normal)
    places = []
    for im in sorted(images, key=lambda im: (im.at, im.number)):
        if places and im.at - places[-1][0].at <= _SAME_PLACE:
            places[-1].append(im)
        else:
            places.append([im])
    return places


def _step(places):
    """From one slice to the next, as a vector.  Raises _No when that is not
    the same all along, or not along the normal."""
    first, last = places[0][0], places[-1][0]
    normal = np.cross(first.row, first.col)
    if len(places) == 1:
        return normal * (first.thickness or 1.0)
    step = (last.pos - first.pos) / (len(places) - 1)
    size = float(step @ normal)
    far = min(max(0.1, 0.05 * size), 0.3 * size)     # positions are often rounded to 0.1 mm
    pixel = float(min(first.spacing))
    for k, place in enumerate(places):
        for im in place:
            off = im.pos - (first.pos + k * step)
            along = float(off @ normal)
            if abs(along) > far:
                raise _No('gaps')
            if np.linalg.norm(off - along * normal) > max(0.1, 0.5 * pixel):
                raise _No('gaps')
    aside = (last.pos - first.pos) - (last.at - first.at) * normal
    if np.linalg.norm(aside) > max(0.1, 0.5 * pixel):
        raise _No('tilt')
    return normal * size


def _direction(im):
    return None if im.grad is None else tuple(np.round(im.grad, 4))


def _volumes(places):
    """Several images at every place -> [[image per place]], one list per
    volume, in the order in which they were made."""
    n = len(places)
    keys = [lambda im: (im.b, _direction(im))]
    keys += [lambda im, i=i: im.times[i] for i in range(5)]
    keys += [lambda im, i=i: (im.b, _direction(im), im.times[i]) for i in range(5)]
    for key in keys:
        parts = _split((im for place in places for im in place), key)
        if len(parts) == len(places[0]) and all(
                len({im.at for im in v}) == n == len(v) for v in parts.values()):
            volumes = list(parts.values())
            break
    else:
        # Nothing tells them apart but the order they are in.
        volumes = [list(v) for v in zip(*(sorted(p, key=lambda im: im.number) for p in places))]
        if any(len({(im.b, _direction(im)) for im in v}) > 1 for v in volumes):
            raise _No('incomplete')
    for v in volumes:
        v.sort(key=lambda im: im.at)
    return sorted(volumes, key=lambda v: min(im.number for im in v))


def _arrange(images, label=()):
    """-> [(what tells them from the rest, volumes, step)] and [(reason, images)]"""
    places = _by_place(images)
    if len(images) == 1:
        return [], [('single', images)]
    if len(places) < len(images):
        # Several images of the same slices: water and fat, two echoes, ...
        for key, name in ((lambda im: im.kind, lambda k: '-'.join(k)),
                          (lambda im: None if im.echo is None else round(im.echo, 2), None)):
            if any(len(_split(p, key)) > 1 for p in places):
                done, out = [], []
                for i, (value, part) in enumerate(sorted(
                        _split(images, key).items(), key=lambda x: (x[0] is not None, x[0]))
                        if name is None else _split(images, key).items(), 1):
                    word = name(value) if name else f"e{i}"
                    a, b = _arrange(part, label + ((word,) if word else ()))
                    done += a
                    out += b
                return done, out
    try:
        if len({len(p) for p in places}) > 1:
            raise _No('incomplete')
        step = _step(places)
        volumes = _volumes(places) if len(places[0]) > 1 else [[p[0] for p in places]]
        return [(label, volumes, step)], []
    except _No as exc:
        reason = exc.args[0]
    # Two runs in one series, of different parts of the body, say.
    for key in (lambda im: im.stack, lambda im: im.acquisition, lambda im: im.type):
        parts = list(_split(images, key).values())
        if 1 < len(parts) <= len(images) // 2:
            done = [_arrange(part, label) for part in parts]
            if not any(out for _d, out in done):
                return [x for d, _out in done for x in d], []
    return [], [(reason, images)]


# ─────────────────────────────────────────────────────────────
#  The file
# ─────────────────────────────────────────────────────────────
_LPS_TO_RAS = np.array([-1.0, -1.0, 1.0])


def _affine(first, step):
    rows = first.shape[0]
    out = np.zeros((3, 4))
    out[:, 0] = first.row * first.spacing[1]
    out[:, 1] = -first.col * first.spacing[0]
    out[:, 2] = step
    out[:, 3] = first.pos + first.col * first.spacing[0] * (rows - 1)
    return out * _LPS_TO_RAS[:, None]


def _quaternion(affine):
    """-> (b, c, d, qfac) of the rotation in an affine, as NIfTI wants them."""
    r = affine[:, :3] / np.linalg.norm(affine[:, :3], axis=0)
    qfac = 1.0
    if np.linalg.det(r) < 0:
        r[:, 2] *= -1
        qfac = -1.0
    # The largest eigenvector of this matrix is the quaternion, whatever the angle.
    k = np.array([
        [r[0, 0] - r[1, 1] - r[2, 2], 0, 0, 0],
        [r[0, 1] + r[1, 0], r[1, 1] - r[0, 0] - r[2, 2], 0, 0],
        [r[0, 2] + r[2, 0], r[1, 2] + r[2, 1], r[2, 2] - r[0, 0] - r[1, 1], 0],
        [r[2, 1] - r[1, 2], r[0, 2] - r[2, 0], r[1, 0] - r[0, 1], r[0, 0] + r[1, 1] + r[2, 2]]])
    _values, vectors = np.linalg.eigh(k)          # reads the lower triangle
    x, y, z, w = vectors[:, -1]
    return (x, y, z, qfac) if w >= 0 else (-x, -y, -z, qfac)


def _number_type(volumes):
    """-> (NIfTI code, numpy type, slope, intercept).  A slope of None: every
    slice has its own, which is to be applied."""
    images = [im for v in volumes for im in v]
    first = images[0]
    if (any(im.pixels != first.pixels for im in images)
            or any((im.slope, im.inter) != (first.slope, first.inter) for im in images)
            or first.pixels[0] not in (8, 16, 32)):
        return 16, np.dtype('<f4'), None, None
    allocated, stored, signed = first.pixels
    if allocated == 32:
        code, kind = (8, '<i4') if signed else (768, '<u4')
    elif allocated == 16:
        code, kind = (4, '<i2') if signed or stored < 16 else (512, '<u2')
    else:
        code, kind = (256, 'i1') if signed else (2, 'u1')
    return code, np.dtype(kind), first.slope or 1.0, first.inter


def _header(volumes, step, code, kind, slope, inter):
    first = volumes[0][0]
    affine = _affine(first, step)
    b, c, d, qfac = _quaternion(affine)
    rows, cols = first.shape
    n = len(volumes)
    dim = (4 if n > 1 else 3, cols, rows, len(volumes[0]), n, 1, 1, 1)
    size = float(np.linalg.norm(step))
    pixdim = (qfac, first.spacing[1], first.spacing[0], size, 1.0, 1.0, 1.0, 1.0)
    return _HEADER.pack(
        348, b'', b'', 0, 0, b'r', 0, *dim, 0, 0, 0, 0, code, kind.itemsize * 8, 0, *pixdim, 352,
        slope, inter, 0, 0, 2, 0, 0, 0, 0, 0, 0, b'Hwang Viewer', b'', 1, 1,      # 2: mm
        b, c, d, *affine[:, 3], *affine.ravel(), b'', b'n+1\0') + b'\0' * 4


class _Reader:
    """Pixels of one slice after another; keeps the file of the last one."""

    def __init__(self):
        self._path = self._ds = None

    def __call__(self, im):
        if im.path != self._path:
            self._ds = pydicom.dcmread(im.path, force=True)
            self._path = im.path
        data = pixel_array(self._ds, raw=True, **({} if im.frame is None else {'index': im.frame}))
        if data.shape != im.shape:
            raise ValueError("not the size the header says")
        return data


def _write(path, volumes, step, stop, run, tell=lambda: None):
    """Write one file.  Raises OSError for trouble with it, ValueError or
    whatever pydicom has for trouble with the images."""
    code, kind, slope, inter = _number_type(volumes)
    limits = np.iinfo(kind) if kind.kind in 'iu' else None
    read = _Reader()
    tmp = hvc.part_name(os.path.dirname(path), run)
    try:
        with open(tmp, 'wb') as raw, gzip.GzipFile('', 'wb', _GZIP_LEVEL, raw, 0) as f:
            f.write(_header(volumes, step, code, kind, slope if slope is not None else 1.0,
                            inter if slope is not None else 0.0))
            for volume in volumes:
                for im in volume:
                    if stop and os.path.exists(stop):
                        raise Stopped
                    tell()
                    try:
                        data = read(im)
                    except OSError as exc:          # the source's trouble, not the copy's
                        raise ValueError(type(exc).__name__) from None
                    if slope is None:
                        data = data.astype(np.float64) * (im.slope or 1.0) + im.inter
                    elif limits and data.dtype != kind and data.size and (
                            data.min() < limits.min or data.max() > limits.max):
                        raise ValueError("values beyond what the header says")
                    f.write(data[::-1].astype(kind).tobytes())
        hvc.when_free(os.replace, tmp, path)
    finally:
        hvc.remove_quietly(tmp)


def _write_gradients(base, volumes):
    """.bval, and .bvec when every weighted volume has a direction: FSL's
    format, directions relative to the axes of the image."""
    values = [v[0].b for v in volumes]
    if None in values or not any(values):
        return
    with open(base + '.bval', 'w', encoding='ascii', newline='\n') as f:
        f.write(' '.join(f'{b:g}' for b in values) + '\n')
    if any(b and v[0].grad is None for b, v in zip(values, volumes)):
        return
    axes = []
    for b, v in zip(values, volumes):
        im = v[0]
        axes.append([0.0] * 3 if not b else [
            im.grad @ im.row, -(im.grad @ im.col), im.grad @ np.cross(im.row, im.col)])
    with open(base + '.bvec', 'w', encoding='ascii', newline='\n') as f:
        for line in zip(*axes):
            f.write(' '.join(f'{x + 0.0:.6g}' for x in line) + '\n')


# ─────────────────────────────────────────────────────────────
#  One series
# ─────────────────────────────────────────────────────────────
# Column names of the table that goes with the files, and where each is from.
_DESCRIBED = (
    ('modality', 'Modality'), ('series_number', 'SeriesNumber'),
    ('series_description', 'SeriesDescription'))
_TAGS = (
    ('te_ms', 'EchoTime'), ('tr_ms', 'RepetitionTime'), ('ti_ms', 'InversionTime'),
    ('flip_angle', 'FlipAngle'), ('kvp', 'KVP'), ('kernel', 'ConvolutionKernel'),
    ('contrast', 'ContrastBolusAgent'), ('field_t', 'MagneticFieldStrength'),
    ('manufacturer', 'Manufacturer'), ('model', 'ManufacturerModelName'))
COLUMNS = ('file', *(c for c, _k in _DESCRIBED), 'nx', 'ny', 'nz', 'volumes',
           'dx_mm', 'dy_mm', 'dz_mm', 'slice_thickness_mm', 'b_values', *(c for c, _k in _TAGS),
           'philips_factor')


def _plain(value):
    if value is None:
        return ''
    if isinstance(value, (list, tuple, pydicom.multival.MultiValue)):
        return '/'.join(_plain(v) for v in value)
    if isinstance(value, (int, str)):             # '007' is a name
        return str(value).strip()
    x = _float(value)
    return str(value).strip() if x is None else f'{x:g}'


def _describe(ds, name, volumes, step):
    first = volumes[0][0]
    row = {'file': name, 'nx': first.shape[1], 'ny': first.shape[0], 'nz': len(volumes[0]),
           'volumes': len(volumes), 'dx_mm': f'{first.spacing[1]:.6g}',
           'dy_mm': f'{first.spacing[0]:.6g}', 'dz_mm': f'{float(np.linalg.norm(step)):.6g}',
           'slice_thickness_mm': _plain(first.thickness),
           'b_values': '/'.join(f'{b:g}' for b in sorted({
               v[0].b for v in volumes if v[0].b is not None}))}
    row.update((column, _plain(ds.get(key))) for column, key in _DESCRIBED + _TAGS)
    if first.echo is not None:
        row['te_ms'] = f'{first.echo:g}'
    factors = [im.factor for v in volumes for im in v]
    if None not in factors and np.allclose(factors, factors[0], rtol=1e-5, atol=0):
        row['philips_factor'] = f'{factors[0]:.7g}'
    return row


def _teller(job, n_files):
    """A series can take a minute.  -> tell(images=None), to be called for each
    header read and again for each image written: now and then it writes down
    how many of the files that amounts to, for whoever shows the progress."""
    done, whole, last = 0, 2 * n_files, time.monotonic()

    def tell(images=None):
        nonlocal done, whole, last
        if images is not None:                # known when the headers have been read
            whole = n_files + images
            return
        done += 1
        if job.get('pace') and time.monotonic() - last > 0.25:
            last = time.monotonic()
            try:
                with open(f"{job['pace']}{os.getpid()}", 'w') as f:
                    f.write(str(n_files * done // whole))
            except OSError:
                pass
    return tell


def convert_series(job, items):
    """One worker task.  items: series, as (paths, where its files go without
    '.nii.gz').  job: 'stop' (a file that exists once the user wants to stop),
    'run' (hv_collection.RUN of the program),
    'pace' (optional: a path; this process writes to it, with its number at the
    end, how many files of the series under way are done).

    -> ([(rows for the table, [(reason, number of images)]) per series], None
    or (errno, text) of the trouble with the destination that ended it early).
    Of a series that was not finished no file stays.
    Raises nothing: what goes wrong with a series is a reason to leave it out."""
    out = []
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')       # pydicom quotes values in its warnings
        for paths, base in items:
            try:
                out.append(_one_series(paths, base, job))
            except Stopped:
                return out, None
            except OSError as exc:
                return out, (exc.errno, exc.strerror or type(exc).__name__)
            finally:
                if job.get('pace'):
                    hvc.remove_quietly(f"{job['pace']}{os.getpid()}")
    return out, None


def _one_series(paths, base, job):
    images, left, head = [], {}, None
    tell = _teller(job, len(paths))

    def leave(reason, n):
        left[reason] = left.get(reason, 0) + n
    for path in paths:
        if job['stop'] and os.path.exists(job['stop']):
            raise Stopped
        tell()
        try:
            ds = pydicom.dcmread(path, stop_before_pixels=True, force=True)
            images += _images_of(path, ds)
        except _No as exc:
            leave(exc.args[0], 1)
            continue
        except Exception:                     # whatever pydicom has against it
            leave('unreadable', 1)
            continue
        head = ds if head is None else head
    if not images:
        return [], list(left.items())
    tell(len(images))
    silent = str(head.get('Manufacturer', '')).upper().startswith(('TOSHIBA', 'CANON'))
    if silent and any(im.b for im in images):
        for im in images:                     # they do not mention that b is 0
            im.b = im.b or 0.0
    found = []
    for group in _same_geometry(images):
        if any(im.b and im.grad is not None for im in group):
            for im in group:                  # the mean of the directions, in with them
                if im.b and im.grad is None:
                    im.kind += ('trace',)
        done, out = _arrange(group)
        found += done
        for reason, part in out:
            leave(reason, len(part))
    rows, names = [], set()
    folder, stem = os.path.split(base)
    for label, volumes, step in found:
        name = '_'.join((stem, *label))
        n = 2
        while name in names:
            name = '_'.join((stem, *label, str(n)))
            n += 1
        names.add(name)
        try:
            _write(os.path.join(folder, name + '.nii.gz'), volumes, step, job['stop'], job['run'],
                   tell)
            _write_gradients(os.path.join(folder, name), volumes)
        except (OSError, Stopped):
            for name in names:
                for ext in ('.nii.gz', '.bval', '.bvec'):
                    hvc.remove_quietly(os.path.join(folder, name + ext))
            raise
        except Exception:
            leave('unreadable', sum(len(v) for v in volumes))
            continue
        rows.append(_describe(head, name + '.nii.gz', volumes, step))
    return rows, list(left.items())
