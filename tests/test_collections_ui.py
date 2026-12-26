"""Tests for collections on the library page.  Runs without a display."""

import csv
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from concurrent.futures import Future
from datetime import date, timedelta
from unittest import mock
from xml.etree import ElementTree

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from PyQt6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
    from PyQt6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox
    import hv_library_ui
    from hv_library_ui import LibraryPage, _LeftOutDialog, _NewCollectionDialog
    HAVE_QT = True
except ImportError:
    HAVE_QT = False
import hv_anonymize as hva                          # noqa: E402
import hv_collection as hvc                         # noqa: E402
import hv_xlsx                                      # noqa: E402
from hv_library import Library                      # noqa: E402
from make_dicom import write_study                  # noqa: E402


def cells(path):
    """The text in a workbook written by hv_xlsx, row by row."""
    ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    with zipfile.ZipFile(path) as z:
        sheet = ElementTree.fromstring(z.read('xl/worksheets/sheet1.xml'))
    width = len(sheet.find(f'.//{ns}row'))
    out = []
    for row in sheet.iter(f'{ns}row'):
        line = [''] * width
        for c in row:
            number = c.find(f'{ns}v')
            line[ord(c.get('r')[0]) - 65] = (c.find(f'{ns}is/{ns}t').text if number is None
                                             else int(number.text))
        out.append(line)
    return out


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class CollectionPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv[:1])

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvcui-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data = os.path.join(self.tmp, 'reading')
        self.home = os.path.join(self.tmp, 'HwangViewer Library')
        day = lambda n: (date.today() - timedelta(days=n)).strftime('%Y%m%d')
        self.kim, self.kim_series = write_study(
            os.path.join(self.data, 'kim'), series=[(2, 'T2', 3), (9, 'Arterial', 4)],
            patient_name='김영희', patient_id='P1', modality='MR', study_date=day(0))
        self.lee, _ = write_study(os.path.join(self.data, 'lee'), series=[(2, 'Lung', 5)],
                                  patient_name='이철수', patient_id='P2', study_date=day(3))
        self.lib = Library(os.path.join(self.tmp, 'db', 'library.db'))
        self.messages, self.opened, self.warnings, self.trashed, self.logged = [], [], [], [], []
        strings = hv_library_ui.STRINGS['en']
        self.page = LibraryPage(self.lib, lambda k: strings.get(k, k),
                                os.path.join(self.tmp, 'thumbs'), log=self.logged.append)
        self.page._warn = self.warnings.append
        self.page._trash = self.trash              # never the real recycle bin
        waits = mock.patch.object(hv_library_ui, '_BIN_WAITS', (0.01,))
        waits.start()
        self.addCleanup(waits.stop)
        self.page.message.connect(self.messages.append)
        self.page.open_files.connect(lambda *a: self.opened.append(a))
        self.page.resize(1400, 900)
        self.page.show()
        self.addCleanup(self._close)
        self.page.add_folders([self.data])
        self.wait()
        self.src = self.lib.roots()[0]['id']

    def _close(self):
        self.page.shutdown()
        self.page.close()
        self.page.deleteLater()
        self.pump(0.05)
        self.lib.close()

    def trash(self, path):
        bin_dir = os.path.join(self.tmp, 'bin', str(len(self.trashed)))
        os.makedirs(bin_dir)
        shutil.move(path, bin_dir)
        self.trashed.append(path)
        return True

    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.005)

    def wait(self):
        self.pump(0.05)
        end = time.time() + 30
        while (self.page.scanner.busy() or self.page.copier.busy()) and time.time() < end:
            self.pump(0.02)
            if not (self.page.scanner.busy() or self.page.copier.busy()):
                self.pump(0.1)               # a finished copy starts a scan
        self.pump(0.1)

    def make(self, name='HCC'):
        rid, problem = self.page.new_collection(name, self.home)
        self.assertEqual(problem, '')
        return rid

    def show(self, rid):
        item = self.item(rid)
        self.page.tree.setCurrentItem(item)
        self.pump(0.15)

    def item(self, rid):
        return self.item_of(('root', rid))

    def item_of(self, view):
        tree = self.page.tree
        for i in range(tree.topLevelItemCount()):
            top = tree.topLevelItem(i)
            for k in range(top.childCount()):
                if top.child(k).data(0, Qt.ItemDataRole.UserRole) == view:
                    return top.child(k)
        self.fail('not in the tree')

    def shown(self):
        proxy = self.page.proxy
        return [self.page._row_at(proxy.index(i, 0))['study_uid']
                for i in range(proxy.rowCount())]

    def select(self, uid):
        src = self.page.model.index(self.page.model.row_of(uid), 0)
        self.page.table.selectRow(self.page.proxy.mapFromSource(src).row())
        self.pump(0.12)

    def manifest(self, rid):
        with open(os.path.join(self.lib.root_path(rid), 'collection.json'), encoding='utf-8') as f:
            return json.load(f)

    # ── making and filling ────────────────────────────────────
    def test_make_fill_look_and_open(self):
        rid = self.make()
        entry = self.item(rid)
        self.assertEqual(entry.parent().text(0), 'Collections')
        self.assertEqual((entry.text(0), entry.text(1)), ('HCC', '0'))
        self.show(rid)
        self.assertEqual(self.page.stack.currentIndex(), 2)
        self.assertIn('Drag studies', self.page.note.text())

        self.page.add_to_collection([self.kim, self.lee], rid)
        self.wait()
        self.assertEqual(self.warnings, [])
        self.assertIn("Copied to 'HCC'  —  12 new files, 0 already there", self.messages[-1])
        self.assertFalse(self.page.scan_box.isVisible())
        self.assertEqual(self.shown(), [self.kim, self.lee])
        self.assertEqual(self.item(rid).text(1), '2')
        self.assertEqual(self.item(rid).childCount(), 0)       # not our per-study folders
        row = self.page.model.rows[self.page.model.row_of(self.kim)]
        self.assertEqual(set(row['loc_text'].split(', ')), {'reading › kim', 'HCC'})

        # Opened from the collection: its own copies.
        self.select(self.kim)
        self.page.open_current()
        paths, key, _series = self.opened[-1]
        self.assertEqual(len(paths), 7)
        self.assertTrue(all(p.startswith(self.home + os.sep) for p in paths))
        self.assertEqual(key, f'study:{self.kim}@{rid}')

        self.page.add_to_collection([self.kim], rid)             # its only other place is the source
        self.wait()
        self.assertIn('0 new files, 7 already there', self.messages[-1])
        self.assertFalse([m for m in self.logged if 'HCC' in m or self.tmp in m])   # counts only

    def test_dialog_checks_name_and_place(self):
        with mock.patch.object(hvc, 'synced_folder', return_value=True):
            dlg = _NewCollectionDialog(self.page._tr, self.home, lambda *a: '', self.page)
            self.assertIn('cloud', dlg.problem.text())
        made = []

        def create(*what):
            rid, problem = self.page.new_collection(*what)
            made.append(rid)
            return problem
        dlg = _NewCollectionDialog(self.page._tr, self.home, create, self.page)
        self.assertEqual(dlg.problem.text(), '')
        self.assertFalse(dlg.ok.isEnabled())
        dlg.name.setText('???')
        self.assertFalse(dlg.ok.isEnabled())
        os.makedirs(os.path.join(self.home, 'taken', 'x'))
        dlg.name.setText('taken')
        dlg.accept()
        self.assertIn('already a folder', dlg.problem.text())
        self.assertEqual(dlg.result(), 0)                       # still open
        dlg.name.setText('증례: 간')
        dlg.accept()
        self.assertEqual(dlg.result(), 1)
        self.assertEqual(self.page._roots[made[-1]]['name'], '증례: 간')
        self.assertEqual(self.page._collection_home(), (self.home, ''))     # remembered

    def test_dialog_says_when_the_last_place_is_gone(self):
        gone, default = os.path.join(self.tmp, 'E', 'cases'), os.path.join(self.tmp, 'default')
        self.lib.set_setting('collection_home', gone)
        shown = []

        def look(dlg):
            shown.append((dlg.home, dlg.problem.text()))
            dlg.home = self.home                                # another one is chosen
            dlg._check()
            shown.append((dlg.home, dlg.problem.text()))
            return 0
        with mock.patch.object(hv_library_ui, '_default_collection_home', return_value=default), \
                mock.patch.object(_NewCollectionDialog, 'exec', look):
            self.page.new_collection_dialog()
            self.assertEqual(shown[0][0], default)
            self.assertIn(gone, shown[0][1])
            self.assertEqual(shown[1], (self.home, ''))
            for last in ('', default):                          # nothing to tell
                self.lib.set_setting('collection_home', last)
                self.assertEqual(self.page._collection_home(), (default, ''))

    def test_default_place_is_not_a_synced_one(self):
        cloud = os.path.join(self.tmp, 'OneDrive - Hospital', 'Documents')
        with mock.patch.object(hv_library_ui.QStandardPaths, 'writableLocation',
                               return_value=cloud):
            self.assertFalse(hvc.synced_folder(hv_library_ui._default_collection_home()))
        plain = os.path.join(self.tmp, 'Documents')
        with mock.patch.object(hv_library_ui.QStandardPaths, 'writableLocation',
                               return_value=plain):
            self.assertEqual(hv_library_ui._default_collection_home(),
                             os.path.join(plain, 'HwangViewer Library'))

    def test_new_collection_from_the_study_menu_takes_the_selection(self):
        def fill(dlg):
            dlg.home = self.home
            dlg.name.setText('from menu')
            dlg.accept()
            return dlg.result()
        with mock.patch.object(_NewCollectionDialog, 'exec', fill):
            self.page.new_collection_dialog([self.lee])
        self.wait()
        rid = next(r['id'] for r in self.lib.roots() if r['name'] == 'from menu')
        self.show(rid)
        self.assertEqual(self.shown(), [self.lee])

    def test_menu_entries(self):
        a, b = self.make('a & b'), self.make('b')
        self.page.add_to_collection([self.kim], a)
        self.wait()
        self.select(self.kim)
        targets, out = self.page._collection_actions(QMenu(self.page))
        self.assertEqual([(x.text(), t) for x, t in targets.items()],
                         [('a && b', a), ('b', b), ('New collection…', None)])
        self.assertIsNone(out)                                  # a folder is shown, not a collection
        self.show(a)
        targets, out = self.page._collection_actions(QMenu(self.page))
        self.assertEqual([x.isEnabled() for x in targets], [False, True, True])
        self.assertTrue(out.isEnabled())

    # ── de-identified copies ──────────────────────────────────
    def make_anonymous(self, name='HCC', prefix='HCC', dates=hva.SHIFT):
        rid, problem = self.page.new_collection(name, self.home, (prefix, dates))
        self.assertEqual(problem, '')
        return rid

    def rows_in(self, rid):
        return sorted((r for r in self.page.model.rows if any(x == rid for x, _n in r['locations'])),
                      key=lambda r: r['patient_id'])

    def test_dialog_for_deidentified_copies(self):
        got = []
        dlg = _NewCollectionDialog(self.page._tr, self.home,
                                   lambda *a: got.append(a) or '', self.page)
        dlg.show()
        self.assertFalse(dlg.prefix.isVisible() or dlg.no_dates.isVisible())
        self.assertIn('not changed', dlg.about.text())
        dlg.name.setText('LI-RADS 증례')
        dlg.anonymous.setChecked(True)
        self.assertTrue(dlg.prefix.isVisible() and dlg.no_dates.isVisible())
        self.assertIn('Ultrasound images are shown to you', dlg.about.text())
        self.assertEqual(dlg.prefix.text(), 'LI')               # from the name ...
        dlg.name.setText('간암')
        self.assertEqual(dlg.prefix.text(), 'CASE')
        dlg.prefix.clear()
        QTest.keyClicks(dlg.prefix, 'hcc')                      # ... until one is typed
        dlg.name.setText('Liver')
        self.assertEqual(dlg.prefix.text(), 'hcc')
        self.assertIn('HCC-001', dlg.example.text())
        dlg.prefix.setText('???')
        dlg._on_prefix('???')
        self.assertFalse(dlg.ok.isEnabled())
        dlg.prefix.setText('hcc')
        dlg._on_prefix('hcc')
        dlg.no_dates.click()
        self.assertIn('SUV', dlg.about_dates.text())
        dlg.accept()
        self.assertEqual(got, [('Liver', self.home, ('HCC', hva.REMOVE), 'general')])

    def test_dropping_studies_gives_numbered_copies(self):
        rid = self.make_anonymous()
        self.page.add_to_collection([self.lee, self.kim], rid)
        self.wait()
        rows = self.rows_in(rid)
        self.assertEqual([(r['patient_name'], r['patient_id'], r['n_images']) for r in rows],
                         [('HCC-001', 'HCC-001', 5), ('HCC-002', 'HCC-002', 7)])
        self.assertEqual(self.item(rid).text(0), '[De-ID] HCC')
        self.assertTrue(any('12 new' in m for m in self.messages), self.messages)
        self.assertEqual(self.warnings, [])
        self.assertEqual([x for x in self.logged if 'HCC' in x or '김' in x], [])
        # adding them again is no news, and no second copy
        self.page.add_to_collection([self.kim], rid)
        self.wait()
        self.assertEqual(len(self.rows_in(rid)), 2)
        # not two more studies to read
        self.assertEqual(self.item_of(('quick', 'unread')).text(1), '2')
        self.assertEqual(self.item_of(('quick', 'all')).text(1), '4')

    def test_what_was_left_out_is_listed(self):
        us, _ = write_study(os.path.join(self.data, 'us'), series=[(3, 'Liver US', 2)],
                            patient_name='박민수', patient_id='P3', modality='US',
                            study_date='20260105')
        self.page.rescan()
        self.wait()
        rid = self.make_anonymous()
        self.page.add_to_collection([self.kim, us], rid)
        self.wait()
        (dlg,) = self.page.findChildren(_LeftOutDialog)
        (images,) = dlg.lists                                      # nothing was entered to go along
        item = images.topLevelItem(0)
        self.assertEqual(images.topLevelItemCount(), 1)
        self.assertEqual([item.text(c) for c in range(4)],
                         ['박민수  (P3)  2026-01-05', '3  Liver US', '2',
                          'A kind of image that usually has text in it'])
        self.assertEqual(self.warnings, [])
        self.assertTrue(any('2 left out' in x for x in self.logged), self.logged)
        dlg.accept()
        self.assertEqual([r['patient_id'] for r in self.rows_in(rid)], ['HCC-001'])

    def test_a_whole_collection_deidentified(self):
        plain = self.make('Liver')
        self.page.add_to_collection([self.kim, self.lee], plain)
        self.wait()
        seen = []

        def fill(dlg):
            seen.append((dlg.name.text(), dlg.anonymous.isChecked()))
            dlg.accept()
            return dlg.result()

        def choose(menu, _pos):
            return next(a for a in menu.actions() if a.text() == 'Make a de-identified copy…')
        with mock.patch.object(_NewCollectionDialog, 'exec', fill), \
                mock.patch.object(QMenu, 'exec', choose):
            self.page._source_menu(self.page.tree.visualItemRect(self.item(plain)).center())
        self.wait()
        self.assertEqual(seen, [('Liver de-identified', True)])
        rid = next(r['id'] for r in self.lib.roots() if r['name'] == 'Liver de-identified')
        self.assertEqual({r['patient_id'] for r in self.rows_in(rid)}, {'LIVER-001', 'LIVER-002'})
        self.assertEqual(len(self.rows_in(plain)), 2)

    def test_linking_table(self):
        rid = self.make_anonymous()
        self.page.add_to_collection([self.kim, self.lee], rid)
        self.wait()
        path = os.path.join(self.tmp, 'who.csv')
        self.assertTrue(self.page.save_linking_table(rid, path))
        with open(path, encoding='utf-8-sig', newline='') as f:
            head, *rows = list(csv.reader(f))
        self.assertEqual(head[:3], ['Number', 'Patient ID', 'Name'])
        self.assertEqual([r[:3] for r in rows], [['HCC-001', 'P1', '김영희'], ['HCC-002', 'P2', '이철수']])
        self.assertEqual(rows[0][4], date.today().isoformat())
        self.assertLess(rows[0][5], rows[0][4])
        inside = os.path.join(self.lib.root_path(rid), 'who.csv')
        self.assertFalse(self.page.save_linking_table(rid, inside))
        self.assertFalse(os.path.exists(inside))
        self.assertIn('inside', self.warnings[-1])
        self.assertFalse(self.page.save_linking_table(rid, os.path.join(self.tmp, 'no', 'x.csv')))
        self.assertNotIn(self.tmp, self.warnings[-1])
        os.chmod(path, 0o444)                                   # as good as open in Excel
        self.addCleanup(os.chmod, path, 0o644)
        self.assertFalse(self.page.save_linking_table(rid, path))
        self.assertIn('close it', self.warnings[-1])
        self.assertGreater(os.path.getsize(path), 100)

    def test_linking_table_for_excel(self):
        rid = self.make_anonymous('간암')
        self.page.add_to_collection([self.kim, self.lee], rid)
        self.wait()
        table, book = (os.path.join(self.tmp, n) for n in ('who.csv', 'who.XLSX'))
        for path in (table, book):
            self.assertTrue(self.page.save_linking_table(rid, path))
        with open(table, encoding='utf-8-sig', newline='') as f:
            self.assertEqual(cells(book), list(csv.reader(f)))

    def test_linking_table_file_name(self):
        """The kind chosen in the dialog counts, whatever the name ends in."""
        rid = self.make_anonymous()
        at = lambda n: os.path.join(self.tmp, n)                                # noqa: E731
        with open(at('there.csv'), 'w'):
            pass
        excel, table = "Excel (*.xlsx)", "CSV (*.csv)"
        for answers, saved in [
                ([(at('a.xlsx'), excel)], at('a.xlsx')), ([(at('a.csv'), table)], at('a.csv')),
                ([(at('a.xlsx'), table)], at('a.csv')), ([(at('a'), excel)], at('a.xlsx')),
                ([(at('a b.c'), table)], at('a b.c.csv')), ([(at('a.xlsx'), '')], at('a.xlsx')),
                ([('', '')], None),
                ([(at('there.xlsx'), table), (at('there.csv'), table)], at('there.csv')),
                ([(at('there.xlsx'), table), ('', '')], None)]:
            with mock.patch.object(hv_library_ui.QFileDialog, 'getSaveFileName',
                                   side_effect=answers) as ask, \
                    mock.patch.object(self.page, 'save_linking_table') as save:
                self.page.linking_table_dialog(rid)
            self.assertEqual(ask.call_count, len(answers))
            self.assertTrue(ask.call_args_list[0].args[2].endswith('.xlsx'))
            self.assertEqual([c.args for c in save.call_args_list], [(rid, saved)] if saved else [])

    def test_list_of_studies(self):
        rid, _ = self.page.new_collection('Trial', self.home, purpose='research')
        self.page.add_to_collection([self.kim, self.lee], rid)
        self.wait()
        lib = self.lib
        lib.set_fields(rid, [self.kim], {'subject': 'S-10', 'decision': 'include', 'reason': 'motion'})
        lib.set_fields(rid, [self.lee], {'subject': 'S-9', 'decision': 'exclude', 'reason': 'motion',
                                         'group': '=1+1', 'title': 'of another purpose'})
        lib.set_comment(self.kim, '- 2 cm\n@S8')
        lib.set_tags(self.kim, 'HCC, LR-4')
        lib.set_flagged([self.kim], True)
        self.page.reload()
        table, book = (os.path.join(self.tmp, n) for n in ('list.csv', 'list.xlsx'))
        for path in (table, book):
            self.assertTrue(self.page.save_list(rid, path))
            self.assertIn('names and IDs', self.messages[-1])
        head, lee, kim = cells(book)
        self.assertEqual(head, [
            'Patient', 'ID', 'Sex', 'Age', 'Date', 'Modality', 'Description', 'Accession No.', 'Series',
            'Images', 'Subject no.', 'Group', 'Timepoint', 'Inclusion', 'Reason', 'Status', '★',
            'Tags', 'Memo', 'Study UID'])
        lee, kim = dict(zip(head, lee)), dict(zip(head, kim))              # S-9 before S-10
        self.assertEqual([lee[k] for k in ('Patient', 'ID', 'Subject no.', 'Inclusion', 'Reason')],
                         ['이철수', 'P2', 'S-9', 'Excluded', 'motion'])
        self.assertEqual([kim[k] for k in ('Patient', 'Subject no.', 'Inclusion', 'Reason', '★')],
                         ['김영희', 'S-10', 'Included', '', '★'])            # the reason is not shown then
        self.assertEqual((kim['Tags'], kim['Memo'], kim['Study UID']), ('HCC, LR-4', '- 2 cm\n@S8', self.kim))
        self.assertEqual(kim['Date'], date.today().isoformat())
        row = self.page.model.rows[self.page.model.row_of(self.kim)]
        self.assertEqual((kim['Series'], kim['Images']), (row['n_series'], row['n_images']))
        self.assertEqual(kim['Age'], int(row['age']))                      # to calculate with
        # the same in the other file, but for what Excel would take for a formula
        with open(table, encoding='utf-8-sig', newline='') as f:
            rows = list(csv.reader(f))
        same = [[str(v) for v in r] for r in cells(book)]
        self.assertEqual([rows[1][11], rows[2][18]], ["'=1+1", "'- 2 cm\n@S8"])
        rows[1][11], rows[2][18] = same[1][11], same[2][18]
        self.assertEqual(rows, same)

    def test_list_of_deidentified_studies(self):
        rid, _ = self.page.new_collection('copies', self.home, ('HCC', hva.SHIFT), 'teaching')
        self.page.add_to_collection([self.kim, self.lee], rid)
        self.wait()
        uid = self.lib.linking_table(rid)[0][-1]
        self.lib.set_fields(rid, [uid], {'title': 'Liver mass', 'level': 'advanced'})
        self.page.reload()
        path = os.path.join(self.lib.root_path(rid), 'list.xlsx')            # goes with the folder
        self.assertTrue(self.page.save_list(rid, path))
        self.assertNotIn('names', self.messages[-1])
        head, one, two = cells(path)
        self.assertEqual(head[:3] + head[7:10], ['Patient', 'Sex', 'Age', 'Images', 'Title', 'History'])
        self.assertFalse({'ID', 'Accession No.', 'Subject no.'} & set(head))
        self.assertEqual((one[0], one[8], dict(zip(head, one))['Level']), ('HCC-001', 'Liver mass', 'Advanced'))
        self.assertEqual((two[0], two[8]), ('HCC-002', ''))
        self.assertNotIn('김영희', str(one))
        self.page.set_purpose(rid, 'research')
        self.assertTrue(self.page.save_list(rid, path))
        self.assertEqual(cells(path)[0][8:10], ['Group', 'Timepoint'])       # the number is the patient's
        # one with names in it does not
        plain, _ = self.page.new_collection('plain', self.home)
        self.page.add_to_collection([self.kim], plain)
        self.wait()
        inside = os.path.join(self.lib.root_path(rid), 'names.xlsx')
        self.assertFalse(self.page.save_list(plain, inside))
        self.assertFalse(os.path.exists(inside))
        self.assertIn('names', self.warnings[-1])
        self.assertTrue(self.page.save_list(plain, os.path.join(self.lib.root_path(plain), 'names.xlsx')))

    def test_list_asked_for_from_the_menu(self):
        plain = self.make('Liver')
        self.page.add_to_collection([self.kim], plain)
        self.wait()
        anon = self.make_anonymous('copies')
        self.page.add_to_collection([self.kim], anon)
        self.wait()
        path = os.path.join(self.tmp, 'OneDrive', 'x.xlsx')
        os.makedirs(os.path.dirname(path))
        for rid, asked in ((plain, 1), (anon, 0)):                     # no names, nothing to ask
            choose = lambda menu, _pos: next(                                    # noqa: E731
                a for a in menu.actions() if a.text() == 'Save list of studies…')
            no = hv_library_ui.QMessageBox.StandardButton.Cancel
            with mock.patch.object(hv_library_ui.QMenu, 'exec', choose), \
                    mock.patch.object(hvc, 'synced_folder', lambda p: 'OneDrive' in p), \
                    mock.patch.object(hv_library_ui.QFileDialog, 'getSaveFileName',
                                      return_value=(path, "Excel (*.xlsx)")) as ask, \
                    mock.patch.object(hv_library_ui.QMessageBox, 'question', return_value=no) as question:
                self.page._source_menu(self.page.tree.visualItemRect(self.item(rid)).center())
            self.assertTrue(ask.call_args.args[2].endswith(
                f"{self.page._roots[rid]['name']} studies.xlsx"))
            self.assertEqual(question.call_count, asked)
            self.assertEqual(os.path.exists(path), not asked)

    def test_cells_of_tables(self):
        for text in ('=1+1', '+82', '-a', '@x', '\tx', '- 2 cm'):
            self.assertEqual(hv_xlsx.csv_cell(text), text if text == '+82' else "'" + text)
        for value in ('', 'a=b', '-5', '-1.5', '+3,5', 'P-1', 7, -7):
            self.assertEqual(hv_xlsx.csv_cell(value), value)
        path = os.path.join(self.tmp, 'x.xlsx')
        with open(path, 'wb') as f:
            f.write(hv_xlsx.workbook([['a', 'b', 'c'], [0, '7', None], [12, 'x' * 40000, '\x01<&\n']]))
        self.assertEqual(cells(path), [['a', 'b', 'c'], [0, '7', ''], [12, 'x' * 32767, '<&\n']])

    def test_nothing_is_added_without_the_linking_table(self):
        rid = self.make_anonymous()
        folder = self.lib.root_path(rid)
        self.page.add_to_collection([self.kim], rid)
        self.wait()
        conn = self.lib._conn()
        with conn:                                   # as in another library
            conn.execute("DELETE FROM anon_set")
            conn.execute("DELETE FROM anon_study")
        before = self.on_disk(folder)
        self.page.add_to_collection([self.lee], rid)
        self.wait()
        self.assertIn('another library', self.warnings[-1])
        self.assertEqual(self.on_disk(folder), before)

    def on_disk(self, folder):
        return sorted(n for _d, _s, names in os.walk(folder) for n in names if n.endswith('.dcm'))

    def test_last_copy_warning_looks_at_the_original(self):
        rid = self.make_anonymous()
        self.page.add_to_collection([self.kim, self.lee], rid)
        self.wait()
        uids = [r['study_uid'] for r in self.rows_in(rid)]
        self.assertEqual(self.page._only_here(rid, uids), 0)
        shutil.rmtree(os.path.join(self.data, 'kim'))
        self.assertEqual(self.page._only_here(rid, uids), 1)
        self.assertTrue(self.page.take_out(rid, uids[:1]))
        self.assertEqual([r['patient_id'] for r in self.rows_in(rid)], ['HCC-002'])
        self.assertEqual(len(self.trashed), 1)

    # ── drag and drop ─────────────────────────────────────────
    def drag(self, mime, pos, kind):
        args = (Qt.DropAction.CopyAction | Qt.DropAction.MoveAction, mime,
                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        ev = kind(QPointF(pos) if kind is QDropEvent else pos, *args)
        ev.ignore()
        {QDragEnterEvent: self.page.tree.dragEnterEvent, QDragMoveEvent: self.page.tree.dragMoveEvent,
         QDropEvent: self.page.tree.dropEvent}[kind](ev)
        return ev

    def test_studies_are_dropped_on_a_collection(self):
        rid = self.make()
        table, tree = self.page.table, self.page.tree
        table.selectAll()
        mime = self.page.proxy.mimeData(table.selectionModel().selectedIndexes())
        on_it = tree.visualItemRect(self.item(rid)).center()
        on_folder = tree.visualItemRect(self.item(self.src)).center()

        self.assertTrue(self.drag(mime, on_it, QDragEnterEvent).isAccepted())
        self.assertFalse(self.drag(mime, on_folder, QDragMoveEvent).isAccepted())
        self.assertFalse(self.drag(mime, on_folder, QDropEvent).isAccepted())
        self.assertTrue(self.drag(mime, on_it, QDragMoveEvent).isAccepted())
        self.assertEqual(tree._target, rid)
        self.page.reload()                                      # a scan rebuilds the tree meanwhile
        tree.grab()                                             # ...and it is drawn
        self.assertEqual(self.drag(mime, on_it, QDropEvent).dropAction(), Qt.DropAction.CopyAction)
        self.assertIsNone(tree._target)
        self.wait()
        self.show(rid)
        self.assertEqual(self.shown(), [self.kim, self.lee])

        # Folders from Explorer still belong to the page.
        files = QMimeData()
        files.setUrls([QUrl.fromLocalFile(self.data)])
        self.assertFalse(self.drag(files, on_it, QDragEnterEvent).isAccepted())

    # ── what the user enters ──────────────────────────────────
    def test_entries_reach_the_collection_and_its_name_follows(self):
        rid = self.make()
        self.page.add_to_collection([self.kim], rid)
        self.wait()
        self.select(self.kim)
        self.page._sync_timer.setInterval(50)
        QTest.keyClicks(self.page.memo, 'S8 HCC')
        self.page._flush_edits()
        self.page._on_star_clicked(True)
        self.pump(0.4)
        entry = self.manifest(rid)['studies'][self.kim]
        self.assertEqual((entry['memo'], entry['flagged']), ('S8 HCC', True))

        # Still pending when the window closes: written then.
        self.page._sync_timer.setInterval(60000)
        self.page._on_status_clicked(2)
        self.assertNotEqual(self.manifest(rid)['studies'][self.kim]['status'], 'done')
        self.page.shutdown()
        self.assertEqual(self.manifest(rid)['studies'][self.kim]['status'], 'done')

    # ── taking out and deleting ───────────────────────────────
    def test_take_out_sends_only_the_copies_to_the_bin(self):
        rid = self.make()
        self.page.add_to_collection([self.kim, self.lee], rid)
        self.wait()
        self.show(rid)
        folder = self.lib.root_path(rid)
        copies = os.path.dirname(self.lib.study_files(self.kim, rid)[0])
        leaving = []
        self.page.copies_leaving.connect(
            lambda keys, _reading: leaving.append((keys, os.path.isdir(copies))))
        self.assertTrue(self.page.take_out(rid, [self.kim]))
        self.assertEqual(leaving, [([f'study:{self.kim}@{rid}'], True)])     # told before they go
        self.assertEqual(self.shown(), [self.lee])
        self.assertEqual(len(self.trashed), 1)
        self.assertTrue(self.trashed[0].startswith(folder + os.sep))
        self.assertEqual(len(os.listdir(folder)), 2)            # the other study, collection.json
        self.assertTrue(os.path.isfile(os.path.join(self.data, 'kim', 'S002', 'IM0001.dcm')))
        self.wait()
        self.assertEqual(self.shown(), [self.lee])

        self.page._trash = lambda path: False                   # a drive without a recycle bin
        self.assertFalse(self.page.take_out(rid, [self.lee]))
        self.assertEqual(len(self.warnings), 1)
        self.wait()
        self.assertEqual(self.shown(), [self.lee])              # nothing lost, still listed

    def test_thumbnails_being_read_are_waited_for(self):
        big, _ = write_study(os.path.join(self.data, 'big'), patient_name='박민수',
                             series=[(n, f'S{n}', 1) for n in range(1, 7)])
        self.page.rescan([self.src])
        self.wait()
        rid = self.make()
        self.page.add_to_collection([big, self.lee], rid)
        self.wait()
        self.show(rid)
        reading, read, tries = [], [], []

        def slow_thumbnail(path):
            read.append(path)
            reading.append(path)
            time.sleep(0.4)
            reading.remove(path)

        def trash(path):                        # Windows does not move an open file
            tries.append(path)
            return not any(p.startswith(path + os.sep) for p in reading) and self.trash(path)
        self.page._trash = trash
        with mock.patch.object(hv_library_ui, '_thumbnail', slow_thumbnail):
            for moved_on in (False, True):      # still selected; another one selected since
                shutil.rmtree(os.path.join(self.tmp, 'thumbs'), ignore_errors=True)
                del read[:], tries[:]
                self.select(big)
                while not reading:
                    self.pump(0.02)
                if moved_on:
                    self.select(self.lee)
                    self.page._show_current()
                folder = os.path.dirname(os.path.dirname(reading[0]))
                self.assertTrue(self.page.take_out(rid, [big]))
                self.assertEqual((tries, self.warnings), ([folder], []))
                # Two at a time: the other series were not read first.
                self.assertLessEqual(len([p for p in read if p.startswith(folder)]), 2)
                self.assertIsNone(QApplication.overrideCursor())
                self.page.add_to_collection([big], rid)
                self.wait()
                while reading:
                    self.pump(0.02)

    def test_reads_in_the_viewer_are_waited_for_but_not_for_ever(self):
        rid = self.make()
        self.page.add_to_collection([self.kim, self.lee], rid)
        self.wait()
        futures = [Future(), Future()]
        for fut in futures:
            fut.set_running_or_notify_cancel()
        self.page.copies_leaving.connect(lambda _keys, reading: reading.append(futures[0]))
        done = []
        self.page._trash = lambda path: done.append(futures[0].done()) or self.trash(path)
        threading.Timer(0.3, futures[0].set_result, [None]).start()
        self.assertTrue(self.page.take_out(rid, [self.kim]))
        self.assertEqual(done, [True])
        futures[0] = futures[1]                 # one that hangs
        start = time.time()
        with mock.patch.object(hv_library_ui, '_READ_WAIT', 0.1):
            self.assertTrue(self.page.delete_collection(rid))
        self.assertLess(time.time() - start, 4)
        futures[1].set_result(None)

    def test_a_refused_move_is_tried_again_but_not_for_every_study(self):
        rid = self.make()
        self.page.add_to_collection([self.kim, self.lee], rid)
        self.wait()
        tries = []

        def busy_twice(path):
            tries.append(path)
            return len(tries) > 2 and self.trash(path)
        with mock.patch.object(hv_library_ui, '_BIN_WAITS', (0.01, 0.01, 0.01)):
            self.page._trash = busy_twice                       # held by another program
            self.assertTrue(self.page.take_out(rid, [self.kim]))
            self.assertEqual((len(tries), self.warnings), (3, []))

            self.page.add_to_collection([self.kim], rid)
            self.wait()
            del tries[:]
            self.page._trash = lambda path: tries.append(path)  # a drive without a recycle bin
            self.assertFalse(self.page.take_out(rid, [self.kim, self.lee]))
            self.assertEqual(len(tries), 2 + 3)
            self.assertEqual(len(set(tries)), 2)
            self.assertEqual(len(self.warnings), 1)

    def test_confirmation_says_when_it_is_the_last_copy(self):
        rid = self.make()
        self.page.add_to_collection([self.kim], rid)
        self.wait()
        asked = []
        with mock.patch.object(QMessageBox, 'question', side_effect=lambda *a: (
                asked.append(a[2]), QMessageBox.StandardButton.Cancel)[1]):
            self.page.take_out_dialog(rid, [self.kim])
            os.rename(os.path.join(self.data, 'kim'), os.path.join(self.tmp, 'gone'))
            self.page.take_out_dialog(rid, [self.kim])          # deleted, not scanned since
            os.rename(os.path.join(self.tmp, 'gone'), os.path.join(self.data, 'kim'))
            self.page.remove_folder(self.src)
            self.page.take_out_dialog(rid, [self.kim])
        self.assertEqual(['last copy' in a for a in asked if 'Take' in a or 'collection' in a],
                         [False, True, True])
        self.assertEqual(self.trashed, [])                      # cancelled

    def test_delete_and_unlist(self):
        a, b = self.make('a'), self.make('b')
        for rid in (a, b):
            self.page.add_to_collection([self.kim], rid)
        self.wait()
        path_a, path_b = self.lib.root_path(a), self.lib.root_path(b)
        self.assertTrue(self.page.delete_collection(a))
        self.assertEqual(self.trashed, [path_a])
        self.assertFalse(self.page.delete_collection(self.src))  # a registered folder: never
        self.page._trash = lambda path: False
        self.assertFalse(self.page.delete_collection(b))
        self.assertIn(b, self.page._roots)
        self.wait()
        self.page.remove_folder(b)                               # off the list, still on disk
        self.assertTrue(os.path.isfile(os.path.join(path_b, 'collection.json')))
        self.assertEqual([r['id'] for r in self.lib.roots()], [self.src])

        # Dropping the folder that holds the collections brings them back.
        self.page.add_folders([self.home])
        self.wait()
        self.assertEqual([(r['name'], r['kind']) for r in self.lib.roots()],
                         [('b', 'collection'), ('reading', 'folder')])
        self.assertEqual(len(self.page.model.rows[self.page.model.row_of(self.kim)]['locations']), 2)

    # ── when things go wrong ──────────────────────────────────
    def test_offline_places(self):
        rid = self.make()
        path = self.lib.root_path(rid)
        os.rename(path, path + '.away')
        self.page.add_to_collection([self.kim], rid)
        self.assertIn('offline', self.messages[-1])
        self.assertFalse(os.path.exists(path))
        os.rename(path + '.away', path)
        os.rename(self.data, self.data + '.away')
        self.page.add_to_collection([self.kim], rid)
        self.assertIn('not connected', self.messages[-1])
        self.assertFalse(self.page.copier.busy())

    def test_problems_are_shown_until_read(self):
        rid = self.make()
        with mock.patch.object(hvc.shutil, 'disk_usage', return_value=mock.Mock(free=2048)):
            self.page.add_to_collection([self.kim], rid)
            self.wait()
        self.assertIn('free 2 KB', self.warnings[-1])
        os.remove(os.path.join(self.data, 'kim', 'S002', 'IM0002.dcm'))
        self.page.add_to_collection([self.kim], rid)
        self.wait()
        self.assertIn('1 file(s) could not be read', self.warnings[-1])
        self.assertIn('6 new files', self.warnings[-1])

    def test_stop_and_busy_collection_is_left_alone(self):
        rid, other = self.make('one'), self.make('two')
        gate, started = threading.Event(), threading.Event()
        real = hvc.copy_file

        def slow(*args):
            started.set()
            gate.wait(10)
            return real(*args)
        with mock.patch.object(hvc, 'copy_file', slow):
            self.page.add_to_collection([self.kim], rid)
            self.page.add_to_collection([self.kim], other)
            started.wait(5)
            self.pump(0.05)
            self.assertIn('Copying: one', self.page.scan_label.text())
            self.assertFalse(self.page.take_out(rid, [self.kim]))
            self.assertFalse(self.page.delete_collection(other))   # queued counts too
            self.page.stop_btn.click()
            gate.set()
            self.wait()
        self.assertEqual(self.warnings, [])
        self.assertIn('was stopped  —  1 files copied', ' '.join(self.messages))
        self.assertEqual(len(self.lib.study_files(self.kim, rid)), 1)
        self.assertEqual(self.lib.study_files(self.kim, other), [])
        self.page.add_to_collection([self.kim], rid)              # goes on where it stopped
        self.wait()
        self.assertEqual(len(self.lib.study_files(self.kim, rid)), 7)

    def test_wipe_leaves_collections_on_disk_with_their_entries(self):
        rid = self.make()
        self.page.add_to_collection([self.kim], rid)
        self.wait()
        path = self.lib.root_path(rid)
        self.select(self.kim)
        QTest.keyClicks(self.page.memo, 'kept')
        self.page.wipe_all()
        self.assertEqual(self.lib.roots(), [])
        self.assertEqual(self.lib.setting('collection_home'), '')
        self.page.add_folders([path])
        self.wait()
        self.assertEqual([r['comment'] for r in self.lib.studies()], ['kept'])
        self.assertEqual(self.page._viewed_collection(), self.lib.roots()[0]['id'])

    def test_only_collections_and_no_folder(self):
        self.page.remove_folder(self.src)
        self.assertEqual(self.page.stack.currentIndex(), 1)
        rid = self.make()
        self.assertEqual(self.page.stack.currentIndex(), 1)       # still: add a folder first
        self.show(rid)
        self.assertEqual(self.page.stack.currentIndex(), 2)


if __name__ == '__main__':
    unittest.main()
