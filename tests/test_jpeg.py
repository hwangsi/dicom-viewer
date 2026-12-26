"""Tests for the JPEG decoder of the viewer's own process.

    python -m unittest discover -s tests
"""

import os
import sys
import tempfile
import unittest
import warnings
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from PyQt6.QtCore import QBuffer, QIODevice
    from PyQt6.QtGui import QImage
    import hv_jpeg
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

import hv_dicom as hd                                                    # noqa: E402
from make_dicom import us_frame, write_us                                # noqa: E402
import pydicom                                                           # noqa: E402
from pydicom.data import get_testdata_file                               # noqa: E402
from pydicom.pixels import get_decoder                                   # noqa: E402
from pydicom.uid import JPEGBaseline8Bit, JPEGExtended12Bit              # noqa: E402

RGB_IDS = {1: 82, 2: 71, 3: 66}


def jpeg(rgb, grey=False):
    """As Qt writes it: YCbCr with a JFIF marker."""
    rows, columns = rgb.shape[:2]
    rgb = np.ascontiguousarray(rgb)
    image = QImage(rgb.tobytes(), columns, rows, 3 * columns, QImage.Format.Format_RGB888)
    if grey:
        image = image.convertToFormat(QImage.Format.Format_Grayscale8)
    out = QBuffer()
    out.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(out, 'JPEG', 95)
    return bytes(out.data())


def without_jfif(data):
    assert data[2:4] == b'\xff\xe0'
    return data[:2] + data[4 + int.from_bytes(data[4:6], 'big'):]


def adobe(transform):
    return lambda data: data[:2] + hv_jpeg._ADOBE_RGB[:-1] + bytes([transform]) + without_jfif(data)[2:]


