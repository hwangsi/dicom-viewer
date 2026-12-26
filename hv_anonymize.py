"""De-identified copies of DICOM images.

A collection of the kind 'anonymized' only takes files that went through
anonymize_files().  The rules are those of DICOM PS3.15 Annex E, the Basic
Application Level Confidentiality Profile (edition 2026e, table E.1-1), with
these options of the same annex:

  - Clean Descriptors: study and series description, protocol name and contrast
    agent stay, unless something that identifies the patient is found in them.
  - Retain Patient Characteristics: sex, age, size and weight stay (an age over
    89 becomes 90).
  - Retain Longitudinal Temporal Information, Modified Dates: every date of a
    patient is moved by the same number of days.  Or, if asked for, dates and
    times are removed.
  - Retain Safe Private: the b-value and direction of diffusion images.

Beyond the table: public attributes that neither the table nor the DICOM
dictionary knows go, and so do names, dates, addresses and long free texts the
table does not list, and a few more attributes (_ALSO_REMOVED).  Then
the text that is left is searched for the patient's name, numbers and dates, in
the dataset and once more in the file as written.  A file that does not pass is
not written.

What cannot be cleaned is left out and reported: images that may have text
burned in (screen captures, dose reports, colour images) and objects that are
not images.  The pixels of the others are not looked at.

An ultrasound image is a picture of the screen, with the patient's name at the
top.  Its file says where on it the image is (Sequence of Ultrasound Regions);
everything else is blackened, and somebody has to look at the result before a
copy is made: the first time, anonymize_files() says 'review' and about_review()
has what the screen for that needs; the second time the job has 'reviewed', what
was approved.  Copies of ultrasound images are compressed without loss.

Top-level and Qt-free: anonymize_files() runs in the worker processes.
"""

import contextlib
import functools
import hashlib
import hmac
import os
import re
import unicodedata
import warnings
from datetime import date, timedelta

import numpy as np
import pydicom
from pydicom.datadict import dictionary_has_tag, dictionary_keyword
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.encaps import encapsulate
from pydicom.multival import MultiValue
from pydicom.tag import Tag
from pydicom.uid import (
    ExplicitVRBigEndian, ExplicitVRLittleEndian, ImplicitVRLittleEndian, JPEG2000Lossless)

import hv_collection as hvc
import hv_dicom as hvd
from hv_dicom import _dicom_text

PROFILE = 'DICOM PS3.15 2026e Basic Profile'
SHIFT, REMOVE = 'shift', 'remove'      # what happens to dates

# Why an image is left out.
(R_MARKED, R_CAPTURE, R_KIND, R_COLOUR, R_OVERLAY, R_NO_IMAGE, R_REGIONS, R_REFUSED) = SKIPPED = (
    'marked', 'capture', 'kind', 'colour', 'overlay', 'no_image', 'regions', 'refused')
REVIEW = 'review'                      # an ultrasound image that somebody has to look at first


# ─────────────────────────────────────────────────────────────
#  PS3.15 table E.1-1
# ─────────────────────────────────────────────────────────────
def _read_table(blocks):
    """{action: 'gggg: eeee eeee ...' lines} -> {tag: action}"""
    out = {}
    for action, text in blocks.items():
        for word in text.split():
            if word.endswith(':'):
                group = int(word[:-1], 16) << 16
            else:
                out[group | int(word, 16)] = action
    return out


# X remove, Z empty, D dummy value, U replace the UID.  Where the table leaves
# a choice ('X/Z/D': depends on how the object requires the attribute) the first
# is used for ordinary images and the last for multi-frame ones with functional
# groups, which require more.
_ACTIONS = _read_table({
    'X': '''
        0000: 1000
        0008: 0015 0024 0025 0034 0035 0054 0055 0081 0092 0094 0096 009D 0201 1000 1030 103E
              1040 1041 1048 1049 1050 1052 1060 1062 1080 1084 1088 1120 1301 1302 1303 1304
              2111 4000
        0010: 0011 0012 0013 0014 0015 0016 0021 0032 0041 0042 0043 0044 0045 0046 0047 0050
              0101 0102 1000 1001 1002 1005 1010 1020 1030 1040 1050 1060 1080 1081 1090 1100
              2000 2110 2150 2152 2154 2155 2160 2161 2162 2180 21A0 21B0 21C0 21D0 21F0 2297
              2299 4000
        0012: 0022 0023 0032 0041 0043 0051 0055 0071 0072 0073 0082 0086 0087
        0014: 407C 407E
        0016: 002B 004B 004D 004E 004F 0050 0051 0070 0071 0072 0073 0074 0075 0076 0077 0078
              0079 007A 007B 007C 007D 007E 007F 0080 0081 0082 0083 0084 0085 0086 0087 0088
              0089 008A 008B 008C 008D 008E
        0018: 0027 0035 1004 1005 1007 1008 1009 100A 1010 1011 1012 1014 1042 1043 1072 1073
              1078 1079 1200 1201 1202 1204 1205 4000 5011 9185 9373 937B 937F 9424 9937 A002
              A003
        0020: 0027 3401 3403 3405 3406 4000 9158
        0028: 4000
        0032: 0012 0032 0033 0034 0035 1000 1001 1010 1011 1020 1021 1030 1032 1033 1040 1041
              1050 1051 1066 1067 1070 4000
        0038: 0004 0010 0011 0014 001A 001B 001C 001D 001E 0020 0021 0030 0032 0040 0050 0060
              0061 0062 0064 0300 0400 0500 4000
        003A: 0020 0203 020C 0329 032B
        0040: 0001 0002 0003 0004 0005 0006 0007 0009 000B 0010 0011 0012 0241 0242 0243 0244
              0245 0250 0251 0253 0254 0275 0280 0310 050A 051A 0556 0600 0602 06FA 1001 1002
              1004 1005 100A 1010 1011 1102 1103 1104 1400 2001 2004 2005 2008 2009 2010 2011
              2400 3001 4005 4008 4010 4011 4025 4027 4028 4030 4034 4035 4036 4037 4050 4051
              4052 A023 A024 A033 A034 A035 A078 A07A A07C A110 A112 A192 A193 A307 A352 A353
              A354 A358 B034 B036 B03B B03F DB06 DB07 E004 E012
        0044: 0004 000B 0010 0105
        0050: 001B 0020 0021
        006A: 0006
        0070: 0082 0083 0086
        0074: 1234 1236
        0088: 0200 0904 0906 0910 0912
        0100: 0420
        0400: 0310 0402 0403 0404 0550 0551 0552 0561 0600
        2030: 0020
        2100: 0040 0050 0070
        3002: 0121 0123
        3004: 007F
        3006: 0004 0006 0028 002D 002E 0038 004D 004E 0085 0088
        300A: 0003 0004 000B 000E 0016 0072 00C3 00DD 0196 01A6 01B2 0216 02EB 0676 078E 0792
              0794 079A
        300C: 0113
        3010: 0036 0037 0061 0085
        4000: 0010 4000
        4008: 0040 0042 0100 0101 0102 0108 0109 010A 010B 010C 0111 0112 0113 0114 0115 0118
              0119 011A 0200 0202 0300 4000
        FFFA: FFFA
        FFFC: FFFC''',
    'Z': '''
        0008: 0020 0030 0050 0090 009C
        0010: 0010 0030 0040
        0012: 0021 0030 0031 0050 0060
        0018: 1203
        0020: 0010
        0040: 0513 0562 0610 2016 2017 A082 A088
        0400: 0564
        3006: 0008 0009 0026 00A6
        300A: 0611 0615 067D
        300E: 0004 0005
        3010: 000F 0017 001B 0043 005A 005C 007A 007B 007F 0081''',
    'D': '''
        0008: 0106 0107
        0012: 0010 0020 0040 0042 0081
        0018: 11BB 9074 9151 9367 9369 936A 9371 9623 9701 9804
        0034: 0001 0002 0005 0007
        003A: 0314
        0040: 0512 0551 1101 A027 A030 A073 A075 A120 A121 A122 A123 A13A A730
        0042: 0011
        0044: 0104
        0068: 6226 6270
        006A: 0003 0005
        0070: 0001 0006
        0072: 000A 005E 005F 0061 0063 0065 0066 0068 006A 006B 006C 006D 006E 0070 0071
        0400: 0105 0115 0562 0563 0565
        2100: 0140
        3006: 0002
        3008: 0024 0025 0162 0164 0166 0168
        300A: 0002 022C 022E 0608 0619 0623 062A 067C 0734 0736 073A 0741 0742 0760 0783
        300C: 0127
        3010: 002D 0033 0034 0035 0038 0054''',
    'U': '''
        0000: 1001
        0002: 0003
        0004: 1511
        0008: 0014 0017 0018 0019 0058 1155 1195 3010
        0018: 1002 100B 2042
        0020: 000D 000E 0052 0200 9161 9164
        0028: 1199 1214
        003A: 0310
        0040: 0554 4023 A124 A171 A172 A402 DB0C DB0D
        0062: 0021
        0064: 0003
        0070: 031A 1101 1102
        0088: 0140
        0400: 0100
        3006: 0024 00C2
        300A: 0013 0054 0083 0609 0650 0700 0785
        3010: 0006 000B 0013 0015 0031 003B 006E 006F''',
    'X/Z': '''
        0008: 0022 0032 1110
        0010: 2203
        0032: 1060
        0040: 0555
        2200: 0002 0005
        3008: 0105
        300A: 00B2
        300E: 0008''',
    'X/D': '''
        0008: 0012 0021 0031 1072
        0018: 1030 1400 700A 700C 700E 9516 9517
        0040: A032 B020
        3008: 0054 0056 0250 0251
        300A: 0006 0007
        3010: 004C 004D 0056 0077''',
    'Z/D': '''
        0008: 0023 0033
        0010: 0020
        0018: 0010 9919
        0070: 0084''',
    'X/Z/D': '''
        0008: 0013 002A 0080 0082 1010 1070 1111
        0018: 1000''',
    'X/Z/U*': '''
        0008: 1140 2112''',
})

