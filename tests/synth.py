"""Synthetic axial CT with a bright target.  No patient data."""
from pathlib import Path

import numpy as np
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

CT_STORAGE = "1.2.840.10008.5.1.4.1.1.2"


def header(number, z, series_uid, rows=96, cols=128, **tags):
    ds = Dataset()
    ds.SOPClassUID = CT_STORAGE
    ds.SOPInstanceUID = generate_uid()
    ds.SeriesInstanceUID = series_uid
    ds.StudyInstanceUID = generate_uid()
    ds.Modality = "CT"
    ds.PatientName = "SYNTH^PHANTOM"
    ds.PatientID = "SYN00123"
    ds.SeriesNumber, ds.InstanceNumber = 1, number
    ds.SeriesDescription = "synthetic"
    ds.Rows, ds.Columns = rows, cols
    ds.SamplesPerPixel = 1
    ds.PixelSpacing = [0.8, 0.7]
    ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
    ds.ImagePositionPatient = [-40, -30, z]
    for k, v in tags.items():
        setattr(ds, k, v)
    return ds


def pairs(n, descending=False, **kw):
    """Header-only series in viewer (InstanceNumber) order, 1 mm apart."""
    uid = generate_uid()
    return [(Path(f"/x/{i:04d}.dcm"),
             header(i, float(n - i if descending else i), uid, **kw))
            for i in range(1, n + 1)]


def body(i, n, rows, cols):
    """Abdomen-like slice (HU) with noise: a 9 x 8 px, 900 HU stone sits in the
    image-left kidney at x 176-184, y 266-273 on viewer images 19-21."""
    y, x = np.mgrid[:rows, :cols]

    def inside(cx, cy, rx, ry):
        return ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1

    hu = np.full((rows, cols), -1000.0)
    hu[inside(256, 256, 215, 160)] = -100       # fat
    hu[inside(256, 256, 195, 140)] = 45         # soft tissue
    size = 1 - abs(i - n / 2) / n
    for cx in (180, 332):
        hu[inside(cx, 280, 36 * size, 46 * size)] = 110
        hu[inside(cx, 280, 13 * size, 20 * size)] = 5
    hu[inside(256, 262, 15, 15)] = 160          # aorta
    hu[inside(256, 325, 32, 26)] = 350          # vertebra
    hu[inside(256, 358, 10, 9)] = 20            # canal
    if 18 <= i <= 20:
        hu[266:274, 176:185] = 900
    return (hu + np.random.default_rng(i).normal(0, 12, hu.shape)).astype(np.int16)


def write_series(folder, n=12, descending=False, target=(4, (30, 50, 16, 12)),
                 phantom=False, **kw):
    """target = (viewer index, (x, y, w, h)): that box holds 300 HU on -50 HU.
    phantom=True draws body() instead (512 x 512)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for i, (_p, ds) in enumerate(pairs(n, descending, **kw)):
        arr = np.full((ds.Rows, ds.Columns), -50 + i, np.int16)
        if i == target[0]:
            x, y, w, h = target[1]
            arr[y:y + h, x:x + w] = 300
        if phantom:
            arr = body(i, n, ds.Rows, ds.Columns)
        meta = FileMetaDataset()
        meta.MediaStorageSOPClassUID = CT_STORAGE
        meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        meta.TransferSyntaxUID = ExplicitVRLittleEndian
        path = folder / f"{i + 1:04d}.dcm"
        fd = FileDataset(str(path), dict(ds.items()), file_meta=meta, preamble=b"\0" * 128)
        fd.BitsAllocated = fd.BitsStored = 16
        fd.HighBit, fd.PixelRepresentation = 15, 1
        fd.PhotometricInterpretation = "MONOCHROME2"
        fd.RescaleSlope, fd.RescaleIntercept = 1, 0
        fd.PixelData = arr.tobytes()
        fd.save_as(str(path), enforce_file_format=True)
        out.append(path)
    return out


if __name__ == "__main__":      # python tests/synth.py <folder>: data to open by hand
    import sys
    print(len(write_series(sys.argv[1], n=40, descending=True, phantom=True,
                           rows=512, cols=512, WindowCenter=40, WindowWidth=400)), "files")