def cut_off(data):
    return data[:len(data) * 2 // 3]


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class Jpeg(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='hvjpeg-', ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        # A window opened by another test may have installed it already.
        self.use_pylibjpeg()
        self.addCleanup(self.use_pylibjpeg)
        self.by_qt = []
        real = hv_jpeg._by_qt

        def watched(src, runner):
            frame = real(src, runner)
            self.by_qt.append(frame is not None)
            return frame
        patch = mock.patch.object(hv_jpeg, '_by_qt', watched)
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def use_pylibjpeg():
        for syntax in (JPEGBaseline8Bit, JPEGExtended12Bit):
            decoder = get_decoder(syntax)
            if 'hv_jpeg' in decoder.available_plugins:
                decoder.remove_plugin('hv_jpeg')
                decoder.add_plugin('pylibjpeg', ('pydicom.pixels.decoders.pylibjpeg', '_decode_frame'))

    def read(self, path, frame=None):
        """-> (by pylibjpeg, as in the viewer, whether that was Qt)"""
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')               # (what pydicom thinks of the header)
            self.use_pylibjpeg()
            old = hd._read_pixel_array(path, frame)
            hv_jpeg.install()
            del self.by_qt[:]
            new = hd._read_pixel_array(path, frame)
        return old, new, all(self.by_qt) and bool(self.by_qt)

    def write(self, change=lambda data: data, colour='YBR_FULL_422', **kwargs):
        path = os.path.join(self.folder, 'a.dcm')
        write_us(path, colour=colour, compress=lambda rgb: change(jpeg(rgb, colour == 'MONOCHROME2')), **kwargs)
        return path

    def test_public_samples(self):
        """All the ways of saying which colours these are."""
        for name, qt in (('SC_rgb_jpeg_dcmtk.dcm', True), ('SC_rgb_dcmtk_+eb+cr.dcm', True),
                         ('SC_rgb_dcmtk_+eb+cy+s2.dcm', True), ('SC_rgb_dcmtk_+eb+cy+np.dcm', True),
                         ('SC_rgb_jpeg_app14_dcmd.dcm', True), ('SC_rgb_jpeg_lossy_gdcm.dcm', True),
                         ('SC_jpeg_no_color_transform.dcm', True), ('SC_jpeg_no_color_transform_2.dcm', True),
                         ('SC_rgb_small_odd_jpeg.dcm', True), ('examples_ybr_color.dcm', True),
                         ('JPGExtended.dcm', False)):                    # 12 bits
            path = get_testdata_file(name, download=False)
            if not path:
                continue
            with self.subTest(name):
                old, new, was_qt = self.read(path)
                self.assertEqual(was_qt, qt)
                self.assertEqual(new.shape, old.shape)
                self.assertLessEqual(np.abs(new.astype(float) - old).max(), 3 if qt else 0)

    def test_what_the_file_says_about_its_colours(self):
        for header, change, qt in (
                ('YBR_FULL_422', lambda d: d, True), ('YBR_FULL_422', without_jfif, True),
                ('YBR_FULL', adobe(1), True), ('RGB', lambda d: d, True),    # (JFIF: the header is wrong)
                ('RGB', without_jfif, True), ('RGB', adobe(0), True),
                ('RGB', adobe(1), False), ('YBR_FULL', adobe(0), False),     # they contradict each other
                ('YBR_PARTIAL_422', lambda d: d, False)):
            with self.subTest(header, change=change):
                old, new, was_qt = self.read(self.write(change, colour=header))
                self.assertEqual(was_qt, qt)
                self.assertLessEqual(np.abs(new.astype(float) - old).max(), 4 if qt else 0)

    def test_the_letters_rgb_for_names(self):
        def named(data):
            data = bytearray(without_jfif(data))
            sof, sos = data.index(b'\xff\xc0'), data.index(b'\xff\xda')
            for k in range(3):
                data[sof + 10 + 3 * k] = data[sos + 5 + 2 * k] = b'RGB'[k]
            return bytes(data)
        old, new, was_qt = self.read(self.write(named))
        self.assertTrue(was_qt)
        self.assertLessEqual(np.abs(new.astype(float) - old).max(), 4)

    def test_all_frames_of_a_clip_at_once(self):
        for change in (lambda d: d, without_jfif):
            path = self.write(change, frames=4)
            hv_jpeg.install()
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                frames = pydicom.dcmread(path).pixel_array
            self.assertEqual(self.by_qt, [True] * 4)
            del self.by_qt[:]
            for k in range(4):
                self.assertLess(np.abs(frames[k].astype(float) - us_frame(k)).mean(), 2, k)

    def test_grey(self):
        old, new, was_qt = self.read(self.write(colour='MONOCHROME2', frames=3), 1)
        self.assertTrue(was_qt)
        self.assertEqual((new.dtype, new.shape), (np.float32, old.shape))
        self.assertLessEqual(np.abs(new - old).max(), 1)

    def test_rows_of_every_length(self):
        for columns in (160, 161, 162, 163):                             # (Qt fills them up to 4 bytes)
            for colour in ('YBR_FULL_422', 'MONOCHROME2'):
                if columns % 2 and colour != 'MONOCHROME2':
                    colour = 'YBR_FULL'
                old, new, was_qt = self.read(self.write(colour=colour, columns=columns))
                self.assertTrue(was_qt)
                self.assertLessEqual(np.abs(new.astype(float) - old).mean(), 1, columns)

    def test_cut_off_or_of_another_size_is_left_to_pylibjpeg(self):
        old, new, was_qt = self.read(self.write(cut_off))
        self.assertFalse(was_qt)
        np.testing.assert_array_equal(new, old)
        path = self.write()
        ds = pydicom.dcmread(path)
        ds.Rows = 100
        ds.save_as(path)
        old, new, was_qt = self.read(path)
        self.assertFalse(was_qt)

        self.assertIsNone(hv_jpeg._look_at(jpeg(us_frame(0)).replace(b'\xff\xc0\x00\x11\x08', b'\xff\xc1\x00\x11\x0c')))
        self.assertIsNotNone(hv_jpeg._look_at(jpeg(us_frame(0))))

    def test_installing_it_twice(self):
        hv_jpeg.install()
        hv_jpeg.install()
        for syntax in (JPEGBaseline8Bit, JPEGExtended12Bit):
            self.assertEqual(get_decoder(syntax).available_plugins, ('hv_jpeg',))


if __name__ == '__main__':
    unittest.main()