_DATES = frozenset(_read_table({'': '''
        0008: 0012 0013 0015 0020 0021 0022 0023 0024 0025 002A 0030 0031 0032 0033 0034 0035
              0106 0107
        0010: 21D0
        0012: 0086 0087
        0014: 407C 407E
        0016: 008D
        0018: 0027 0035 1012 1014 1042 1043 1072 1073 1078 1079 1200 1201 1202 1203 1204 1205
              700C 700E 9074 9151 9369 936A 9516 9517 9623 9701 9804 9919 A002
        0020: 3403 3405
        0032: 0032 0033 0034 0035 1000 1001 1010 1011 1040 1041 1050 1051
        0038: 001A 001B 001C 001D 0020 0021 0030 0032
        003A: 0314
        0040: 0002 0003 0004 0005 0244 0245 0250 0251 2004 2005 4005 4008 4010 4011 4050 4051
              4052 A023 A024 A030 A032 A033 A082 A110 A112 A120 A121 A122 A13A A192 A193 DB06
              DB07 E004
        0044: 0004 000B 0010 0104 0105
        0068: 6226 6270
        0070: 0082 0083
        0072: 000A 0061 0063 006B
        0100: 0420
        0400: 0105 0562
        2100: 0040 0050
        3006: 0008 0009 002D 002E
        3008: 0024 0025 0054 0056 0162 0164 0166 0168 0250 0251
        300A: 0006 0007 022C 022E 0736 073A 0741 0760
        300C: 0127
        300E: 0004 0005
        3010: 004C 004D 0085
        4008: 0100 0101 0108 0109 0112 0113'''}))

# Attributes of the table that stay: descriptions and patient characteristics
# (see the module's description).
_KEPT = frozenset((
    0x00081030, 0x0008103E, 0x00181030,             # study, series description; protocol name
    0x00180010,                                     # contrast agent
    0x00100040, 0x00101010, 0x00101020, 0x00101030,  # sex, age, size, weight
))

# Not in the table, and yet about the patient, the order or the hospital.
_ALSO_REMOVED = frozenset((
    0x00080051, 0x00100024, 0x00100026, 0x00100027,  # who issued a number, a group of patients
    0x00100033, 0x00100034, 0x00100035,             # birth and death in another calendar
    0x00181803,                                     # address of the time server
    0x00321031, 0x00321034,                         # who asked for the study
    0x00401006, 0x00401007, 0x00402006, 0x00402007,  # order numbers (retired)
    0x04000500,                                     # the original's values, encrypted
    0x21000160))
_ALSO_REMOVED_GROUPS = frozenset((
    0x0012,                     # an earlier trial, an earlier cleaning
    0x0038, 0x4010))            # the hospital stay; airport security
# Long texts and addresses that the table does not list go, but for these.
_KEPT_TEXTS = frozenset((0x00080120, 0x00620006, 0x00189080, 0x00281351))

# (creator, group, element & 0xFF): PS3.15 table E.3.10-1, diffusion only.
_SAFE_PRIVATE = frozenset((
    ('SIEMENS MR HEADER', 0x0019, 0x0C), ('SIEMENS MR HEADER', 0x0019, 0x0D),
    ('SIEMENS MR HEADER', 0x0019, 0x0E),
    ('Philips Imaging DD 001', 0x2001, 0x03), ('Philips Imaging DD 001', 0x2001, 0x04),
    ('GEMS_PARM_01', 0x0043, 0x39),
))

_PATIENT_NAME, _PATIENT_ID, _BIRTH_DATE = 0x00100010, 0x00100020, 0x00100030
_AGE, _SEX = 0x00101010, 0x00100040
_PIXEL_TAGS = (0x7FE00010, 0x7FE00008, 0x7FE00009)

# Written by us, or codes: not searched for the patient's name.
_NOT_SEARCHED = frozenset((
    0x00080005, 0x00080008, 0x00080060, 0x00100040, 0x00180015, 0x00185100, 0x00280004,
    0x00120062, 0x00120063, 0x00120064, 0x00280303))
_TEXT_VRS = frozenset(('AE', 'CS', 'LO', 'LT', 'PN', 'SH', 'ST', 'UC', 'UR', 'UT'))

