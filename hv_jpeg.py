"""JPEG frames decoded by Qt.

pylibjpeg, which knows every kind of JPEG that DICOM allows, takes a tenth of a
second for a large ultrasound frame on a laptop, and nothing else in the
program gets a turn meanwhile.  Qt brings a decoder that is ten times as fast
and lets go of the interpreter.  It does ordinary 8-bit JPEG only, and it
decides about the colours by itself, so it gets the frames where it can only
decide as pydicom does; the others go to pylibjpeg as before.

Only the viewer's own process uses this (see dicom_viewer): the workers do not
load Qt.
"""

import struct

import numpy as np
from pydicom.pixels.decoders import pylibjpeg
from pydicom.pixels.decoders.pylibjpeg import DECODER_DEPENDENCIES, is_available  # noqa: F401 (pydicom asks)
from pydicom.uid import JPEGBaseline8Bit, JPEGExtended12Bit

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
from PyQt6.QtGui import QImage, QImageReader

_ADOBE_RGB = b'\xff\xee\x00\x0eAdobe\x00\x64\x00\x00\x00\x00\x00'       # APP14, transform 0: no YCbCr


def install():
    """From now on pydicom uses decode_frame() for lossy JPEG in this process."""
    from pydicom.pixels import get_decoder
    for syntax in (JPEGBaseline8Bit, JPEGExtended12Bit):
        decoder = get_decoder(syntax)
        if 'pylibjpeg' in decoder.available_plugins:
            decoder.remove_plugin('pylibjpeg')
            decoder.add_plugin('hv_jpeg', (__name__, 'decode_frame'))


def decode_frame(src, runner):
    """A decoding function as pydicom wants them."""
    try:
        frame = _by_qt(bytes(src), runner)
    except Exception:
        frame = None
    return pylibjpeg._decode_frame(src, runner) if frame is None else frame


def _by_qt(src, runner):
    """The decoded frame, or None if it is one for pylibjpeg."""
    found = _look_at(src)
    if found is None or (runner.rows, runner.columns, runner.samples_per_pixel) != found[:3]:
        return None
    rows, columns, samples, is_ycc, says_so = found
    if samples == 3:
        # pydicom has set right what the header says by what the JPEG says.  (In
        # the second frame it is what we have written there after the first.)
        kind = runner.photometric_interpretation
        turned = getattr(runner, 'hv_turned', False)
        if not runner.get_option('as_rgb', False) or not (kind == 'RGB' or kind.startswith('YBR_FULL')):
            return None
        if is_ycc != (turned or kind != 'RGB'):
            if says_so or not is_ycc:
                return None                       # header and JPEG contradict each other
            src = src[:2] + _ADOBE_RGB + src[2:]  # Qt would have to guess, and guess wrong
    elif not runner.photometric_interpretation.startswith('MONOCHROME'):
        return None

    data = QByteArray(src)
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    image = QImageReader(buffer, b'jpeg').read()
    if image.isNull() or (image.height(), image.width()) != (rows, columns):
        return None
    image = image.convertToFormat(QImage.Format.Format_RGB888 if samples == 3 else QImage.Format.Format_Grayscale8)
    bits = image.constBits()
    bits.setsize(image.sizeInBytes())
    pixels = np.frombuffer(bits, np.uint8).reshape(rows, image.bytesPerLine())[:, :columns * samples].tobytes()
    if samples == 3 and kind != 'RGB':
        runner.set_option('photometric_interpretation', 'RGB')
        runner.hv_turned = True
    return pixels


def _look_at(src):
    """(rows, columns, samples, whether libjpeg will take it for YCbCr, whether
    the file says which it is) of a complete ordinary 8-bit JPEG, else None."""
    if src[:2] != b'\xff\xd8' or not src[-64:].rstrip(b'\0').endswith(b'\xff\xd9'):
        return None                               # cut off: Qt would fill up the rest in grey
    at, jfif, adobe = 2, False, None
    while True:
        if src[at] != 0xFF:
            return None
        marker = src[at + 1]
        if marker == 0xFF:                        # (padding)
            at += 1
            continue
        length, = struct.unpack('>H', src[at + 2:at + 4])
        body = src[at + 4:at + 2 + length]
        if marker == 0xE0 and body.startswith(b'JFIF\0'):
            jfif = True
        elif marker == 0xEE and body.startswith(b'Adobe') and len(body) >= 12:
            adobe = body[11]
        elif marker in (0xC0, 0xC1, 0xC2):
            precision, rows, columns, samples = struct.unpack('>BHHB', body[:6])
            if precision != 8 or samples not in (1, 3):
                return None
            return rows, columns, samples, jfif or adobe != 0, jfif or adobe is not None
        elif 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC) or marker in (0xD9, 0xDA):
            return None
        at += 2 + length
