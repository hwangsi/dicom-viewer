"""Tests for hv_nifti: series as NIfTI volumes.  Made-up images only.

The files are read back by the few lines below, not by hv_nifti's own idea of
the format."""

import gzip
import os
import shutil
import struct
import sys
import tempfile
import time
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                                                          # noqa: E402
from pydicom.dataset import Dataset, FileMetaDataset                        # noqa: E402
from pydicom.sequence import Sequence                                       # noqa: E402
from pydicom.uid import ExplicitVRLittleEndian, RLELossless, generate_uid   # noqa: E402

import hv_nifti                                                             # noqa: E402

MR, CT = '1.2.840.10008.5.1.4.1.1.4', '1.2.840.10008.5.1.4.1.1.2'
ENHANCED_MR = '1.2.840.10008.5.1.4.1.1.4.1'
AXIAL, SAGITTAL, CORONAL = ((1, 0, 0, 0, 1, 0), (0, 1, 0, 0, 0, -1), (1, 0, 0, 0, 0, -1))
ROWS, COLS = 5, 4


def picture(seed, kind='<i2', low=0, high=1000):
    return np.random.default_rng(seed).integers(low, high, (ROWS, COLS)).astype(kind)


def image(pos, orient=AXIAL, pixels=None, number=1, **tags):
    """A slice as a dataset.  tags: DICOM keywords; None leaves one out."""
    pixels = picture(number) if pixels is None else pixels
    ds = Dataset()
    ds.file_meta = FileMetaDataset()
    ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    values = dict(
        SOPClassUID=MR, SOPInstanceUID=generate_uid(), Modality='MR', SeriesNumber=3,
        SeriesDescription='T1', InstanceNumber=number, ImagePositionPatient=list(pos),
        ImageOrientationPatient=list(orient), PixelSpacing=[0.7, 0.9], SliceThickness=2.0,
        Rows=pixels.shape[0], Columns=pixels.shape[1], SamplesPerPixel=1,
        PhotometricInterpretation='MONOCHROME2', BitsAllocated=pixels.dtype.itemsize * 8,
        BitsStored=pixels.dtype.itemsize * 8, HighBit=pixels.dtype.itemsize * 8 - 1,
        PixelRepresentation=int(pixels.dtype.kind == 'i'), PixelData=pixels.tobytes())
    for key, value in {**values, **tags}.items():
        if value is not None:
            setattr(ds, key, value)
    if ds.BitsAllocated == 8:
        ds['PixelData'].VR = 'OB'
    ds.file_meta.MediaStorageSOPClassUID = ds.SOPClassUID
    ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
    return ds


def stack(n=4, step=3.0, orient=AXIAL, start=(-10.0, -20.0, 5.0), first=1, **tags):
    normal = np.cross(orient[:3], orient[3:])
    return [image(np.add(start, normal * step * k), orient, number=first + k, **tags)
            for k in range(n)]


def read(path):
    """-> (voxels as [x, y, z(, volume)] with the scaling applied, sform
    affine, qform affine, the raw header fields)"""
    with gzip.open(path) as f:
        data = f.read()
    size, = struct.unpack_from('<i', data, 0)
    dim = struct.unpack_from('<8h', data, 40)
    code, bits = struct.unpack_from('<hh', data, 70)
    pixdim = struct.unpack_from('<8f', data, 76)
    offset, slope, inter = struct.unpack_from('<fff', data, 108)
    forms = struct.unpack_from('<hh', data, 252)
    b, c, d, x, y, z = struct.unpack_from('<6f', data, 256)
    sform = np.array(struct.unpack_from('<12f', data, 280)).reshape(3, 4)
    kind = np.dtype({2: 'u1', 4: '<i2', 8: '<i4', 16: '<f4', 256: 'i1', 512: '<u2', 768: '<u4'}[code])
    assert (size, data[344:348], bits, forms) == (348, b'n+1\0', kind.itemsize * 8, (1, 1))
    a = np.sqrt(max(0.0, 1 - b * b - c * c - d * d))
    turn = np.array([[a*a+b*b-c*c-d*d, 2*b*c-2*a*d, 2*b*d+2*a*c],
                     [2*b*c+2*a*d, a*a+c*c-b*b-d*d, 2*c*d-2*a*b],
                     [2*b*d-2*a*c, 2*c*d+2*a*b, a*a+d*d-c*c-b*b]])
    qform = np.column_stack((turn * (pixdim[1], pixdim[2], pixdim[3] * pixdim[0]), (x, y, z)))
    shape = dim[1:1 + dim[0]]
    voxels = np.frombuffer(data, kind, int(np.prod(shape)), int(offset)).reshape(shape, order='F')
    assert len(data) == offset + voxels.nbytes
    return voxels * slope + inter, sform, qform, {'code': code, 'slope': slope, 'inter': inter}


