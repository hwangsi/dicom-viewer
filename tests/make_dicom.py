"""Synthetic DICOM files for the tests (and for trying the library by hand).

    python tests/make_dicom.py <folder>     writes a few made-up studies

Nothing here is real patient data.
"""

import os
import sys

import numpy as np
import pydicom
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.encaps import encapsulate
from pydicom.uid import ExplicitVRLittleEndian, JPEGBaseline8Bit, generate_uid

_SOP_CLASS = {
    'CT': '1.2.840.10008.5.1.4.1.1.2',
    'MR': '1.2.840.10008.5.1.4.1.1.4',
    'US': '1.2.840.10008.5.1.4.1.1.6.1',
    'CR': '1.2.840.10008.5.1.4.1.1.1',
}
_US_CLIP = '1.2.840.10008.5.1.4.1.1.3.1'

# What an ultrasound image made here shows in its four quarters (RGB).
QUARTERS = {'top left': (220, 40, 20), 'top right': (20, 60, 230),
            'bottom left': (30, 200, 60), 'bottom right': (128, 128, 128)}


def _pixels(size, k, n):
    """A disc with a few blobs that change from slice to slice."""
    y, x = np.mgrid[0:size, 0:size].astype(np.float32)
    c = (size - 1) / 2.0
    r = np.hypot(x - c, y - c)
    img = np.where(r < size * 0.42, 900.0, 0.0)
    img += np.where(r < size * 0.36, 300.0 * np.cos(r / size * 9 + k / max(1, n) * 3), 0.0)
    bx, by = c + size * 0.15 * np.cos(k * 0.7), c + size * 0.15 * np.sin(k * 0.7)
    img += np.where(np.hypot(x - bx, y - by) < size * 0.07, 700.0, 0.0)
    return np.clip(img, 0, 4095).astype(np.uint16)


def write_file(path, *, study_uid, series_uid, sop_uid=None, modality='CT',
               patient_name='TEST^PATIENT', patient_id='T0001', birth_date='19700101',
               sex='M', age='', study_date='20261201', study_time='093000',
               study_description='Test study', accession='A0001',
               series_number=1, series_description='Series', instance_number=1,
               n_instances=1, size=64, charset='ISO_IR 192', institution='Test Hospital'):
    sop_uid = sop_uid or generate_uid()
    ds = Dataset()
    ds.file_meta = FileMetaDataset()
    ds.file_meta.MediaStorageSOPClassUID = _SOP_CLASS.get(modality, _SOP_CLASS['CT'])
    ds.file_meta.MediaStorageSOPInstanceUID = sop_uid
    ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds.SpecificCharacterSet = charset
    ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID
    ds.SOPInstanceUID = sop_uid
    if study_uid:
        ds.StudyInstanceUID = study_uid
    if series_uid:
        ds.SeriesInstanceUID = series_uid
    ds.PatientName = patient_name
    ds.PatientID = patient_id
    ds.PatientBirthDate = birth_date
    ds.PatientSex = sex
    if age:
        ds.PatientAge = age
    ds.StudyDate = study_date
    ds.StudyTime = study_time
    ds.StudyDescription = study_description
    ds.AccessionNumber = accession
    ds.InstitutionName = institution
    ds.Modality = modality
    ds.SeriesNumber = series_number
    ds.SeriesDescription = series_description
    ds.InstanceNumber = instance_number
    ds.ImagePositionPatient = [0.0, 0.0, float(instance_number) * 3.0]
    ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
    ds.PixelSpacing = [0.8, 0.8]
    ds.SliceThickness = 3.0
    ds.Rows = ds.Columns = size
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = 'MONOCHROME2'
    ds.BitsAllocated = 16
    ds.BitsStored = 12
    ds.HighBit = 11
    ds.PixelRepresentation = 0
    ds.RescaleIntercept = -1024 if modality == 'CT' else 0
    ds.RescaleSlope = 1
    ds.PixelData = _pixels(size, instance_number, n_instances).tobytes()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        ds.save_as(path, enforce_file_format=True)       # pydicom 3
    except TypeError:
        ds.save_as(path, write_like_original=False)      # pydicom 2
    return sop_uid