# Attributes whose value identifies the patient or the examination.
_NUMBERS = frozenset((
    0x00080050, 0x00100020, 0x00101000, 0x00101090, 0x00102154, 0x00200010,
    0x00321070, 0x00380010, 0x00380060, 0x00400009, 0x00400253, 0x00401001,
    0x00402016, 0x00402017, 0x00080080, 0x00080081, 0x00101040, 0x001021F0))


# ─────────────────────────────────────────────────────────────
#  May there be text in the picture?
# ─────────────────────────────────────────────────────────────
# Modalities whose images come without the patient's name in the pixels.  Any
# other (US, ES, XC, OT, SC, DOC, SM, ...) is left out.
_PLAIN_MODALITIES = frozenset((
    'CT', 'MR', 'PT', 'NM', 'CR', 'DX', 'DR', 'MG', 'XA', 'RF', 'IO', 'PX',
    'SEG', 'RTDOSE', 'RTIMAGE'))
_CAPTURE_CLASS = '1.2.840.10008.5.1.4.1.1.7'        # Secondary Capture and its multi-frame kin
_CAPTURE_TYPE = re.compile(r'SCREEN|CAPTURE|REPORT|\bPROT\b|PROTOCOL|DOSE[ _]?(INFO|SUM)', re.I)
_CAPTURE_TEXT = re.compile(
    r'dose[\s_-]*(report|info|record|summary|sheet)|(patient|exam)[\s_-]*protocol|'
    r'screen[\s_-]*(save|shot|cap)|\bcapture|선량|캡[쳐처]', re.I)


def _values(elem):
    v = elem.value
    if v is None:
        return []
    return list(v) if elem.VM > 1 or isinstance(v, (list, MultiValue)) else [v]


def _texts(ds, tag):
    return [str(v).strip() for v in _values(ds[tag])] if tag in ds else []


def _filled(ds, tag):
    """Whether an attribute is there and has a value.  Many devices write what
    does not apply to an image as an empty attribute (Philips MR: a Conversion
    Type, as of a digitised film), so being there says nothing."""
    return tag in ds and not ds[tag].is_empty


# Ultrasound Image and Multi-frame Image Storage, today's and the retired ones.
_ULTRASOUND_CLASSES = frozenset('1.2.840.10008.5.1.4.1.1.' + x for x in ('6.1', '3.1', '6', '3'))


_ERASABLE = frozenset(('MONOCHROME2', 'PALETTE COLOR', 'RGB', 'YBR_FULL', 'YBR_FULL_422', 'YBR_ICT', 'YBR_RCT'))


def is_ultrasound(ds):
    return (''.join(_texts(ds, 0x00080060)[:1]).upper() in ('US', 'IVUS')
            and ''.join(_texts(ds, 0x00080016)[:1]) in _ULTRASOUND_CLASSES)


def image_regions(ds):
    """Where the image is on the picture of an ultrasound screen: rectangles
    (left, top, right, bottom), the last two not included.  () if the file does
    not say, or says something that cannot be."""
    rows, columns = (hvd._number(ds.get(k)) for k in ('Rows', 'Columns'))
    out, images = [], 0
    for r in ds.get('SequenceOfUltrasoundRegions') or ():
        box = [hvd._number(r.get(f'RegionLocation{k}')) for k in ('MinX0', 'MinY0', 'MaxX1', 'MaxY1')]
        if None in box:
            continue
        x0, y0, x1, y1 = map(int, box)
        if not (rows and columns and x1 <= columns and y1 <= rows):
            return ()                 # those of a larger picture: see hv_dicom.scale_between
        form = hvd._number(r.get('RegionSpatialFormat')) or 0
        if x1 > x0 and y1 > y0 and 1 <= form <= 5:      # 5: graphics, such as the colour bar
            out.append((x0, y0, min(x1 + 1, int(columns)), min(y1 + 1, int(rows))))
            images += form < 5
    return tuple(dict.fromkeys(out)) if images else ()


def why_not(ds):
    """'' when an image can be copied, REVIEW when it can after somebody has
    looked at it, else the reason to leave it out."""
    if not any(_filled(ds, t) for t in _PIXEL_TAGS) or not _filled(ds, 0x00280010):
        return R_NO_IMAGE
    if is_ultrasound(ds):             # what is burned in, and where, is seen in the review
        if (hvd._number(ds.get('BitsAllocated')) != 8 or hvd._number(ds.get('PixelRepresentation'))
                or ''.join(_texts(ds, 0x00280004)).upper() not in _ERASABLE or hvd.is_video(ds)):
            return R_KIND
        return REVIEW if image_regions(ds) else R_REGIONS
    if 'YES' in (t.upper() for t in _texts(ds, 0x00280301)):
        return R_MARKED
    sop_class = ''.join(_texts(ds, 0x00080016)[:1])
    if (sop_class == _CAPTURE_CLASS or sop_class.startswith(_CAPTURE_CLASS + '.')
            or _filled(ds, 0x00080064)                  # Conversion Type
            or any(_CAPTURE_TYPE.search(t) for t in _texts(ds, 0x00080008))
            or any(_CAPTURE_TEXT.search(t) for t in _texts(ds, 0x0008103E))):
        return R_CAPTURE
    if ''.join(_texts(ds, 0x00080060)[:1]).upper() not in _PLAIN_MODALITIES:
        return R_KIND
    if not ''.join(_texts(ds, 0x00280004)).upper().startswith('MONOCHROME'):
        return R_COLOUR
    # An overlay kept in unused bits of the pixels would stay there.
    for group in range(0x6000, 0x6020, 2):
        if _filled(ds, (group, 0x0010)) and not _filled(ds, (group, 0x3000)):
            return R_OVERLAY
    return ''


# ─────────────────────────────────────────────────────────────
#  Pictures of an ultrasound screen
# ─────────────────────────────────────────────────────────────
def _stored(args):
    """Pixels of one image or frame without the rescale of the header: what is
    black on the screen is 0 only there.  None if it cannot be read."""
    path, frame, source = (*args, None, None)[:3]
    return hvd._read_pixel_array(path, frame, source, (1.0, 0.0))


def erased_frame(args, keep, black=()):
    """One image or frame (args: hv_dicom._pixel_args) as it is in the copy:
    uint8, black outside `keep` and inside `black`, both lists of rectangles as
    image_regions() gives them.  None if it cannot be read.

    What is looked at in the review and what is written both come from here."""
    arr = _stored(args)
    if arr is None:
        return None
    arr = arr.astype(np.uint8, copy=False)
    out = np.zeros_like(arr)
    for x0, y0, x1, y1 in keep:
        out[y0:y1, x0:x1] = arr[y0:y1, x0:x1]
    for x0, y0, x1, y1 in black:
        out[y0:y1, x0:x1] = 0
    return out


def erased_picture(args, keep, black=(), white=255):
    """erased_frame() for the screen, as a worker task: (width, height, bytes).
    white: see _white.  A grey image that viewers show brighter than it is stored
    is made brighter here too, or text on it could be overlooked; but never so
    much that anything is cut off, which would hide text as well."""
    arr = erased_frame(args, keep, black)
    if arr is None:
        return None
    if arr.ndim == 2:
        white = max(white, int(arr.max()))
        if white < 255:
            arr = np.rint(arr * (255.0 / white)).astype(np.uint8)
    return arr.shape[1], arr.shape[0], arr.tobytes()