def at(voxels, affine, point):
    """The value at a place given in DICOM's patient coordinates."""
    ras = np.array(point, float) * (-1, -1, 1)
    ijk = np.linalg.solve(affine[:, :3], ras - affine[:, 3])
    near = np.round(ijk).astype(int)
    assert np.allclose(ijk, near, atol=1e-2), ijk
    return voxels[tuple(near)]


class NiftiCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvnii-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.job = {'stop': os.path.join(self.tmp, 'stop'), 'run': 'test'}
        self.out = os.path.join(self.tmp, 'out')
        os.mkdir(self.out)
        self._n = 0

    def save(self, images):
        paths = []
        for ds in images:
            self._n += 1
            paths.append(os.path.join(self.tmp, f'{self._n:04d}.dcm'))
            ds.save_as(paths[-1], enforce_file_format=True)
        return paths

    def convert(self, images):
        """-> (rows, {reason: images left out})"""
        for name in os.listdir(self.out):
            os.remove(os.path.join(self.out, name))
        results, trouble = hv_nifti.convert_series(
            self.job, [(self.save(images), os.path.join(self.out, '0003_T1'))])
        self.assertIsNone(trouble)
        (rows, left), = results
        self.assertFalse([n for n in os.listdir(self.out) if n.endswith('.part')])
        self.assertEqual(sorted(r['file'] for r in rows),
                         sorted(n for n in os.listdir(self.out) if n.endswith('.nii.gz')))
        return rows, dict(left)

    def volume(self, name='0003_T1.nii.gz'):
        return read(os.path.join(self.out, name))

    def text(self, name):
        with open(os.path.join(self.out, name), encoding='ascii') as f:
            return [[float(x) for x in line.split()] for line in f]

    def check_places(self, images, name='0003_T1.nii.gz', scaled=lambda ds, x: x):
        """Every pixel is where its DICOM header says it is."""
        voxels, sform, qform, _raw = self.volume(name)
        self.assertTrue(np.allclose(sform, qform, atol=1e-3), (sform, qform))
        for ds in images:
            pixels = ds.pixel_array
            for r in range(ROWS):
                for c in range(COLS):
                    place = (np.array(ds.ImagePositionPatient, float)
                             + np.array(ds.ImageOrientationPatient[:3], float) * ds.PixelSpacing[1] * c
                             + np.array(ds.ImageOrientationPatient[3:], float) * ds.PixelSpacing[0] * r)
                    self.assertAlmostEqual(at(voxels, sform, place), scaled(ds, pixels[r, c]), 3)


