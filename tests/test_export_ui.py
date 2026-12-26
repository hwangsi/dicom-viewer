"""Tests for exporting studies from the library page.  Runs without a display."""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from datetime import date
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from PyQt6.QtCore import QItemSelectionModel, Qt
    from PyQt6.QtGui import QDesktopServices
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QDialogButtonBox, QMenu, QMessageBox
    import hv_library_ui as ui
    HAVE_QT = True
except ImportError:
    HAVE_QT = False
import hv_collection as hvc                         # noqa: E402
import hv_export as hve                             # noqa: E402
from hv_library import Library                      # noqa: E402
from make_dicom import write_study                  # noqa: E402

TODAY = f'{date.today():%Y%m%d}'


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class ExportPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv[:1])

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvxui-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data = os.path.join(self.tmp, 'reading')
        self.out = os.path.join(self.tmp, 'out')
        os.mkdir(self.out)
        self.kim, self.kim_series = write_study(
            os.path.join(self.data, 'mr', 'kim'), series=[(2, 'T2', 3), (9, 'Arterial', 4)],
            patient_name='김영희', patient_id='P1', modality='MR', study_date='20261220')
        self.lee, _ = write_study(
            os.path.join(self.data, 'ct', 'lee'), series=[(1, 'Scout', 1), (2, 'Lung', 5)],
            patient_name='이철수', patient_id='P2', study_date='20261211')
        self.lib = Library(os.path.join(self.tmp, 'db', 'library.db'))
        self.messages, self.told, self.logged, self.dialogs = [], [], [], []
        strings = ui.STRINGS['en']
        self.page = ui.LibraryPage(self.lib, lambda k: strings.get(k, k),
                                   os.path.join(self.tmp, 'thumbs'), log=self.logged.append)
        self.page._tell = lambda text, _title, trouble, reveal=None: self.told.append(
            (text, trouble, reveal))
        self.page.message.connect(self.messages.append)
        # never the real Documents folder
        self.lib.set_setting('export_home', self.out)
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
        self.pump(0.15)

    def ask(self, *what, do=None):
        """Open the dialog as the page does, look at it with do(dialog), then
        press 'Export' if do() returned True."""
        def run(dlg):
            self.dialogs.append(dlg)
            dlg.show()
            self.app.processEvents()
            if do is None or do(dlg):
                self.assertTrue(dlg.ok.isEnabled(), dlg.problem.text())
                dlg.ok.click()
            else:
                dlg.reject()
            return dlg.result()
        with mock.patch.object(ui._ExportDialog, 'exec', run):
            self.page.export_studies_dialog(*what)
        self.wait()

    def left_out(self):
        """The dialog that says what was not exported -> (texts, rows, dialog)"""
        dlg = next((w for w in self.page.findChildren(ui._LeftOutDialog) if w.isVisible()), None)
        if dlg is None:
            return None
        table, = dlg.lists
        return ([x.text() for x in dlg.findChildren(ui.QLabel) if x.text()],
                [[table.topLevelItem(i).text(c) for c in range(4)]
                 for i in range(table.topLevelItemCount())], dlg)

    def made(self):
        return sorted(os.path.relpath(os.path.join(d, n), self.out).replace(os.sep, '/')
                      for d, _s, names in os.walk(self.out) for n in names)

    def collection(self, *uids, name='HCC', anon=None):
        rid, problem = self.page.new_collection(name, os.path.join(self.tmp, 'home'), anon)
        self.assertEqual(problem, '')
        self.page.add_to_collection(list(uids), rid, self.src)
        self.wait()
        return rid

    # ── the dialog ────────────────────────────────────────────
    def test_what_the_dialog_says(self):
        def look(dlg):
            self.assertEqual(dlg.kind(), hve.DICOM)
            self.assertRegex(dlg.total.text(), r'^Studies: 2, series: 4, images: 13 \(\d+ KB\)$')
            self.assertEqual(dlg.folder(), os.path.join(self.out, f'HwangViewer_DICOM_{TODAY}'))
            self.assertIn('Patient names and IDs', dlg.about_names.text())
            QTest.keyClicks(dlg.only, 'lung, ART')
            self.assertTrue(dlg.total.text().startswith('Studies: 2, series: 2, images: 9'))
            dlg.kinds[hve.NIFTI].click()
            self.assertEqual(dlg.name.text(), f'HwangViewer_NIfTI_{TODAY}')
            self.assertIn('3D Slicer', dlg.about.text())
            self.assertIn('subject number or the patient ID', dlg.about_names.text())
            dlg.only.setText('nothing like it')
            self.assertEqual((dlg.ok.isEnabled(), dlg.problem.text()),
                             (False, 'No series has this in its name.'))
            dlg.accept()                                    # Enter
            self.assertTrue(dlg.isVisible())
        self.ask([self.kim, self.lee], do=look)
        self.assertEqual((self.made(), self.told), ([], []))

    def test_where_it_may_not_go(self):
        rid = self.collection(self.kim)
        folder = self.lib.root_path(rid)
        study = next(e.path for e in os.scandir(folder) if e.is_dir())

        def look(dlg):
            for home, name, problem in (
                    (folder, '', 'into the folder of a collection'),
                    (folder, 'new', 'into the folder of a collection'),
                    (study, 'x', 'into the folder of a collection'),
                    (os.path.join(self.tmp, 'gone'), 'x', 'cannot be found'),
                    (self.out, 'used', 'holds other files'),
                    (self.out, '..', ''), (os.path.dirname(folder), 'HCC 2', ''), (self.out, '', '')):
                dlg.home = home
                dlg.name.setText(name)
                dlg._on_name(name)
                self.assertEqual(dlg.ok.isEnabled(), not problem, (home, name))
                self.assertIn(problem, dlg.problem.text())
                self.assertEqual(os.path.dirname(dlg.folder()) if name else dlg.folder(), home)
            # something came there meanwhile
            os.mkdir(os.path.join(self.out, 'DICOM'))
            dlg.accept()
            self.assertTrue(dlg.isVisible())
            self.assertIn('holds other files', dlg.problem.text())
        os.makedirs(os.path.join(self.out, 'used', 'DICOM'))
        self.ask([self.kim], do=look)

    def test_a_folder_that_is_synced(self):
        def look(dlg):
            self.assertIn('synced with a cloud', dlg.problem.text())
            self.assertTrue(dlg.ok.isEnabled())              # a warning
        with mock.patch.object(hvc, 'synced_folder', return_value=True):
            self.ask([self.kim], do=look)
            rid = self.collection(self.kim, anon=('X', 'shift'))
            uid = next(r['study_uid'] for r in self.page.model.rows if r['anonymous'])

            def look_again(dlg):
                self.assertEqual((dlg.problem.text(), dlg.about_names.isVisible()), ('', False))
                self.assertTrue(dlg.name.text().startswith('HCC_DICOM_'))
            self.ask([uid], rid, do=look_again)
        self.assertEqual(len(self.dialogs), 2)

    def test_the_name_is_free_unless_typed(self):
        for name in (f'HwangViewer_DICOM_{TODAY}', f'HwangViewer_DICOM_{TODAY}_2',
                     f'HwangViewer_NIfTI_{TODAY}'):
            os.mkdir(os.path.join(self.out, name))

        def look(dlg):
            self.assertEqual(dlg.name.text(), f'HwangViewer_DICOM_{TODAY}_3')
            dlg.kinds[hve.NIFTI].click()
            self.assertEqual(dlg.name.text(), f'HwangViewer_NIfTI_{TODAY}_2')
            dlg.name.setFocus()
            dlg.name.selectAll()
            QTest.keyClicks(dlg.name, 'mine')
            dlg.kinds[hve.DICOM].click()
            self.assertEqual(dlg.folder(), os.path.join(self.out, 'mine'))
        self.ask([self.kim], do=look)

    # ── exporting ─────────────────────────────────────────────
    def test_dicom(self):
        opened = []
        self.ask([self.kim, self.lee])
        folder = os.path.join(self.out, f'HwangViewer_DICOM_{TODAY}')
        (text, trouble, reveal), = self.told
        self.assertEqual((text, trouble), (f'13 image(s) exported: {folder}', False))
        with mock.patch.object(QDesktopServices, 'openUrl', lambda url: opened.append(url.toLocalFile())):
            reveal[1]()
        self.assertEqual([os.path.normpath(p) for p in opened], [folder])
        self.assertEqual(len(self.made()), 14)
        self.assertIn('[LIBRARY] export as dicom: 13 written, 0 failed, 0 left out', self.logged)
        self.assertFalse(self.page.scan_box.isVisible())
        self.assertIsNone(self.left_out())
        for line in self.logged:                            # counts only
            for word in ('김영희', '이철수', 'P1', 'Lung', self.out):
                self.assertNotIn(word, line)

    def test_nifti_and_what_was_left_out(self):
        def choose(dlg):
            dlg.kinds[hve.NIFTI].click()
            return True
        self.ask([self.kim, self.lee], do=choose)
        folder = os.path.join(self.out, f'HwangViewer_NIfTI_{TODAY}')
        texts, rows, dlg = self.left_out()
        self.assertEqual(texts, [f'3 NIfTI file(s) made: {folder}', 'These 1 image(s) were not exported:',
                                 'What was left out, and why, is in series.csv as well.'])
        self.assertEqual(rows, [['이철수  (P2)  2026-12-11', '1  Scout', '1',
                                 'Only one image: not a volume']])
        self.assertEqual(self.told, [])
        buttons = dlg.findChild(QDialogButtonBox).buttons()
        self.assertIn('Show in Explorer', [b.text() for b in buttons])
        self.assertEqual([n for n in self.made() if n.endswith('.gz')], [
            f'HwangViewer_NIfTI_{TODAY}/{x}.nii.gz' for x in
            ('P1_20261220/0002_T2', 'P1_20261220/0009_Arterial', 'P2_20261211/0002_Lung')])
        # the next time it begins with the same kind and place
        self.ask([self.kim], do=lambda d: self.assertEqual((d.kind(), d.home), (hve.NIFTI, self.out)))

    def test_every_reason_has_words(self):
        plan = self.lib.export_plan(self.lee, self.src)
        series = plan['series'][0]['uid']
        import hv_nifti
        for kind, reasons in ((hve.NIFTI, hv_nifti.LEFT_OUT), (hve.DICOM, ('nouid', 'private'))):
            self.page._on_exported({**hvc.new_result(), 'kind': kind, 'folder': self.out, 'new': 1,
                                    'skipped': [(plan, series, why, 1) for why in reasons]})
            _texts, rows, dlg = self.left_out()
            self.assertEqual(len({r[3] for r in rows}), len(reasons))
            self.assertFalse([r[3] for r in rows if r[3].startswith('lib_')])
            dlg.close()
            self.pump(0.02)

    def test_reports(self):
        def report(kind=hve.DICOM, **res):
            self.told.clear(), self.messages.clear()
            self.page._on_exported({**hvc.new_result(), 'kind': kind, 'folder': self.out,
                                    'skipped': [], **res})
            return [(t, trouble, bool(r)) for t, trouble, r in self.told] + self.messages
        (text, *rest), = report(error='space', need=5 << 30, free=1 << 20)
        self.assertTrue('5.0 GB' in text and rest == [True, False], (text, rest))
        self.assertEqual(report(error='taken')[0][1:], (True, False))
        self.assertEqual(report(error='Access denied', new=5), [
            ('The export stopped: that place cannot be written to (Access denied)', True, False)])
        self.assertTrue(report(hve.NIFTI, error='x', new=5)[0][2])         # those are still there
        self.assertEqual(report(cancelled=True, new=5), [
            'The export was stopped. The unfinished folder was deleted.'])
        self.assertIn('made so far, 5 file(s),', report(hve.NIFTI, cancelled=True, new=5)[0])
        self.assertNotIn('0 file', report(hve.NIFTI, cancelled=True)[0])
        self.assertEqual(report()[0], ('There was no image that could be exported.', True, False))
        text, trouble, _reveal = report(new=1234, failed=2)[0]
        self.assertTrue(text.startswith('1,234 image(s) exported') and '2 file(s)' in text and trouble)
        # What another program did not let go is said, and where it is.
        held = os.path.join(self.out, 'DICOM')
        for how in ({'error': 'Access denied'}, {'cancelled': True}):
            for kind in hve.KINDS:
                (text, *rest), = report(kind, left=[held], failed=1, skipped=[(None, '', 'color', 1)], **how)
                self.assertEqual(rest, [True, True])
                self.assertIn('could not all be deleted', text)
                self.assertTrue(text.endswith(held))
                self.assertNotIn('was deleted', text)
        self.assertIn('[unfinished files remain]', self.logged[-1])
        self.assertNotIn(self.out, self.logged[-1])
        many = [f'{held}{n}' for n in range(8)]
        text = report(hve.NIFTI, left=many, cancelled=True)[0][0]
        self.assertTrue(text.endswith(f'{held}4\n… (+3)'), text)

    def test_what_is_left_when_the_program_ends(self):
        """Closing it waits for the unfinished folder to be deleted; if that
        does not work there is nobody to tell until it starts again."""
        page = self.page
        with mock.patch.object(page.copier, 'busy_exporting', return_value=True), \
                mock.patch.object(page.copier, 'stop') as stop:
            page.shutdown()
        self.assertGreater(stop.call_args.kwargs['timeout'], sum(hve._CLEAR_WAITS) + 8)
        note = {'kind': hve.DICOM, 'folder': self.out, 'tmp': 'gone'}
        self.lib.set_setting('exports', json.dumps([note]))
        os.mkdir(os.path.join(self.out, 'DICOM'))
        page.start()
        self.wait()
        (text, trouble, reveal), = self.told
        self.assertTrue(text.endswith(os.path.join(self.out, 'DICOM')) and trouble and reveal)
        self.assertIn('ended last time', text)
        self.assertFalse([x for x in self.logged if self.out in x])
        self.told.clear()
        page.start()
        self.wait()
        self.assertEqual(self.told, [])
        # What the user has seen is not told again.
        self.lib.set_setting('exports', json.dumps([note]))
        page._on_exported({**hvc.new_result(), 'kind': hve.DICOM, 'folder': self.out, 'skipped': [],
                           'cancelled': True, 'left': [os.path.join(self.out, 'DICOM')]})
        self.assertEqual(self.lib.unfinished_exports(), [])

    def test_stop_and_what_is_in_use_meanwhile(self):
        """Nothing of a DICOM export stays, and the collection it reads from
        cannot be deleted from under it."""
        rid = self.collection(self.kim, self.lee)
        real, began, go_on = hvc.copy_file, threading.Event(), threading.Event()

        def slow(*args):
            began.set()
            go_on.wait(10)
            return real(*args)
        plans = self.page._export_plans([self.kim, self.lee], rid)
        self.assertEqual([p['source'] for p in plans], [rid, rid])
        with mock.patch.object(hvc, 'copy_file', slow):
            self.page.export_studies(hve.DICOM, os.path.join(self.out, 'x'), plans)
            self.assertTrue(began.wait(10))
            self.pump(0.05)
            self.assertTrue(self.page.scan_box.isVisible())
            self.assertRegex(self.page.scan_label.text(), r'^Exporting: 0 / 13 images')
            self.assertTrue(self.page.copier.busy_with(rid) and not self.page.copier.busy_with(self.src))
            self.assertFalse(self.page.delete_collection(rid) or self.page.take_out(rid, [self.kim]))
            asked = []
            for answer in (QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes):
                with mock.patch.object(QMessageBox, 'question',
                                       side_effect=lambda *a, x=answer: asked.append(a[2]) or x):
                    self.assertEqual(self.page.may_close(), answer == QMessageBox.StandardButton.Yes)
            self.assertIn('Studies are being exported', asked[0])
            self.page._stop_work()
            go_on.set()
            self.wait()
        self.assertEqual((self.made(), self.told), ([], []))
        self.assertIn('was stopped', self.messages[-1])
        self.assertFalse(self.page.copier.busy_with(rid))
        self.assertTrue(self.page.may_close())              # without asking

    def test_from_where_the_list_is(self):
        """A study that is in a folder and in a collection: from the one shown."""
        rid = self.collection(self.kim)
        self.page._show_view(('root', rid))
        self.assertEqual(self.page._export_plans([self.kim], self.page._viewed_root())[0]['source'], rid)
        self.assertEqual(self.page._export_plans([self.kim])[0]['source'], self.src)
        os.rename(self.lib.root_path(rid), os.path.join(self.tmp, 'unplugged'))
        self.assertEqual(self.page._export_plans([self.kim], rid)[0]['source'], self.src)

    def test_one_of_two_drives_is_not_there(self):
        """Said before, not found out by the one who gets it."""
        self.collection(self.kim)
        os.rename(self.data, self.data + '-gone')

        def look(dlg):
            self.assertIn('drive is not connected: 1', dlg.problem.text())
            self.assertTrue(dlg.total.text().startswith('Studies: 1, series: 2'))
            dlg.only.setText('nothing like it')
            self.assertEqual(len(dlg.problem.text().split('\n')), 2)
            dlg.only.clear()
            return True
        self.ask([self.kim, self.lee], do=look)
        self.assertTrue(self.told[-1][0].startswith('7 image(s) exported'))

    def test_drive_that_is_not_there(self):
        os.rename(self.data, self.data + '-gone')
        self.ask([self.kim, self.lee])
        self.assertEqual((self.dialogs, self.made()), ([], []))
        self.assertIn('reading', self.messages[-1])

    # ── menus ─────────────────────────────────────────────────
    def choose(self, open_menu, text):
        """Open a context menu, choose an entry -> what the dialog got."""
        seen = []

        def pick(menu, *_a):
            action = next(a for a in menu.actions() if a.text() == text)
            return action if action.isEnabled() else None
        with mock.patch.object(QMenu, 'exec', pick), mock.patch.object(
                ui._ExportDialog, 'exec', lambda dlg: seen.append(
                    [(p['study_uid'], [s['description'] for s in p['series']]) for p in dlg._plans])):
            open_menu()
        return seen

    def test_menus(self):
        page = self.page
        page._show_view(('quick', 'all'))
        page.table.selectAll()
        page.table.selectionModel().setCurrentIndex(
            page.proxy.index(0, 0), QItemSelectionModel.SelectionFlag.NoUpdate)
        kim, lee = (self.kim, ['T2', 'Arterial']), (self.lee, ['Scout', 'Lung'])
        table = lambda: page._study_menu(page.table.visualRect(page.proxy.index(0, 0)).center())    # noqa: E731
        self.assertEqual(self.choose(table, 'Export studies…'), [[kim, lee]])
        # one series
        page.table.selectRow(1)
        self.pump(0.15)
        strip = lambda: page._series_menu(page.series.visualItemRect(page.series.item(1)).center())  # noqa: E731
        self.assertEqual(self.choose(strip, 'Export this series only…'), [[(self.lee, ['Lung'])]])
        page._series_menu(page.series.viewport().rect().bottomRight())            # beside them
        opened = []
        page.open_files.connect(lambda *a: opened.append(a[2]))
        self.choose(strip, 'Open')
        self.assertEqual(opened, [page.series.item(1).data(Qt.ItemDataRole.UserRole)])
        # a folder, and one in it
        folder = next(page.tree.topLevelItem(i).child(0) for i in range(page.tree.topLevelItemCount())
                      if page.tree.topLevelItem(i).text(0) == 'Folders')
        at = lambda item: page._source_menu(page.tree.visualItemRect(item).center())      # noqa: E731
        found, = self.choose(lambda: at(folder), 'Export studies…')
        self.assertEqual(sorted(found), sorted([kim, lee]))
        folder.setExpanded(True)
        self.assertEqual(self.choose(lambda: at(folder.child(0)), 'Export studies…'), [[lee]])

    def test_dialogs_in_every_language(self):
        """Long texts wrap, nothing is cut off."""
        for lang, strings in ui.STRINGS.items():
            self.page._tr = lambda k, words=strings: words.get(k, k)

            def look(dlg):
                for kind in hve.KINDS:
                    dlg.kinds[kind].click()
                    self.app.processEvents()
                    self.assertEqual(dlg.width(), 640, lang)
                    for label in dlg.findChildren(ui.QLabel):
                        if label.isVisible() and label.wordWrap():
                            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()), lang)
            self.ask([self.kim, self.lee], do=look)


if __name__ == '__main__':
    unittest.main()