def _white(ds):
    """The stored value from which on viewers show white, by the window in the header."""
    try:
        center, width = hvd.header_window(ds)
        slope, intercept = hvd._rescale(ds)
        value = (center + width / 2 - intercept) / slope
        return value if 1 <= value < 255 else 255
    except (TypeError, ZeroDivisionError):
        return 255


def frames_of_file(path):
    """A worker task: what erased_picture() needs to read single frames of a
    file -> (number of frames, source or None, frames per second or None)."""
    images = hvd.images_of(*hvd._read_dicom_header(path))
    if not isinstance(images[0][1], hvd.Frame):
        return 1, None, None
    return len(images), images[0][1].source, images[0][1].rate


def _stamp(path):
    """To notice that a file is not the one that was looked at."""
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns


def _about_review(ds, path):
    return {'keep': image_regions(ds), 'stamp': _stamp(path), 'frames': hvd.frame_count(ds),
            'rows': int(ds.Rows), 'columns': int(ds.Columns), 'white': _white(ds)}


class _Stopped(Exception):
    """The user has stopped the copy."""


_LOSSY = re.compile(r'1\.2\.840\.10008\.1\.2\.4\.(50|51|81|91|203)')
# Colour tables, and the smallest and largest value of what the pixels were.
_OF_THE_OLD_PIXELS = (0x00280106, 0x00280107, 0x00281101, 0x00281102, 0x00281103, 0x00281199, 0x00281201,
                      0x00281202, 0x00281203, 0x00281221, 0x00281222, 0x00281223, 0x7FE00001, 0x7FE00002)


def _erase(ds, path, look, syntax, stop):
    """Give an ultrasound dataset the pixels that were approved in the review.
    A long clip takes a minute: `stop` is a file that exists once it is not wanted."""
    from openjpeg.utils import encode_buffer
    del ds.PixelData                             # read again below, a frame at a time
    frames = []
    for image in hvd.images_of(*hvd._read_dicom_header(path)):
        if stop and os.path.exists(stop):
            raise _Stopped
        arr = erased_frame(hvd._pixel_args(image), look['keep'], look['black'])
        colour = arr.ndim == 3
        frames.append(encode_buffer(
            arr.tobytes(), columns=arr.shape[1], rows=arr.shape[0], samples_per_pixel=3 if colour else 1,
            bits_stored=8, is_signed=False, photometric_interpretation=1 if colour else 2, use_mct=colour))
    for tag in _OF_THE_OLD_PIXELS:
        if tag in ds:
            del ds[tag]
    ds.SamplesPerPixel, ds.PhotometricInterpretation = (3, 'YBR_RCT') if colour else (1, 'MONOCHROME2')
    if colour:
        ds.PlanarConfiguration = 0
    elif 'PlanarConfiguration' in ds:
        del ds.PlanarConfiguration
    ds.BitsAllocated = ds.BitsStored = 8
    ds.HighBit, ds.PixelRepresentation = 7, 0
    ds.PixelData = encapsulate(frames)
    ds['PixelData'].VR = 'OB'
    ds['PixelData'].is_undefined_length = True
    if _LOSSY.fullmatch(syntax) and not _filled(ds, 0x00282110):
        ds.LossyImageCompression = '01'       # what was lost before stays lost
    kind = _texts(ds, 0x00080008)
    ds.ImageType = ['DERIVED', *(kind[1:] or ['PRIMARY'])]
    ds.BurnedInAnnotation = 'NO'
    ds.DeidentificationMethod = [*ds.DeidentificationMethod, 'Screen around the image erased, result looked at']
    ds.DeidentificationMethodCodeSequence.append(_code_item('113101', 'Clean Pixel Data Option'))