class Geometry(NiftiCase):
    def test_every_pixel_is_where_it_was(self):
        tilted = np.linalg.qr(np.random.default_rng(1).normal(size=(3, 3)))[0]
        for orient in (AXIAL, SAGITTAL, CORONAL, tuple(np.round(tilted[:2].ravel(), 6))):
            with self.subTest(orient=orient):
                images = stack(orient=orient)
                rows, left = self.convert(images)
                self.assertEqual((len(rows), left), (1, {}))
                self.check_places(images)
                self.assertEqual([rows[0][k] for k in ('nx', 'ny', 'nz', 'volumes')],
                                 [COLS, ROWS, 4, 1])
                self.assertEqual([rows[0][k] for k in ('dx_mm', 'dy_mm', 'dz_mm')],
                                 ['0.9', '0.7', '3'])

    def test_axial_runs_to_the_right_front_and_head(self):
        """Not that it has to: but it is what other converters do."""
        self.convert(stack())
        _voxels, sform, _qform, _raw = self.volume()
        self.assertTrue(np.allclose(sform[:, :3], np.diag((-0.9, 0.7, 3.0)), atol=1e-6))

    def test_order_of_the_files_does_not_matter(self):
        images = stack(6)
        self.convert(images[::-1])
        whole = self.volume()[0]
        self.check_places(images)
        for k, ds in enumerate(images):            # numbered from the head down
            ds.InstanceNumber = 6 - k
        self.convert([images[k] for k in (3, 0, 5, 1, 4, 2)])
        self.assertTrue(np.array_equal(self.volume()[0], whole))

    def test_positions_rounded_by_the_scanner(self):
        images = stack(9, step=0.625)
        for ds in images:
            ds.ImagePositionPatient = [round(float(v), 1) for v in ds.ImagePositionPatient]
        rows, left = self.convert(images)
        self.assertEqual((len(rows), left), (1, {}))

    def test_uneven_spacing_is_left_out(self):
        images = stack(6)
        self.assertEqual(self.convert(images[:2] + images[3:]), ([], {'gaps': 5}))
        images[-1].ImagePositionPatient[2] += 1.0
        self.assertEqual(self.convert(images), ([], {'gaps': 6}))

    def test_tilted_gantry_is_left_out(self):
        images = stack(5)
        for k, ds in enumerate(images):
            ds.ImagePositionPatient = [-10, -20 + 0.8 * k, 5 + 3 * k]
        self.assertEqual(self.convert(images), ([], {'tilt': 5}))

    def test_one_image_and_localizers(self):
        self.assertEqual(self.convert(stack(1)), ([], {'single': 1}))
        self.assertEqual(self.convert(stack(3, ImageType=['ORIGINAL', 'PRIMARY', 'LOCALIZER'])),
                         ([], {'localizer': 3}))

    def test_three_planes_in_one_series(self):
        axial, sagittal = stack(4), stack(3, orient=SAGITTAL, first=5)
        rows, left = self.convert(axial + sagittal)
        self.assertEqual(([r['file'] for r in rows], left),
                         (['0003_T1.nii.gz', '0003_T1_2.nii.gz'], {}))
        self.check_places(axial)
        self.check_places(sagittal, '0003_T1_2.nii.gz')

    def test_two_stations_in_one_series(self):
        chest = stack(4, AcquisitionNumber=1)
        pelvis = stack(4, start=(-10, -20, -300), first=5, AcquisitionNumber=2)
        rows, left = self.convert(chest + pelvis)
        self.assertEqual((len(rows), left), (2, {}))
        self.check_places(pelvis, '0003_T1_2.nii.gz')


class NotVolumes(NiftiCase):
    def test_reasons(self):
        for reason, tags in (
                ('position', {'ImagePositionPatient': None}),
                ('position', {'PixelSpacing': None}),
                ('position', {'ImageOrientationPatient': [1, 0, 0, 1, 0, 0]}),
                ('position', {'NumberOfFrames': 3}),
                ('color', {'SamplesPerPixel': 3, 'PhotometricInterpretation': 'RGB'}),
                ('color', {'PhotometricInterpretation': 'PALETTE COLOR'}),
                ('noimage', {'Rows': None, 'Columns': None, 'PixelData': None}),
                ('mosaic', {'ImageType': ['ORIGINAL', 'PRIMARY', 'M', 'ND', 'MOSAIC']}),
                ('mosaic', {'ImageType': ['ORIGINAL', 'PRIMARY', 'DIFFUSION', 'VFRAME']})):
            with self.subTest(reason=reason, tags=tags):
                self.assertEqual(self.convert(stack(3, **tags)), ([], {reason: 3}))
                self.assertIn(reason, hv_nifti.LEFT_OUT)
                self.assertEqual(os.listdir(self.out), [])

    def test_not_the_same_number_everywhere(self):
        self.assertEqual(self.convert(stack(4) + stack(2, first=5)), ([], {'incomplete': 6}))

    def test_unreadable_files(self):
        junk = os.path.join(self.tmp, 'junk.dcm')
        with open(junk, 'wb') as f:
            f.write(b'not an image at all' * 50)
        cut = self.save(stack(3))
        with open(cut[1], 'r+b') as f:
            f.truncate(os.path.getsize(cut[1]) - 9)
        gone = os.path.join(self.tmp, 'gone.dcm')
        for paths in ([junk], cut, [gone]):
            with self.subTest(paths=paths):
                results, trouble = hv_nifti.convert_series(
                    self.job, [(paths, os.path.join(self.out, 'x'))])
                self.assertEqual((results, trouble), ([([], [('unreadable', len(paths))])], None))
                self.assertEqual(os.listdir(self.out), [])


