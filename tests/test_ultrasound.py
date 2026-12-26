"""Tests for reading colour and multi-frame images and for ultrasound distances
(hv_dicom, no Qt).

    python -m unittest discover -s tests
"""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
import pydicom
from pydicom.data import get_testdata_file
from pydicom.dataset import Dataset
from pydicom.sequence import Sequence
from pydicom.uid import (
    DeflatedExplicitVRLittleEndian, ExplicitVRBigEndian, ImplicitVRLittleEndian, JPEG2000Lossless, RLELossless,
)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hv_dicom as hd                                                    # noqa: E402
from make_dicom import QUARTERS, region, us_frame, write_file, write_us  # noqa: E402


def quarters(img):
    h, w = img.shape[:2]
    at = {'top left': (h // 8, w // 8), 'top right': (h // 8, w * 7 // 8),
          'bottom left': (h * 7 // 8, w // 8), 'bottom right': (h * 7 // 8, w * 7 // 8)}
    return {name: tuple(int(v) for v in img[y, x]) for name, (y, x) in at.items()}


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvus-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def path(self, name='a.dcm'):
        return os.path.join(self.tmp, name)

    def images(self, path):
        return hd.images_of(*hd._read_dicom_header(path))

    def read(self, image):
        return hd._read_pixel_array(*hd._pixel_args(image))


class Colours(Files):
    KINDS = [
        ('RGB', dict()),
        ('RGB', dict(planar=1)),
        ('RGB', dict(compress=RLELossless)),
        ('RGB', dict(compress=JPEG2000Lossless)),
        ('YBR_FULL', dict()),
        ('YBR_FULL', dict(planar=1)),
        ('YBR_FULL', dict(compress=RLELossless)),
        ('YBR_FULL_422', dict()),
        ('PALETTE COLOR', dict()),
        ('PALETTE COLOR', dict(compress=RLELossless)),
    ]

    def assertColours(self, img, tolerance):
        self.assertEqual((img.dtype, img.shape[2]), (np.uint8, 3))
        for name, got in quarters(img).items():
            for a, b in zip(got, QUARTERS[name]):
                self.assertLessEqual(abs(a - b), tolerance, (name, got, QUARTERS[name]))

    def test_every_colour_space_is_shown_in_its_colours(self):
        for i, (kind, how) in enumerate(self.KINDS):
            for frames in (1, 3):
                with self.subTest(kind=kind, frames=frames, **{k: str(v) for k, v in how.items()}):
                    path = self.path(f'{i}-{frames}.dcm')
                    write_us(path, colour=kind, frames=frames, **how)
                    images = self.images(path)
                    self.assertEqual(len(images), frames)
                    self.assertTrue(hd.is_colour(images[-1][1]))
                    img = self.read(images[-1])
                    self.assertColours(img, 0 if kind in ('RGB', 'PALETTE COLOR') else 2)
                    # not only the right colours: the right frame, not turned or mirrored
                    self.assertLessEqual(np.abs(img[60, :80].astype(int) - us_frame(frames - 1)[60, :80])
                                         [2 * frames:].max(), 2)

    def test_other_ways_of_storing_the_same(self):
        for syntax in (ImplicitVRLittleEndian, ExplicitVRBigEndian):
            path = self.path()
            write_us(path, frames=3)
            ds = pydicom.dcmread(path)
            ds.file_meta.TransferSyntaxUID = syntax
            if syntax.is_implicit_VR:
                ds['PixelData'].VR = 'OW'
            pydicom.dcmwrite(path, ds, implicit_vr=syntax.is_implicit_VR,
                             little_endian=syntax.is_little_endian)
            for k, image in enumerate(self.images(path)):
                np.testing.assert_array_equal(self.read(image), us_frame(k))

    def test_a_palette_of_16_bits_that_begins_later(self):
        path = self.path()
        write_us(path, colour='PALETTE COLOR')
        ds = pydicom.dcmread(path)
        img = ds.pixel_array + 7                      # the first entry belongs to the value 7
        img[0, 0] = 0                                 # below: the first one; above: the last one
        ds.PixelData = img.tobytes()
        for name in ('Red', 'Green', 'Blue'):
            ds[f'{name}PaletteColorLookupTableDescriptor'].value = [5, 7, 16]
            entry = ds[f'{name}PaletteColorLookupTableData']
            entry.value = entry.value[:10]
        ds.save_as(path)
        got = self.read(self.images(path)[0])
        self.assertColours(got, 0)
        self.assertEqual(tuple(got[0, 0]), QUARTERS['top left'])

    def test_colours_of_16_bits(self):
        path = self.path()
        write_us(path)
        ds = pydicom.dcmread(path)
        ds.PixelData = (us_frame(0).astype(np.uint16) << 4).tobytes()
        ds['PixelData'].VR = 'OW'
        ds.BitsAllocated, ds.BitsStored, ds.HighBit = 16, 12, 11
        ds.save_as(path)
        self.assertColours(self.read(self.images(path)[0]), 0)

    def test_a_kind_of_colour_nobody_converts_is_shown_in_grey(self):
        path = self.path()
        write_us(path, colour='YBR_FULL')
        ds = pydicom.dcmread(path)
        ds.PhotometricInterpretation = 'YBR_PARTIAL_420'
        ds.save_as(path)
        got = self.read(self.images(path)[0])
        self.assertTrue(got is None or got.ndim == 2)

    def test_brightness_of_a_colour(self):
        img = np.array([[[255, 255, 255], [0, 0, 0], [200, 100, 50]]], np.uint8)
        np.testing.assert_allclose(hd.luminance(img)[0], [255, 0, 124.2], atol=0.05)
        grey = np.zeros((2, 2), np.float32)
        self.assertIs(hd.luminance(grey), grey)

    def test_window(self):
        img = us_frame(0)
        self.assertIs(hd.windowed(img, *hd.AS_STORED), img)
        harder = hd.windowed(img, 127.5, 127.5)
        self.assertEqual(harder.shape, img.shape)
        self.assertEqual(quarters(harder)['top left'], (255, 0, 0))
        self.assertEqual(quarters(harder)['bottom right'], (128, 128, 128))

    def test_the_window_to_begin_with(self):
        path = self.path()
        for tags, expected in (({}, hd.AS_STORED),
                               ({'WindowCenter': 60, 'WindowWidth': 100}, (60.0, 100.0))):
            write_us(path, colour='MONOCHROME2', tags=tags)
            self.assertEqual(hd.header_window(self.images(path)[0][1]), expected)
            write_us(path, colour='RGB', tags=tags)              # a window is not for colours
            self.assertEqual(hd.header_window(self.images(path)[0][1]), hd.AS_STORED)
        write_file(path, study_uid='1.2', series_uid='1.3')
        self.assertIsNone(hd.header_window(self.images(path)[0][1]))    # from the pixels, as before


class Frames(Files):
    def test_every_frame_is_read_on_its_own(self):
        for compress in (None, RLELossless):
            path = self.path()
            write_us(path, frames=12, compress=compress)
            images = self.images(path)
            self.assertEqual([ds.frame for _p, ds in images], list(range(12)))
            self.assertTrue(all(ds.frames == 12 and ds.clip for _p, ds in images))
            for k in (0, 5, 11, 3):
                np.testing.assert_array_equal(self.read(images[k]), us_frame(k))

    def test_reading_a_frame_does_not_read_the_file(self):
        path = self.path()
        write_us(path, frames=40, rows=200, columns=300)
        image = self.images(path)[30]
        real, read = open, []

        class Counting:
            def __init__(self, f):
                self.f = f

            def read(self, n=-1):
                data = self.f.read(n)
                read.append(len(data))
                return data

            def __getattr__(self, name):
                return getattr(self.f, name)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.f.close()
        with mock.patch('builtins.open', lambda *a, **k: Counting(real(*a, **k))):
            got = self.read(image)
        np.testing.assert_array_equal(got, us_frame(30, 200, 300))
        self.assertLess(sum(read), 2 * 200 * 300 * 3)

    def test_a_file_with_one_image_stays_as_it_was(self):
        path = self.path()
        write_file(path, study_uid='1.2', series_uid='1.3')
        header = hd._read_dicom_header(path)
        (p, ds), = hd.images_of(*header)
        self.assertIs(ds, header[1])
        self.assertEqual(hd._pixel_args((p, ds)), (path,))
        self.assertEqual(hd.image_key((p, ds)), path)
        got = self.read((p, ds))
        full = pydicom.dcmread(path)
        np.testing.assert_array_equal(got, full.pixel_array.astype(np.float32) - 1024)

    def test_what_cannot_be_opened(self):
        path = self.path()
        write_us(path, frames=5)
        ds = pydicom.dcmread(path)
        ds.file_meta.TransferSyntaxUID = '1.2.840.10008.1.2.4.102'       # H.264
        (_p, header), = hd.images_of(path, ds)
        self.assertTrue(hd.is_video(header))
        self.assertFalse(hd.is_clip(header))
        self.assertFalse(hd.is_video(pydicom.dcmread(path)))
        # a file that ends too early, and one that is gone
        images = self.images(path)
        with open(path, 'r+b') as f:
            f.truncate(os.path.getsize(path) - 2 * 120 * 160 * 3)
        np.testing.assert_array_equal(self.read(images[2]), us_frame(2))
        self.assertIsNone(self.read(images[4]))
        os.remove(path)
        self.assertIsNone(self.read(images[0]))

    def test_transfer_syntaxes_that_need_care(self):
        path = self.path()
        write_us(path, frames=3)
        ds = pydicom.dcmread(path)
        ds.file_meta.TransferSyntaxUID = DeflatedExplicitVRLittleEndian      # no position to go to
        ds.save_as(path)
        for k, image in enumerate(self.images(path)):
            np.testing.assert_array_equal(self.read(image), us_frame(k))
        write_us(path, frames=3)
        with open(path, 'rb') as f:
            data = f.read()
        known, unknown = b'1.2.840.10008.1.2.1\0', b'1.2.840.113619.5.20\0'
        self.assertEqual(data.count(known), 1)
        with open(path, 'wb') as f:
            f.write(data.replace(known, unknown))                            # some manufacturer's own
        images = self.images(path)                                           # listed, if not shown
        self.assertEqual(len(images), 3)
        self.assertFalse(hd.is_video(images[0][1]))
        self.assertIsNone(self.read(images[1]))

    def test_a_header_that_makes_no_sense(self):
        path = self.path()
        write_us(path, frames=2)
        header = hd._read_dicom_header(path)[1]
        with mock.patch.object(hd, '_values_of_frame', side_effect=ValueError):
            self.assertEqual(hd.images_of(path, header), [(path, header)])

    def test_an_image_counts_once_and_a_frame_has_its_own_name(self):
        paths = [self.path(n) for n in ('a.dcm', 'b.dcm', 'c.dcm')]
        write_us(paths[0])
        write_us(paths[1], frames=4)
        write_us(paths[2])
        images = [i for p in paths for i in self.images(p)]
        self.assertEqual(hd.image_starts(images), [0, 1, 5])
        self.assertEqual(len({hd.image_key(i) for i in images}), 6)

    def test_rate(self):
        def rate(**tags):
            ds = Dataset()
            for name, value in tags.items():
                setattr(ds, name, value)
            return hd.frame_rate(ds)
        self.assertIsNone(rate())
        self.assertEqual(rate(FrameTime='40'), 25)
        self.assertEqual(rate(CineRate='30', FrameTime='40'), 30)
        self.assertEqual(rate(RecommendedDisplayFrameRate='12', CineRate='30'), 12)
        self.assertEqual(rate(FrameTimeVector=['0', '20', '20', '20']), 50)
        self.assertEqual(rate(CineRate='0', FrameTime='50'), 20)
        self.assertIsNone(rate(FrameTime='0'))

    def test_enhanced_files_have_a_header_per_frame(self):
        path = self.path()
        write_file(path, study_uid='1.2', series_uid='1.3', modality='MR')
        ds = pydicom.dcmread(path)
        one = ds.pixel_array
        for name in ('ImagePositionPatient', 'ImageOrientationPatient', 'PixelSpacing', 'SliceThickness',
                     'RescaleSlope', 'RescaleIntercept'):
            delattr(ds, name)

        def item(**values):
            out = Dataset()
            for name, value in values.items():
                setattr(out, name, value)
            return out
        ds.SharedFunctionalGroupsSequence = Sequence([item(
            PixelMeasuresSequence=Sequence([item(PixelSpacing=[0.5, 0.7], SliceThickness=4)]),
            PlaneOrientationSequence=Sequence([item(ImageOrientationPatient=[1, 0, 0, 0, 1, 0])]),
            FrameVOILUTSequence=Sequence([item(WindowCenter=1, WindowWidth=1)]))])     # each has its own
        per_frame = []
        for z, b, slope in ((0, 0, 1), (0, 800, 2), (5, 0, 3), (5, 800, 4)):
            per_frame.append(item(
                PlanePositionSequence=Sequence([item(ImagePositionPatient=[0, 0, z])]),
                MRDiffusionSequence=Sequence([item(DiffusionBValue=float(b)) if b else
                                              item(DiffusionDirectionality='NONE')]),
                PixelValueTransformationSequence=Sequence([item(RescaleSlope=slope, RescaleIntercept=-5)]),
                FrameVOILUTSequence=Sequence([item(WindowCenter=100 + z, WindowWidth=50)])))
        ds.PerFrameFunctionalGroupsSequence = Sequence(per_frame)
        ds.NumberOfFrames = 4
        ds.PixelData = b''.join((one + k).astype(np.uint16).tobytes() for k in range(4))
        ds.save_as(path)
        images = self.images(path)
        self.assertEqual([(f.ImagePositionPatient[2], f.DiffusionBValue) for _p, f in images],
                         [(0, 0), (0, 800), (5, 0), (5, 800)])
        self.assertFalse(any(hd.is_clip(f) for _p, f in images))         # slices, not time
        self.assertEqual(hd.image_starts(images), [0, 1, 2, 3])
        f = images[3][1]
        self.assertEqual((list(f.PixelSpacing), f.SliceThickness, f.get('WindowCenter')), ([0.5, 0.7], 4, 105))
        self.assertIn('PixelSpacing', f)
        self.assertEqual((f.PatientID, hd._tag(f, 'PatientID'), hd._tag(f, 'SliceThickness')),
                         ('T0001', 'T0001', '4.0'))
        self.assertFalse(hasattr(f, 'EchoTime'))
        self.assertEqual(hd.header_window(f), (105.0, 50.0))
        for k, image in enumerate(images):
            np.testing.assert_array_equal(self.read(image), (one + k).astype(np.float32) * (k + 1) - 5)

    def test_one_place_over_time_is_a_clip(self):
        path = self.path()
        write_us(path, colour='MONOCHROME2', frames=3, tags={'FrameTime': '100'})
        self.assertEqual([(f.clip, f.rate) for _p, f in self.images(path)], [(True, 10.0)] * 3)


class Thumbnails(Files):
    def test_colour_and_the_middle_frame(self):
        path = self.path()
        write_us(path, frames=9)
        for args in ((path,), hd._pixel_args(self.images(path)[4])):
            w, h, data = hd._thumbnail(*args)
            self.assertEqual((w, h, len(data)), (160, 120, 160 * 120 * 3))
            np.testing.assert_array_equal(np.frombuffer(data, np.uint8).reshape(h, w, 3), us_frame(4))

    def test_grey_as_before(self):
        path = self.path()
        write_file(path, study_uid='1.2', series_uid='1.3')
        w, h, data = hd._thumbnail(path)
        arr = pydicom.dcmread(path).pixel_array.astype(np.float32) - 1024
        p5, p95 = np.percentile(arr, [5, 95])
        expected = ((np.clip(arr, p5, p95) - p5) / (p95 - p5) * 255).astype(np.uint8)
        got = np.frombuffer(data, np.uint8).reshape(h, w)
        self.assertLessEqual(np.abs(got.astype(int) - expected).max(), 1)

    def test_no_picture(self):
        self.assertIsNone(hd._thumbnail(self.path('missing.dcm')))


class Distances(unittest.TestCase):
    """The regions are those of a screen with a B-mode image on the left (0.05
    cm per pixel), an M-mode strip on the right and a colour bar."""

    def scale(self, p1, p2, *regions, **tags):
        ds = Dataset()
        ds.Rows, ds.Columns = 450, 900
        if regions:
            ds.SequenceOfUltrasoundRegions = Sequence(regions)
        for name, value in tags.items():
            setattr(ds, name, value)
        return hd.scale_between(ds, p1, p2)

    NONE = (None, None)
    B_MODE = staticmethod(lambda **k: region(100, 50, 499, 449, 0.05, 0.04, **k))

    def test_inside_one_region(self):
        row, col = self.scale((60, 110), (400, 480), self.B_MODE())
        self.assertAlmostEqual(row, 0.4)
        self.assertAlmostEqual(col, 0.5)

    def test_the_sign_of_the_scale_does_not_matter(self):
        self.assertEqual(self.scale((60, 110), (400, 480), region(100, 50, 499, 449, 0.05, -0.04)),
                         self.scale((60, 110), (400, 480), self.B_MODE()))

    def test_the_edge_belongs_to_the_region(self):
        for point in ((50, 100), (450, 500), (449.9, 499.9)):
            self.assertNotEqual(self.scale((60, 110), point, self.B_MODE()), self.NONE)
        for point in ((49, 110), (60, 99), (451, 110), (60, 501)):
            self.assertEqual(self.scale((60, 110), point, self.B_MODE()), self.NONE, point)

    def test_outside_or_across(self):
        second = region(500, 50, 899, 449, 0.05, 0.04)           # a second picture beside it
        self.assertEqual(self.scale((10, 10), (20, 20), self.B_MODE()), self.NONE)
        self.assertEqual(self.scale((60, 110), (60, 700), self.B_MODE(), second), self.NONE)
        self.assertNotEqual(self.scale((60, 510), (60, 700), self.B_MODE(), second), self.NONE)

    def test_a_spacing_for_the_whole_image_does_not_count_where_there_are_regions(self):
        self.assertEqual(self.scale((10, 10), (20, 20), self.B_MODE(), PixelSpacing=[1, 1]), self.NONE)

    def test_m_mode_spectrum_and_other_units(self):
        inside = ((60, 110), (400, 480))
        self.assertEqual(self.scale(*inside, self.B_MODE(form=2)), self.NONE)
        self.assertEqual(self.scale(*inside, self.B_MODE(form=3)), self.NONE)
        self.assertEqual(self.scale(*inside, self.B_MODE(units=(4, 3))), self.NONE)
        self.assertEqual(self.scale(*inside, self.B_MODE(units=(3, 7))), self.NONE)
        self.assertEqual(self.scale(*inside, self.B_MODE(units=(0, 0))), self.NONE)
        self.assertEqual(self.scale(*inside, region(100, 50, 499, 449, 0, 0)), self.NONE)

    def test_regions_on_top_of_each_other(self):
        colour_box = region(200, 100, 300, 200, 0.05, 0.04)      # the same scale: nothing changes
        self.assertNotEqual(self.scale((60, 110), (150, 250), self.B_MODE(), colour_box), self.NONE)
        self.assertNotEqual(self.scale((110, 210), (150, 250), self.B_MODE(), colour_box), self.NONE)
        zoomed = region(200, 100, 300, 200, 0.02, 0.02)          # another scale: who knows
        self.assertEqual(self.scale((110, 210), (150, 250), self.B_MODE(), zoomed), self.NONE)
        self.assertEqual(self.scale((60, 110), (150, 250), self.B_MODE(), zoomed), self.NONE)
        # ... unless the file says whose pixels they are
        row, col = self.scale((110, 210), (150, 250), self.B_MODE(low_priority=True), zoomed)
        self.assertAlmostEqual(row, 0.2)
        self.assertAlmostEqual(col, 0.2)
        self.assertEqual(self.scale((60, 110), (150, 250), self.B_MODE(low_priority=True), zoomed), self.NONE)

    def test_a_region_without_its_borders(self):
        broken = self.B_MODE()
        del broken.RegionLocationMaxX1
        self.assertEqual(self.scale((60, 110), (400, 480), broken), self.NONE)

    def test_regions_of_the_image_before_it_was_made_smaller(self):
        points = (60, 110), (200, 300)
        bar = region(850, 50, 899, 449, form=5, units=(0, 0))
        self.assertNotEqual(self.scale(*points, self.B_MODE(), bar), self.NONE)
        for size in (dict(Rows=225, Columns=450), dict(Rows=448), dict(Columns=498)):
            self.assertEqual(self.scale(*points, self.B_MODE(), **size), self.NONE, size)
        self.assertEqual(self.scale(*points, self.B_MODE(), bar, Columns=800), self.NONE)   # another one tells
        # Some devices write the first pixel that is not in it.
        self.assertNotEqual(self.scale(*points, region(100, 50, 900, 450), bar), self.NONE)
        sample = get_testdata_file('examples_ybr_color.dcm', read=True, download=False)
        if sample is not None:                       # 320 x 240, with the regions of 640 x 480
            self.assertEqual(hd.scale_between(sample, (100, 100), (100, 200)), self.NONE)

    def test_without_regions_as_before(self):
        self.assertEqual(self.scale((0, 0), (5, 5), PixelSpacing=[0.8, 0.9]), (0.8, 0.9))
        self.assertEqual(self.scale((0, 0), (5, 5)), self.NONE)
        self.assertEqual(self.scale((0, 0), (5, 5), PixelSpacing=[0, 0]), self.NONE)


if __name__ == '__main__':
    unittest.main()