def _is_black(path, look):
    """Read a written copy back: can it be decoded, and is it black where it
    should be?  Of a clip three frames: decoding takes as long as all the rest."""
    images = hvd.images_of(*hvd._read_dicom_header(path))
    for k in sorted({0, len(images) // 2, len(images) - 1}):
        arr = _stored(hvd._pixel_args(images[k]))
        if arr is None:
            return False
        out = arr.any(axis=2) if arr.ndim == 3 else arr != 0
        for x0, y0, x1, y1 in look['black']:
            if out[y0:y1, x0:x1].any():
                return False
        for x0, y0, x1, y1 in look['keep']:
            out[y0:y1, x0:x1] = False
        if out.any():
            return False
    return True


# ─────────────────────────────────────────────────────────────
#  What identifies this patient
# ─────────────────────────────────────────────────────────────
def _norm(text):
    return unicodedata.normalize('NFC', str(text)).casefold()


def _readings(value):
    """A text as decoded, and as it reads when its character set was declared
    wrongly (common with Korean names)."""
    s = _norm(value)
    fixed = _norm(_dicom_text(value))
    return (s,) if fixed == s else (s, fixed)


def _date_forms(value, short):
    m = re.match(r'\s*((?:19|20)\d\d)[.\-/]?(\d\d)[.\-/]?(\d\d)', str(value))
    if not m:
        return []
    y, mo, d = m.groups()
    forms = [y + mo + d] + [f"{y}{sep}{mo}{sep}{d}" for sep in '-./']
    return forms + [y[2:] + mo + d] if short else forms


def _walk(ds):
    """Every element, those inside sequences included."""
    for elem in ds:
        if elem.VR == 'SQ':
            for item in elem.value or ():
                yield from _walk(item)
        else:
            yield elem


def _names(elem):
    """The words of each spelling in a person's name: KIM^YOUNG HEE=金英姬=김영희."""
    for value in _values(elem):
        for s in _readings(value):
            for group in s.split('='):
                yield [w for w in re.split(r'[\^\s,]+', group) if w]


def _identifiers(ds):
    """Texts that must not be found in the copy, taken from the original."""
    out = set()
    for elem in _walk(ds):
        tag, vr = int(elem.tag), elem.VR
        if elem.tag.is_private:
            continue
        if vr == 'PN':
            for words in _names(elem):
                for w in words + [''.join(words)]:
                    if len(w) >= (3 if w.isascii() else 2):
                        out.add(w)
        elif tag in _NUMBERS:
            for value in _values(elem):
                out.update(s for s in (r.strip() for r in _readings(value)) if len(s) >= 4)
        elif vr in ('DA', 'DT'):
            for value in _values(elem):
                out.update(_date_forms(value, tag in (_BIRTH_DATE, 0x00080020)))
    return frozenset(out)


# Whatever the original holds: resident registration, mobile phone, e-mail
# address, a UID written as text.
_ALWAYS = (r'(?<!\d)\d{6}[-\s]?[1-8]\d{6}(?!\d)|(?<!\d)01\d[-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)|'
           r'[\w.+-]+@[\w-]+\.\w|(?<![\d.])\d+(?:\.\d+){6,}')


@functools.lru_cache(maxsize=64)
def _pattern(identifiers):
    parts = [_ALWAYS]
    for s in sorted(identifiers, key=len, reverse=True):
        p = re.escape(s)
        if s.isdigit():
            p = rf'(?<!\d){p}(?!\d)'
        elif s.isascii():             # LEE is a name, SLEEP is not
            p = rf'(?<![0-9a-z]){p}(?![0-9a-z])'
        parts.append(p)
    return re.compile('|'.join(parts))


# ─────────────────────────────────────────────────────────────
#  Texts that people typed
# ─────────────────────────────────────────────────────────────
# What may tell who the patient is besides what the header holds: dates in the
# ways they are written, numbers as long as a patient ID, phone and pathology
# numbers, and an age over 90 (see _age).  Laboratory values and references to
# papers are long numbers, too, and belong in such a text.
_Y, _M, _D = r'(?:19|20)\d\d', r'(?:1[0-2]|0?[1-9])', r'(?:3[01]|[12]\d|0?[1-9])'
_MM, _DD = r'(?:1[0-2]|0[1-9])', r'(?:3[01]|[12]\d|0[1-9])'
_MONTH = (r'(?<![a-z])(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|'
          r'aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|enero|febrero|'
          r'marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)(?![a-z])')
_TH, _OF = r'(?:st|nd|rd|th)?', r'(?:(?:of|del?)\s+)?'
_UNIT = (r'\s?(?:%|[x×]\s?10|[kmµμnpu]?i?u\s?/|[kmµμ]?iu(?![a-z])|copies|cells|[kmµμunpf]?g(?![a-z])|'
         r'/\s?(?:[mµμud]?l|mm|cm|hpf)(?![a-z])|(?:[mµμ]?m|cm|m?l|m?s|hu|percent)(?![a-z]))')
_VALUE = rf'(?!\d|{_UNIT})'                      # the end of a number that is no measurement
# What makes the number after it a value, a reference or a version.
_NO_ID = re.compile(r'(?:nct|kct|pmc|pmid|doi|dna|rna|afp|pivka(?:-ii)?|ca\s?19-9|ca-?\s?125|cea|psa|'
                    r'wbc|rbc|plt|platelets?|백혈구|적혈구|혈소판|rads|version|ver|(?<![a-z])v)[\s:=.수은는이가]{0,4}v?$')
# Names that are words, too, and tell something only together with another one.
_WORDS = frozenset((
    'min', 'max', 'sec', 'sun', 'young', 'long', 'short', 'low', 'high', 'may', 'april', 'june', 'august',
    'song', 'hand', 'head', 'bone', 'neck', 'foot', 'white', 'black', 'brown', 'green', 'gray', 'grey',
    'wall', 'case', 'page', 'field', 'small', 'little', 'rose', 'stone', 'wood', 'the', 'and', 'for'))
_IN_TEXTS = re.compile('|'.join((
    rf'(?<!\d){_Y}\s?[-./]\s?{_M}(?:\s?[-./]\s?{_D})?(?!\d)',              # 2025-03-15, 2025.3
    rf'(?<!\d)(?:{_Y}|\d\d){_MM}{_DD}{_VALUE}',                            # 20250315, 250315
    rf"(?<![\d.])\d\d(?P<s>[-./]){_M}(?P=s){_D}{_VALUE}",                  # 25.3.15
    rf"['’`]\d\d\s?\.\s?{_M}(?:\s?\.\s?{_D})?(?!\d)",                      # '25.3
    rf'(?<!\d)\d\d?(?P<t>[-./])\d\d?(?P=t){_Y}(?!\d)',                     # 15/03/2025
    rf'(?<!\d)(?:19|20)?\d\d\s?[년年]\s?{_M}\s?[월月](?:\s?{_D}\s?[일日])?',      # 2025년 3월
    rf'(?<!\d){_M}\s?[월月]\s?{_D}\s?[일日]',                                # 3월 15일
    rf'(?<!\d){_D}{_TH}[-\s./,]{{0,3}}{_OF}{_MONTH}[-\s./,]{{0,3}}{_OF}{_Y}(?!\d)',    # 15 March 2025
    rf"(?<!\d){_D}[-\s./]?{_MONTH}[-\s./,]{{0,2}}'?\d\d(?!\d)",            # 15-Mar-25
    rf'{_MONTH}[-\s./,]{{0,3}}{_OF}(?:{_D}{_TH}[-\s./,]{{1,3}})?{_Y}(?!\d)',           # March 15, 2025
    rf'(?<!\d){_Y}[-\s./,]{{0,2}}{_MONTH}(?:[-\s./]{{1,2}}{_D}(?!\d))?',   # 2025 March
    rf'{_MONTH}\.?\s+{_D}{_TH}(?![\d]|\.\d|{_UNIT})',                      # March 15
    rf'(?<![\d.]){_D}{_TH}\s+{_OF}{_MONTH}',                               # 15 March
    rf'(?<![\d.])\d{{7,}}{_VALUE}',
    r'(?<!\d)(?:\+?82[-.\s]?\d|0\d)\d?[-.)\s]\s?\d{3,4}[-.\s]\d{4}(?!\d)',  # 02-2072-1234
    r'(?<![0-9a-z])[a-z]{1,3}[-\s]?(?:1[5-9]|2\d)-\d{4,}(?!\d)',           # S26-12345
    r'(?<!\d)(?:9[1-9]|1[0-2]\d)\s?(?:세|살|歳|岁|años|y\.?\s?/?o(?![a-z])|[-\s]?(?:years?|yrs?)[-\s]old)',
    r'(?<![a-z])aged?\s(?:9[1-9]|1[0-2]\d)(?!\d)',
    r'(?<![\d.])(?<!tc)(?<!tc[-\s])(?:(?:9[1-9]|10\d)(?:\s?/\s?)?|9[1-9]\s)[mf](?![a-z/]|[-\s]?tc)',   # 93M
    r'(?<![0-9a-z])[mf]\s?/\s?(?:9[1-9]|1[01]\d)(?!\d)',                   # F/93
)))


def _names_in_texts(elem):
    """A person's name in the ways it is written in a text.  Of a Korean one
    the whole of it, or a part with 님 or 씨: 지연, 하나 and 정상 are names and
    words.  Of one in Latin letters each word that is no other word, or two."""
    for words in _names(elem):
        name = ''.join(words)
        if re.fullmatch('[가-힣]{2,5}', name):
            yield name
            if len(name) >= 3:
                yield from (name[0] + '씨', name[1:] + '씨', name[1:] + '님')
            continue
        for w in words + [name]:
            if len(w) >= (3 if w.isascii() else 2) and w not in _WORDS:
                yield w
        for a, b in zip(words, words[1:]):
            if a.isascii() and b.isascii() and len(a + b) >= 4:
                yield f'{a} {b}'
                if len(words) == 2:
                    yield f'{b} {a}'


def text_identifiers(ds):
    """What to look for in a text that somebody typed about a study, from the
    header of one of its images: as for the copies, but names as in
    _names_in_texts, and besides the hospital's name for short, numbers without
    the zeros in front, and the days without their year or with it at the end
    ('12/24', '12/24/26')."""
    words, out = set(), set()
    for elem in _walk(ds):
        if elem.VR == 'PN' and not elem.tag.is_private:
            words.update(w for name in _names(elem) for w in name + [''.join(name)])
            out.update(_names_in_texts(elem))
    out |= _identifiers(ds) - words
    out.update([s.lstrip('0') for s in out if s.isdigit() and len(s.lstrip('0')) >= 5])
    for s in (r.strip() for t in _texts(ds, 0x00080080) for r in _readings(t)):
        m = (re.match(r'(.{2,}?대)(?:학교?)?(?:\s*부속)?\s*(?:병원|의료원)', s)
             or re.match(r'(.{3,}?)\s*(?:종합병원|병원|의료원)', s)
             or re.match(r'(.*?[a-z]{3}\s.*?[a-z]{3}.*?)[\s,]+(?:university\s+)?'
                         r'(?:hospital|medical cent(?:er|re)|clinic)(?![a-z])', s))
        if m:
            out.add(m[1])
    for tag in (0x00080020, _BIRTH_DATE):
        day = _day(ds, tag)
        if day:
            for md in (f"{day[1]}/{day[2]}", f"{day[1]:02d}/{day[2]:02d}"):
                out.update((md, f"{md}/{day[0] % 100:02d}"))
    return out


@functools.lru_cache(maxsize=64)
def _text_pattern(identifiers):
    """Like _pattern, for the ways in which people write these: 김 영희 for a
    name, 7234-5678 for a number, or only the digits of X-990017."""
    parts = [_ALWAYS]
    for s in sorted(identifiers, key=len, reverse=True):
        core = re.sub('[^0-9a-z]', '', s)
        if not s.isascii():
            # not the 아주대 of a hospital in 아주 대형 종괴
            spaced = len(s) >= 3 and not s.endswith('대') and not re.search(r'\s', s)
            parts.append(r'\s*'.join(map(re.escape, s)) if spaced else re.escape(s))
        elif not re.search(r'\d', s):
            words = r'[-,.\s]{0,2}'.join(map(re.escape, s.split(' ')))
            parts.append(rf'(?<![0-9a-z]){words}(?![0-9a-z])')
        elif len(core) >= 5:
            spread = r'[-./\s]?'.join(core)
            parts.append(rf'(?<![0-9a-z]){spread}(?!\d)')
            parts += [rf'(?<!\d){run}(?!\d)' for run in re.findall(r'\d{5,}', s)]
        else:                             # not in 1234.5 or 1/5/10
            parts.append(rf'(?<![\d/])(?<!\d\.){re.escape(s)}(?![\d]|[./]\d)')
    return re.compile('|'.join(parts))


def _means_something_else(word, before):
    """Whether what looks like a date, an age or a patient's number is none."""
    if re.fullmatch(r'[\d.]+', word):                    # AFP: 1200000, LI-RADS v2018.12
        return bool(_NO_ID.search(before))
    if re.fullmatch(r'\d+\s?m|\d+\sf', word):            # metres
        return True
    month = re.search(_MONTH, word.casefold())
    if not month:
        return False
    written = word[slice(*month.span())]
    if written == 'may':                                 # may 10 percent, but may 2025
        return not re.match(rf'\W{{0,3}}{_Y}', word[month.end():])
    if re.search(_Y, word):
        return False
    # OCT, MAR and SEP are techniques as well: without a year only 'Oct 3'
    return (len(re.findall(r'\d+', word)) == 1 and len(month[0]) <= 4
            and month[0] not in ('june', 'july', 'mayo') and written != written.capitalize())


def found_in_text(text, identifiers):
    """What in a typed text may tell who the patient is -> the words found, []
    if none.  It cannot find everything: nicknames, occupations, other people
    and places, or a name that the header has in another script."""
    text = unicodedata.normalize('NFC', text)
    low = _norm(text)
    if len(low) != len(text):                    # German ß
        text = low
    spans = [m.span() for m in _text_pattern(frozenset(identifiers)).finditer(low)]
    spans += [m.span() for m in _IN_TEXTS.finditer(low)
              if not _means_something_else(text[m.start():m.end()], low[:m.start()])]
    out, end = [], 0
    for a, b in sorted(spans, key=lambda x: (x[0], -x[1])):      # the same words found twice
        if a >= end:
            out.append(text[a:b])
            end = b
    return list(dict.fromkeys(out))


def _leaks(elem, pattern):
    if elem.VR not in _TEXT_VRS or int(elem.tag) in _NOT_SEARCHED:
        return False
    return any(pattern.search(s) for v in _values(elem) if v != _DUMMY for s in _readings(v))


def _drop_leaks(ds, pattern):
    for elem in list(ds):
        if elem.VR == 'SQ':
            for item in elem.value or ():
                _drop_leaks(item, pattern)
        elif _leaks(elem, pattern):
            del ds[elem.tag]


# ─────────────────────────────────────────────────────────────
#  Cleaning
# ─────────────────────────────────────────────────────────────
def new_uid(secret, uid):
    """The UID that stands for `uid` in one set of copies: always the same, and
    not to be traced back without the set's secret."""
    digest = hmac.new(secret, str(uid).strip().encode('utf-8', 'replace'), hashlib.sha256).digest()
    return f"2.25.{int.from_bytes(digest[:16], 'big')}"


def shift_date(value, days):
    """'20260315...' -> the same with the date moved, '' if it is not a full date."""
    m = re.fullmatch(r'\s*(\d{4})[.\-/]?(\d\d)[.\-/]?(\d\d)([\d.]*(?:[+-]\d{4})?)\s*', str(value))
    if not m:
        return ''
    try:
        d = date(int(m[1]), int(m[2]), int(m[3])) + timedelta(days=days)
    except (ValueError, OverflowError):
        return ''
    return f"{d.year:04d}{d.month:02d}{d.day:02d}{m[4]}"


_DUMMY = 'ANONYMIZED'
_DUMMIES = {'DA': '19000101', 'DT': '19000101000000', 'TM': '000000', 'IS': '0', 'DS': '0',
            'AS': '000Y', 'UR': 'about:blank', 'FL': 0.0, 'FD': 0.0, 'SL': 0, 'SS': 0, 'UL': 0,
            'US': 0, 'SV': 0, 'UV': 0, 'OB': b'\0\0', 'OW': b'\0\0'}


def _keeps_class(tag):
    """UIDs that name a kind of thing, not this patient's thing."""
    word = dictionary_keyword(tag) if dictionary_has_tag(tag) else ''
    return bool(re.search(r'SOPClass|TransferSyntax|CodingSchemeUID|ContextUID|MappingResourceUID',
                          word))


def _action(tag, vr, many, days):
    """What to do with a public attribute; 'M' = move the date, 'K' = keep."""
    listed = _ACTIONS.get(tag)
    if tag in _KEPT:
        return 'K'
    if vr in ('DA', 'DT', 'TM') and days is not None and (listed is None or tag in _DATES):
        return 'K' if vr == 'TM' else 'M'
    if listed is None:
        if vr == 'UI':
            return 'K' if _keeps_class(tag) else 'U'
        if tag in _KEPT_TEXTS:
            return 'K'
        return 'X' if vr in ('PN', 'DA', 'DT', 'TM', 'LT', 'ST', 'UT', 'UR') else 'K'
    if listed == 'X/Z/U*':
        return 'U'
    return listed.split('/')[-1 if many else 0]


def _safe_private(ds):
    """Tags of the private elements of this dataset (not below it) that stay."""
    keep = set()
    for tag in ds.keys():
        if not tag.is_private or tag.is_private_creator:
            continue
        owner = Tag(tag.group, tag.element >> 8)
        if owner not in ds:
            continue
        creator = str(ds[owner].value).strip()
        if (creator, tag.group, tag.element & 0xFF) in _SAFE_PRIVATE:
            value = ds[tag].value
            if len(str(value)) <= 200 and ds[tag].VR != 'SQ':
                keep.update((tag, owner))
    return keep


def _clean(ds, secret, days, many):
    keep = _safe_private(ds)
    for tag in list(ds.keys()):
        group = tag.group
        if tag.is_private:
            if tag not in keep:
                del ds[tag]
            continue
        if (tag.element == 0 or group <= 0x0004 or 0x5000 <= group <= 0x50FF
                or 0x6000 <= group <= 0x60FF
                or group in _ALSO_REMOVED_GROUPS or int(tag) in _ALSO_REMOVED
                or not (dictionary_has_tag(tag) or int(tag) in _ACTIONS)):
            del ds[tag]
            continue
        if int(tag) in _PIXEL_TAGS:
            continue
        elem = ds[tag]
        vr = elem.VR
        act = _action(int(tag), vr, many, days)
        if act == 'X' or vr == 'UN':
            del ds[tag]
        elif vr == 'SQ':
            if act == 'D':
                del ds[tag]                                # nothing true to put there
            elif act == 'Z':
                elem.value = []
            else:
                for item in elem.value or ():
                    _clean(item, secret, days, many)
        elif act == 'Z':
            elem.value = None if vr not in _TEXT_VRS else ''
        elif act == 'U' or (act == 'D' and vr == 'UI'):
            new = [v if str(v).startswith('1.2.840.10008.') else new_uid(secret, v)
                   for v in _values(elem) if str(v).strip()]
            elem.value = new if len(new) != 1 else new[0]
        elif act == 'D':
            if vr in _DUMMIES or vr in _TEXT_VRS:
                elem.value = _DUMMIES.get(vr, _DUMMY)
            else:
                del ds[tag]
        elif act == 'M':
            new = [shift_date(v, days) for v in _values(elem)]
            elem.value = new if len(new) > 1 else (new or [''])[0]


def _day(ds, tag):
    """A date of the original as (year, month, day), None unless it is one:
    00000000 is often written where nothing is known."""
    m = re.match(r'(\d{4})\D?(\d\d)\D?(\d\d)', ''.join(_texts(ds, tag)[:1]))
    try:
        return date(*map(int, m.groups())).timetuple()[:3] if m else None
    except ValueError:
        return None


def _age(ds):
    """PatientAge for the copy, from the dates of the original if it has none."""
    text = ''.join(_texts(ds, _AGE)[:1]).upper()
    if not re.fullmatch(r'\d{1,3}[YMWD]', text):
        b, w = _day(ds, _BIRTH_DATE), _day(ds, 0x00080020)
        if not b or not w:
            return ''
        years = w[0] - b[0] - (w[1:] < b[1:])
        if years < 0 or years > 130:
            return ''
        months = (w[0] - b[0]) * 12 + w[1] - b[1] - (w[2] < b[2])
        text = f"{years}Y" if years >= 2 else f"{months}M"
    n = int(text[:-1])
    if text[-1] == 'Y' and n > 89:
        n = 90
    return f"{n:03d}{text[-1]}"


def _code_item(value, meaning):
    item = Dataset()
    item.CodeValue = value
    item.CodingSchemeDesignator = 'DCM'
    item.CodeMeaning = meaning
    return item


def anonymize(ds, job, series_uid, sop_uid):
    """Turn a dataset into its de-identified self -> the pattern of what must
    not be found in it.

    job: 'secret', 'code' (the patient's new name and number), 'days' (how far
    dates move; None removes them), 'study_uid'.  The UIDs are the original's."""
    pattern = _pattern(_identifiers(ds))
    age = _age(ds)
    sex = ''.join(_texts(ds, _SEX)[:1]).upper()
    secret, days = job['secret'], job['days']
    _clean(ds, secret, days, 'SharedFunctionalGroupsSequence' in ds)
    _drop_leaks(ds, pattern)

    ds.PatientName = ds.PatientID = job['code']
    ds.PatientBirthDate = ''
    ds.PatientSex = sex if sex in ('M', 'F', 'O') else ''
    if age:
        ds.PatientAge = age
    elif _AGE in ds:
        del ds[_AGE]
    ds.StudyInstanceUID = new_uid(secret, job['study_uid'])
    ds.SeriesInstanceUID = new_uid(secret, series_uid)
    ds.SOPInstanceUID = new_uid(secret, sop_uid)
    ds.PatientIdentityRemoved = 'YES'
    ds.DeidentificationMethod = [
        PROFILE, 'Dates removed' if days is None else 'Dates moved, per patient',
        'Descriptions kept after a search for identifiers']
    codes = [('113100', 'Basic Application Confidentiality Profile'),
             ('113105', 'Clean Descriptors Option'),
             ('113108', 'Retain Patient Characteristics Option')]
    if days is not None:
        codes.insert(2, ('113107', 'Retain Longitudinal Temporal Information Modified Dates Option'))
    if any(e.tag.is_private for e in _walk(ds)):
        codes.append(('113111', 'Retain Safe Private Option'))
    ds.DeidentificationMethodCodeSequence = [_code_item(*c) for c in codes]
    ds.LongitudinalTemporalInformationModified = 'REMOVED' if days is None else 'MODIFIED'
    return pattern


def _passes(path, job, pattern):
    """Read a written copy back: does it hold anything it should not?"""
    ds = pydicom.dcmread(path, stop_before_pixels=True)
    if (str(ds.PatientName) != job['code'] or str(ds.PatientID) != job['code']
            or ds.StudyInstanceUID != new_uid(job['secret'], job['study_uid'])):
        return False

    def fine(d, top):
        safe = _safe_private(d)
        for elem in d:
            tag = elem.tag
            if tag.is_private:
                if tag not in safe:
                    return False
            elif 0x5000 <= tag.group <= 0x50FF or 0x6000 <= tag.group <= 0x60FF:
                return False
            elif int(tag) in _NOT_SEARCHED:
                continue                                 # our own words among them
            elif elem.VR == 'SQ':
                if not all(fine(item, False) for item in elem.value or ()):
                    return False
            elif top and int(tag) in (_PATIENT_NAME, _PATIENT_ID):
                continue
            elif elem.VR == 'PN' and str(elem.value or '') not in ('', _DUMMY):
                return False
            elif _leaks(elem, pattern):
                return False
        return True
    return fine(ds, True)


# ─────────────────────────────────────────────────────────────
#  Files
# ─────────────────────────────────────────────────────────────
def _transfer_syntax(ds):
    meta = getattr(ds, 'file_meta', None)
    uid = getattr(meta, 'TransferSyntaxUID', None) if meta is not None else None
    if uid:
        return uid
    implicit, little = ds.original_encoding
    if implicit:
        return ImplicitVRLittleEndian
    return ExplicitVRLittleEndian if little else ExplicitVRBigEndian


def _one_file(path, sop_uid, series_uid, job):
    """-> 'new', 'old' (it was there), 'failed', one of SKIPPED, or what is
    needed to look at an ultrasound image first, as a dict.  OSError only for
    trouble on the side of the copies."""
    look = job.get('reviewed', {}).get(path)
    try:
        ds = pydicom.dcmread(path, force=True)
        reason = why_not(ds)
        if reason and reason != REVIEW:
            return reason
        # The file may have been replaced since the library read it: another
        # patient's images must not go out under this one's number.
        uid = ''.join(_texts(ds, 0x0020000D)[:1])
        own = ''.join(_texts(ds, 0x00080018)[:1])
        if (uid and uid != job['study_uid']) or (sop_uid and own != sop_uid):
            return 'failed'
        if reason == REVIEW:
            if look is None:
                return _about_review(ds, path)
            if (look['stamp'], look['keep']) != (_stamp(path), image_regions(ds)):
                return 'failed'                              # not what was looked at
        else:
            look = None
        if not sop_uid:                       # none in the file: from its content
            with open(path, 'rb') as f:
                sop_uid = hashlib.sha256(f.read()).hexdigest()
        syntax = _transfer_syntax(ds)
        pattern = anonymize(ds, job, series_uid, sop_uid)
        if look:
            _erase(ds, path, look, syntax, job.get('stop'))
            syntax = JPEG2000Lossless
        meta = FileMetaDataset()              # the old one names stations and programs
        meta.MediaStorageSOPClassUID = ds.SOPClassUID
        meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        meta.TransferSyntaxUID = syntax
        ds.file_meta = meta
        ds.preamble = b'\0' * 128
        folder = os.path.join(job['folder'], hvc.series_dir_name(
            _number(ds), ds.get('SeriesDescription', '') or '', ds.SeriesInstanceUID))
    except _Stopped:
        raise
    except Exception:
        return 'failed'
    final = os.path.join(folder, hvc.file_name(ds.SOPInstanceUID))
    if os.path.exists(final):
        return 'old'
    os.makedirs(folder, exist_ok=True)
    tmp = hvc.part_name(folder, job['run'])
    try:
        try:
            ds.save_as(tmp, enforce_file_format=True)
            ok = hvc.when_free(_passes, tmp, job, pattern) and (not look or _is_black(tmp, look))
        except OSError:
            raise
        except Exception:
            ok = False
        if not ok:
            return 'failed'
        hvc.when_free(os.replace, tmp, final)
        return 'new'
    finally:
        hvc.remove_quietly(tmp)


def _number(ds):
    try:
        return int(ds.SeriesNumber)
    except (AttributeError, TypeError, ValueError):
        return None


def anonymize_files(job, items):
    """One worker task.  items: (path, SOP instance UID or None, series UID),
    the original's.  -> (what became of each, None or (errno, text) of the
    trouble that ended it early).  Fewer than the items if it was stopped.

    The error's own text is not passed on: it holds the path."""
    out = []
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')       # pydicom quotes values in its warnings
        for path, sop_uid, series_uid in items:
            try:
                out.append(_one_file(path, sop_uid, series_uid, job))
            except _Stopped:
                break
            except OSError as exc:
                return out, (exc.errno, exc.strerror or type(exc).__name__)
    return out, None


def anonymize_studies(root, plans, start, undo, run, is_cancelled=lambda: False, progress=None,
                      stop_file=''):
    """Like hv_collection.copy_studies, for an anonymised collection.

    start(plan) is called before a study's first file: it gives the patient a
    number and makes the study's folder, and fills in 'code', 'days' and 'dir'.
    undo(plan) takes that back when all of the study's files were looked at and
    none could go in.  A study that was stopped keeps its number: should the
    next patient get it as well, two people would become one.
    run(work, items, is_cancelled, long) yields (offset, work(batch)) for batches
    of the items; when it has ended, or been closed, no batch is being worked on.
    long: each of the items takes long (the frames of a clip are compressed).
    The result has 'skipped' besides: [(plan, series UID, reason, images)], and
    'review', the ultrasound images that somebody has to look at before they can
    go in: [{'plan', 'series', 'file' (that of the plan) and _about_review()}].
    They go in when the plan has 'reviewed': {path: 'keep', 'stamp' and 'black'}.
    stop_file: exists once is_cancelled() is true, for the workers."""
    res = hvc.new_result()
    res['skipped'], res['review'] = [], []
    todo = hvc.missing_files(root, plans, res, is_cancelled)
    total = sum(len(files) for _p, files in todo)
    done = 0
    if progress:
        progress(0, total)
    try:
        if res['cancelled'] or not hvc.has_room(root, res, total):
            return res
        for plan, files in todo:
            if not files:
                continue
            if is_cancelled():
                res['cancelled'] = True
                return res
            start(plan)
            job = {'folder': os.path.join(root, plan['dir']), 'study_uid': plan['source_uid'],
                   'code': plan['code'], 'days': plan['days'], 'secret': plan['secret'],
                   'run': hvc.RUN, 'reviewed': plan.get('reviewed', {}), 'stop': stop_file}
            items = [(f['path'], f['source_sop'], f['series']) for f in files]
            copied, left_out, seen, troubles = 0, {}, 0, []

            def stop(troubles=troubles):
                return bool(troubles) or is_cancelled()
            try:
                with contextlib.closing(run(functools.partial(anonymize_files, job),
                                            items, stop, 'reviewed' in plan)) as batches:
                    for offset, (outcomes, trouble) in batches:
                        for k, what in enumerate(outcomes, offset):
                            series = items[k][2]
                            if isinstance(what, dict):
                                res['review'].append({**what, 'plan': plan, 'series': series,
                                                      'file': files[k]})
                            elif what in SKIPPED:
                                left_out[series, what] = left_out.get((series, what), 0) + 1
                            else:
                                res[what] += 1
                                copied += what != 'failed'
                        seen += len(outcomes)
                        done += len(outcomes)
                        if trouble:             # not out of the loop yet: other batches
                            troubles.append(trouble)            # are still being written
                        if progress:
                            progress(done, total)
            finally:
                res['left'] += hvc.drop_parts(job['folder'])
                hvc.drop_empty_dirs(job['folder'])
                if seen == len(items) and not copied:
                    undo(plan)
                res['skipped'] += [(plan, s, why, k) for (s, why), k in left_out.items()]
            if troubles:
                raise OSError(*troubles[0])
            if seen < len(items):
                res['cancelled'] = True
                return res
        if res['review'] and is_cancelled():      # during the last batch: there is more to do,
            res['cancelled'] = True               # but it is not wanted
    except OSError as exc:
        res['error'] = hvc.stop_reason(exc)
    return res
