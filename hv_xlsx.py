"""One table as an Excel workbook.

Excel guesses when it opens a CSV file: the patient ID 00123456 becomes
123456, a 16-digit accession number 2.03E+15.  In a workbook each cell says
that it is text.

Standard library only, no Qt.
"""

import io
import re
import unicodedata
import zipfile
from xml.sax.saxutils import escape

_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
_PKG = 'http://schemas.openxmlformats.org/package/2006'
_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.'
_NOT_XML = re.compile('[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]')

_PARTS = {
    '[Content_Types].xml':
        f'<Types xmlns="{_PKG}/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        f'<Override PartName="/xl/workbook.xml" ContentType="{_TYPE}sheet.main+xml"/>'
        f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{_TYPE}worksheet+xml"/>'
        f'<Override PartName="/xl/styles.xml" ContentType="{_TYPE}styles+xml"/></Types>',
    '_rels/.rels':
        f'<Relationships xmlns="{_PKG}/relationships"><Relationship Id="rId1" '
        f'Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
    'xl/workbook.xml':
        f'<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><sheets>'
        '<sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>',
    'xl/_rels/workbook.xml.rels':
        f'<Relationships xmlns="{_PKG}/relationships">'
        f'<Relationship Id="rId1" Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/>'
        f'<Relationship Id="rId2" Type="{_REL}/styles" Target="styles.xml"/></Relationships>',
    # cell formats: 0 the default, 1 text ('@', number format 49), 2 the same in bold
    'xl/styles.xml':
        f'<styleSheet xmlns="{_MAIN}">'
        '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
        '</cellStyleXfs><cellXfs count="3">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
        '<xf numFmtId="49" fontId="1" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" '
        'applyFont="1"/></cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        '</styleSheet>',
}


def _column(n):
    """0 -> A, 26 -> AA"""
    name = ''
    n += 1
    while n:
        n, k = divmod(n - 1, 26)
        name = chr(65 + k) + name
    return name


def _width(text):
    """Of a text in a column, in characters; Korean, Chinese and Japanese ones count twice."""
    return sum(2 if unicodedata.east_asian_width(c) in 'WF' else 1 for c in text)


def workbook(rows):
    """The .xlsx file, as bytes, of rows of text.  The first row is the heading."""
    rows = [[_NOT_XML.sub('', '' if v is None else str(v)) for v in row] for row in rows]
    n_columns = max(map(len, rows))
    lines = []
    for r, row in enumerate(rows, 1):
        cells = ''.join(
            f'<c r="{_column(c)}{r}" s="{2 if r == 1 else 1}" t="inlineStr">'
            f'<is><t xml:space="preserve">{escape(v)}</t></is></c>'
            for c, v in enumerate(row) if v)
        lines.append(f'<row r="{r}">{cells}</row>')
    widths = [max(_width(row[c]) for row in rows if c < len(row)) for c in range(n_columns)]
    cols = ''.join(f'<col min="{c}" max="{c}" width="{min(max(w, 6), 70) + 2}" customWidth="1"/>'
                   for c, w in enumerate(widths, 1))
    everything = f'A1:{_column(n_columns - 1)}{len(rows)}'
    sheet = (
        f'<worksheet xmlns="{_MAIN}"><sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        f'</sheetView></sheetViews><cols>{cols}</cols><sheetData>{"".join(lines)}</sheetData>'
        # no green corners for numbers kept as text: they are meant to be
        f'<ignoredErrors><ignoredError sqref="{everything}" numberStoredAsText="1"/>'
        '</ignoredErrors></worksheet>')
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, xml in {**_PARTS, 'xl/worksheets/sheet1.xml': sheet}.items():
            z.writestr(name, _XML + xml)
    return out.getvalue()