class Values(NiftiCase):
    def test_numbers_are_kept_and_scaled_by_the_header(self):
        for kind, low, high, code in (('<i2', -900, 900, 4), ('<u2', 0, 60000, 512),
                                      ('u1', 0, 255, 2)):
            with self.subTest(kind=kind):
                images = [image((0, 0, 2.0 * k), pixels=picture(k, kind, low, high), number=k,
                                RescaleSlope=2, RescaleIntercept=-1024) for k in range(3)]
                self.convert(images)
                self.check_places(images, scaled=lambda ds, x: 2.0 * x - 1024)
                raw = self.volume()[3]
                self.assertEqual((raw['code'], raw['slope'], raw['inter']), (code, 2.0, -1024.0))

    def test_twelve_bits_fit_the_type_every_program_knows(self):
        images = [image((0, 0, 2.0 * k), pixels=picture(k, '<u2', 0, 4096), number=k, BitsStored=12,
                        HighBit=11) for k in range(3)]
        self.convert(images)
        self.assertEqual(self.volume()[3]['code'], 4)            # signed, 16 bits
        self.check_places(images)

    def test_a_scale_for_each_slice(self):
        """As in PET, and in Philips MR."""
        images = stack(4)
        for k, ds in enumerate(images):
            ds.RescaleSlope, ds.RescaleIntercept = 0.5 + k, -k
        self.convert(images)
        self.assertEqual(self.volume()[3], {'code': 16, 'slope': 1.0, 'inter': 0.0})
        self.check_places(images, scaled=lambda ds, x: float(ds.RescaleSlope) * x
                          + float(ds.RescaleIntercept))

    def test_compressed(self):
        images = stack(3)
        for ds in images:
            ds.compress(RLELossless, generate_instance_uid=False)
        self.assertEqual(len(self.convert(images)[0]), 1)
        self.check_places(images)