def us_frame(k, rows=120, columns=160):
    """The picture in frame k as RGB: four colours, and a white bar of 4 columns
    that is k columns further to the right in each frame."""
    img = np.zeros((rows, columns, 3), np.uint8)
    h, w = rows // 2, columns // 2
    for (ys, xs), colour in zip(((slice(0, h), slice(0, w)), (slice(0, h), slice(w, None)),
                                 (slice(h, None), slice(0, w)), (slice(h, None), slice(w, None))),
                                QUARTERS.values()):
        img[ys, xs] = colour
    x = k % (columns - 4)
    img[h - 10:h + 10, x:x + 4] = 255
    return img


def _to_ybr(rgb):
    rgb = rgb.astype(np.float64)
    m = np.array([[0.299, 0.587, 0.114], [-0.168736, -0.331264, 0.5], [0.5, -0.418688, -0.081312]])
    return np.clip(np.rint(rgb @ m.T + [0, 128, 128]), 0, 255).astype(np.uint8)


def region(x0, y0, x1, y1, dx=0.05, dy=0.05, *, form=1, units=(3, 3), low_priority=False):
    """An item of the Sequence of Ultrasound Regions; dx, dy: cm per pixel."""
    item = Dataset()
    item.RegionSpatialFormat = form                 # 1: 2D, 2: M-mode, 3: spectral
    item.RegionDataType = 1
    item.RegionFlags = int(low_priority)
    item.RegionLocationMinX0, item.RegionLocationMinY0 = x0, y0
    item.RegionLocationMaxX1, item.RegionLocationMaxY1 = x1, y1
    item.PhysicalUnitsXDirection, item.PhysicalUnitsYDirection = units      # 3: cm, 4: seconds
    item.PhysicalDeltaX, item.PhysicalDeltaY = dx, dy
    return item


def write_us(path, *, colour='RGB', frames=1, compress=None, rows=120, columns=160, regions=None,
             planar=0, tags=None, **ids):
    """One ultrasound file.  colour: its Photometric Interpretation; compress: a
    transfer syntax pydicom can write, or a function (RGB frame) -> JPEG bytes;
    tags: further attributes; ids: as for write_file."""
    study_uid = ids.pop('study_uid', None) or generate_uid()
    write_file(path, study_uid=study_uid, series_uid=ids.pop('series_uid', None) or generate_uid(),
               modality='US', size=8, **ids)
    ds = pydicom.dcmread(path)
    for name in ('ImagePositionPatient', 'ImageOrientationPatient', 'PixelSpacing', 'SliceThickness',
                 'RescaleIntercept', 'RescaleSlope'):
        delattr(ds, name)
    ds.Rows, ds.Columns = rows, columns
    ds.BitsAllocated = ds.BitsStored = 8
    ds.HighBit = 7
    ds.PhotometricInterpretation = colour
    pictures = [us_frame(k, rows, columns) for k in range(frames)]
    if colour == 'PALETTE COLOR':
        table = np.array(list(QUARTERS.values()) + [(255, 255, 255)], np.uint8)
        pictures = [np.argmax((p[:, :, None] == table).all(-1), axis=-1).astype(np.uint8) for p in pictures]
        wide = np.resize(table, (256, 3)).astype(np.uint16) * 256 + 90       # (90: not to be seen)
        for name, k in (('Red', 0), ('Green', 1), ('Blue', 2)):
            ds.add_new(f'{name}PaletteColorLookupTableDescriptor', 'US', [256, 0, 16])
            ds.add_new(f'{name}PaletteColorLookupTableData', 'OW', wide[:, k].tobytes())
    elif colour == 'MONOCHROME2':
        pictures = [p[..., 0] for p in pictures]
    else:
        ds.SamplesPerPixel = 3
        ds.PlanarConfiguration = planar
        if colour.startswith('YBR') and not callable(compress):
            pictures = [_to_ybr(p) for p in pictures]
        if colour == 'YBR_FULL_422' and not callable(compress):       # Y Y B R, B and R of every other
            pictures = [np.stack([p[:, 0::2, 0], p[:, 1::2, 0], p[:, 0::2, 1], p[:, 0::2, 2]], -1)
                        for p in pictures]
        elif planar:
            pictures = [p.transpose(2, 0, 1) for p in pictures]
    if frames > 1:
        ds.NumberOfFrames = frames
        ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = _US_CLIP
    if regions is not None:
        ds.SequenceOfUltrasoundRegions = regions
    for name, value in (tags or {}).items():
        setattr(ds, name, value)
    if callable(compress):
        ds.PixelData = encapsulate([compress(us_frame(k, rows, columns)) for k in range(frames)])
        ds['PixelData'].VR = 'OB'
        ds['PixelData'].is_undefined_length = True
        ds.file_meta.TransferSyntaxUID = JPEGBaseline8Bit
    else:
        ds.PixelData = b''.join(p.tobytes() for p in pictures)
        ds['PixelData'].VR = 'OB'
        if compress:
            ds.compress(compress, generate_instance_uid=False)
    ds.save_as(path)
    return study_uid


