"""Synthetic DICOM files for the tests (and for trying the library by hand).

    python tests/make_dicom.py <folder>     writes a few made-up studies

Nothing here is real patient data.
"""

import os
import sys

import numpy as np
import pydicom
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

_SOP_CLASS = {
    'CT': '1.2.840.10008.5.1.4.1.1.2',
    'MR': '1.2.840.10008.5.1.4.1.1.4',
    'US': '1.2.840.10008.5.1.4.1.1.6.1',
    'CR': '1.2.840.10008.5.1.4.1.1.1',
}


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