class SeveralVolumes(NiftiCase):
    def test_diffusion(self):
        """Volumes in the order they were made, with their b-values and
        directions relative to the image."""
        orient = (0.8, 0.6, 0, -0.6, 0.8, 0)
        table = [(0, None), (800, (1, 0, 0)), (800, (0, 0.6, 0.8)), (0, None)]
        images, n = [], 0
        for time, (b, grad) in enumerate(table):
            for k in range(3):
                n += 1
                images.append(image((0, 0, 4.0 * k), orient, number=n, DiffusionBValue=float(b),
                                    DiffusionGradientOrientation=grad and list(grad),
                                    AcquisitionNumber=time + 1))
        rows, left = self.convert(images[::-1])
        self.assertEqual((left, rows[0]['volumes'], rows[0]['b_values']), ({}, 4, '0/800'))
        voxels, sform, _q, _raw = self.volume()
        self.assertEqual(voxels.shape, (COLS, ROWS, 3, 4))
        for i, ds in enumerate(images):
            self.assertEqual(at(voxels[..., i // 3], sform, ds.ImagePositionPatient),
                             ds.pixel_array[0, 0])
        self.assertEqual(self.text('0003_T1.bval'), [[0, 800, 800, 0]])
        vectors = np.array(self.text('0003_T1.bvec')).T
        axes = np.column_stack((orient[:3], np.negative(orient[3:]), (0, 0, 1)))
        for found, (b, grad) in zip(vectors, table):
            self.assertTrue(np.allclose(found, axes.T @ grad if b else 0, atol=1e-5), found)

    def test_b_values_without_directions(self):
        """No .bvec with made-up zeros in it: that would pass for a tensor."""
        images = [image((0, 0, 4.0 * k), number=1 + k + 3 * v, DiffusionBValue=float(b))
                  for v, b in enumerate((0, 400, 800)) for k in range(3)]
        self.convert(images)
        self.assertEqual(sorted(os.listdir(self.out)), ['0003_T1.bval', '0003_T1.nii.gz'])
        self.assertEqual(self.text('0003_T1.bval'), [[0, 400, 800]])

    def test_the_mean_of_the_directions_is_a_volume_of_its_own(self):
        images = [image((0, 0, 4.0 * k), number=1 + k + 3 * v, DiffusionBValue=float(b),
                        DiffusionGradientOrientation=g)
                  for v, (b, g) in enumerate(((0, None), (800, [1, 0, 0]), (800, [0, 1, 0]),
                                              (800, None))) for k in range(3)]
        rows, left = self.convert(images)
        self.assertEqual(({r['file']: r['volumes'] for r in rows}, left),
                         ({'0003_T1.nii.gz': 3, '0003_T1_trace.nii.gz': 1}, {}))
        self.assertEqual(self.text('0003_T1.bval'), [[0, 800, 800]])
        self.assertTrue(os.path.exists(os.path.join(self.out, '0003_T1.bvec')))

    def test_phases_of_a_contrast_study(self):
        images = [image((0, 0, 4.0 * k), number=1 + k + 3 * v, TemporalPositionIdentifier=v + 1)
                  for v in range(5) for k in range(3)]
        rows, left = self.convert(images)
        self.assertEqual((rows[0]['volumes'], left), (5, {}))
        self.assertEqual(os.listdir(self.out), ['0003_T1.nii.gz'])       # and no .bval
        voxels = self.volume()[0]
        self.assertTrue(np.array_equal(voxels[:, ::-1, 1, 3].T, images[10].pixel_array))

    def test_volumes_known_by_their_order_only(self):
        images = [image((0, 0, 4.0 * k), number=1 + k + 3 * v) for v in range(2) for k in range(3)]
        self.assertEqual(self.convert(images)[0][0]['volumes'], 2)
        self.assertTrue(np.array_equal(self.volume()[0][:, ::-1, 2, 1].T, images[5].pixel_array))

    def test_first_volume_is_the_one_begun_first(self):
        """Also when its lowest slice was not the first of it."""
        images = [image((0, 0, 4.0 * k), number=n, AcquisitionNumber=v)
                  for v, numbers in ((1, (7, 1, 4)), (2, (5, 8, 9))) for k, n in enumerate(numbers)]
        self.convert(images)
        self.assertTrue(np.array_equal(self.volume()[0][:, ::-1, 0, 0].T, images[0].pixel_array))

    def test_echoes_and_kinds_go_apart(self):
        echoes = [image((0, 0, 4.0 * k), number=1 + 2 * k + e, EchoTime=te)
                  for k in range(3) for e, te in enumerate((2.3, 4.6))]
        rows, left = self.convert(echoes)
        self.assertEqual(([(r['file'], r['te_ms']) for r in rows], left),
                         ([('0003_T1_e1.nii.gz', '2.3'), ('0003_T1_e2.nii.gz', '4.6')], {}))
        self.check_places(echoes[1::2], '0003_T1_e2.nii.gz')
        dixon = [image((0, 0, 4.0 * k), number=1 + 4 * k + n, ImageType=['DERIVED', 'PRIMARY', t])
                 for k in range(3) for n, t in enumerate(('W', 'F', 'IP', 'OP'))]
        rows, left = self.convert(dixon)
        self.assertEqual(({r['file'][8:-7] for r in rows}, left),
                         ({'W', 'F', 'in', 'opp'}, {}))
        self.check_places(dixon[1::4], '0003_T1_F.nii.gz')


class OneFile(NiftiCase):
    """Enhanced MR: all slices are frames of one file."""

    def enhanced(self, frames, **shared):
        """frames: [(z, macros)], in the order in which they are stored."""
        ds = image((0, 0, 0), pixels=np.vstack([picture(i) for i in range(len(frames))]),
                   SOPClassUID=ENHANCED_MR, Rows=ROWS, NumberOfFrames=len(frames),
                   ImagePositionPatient=None, ImageOrientationPatient=None, PixelSpacing=None,
                   SliceThickness=None)

        def macros(**groups):
            out = Dataset()
            for name, tags in groups.items():
                item = Dataset()
                for key, value in tags.items():
                    setattr(item, key, value)
                setattr(out, name, Sequence([item]))
            return out
        ds.SharedFunctionalGroupsSequence = Sequence([macros(
            PixelMeasuresSequence={'PixelSpacing': [0.7, 0.9], 'SliceThickness': 2},
            PlaneOrientationSequence={'ImageOrientationPatient': list(AXIAL)}, **shared)])
        ds.PerFrameFunctionalGroupsSequence = Sequence([
            macros(PlanePositionSequence={'ImagePositionPatient': [0, 0, z]}, **own)
            for z, own in frames])
        return ds

    def test_frames(self):
        order = (8.0, 0.0, 4.0)
        ds = self.enhanced([(z, {}) for z in order])
        rows, left = self.convert([ds])
        self.assertEqual((rows[0]['nz'], left), (3, {}))
        voxels, sform, _q, _raw = self.volume()
        for i, z in enumerate(order):
            self.assertEqual(at(voxels, sform, (0, 0, z)), ds.pixel_array[i][0, 0])

    def test_volumes_in_the_order_the_dimensions_say(self):
        """Frames are stored slice by slice, with b 0 first or not."""
        frames = [(4.0 * k, {
            'MRDiffusionSequence': {'DiffusionBValue': float(b)},
            'FrameContentSequence': {'DimensionIndexValues': [v + 1, k + 1]}})
            for k in range(3) for v, b in ((1, 0), (0, 800))]
        self.convert([self.enhanced(frames)])
        self.assertEqual(self.text('0003_T1.bval'), [[800, 0]])
        self.assertEqual(self.volume()[0].shape, (COLS, ROWS, 3, 2))

    def test_scale_of_each_frame(self):
        ds = self.enhanced([(4.0 * k, {'PixelValueTransformationSequence': {
            'RescaleSlope': k + 1, 'RescaleIntercept': 10}}) for k in range(3)])
        self.convert([ds])
        voxels, sform, _q, _raw = self.volume()
        self.assertEqual(at(voxels, sform, (0, 0, 8.0)), 3 * ds.pixel_array[2][0, 0] + 10)


    def test_philips_factor_of_frames(self):
        ds = self.enhanced([(4.0 * k, {'PixelValueTransformationSequence': {
            'RescaleSlope': 2.5, 'RescaleIntercept': 0}}) for k in range(3)])
        for frame in ds.PerFrameFunctionalGroupsSequence:
            own = Dataset()
            own.private_block(0x2005, 'Philips MR Imaging DD 001', create=True).add_new(
                0x0E, 'FL', 0.004)
            frame.private_block(0x2005, 'Philips MR Imaging DD 005', create=True).add_new(
                0x0F, 'SQ', Sequence([own]))
        row, = self.convert([ds])[0]
        self.assertEqual(float(row['philips_factor']), 100)


class Job(NiftiCase):
    def test_table(self):
        images = stack(3, RepetitionTime=4.5, SeriesDescription='007', Manufacturer='ACME',
                       ManufacturerModelName='1234567', MagneticFieldStrength=3)
        row, = self.convert(images)[0]
        self.assertLessEqual(set(row), set(hv_nifti.COLUMNS))
        self.assertEqual([row[k] for k in ('file', 'modality', 'series_number', 'tr_ms', 'field_t',
                                           'series_description', 'model', 'te_ms')],
                         ['0003_T1.nii.gz', 'MR', '3', '4.5', '3', '007', '1234567', ''])

    def test_philips_factor(self):
        """Display values into those of the signal: 1 / (rescale slope x scale slope)."""
        def philips(scales, slopes=(2.5, 2.5, 2.5), **tags):
            images = stack(3, Manufacturer='Philips Medical Systems', **tags)
            for ds, scale, slope in zip(images, scales, slopes):
                ds.RescaleSlope, ds.RescaleIntercept = slope, 0
                if scale is not None:
                    ds.private_block(0x2005, 'Philips MR Imaging DD 001', create=True).add_new(
                        0x0E, 'FL', scale)
            return images

        def factor(images):
            return self.convert(images)[0][0].get('philips_factor', '')
        self.assertEqual(float(factor(philips([0.004] * 3))), 100)
        self.assertAlmostEqual(self.volume()[3]['slope'], 2.5)         # the values stay as shown
        # One number for the whole volume, or none.
        self.assertEqual(factor(philips([0.004, 0.004, 0.005])), '')
        self.assertEqual(factor(philips([0.004, 0.004, None])), '')
        self.assertEqual(factor(philips([0.0] * 3)), '')
        self.assertEqual(factor(philips([0.004] * 3, (2.5, 2.5, 5.0))), '')
        self.assertEqual(float(factor(philips([0.004, 0.004, 0.002], (2.5, 2.5, 5.0)))), 100)
        self.assertEqual(factor(stack(3)), '')

    def test_no_name_in_the_file(self):
        images = stack(3, PatientName='HONG^GILDONG', PatientID='990017')
        self.convert(images)
        with gzip.open(os.path.join(self.out, '0003_T1.nii.gz')) as f:
            data = f.read()
        with open(os.path.join(self.out, '0003_T1.nii.gz'), 'rb') as f:
            data += f.read()
        self.assertNotIn(b'HONG', data)
        self.assertNotIn(b'990017', data)

    def echoes(self):
        return self.save([image((0, 0, 4.0 * k), number=1 + 2 * k + e, EchoTime=te)
                          for k in range(3) for e, te in enumerate((2.3, 4.6))])

    def test_stopping_leaves_whole_series_only(self):
        first, second = self.save(stack(3)), self.echoes()
        write = hv_nifti._write

        def and_stop(path, *args):
            write(path, *args)
            if path.endswith('b_e1.nii.gz'):
                open(self.job['stop'], 'w').close()
        with unittest.mock.patch.object(hv_nifti, '_write', and_stop):
            results, trouble = hv_nifti.convert_series(
                self.job, [(first, os.path.join(self.out, 'a')), (second, os.path.join(self.out, 'b'))])
        self.assertEqual((len(results), trouble), (1, None))
        self.assertEqual(os.listdir(self.out), ['a.nii.gz'])

    def test_says_how_far_it_is(self):
        self.job['pace'] = os.path.join(self.tmp, 'pace-')
        read, said = hv_nifti._Reader.__call__, []

        def slowly(reader, im):
            time.sleep(0.1)
            for name in os.listdir(self.tmp):
                if name.startswith('pace-'):
                    with open(os.path.join(self.tmp, name)) as f:
                        said.append(int(f.read()))
            return read(reader, im)
        with unittest.mock.patch.object(hv_nifti._Reader, '__call__', slowly):
            self.convert(stack(8))
        self.assertGreater(len(set(said)), 1)
        self.assertEqual(said, sorted(said))
        self.assertLessEqual(said[-1], 8)
        self.assertFalse([n for n in os.listdir(self.tmp) if n.startswith('pace-')])   # it is finished

    def test_trouble_with_the_destination(self):
        """Told apart from trouble with the images, without the path."""
        results, trouble = hv_nifti.convert_series(
            self.job, [(self.save(stack(3)), os.path.join(self.tmp, 'not there', 'x'))])
        self.assertEqual((results, trouble[0]), ([], 2))
        self.assertNotIn(self.tmp, trouble[1])

    def test_disk_full_in_the_middle(self):
        def full(base, volumes):
            raise OSError(28, "No space left on device", base)
        with unittest.mock.patch.object(hv_nifti, '_write_gradients', full):
            results, trouble = hv_nifti.convert_series(
                self.job, [(self.save(stack(3)), os.path.join(self.out, 'x'))])
        self.assertEqual((results, trouble), ([], (28, "No space left on device")))
        self.assertEqual(os.listdir(self.out), [])


if __name__ == '__main__':
    unittest.main()