def write_study(folder, *, series=((1, 'Axial', 4),), ext='.dcm', study_uid=None, **tags):
    """Write one study -> (study_uid, [series_uid, ...]).

    series: (number, description, number of images) per series."""
    study_uid = study_uid or generate_uid()
    series_uids = []
    for number, desc, n in series:
        suid = generate_uid()
        series_uids.append(suid)
        for k in range(1, n + 1):
            write_file(os.path.join(folder, f"S{number:03d}", f"IM{k:04d}{ext}"),
                       study_uid=study_uid, series_uid=suid, series_number=number,
                       series_description=desc, instance_number=k, n_instances=n, **tags)
    return study_uid, series_uids


def write_demo(root):
    """A small made-up library: several patients, modalities and dates."""
    from datetime import date, timedelta
    today = date.today()
    d = lambda n: (today - timedelta(days=n)).strftime('%Y%m%d')
    demo = [
        ('hong', dict(patient_name='홍길동', patient_id='10234567', sex='M', birth_date='19680412',
                      modality='MR', study_date=d(0), study_description='Prostate MRI (mp)'),
         [(2, 'T2 TSE ax', 24), (3, 'T2 TSE sag', 20), (5, 'DWI b1000', 22), (6, 'ADC', 22),
          (8, 'DCE', 30)]),
        ('kim', dict(patient_name='김영희', patient_id='10458821', sex='F', birth_date='19830920',
                     modality='MR', study_date=d(1), study_description='Liver MRI (Gd-EOB)'),
         [(2, 'T2 HASTE', 30), (4, 'In/Opp', 30), (6, 'DWI b800', 28), (8, 'Pre', 40),
          (9, 'Arterial', 40), (10, 'Portal', 40), (12, 'HBP 20min', 40)]),
        ('lee', dict(patient_name='이철수', patient_id='10099312', sex='M', birth_date='19590203',
                     modality='CT', study_date=d(4), study_description='Chest CT (low dose)'),
         [(2, 'Lung 1.0', 60), (3, 'Mediastinum 3.0', 30)]),
        ('park', dict(patient_name='박민수', patient_id='10377140', sex='M', birth_date='19551130',
                      modality='CT', study_date=d(12), study_description='Abdomen+Pelvis CT (CE)'),
         [(2, 'Pre', 40), (3, 'Arterial', 40), (4, 'Portal', 40), (5, 'Coronal', 30)]),
        ('choi', dict(patient_name='CHOI^JIWOO', patient_id='10510077', sex='F', age='034Y',
                      modality='US', study_date=d(40), study_description='Thyroid US'),
         [(1, 'Thyroid', 12)]),
        ('jung', dict(patient_name='정수빈', patient_id='10288190', sex='F', birth_date='19741008',
                      modality='CR', study_date=d(75), study_description='Chest PA'),
         [(1, 'PA', 1)]),
    ]
    for name, tags, series in demo:
        write_study(os.path.join(root, name), series=series, **tags)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    write_demo(sys.argv[1])
    print('written to', sys.argv[1])
