"""Tests for the viewer's study tabs (the real main window).  Needs PyQt6; no display.

    python -m unittest discover -s tests
"""

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import pydicom

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QMessageBox
    import dicom_viewer as dv
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

from make_dicom import write_study                  # noqa: E402


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class ViewerTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv[:1])

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvtabs-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        # The window keeps its index, settings and logs below these two: point
        # them at the temporary folder, never at the real ones.
        patch = mock.patch.dict(os.environ, {
            'LOCALAPPDATA': os.path.join(self.tmp, 'local'),
            'APPDATA': os.path.join(self.tmp, 'roaming')})
        patch.start()
        self.addCleanup(patch.stop)
        # A library file exported next to the program is used instead of the
        # per-user one: the program folder is a temporary one here as well.
        self.program = os.path.join(self.tmp, 'program')
        patch = mock.patch.object(dv, '_program_dir', lambda: Path(self.program))
        patch.start()
        self.addCleanup(patch.stop)

        # The texts the tests look for are Korean, whatever the viewer on this PC is set to.
        patch = mock.patch.object(dv.LocaleManager.instance(), '_lang', 'ko')
        patch.start()
        self.addCleanup(patch.stop)
        self.data = os.path.join(self.tmp, 'data')
        self.a = os.path.join(self.data, 'a')
        self.b = os.path.join(self.data, 'b')
        self.c = os.path.join(self.data, 'c')
        self.uid_a, self.series_a = write_study(
            self.a, series=[(1, 'T2', 4), (2, 'DWI', 4), (3, 'ADC', 4)],
            patient_name='KIM^YOUNGHEE', patient_id='A1', modality='MR', study_date='20261224')
        self.uid_b, _ = write_study(
            self.b, series=[(1, 'Axial', 5), (2, 'Coronal', 3)],
            patient_name='이철수', patient_id='B2', modality='CT', study_date='20261220')
        self.uid_c, _ = write_study(
            self.c, series=[(1, 'Pre', 2), (2, 'Post', 2)],
            patient_name='PARK^MINSU', patient_id='C3', modality='CT', study_date='20261101')

        self.win = dv.DicomViewer()
        self.win.showNormal()
        self.win.resize(1400, 900)
        self.addCleanup(self._close)
        self.pump(0.05)

    def _close(self):
        self.win._shutdown_library()
        self.win.close()
        self.win.deleteLater()
        self.pump(0.05)
        self.win.library_page._library.close()

    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.005)

    def wait_idle(self):
        page = self.win.library_page
        self.pump(0.1)
        end = time.time() + 30
        while page.scanner.busy() and time.time() < end:
            self.pump(0.02)
        self.pump(0.2)

    def titles(self):
        """Tab titles without the library tab."""
        tabs = self.win._tabs
        return [tabs.tabText(i) for i in range(tabs.count()) if tabs.tabData(i) != 'library']

    def current_title(self):
        return self.win._tabs.tabText(self.win._tabs.currentIndex())

    def on_library(self):
        return self.win._stack.currentWidget() is self.win.library_page

    def click_tab(self, session):
        self.win._tabs.setCurrentIndex(self.win._tab_index(session))
        self.pump(0.05)

    def open_study(self, uid, series_uid=''):
        """Open a study from the library list, as Enter on its row does."""
        page = self.win.library_page
        src = page.model.index(page.model.row_of(uid), 0)
        page.table.selectRow(page.proxy.mapFromSource(src).row())
        self.pump(0.1)
        page.open_current(series_uid)
        self.pump(0.1)

    # ── opening ───────────────────────────────────────────────
    def test_each_study_gets_a_tab_and_keeps_what_was_set_up_in_it(self):
        win = self.win
        self.assertEqual(self.titles(), ['뷰어'])                 # the empty tab
        self.assertTrue(win._load_path(self.a))
        self.assertEqual(self.titles(), ['KIM YOUNGHEE · MR · 2026-12-24'])   # it was filled, not added to
        tab_a = win._session
        self.assertEqual((len(win._series_list), win.viewer_grid._mode), (3, '2x2'))
        panel = win.viewer_grid.panels[1]
        panel.wl, panel.ww, panel.zoom, panel.idx = 111.0, 222.0, 2.0, 3
        panel._render()
        win.viewer_grid._activate(panel)
        win.sync_manager.ctrl_toggle(win.viewer_grid.panels[0])
        win.sync_manager.ctrl_toggle(win.viewer_grid.panels[2])
        self.assertTrue(any(p._pixel_cache for p in tab_a.grid.panels))

        self.assertTrue(win._load_path(self.b))
        tab_b = win._session
        self.assertIsNot(tab_b, tab_a)
        self.assertEqual(self.titles(), ['KIM YOUNGHEE · MR · 2026-12-24', '이철수 · CT · 2026-12-20'])
        self.assertEqual(self.current_title(), '이철수 · CT · 2026-12-20')
        self.assertIs(win._stack.currentWidget(), tab_b.page)
        self.assertEqual((len(win._series_list), win.viewer_grid._mode), (2, '1x2'))
        self.assertFalse(win.sync_manager.is_active)             # sync groups are per tab
        # Decoded slices of the tab in the background were given back.
        self.assertFalse(any(p._pixel_cache for p in tab_a.grid.panels))

        self.click_tab(tab_a)
        self.assertIs(win._session, tab_a)
        self.assertIs(win._stack.currentWidget(), tab_a.page)
        self.assertEqual((len(win._series_list), win.viewer_grid._mode), (3, '2x2'))
        self.assertIs(win.viewer_grid.panels[1], panel)
        self.assertEqual((panel.wl, panel.ww, panel.zoom, panel.idx), (111.0, 222.0, 2.0, 3))
        self.assertIs(win.viewer_grid.active_panel, panel)
        self.assertTrue(win.sync_manager.is_active)
        self.assertIn('1-3 / 3', win._page_action.text())
        panel._navigate_slice(-1)                                # scrolling decodes again
        self.assertEqual(panel.idx, 2)
        self.assertIsNotNone(panel._disp_pix)

    def test_opening_what_is_already_open_goes_to_its_tab(self):
        win = self.win
        win._load_path(self.a)
        tab_a = win._session
        win.viewer_grid.panels[0].zoom = 3.0
        win._load_path(self.b)
        self.assertTrue(win._load_path(self.a))
        self.assertIs(win._session, tab_a)
        self.assertEqual(len(self.titles()), 2)
        self.assertEqual(win.viewer_grid.panels[0].zoom, 3.0)    # not loaded again

        # The folder changed on disk: the same tab is loaded again.
        write_study(self.a, series=[(9, 'Late', 2)], study_uid=self.uid_a,
                    patient_name='KIM^YOUNGHEE', patient_id='A1', modality='MR',
                    study_date='20261224')
        self.assertTrue(win._load_path(self.a))
        self.assertIs(win._session, tab_a)
        self.assertEqual(len(self.titles()), 2)
        self.assertEqual(len(win._series_list), 4)

    def test_a_folder_that_cannot_be_read_leaves_the_tabs_alone(self):
        win = self.win
        win._load_path(self.a)
        empty = os.path.join(self.tmp, 'empty')
        os.makedirs(empty)
        with open(os.path.join(empty, 'notes.dcm'), 'wb') as f:
            f.write(b'not dicom at all' * 50)
        with mock.patch.object(QMessageBox, 'warning', return_value=None):
            self.assertFalse(win._load_path(empty))
        self.assertEqual(self.titles(), ['KIM YOUNGHEE · MR · 2026-12-24'])
        self.assertEqual(len(win._series_list), 3)

    def test_several_dropped_folders_open_one_tab_each(self):
        self.win._open_dropped([self.a, self.b, self.c])
        self.assertEqual(len(self.titles()), 3)
        self.assertEqual(self.current_title(), 'PARK MINSU · CT · 2026-11-01')

    def test_a_folder_with_several_patients_is_named_after_the_folder(self):
        self.win._load_path(self.data)
        self.assertEqual(self.titles(), ['data (3명)'])
        self.assertEqual(len(self.win._series_list), 7)

    def test_a_new_tab_takes_over_a_layout_only_if_the_user_chose_it(self):
        win = self.win
        win._load_path(self.a)                                   # 3 series -> 2x2 by itself
        win._load_path(self.b)
        self.assertEqual(win.viewer_grid._mode, '1x2')           # fits its own 2 series
        win._change_layout('3x3')
        win._toggle_tags()                                       # overlay: annotations only
        win._load_path(self.c)
        self.assertEqual(win.viewer_grid._mode, '3x3')
        self.assertEqual(win.viewer_grid.overlay_state(), (False, True))

    # ── closing ───────────────────────────────────────────────
    def test_closing_tabs(self):
        win = self.win
        win._load_path(self.a)
        tab_a = win._session
        win._load_path(self.b)
        tab_b = win._session
        win._load_path(self.c)
        self.click_tab(tab_b)
        win._close_current_tab()                                 # Ctrl+W: on to the tab at its right
        self.assertEqual(self.titles(), ['KIM YOUNGHEE · MR · 2026-12-24', 'PARK MINSU · CT · 2026-11-01'])
        self.assertEqual(self.current_title(), 'PARK MINSU · CT · 2026-11-01')
        self.assertNotIn(tab_b, win._sessions)
        self.assertEqual(win._stack.indexOf(tab_b.page), -1)

        win._close_session(tab_a)                                # a tab in the background
        self.assertEqual(self.current_title(), 'PARK MINSU · CT · 2026-11-01')
        self.assertEqual(len(win._series_list), 2)

        win._close_current_tab()                                 # the last one
        self.assertEqual(self.titles(), ['뷰어'])
        self.assertEqual(win._series_list, [])
        self.assertFalse(self.on_library())                      # no folders registered: stay here
        self.assertEqual(win.viewer_grid._mode, '1x1')
        win._close_current_tab()                                 # the empty tab cannot be closed
        self.assertEqual(self.titles(), ['뷰어'])
        self.assertTrue(win._load_path(self.a))                  # and it is used again
        self.assertEqual(self.titles(), ['KIM YOUNGHEE · MR · 2026-12-24'])

    def test_at_the_tab_limit_the_longest_unused_tab_can_make_room(self):
        win = self.win
        with mock.patch.object(dv, '_MAX_STUDY_TABS', 2):
            win._load_path(self.a)
            win._load_path(self.b)
            with mock.patch.object(QMessageBox, 'question',
                                   return_value=QMessageBox.StandardButton.No) as ask:
                self.assertFalse(win._load_path(self.c))
            self.assertIn('KIM YOUNGHEE', ask.call_args[0][2])
            self.assertEqual(len(self.titles()), 2)
            self.assertEqual(self.current_title(), '이철수 · CT · 2026-12-20')
            with mock.patch.object(QMessageBox, 'question',
                                   return_value=QMessageBox.StandardButton.Yes):
                self.assertTrue(win._load_path(self.c))
            self.assertEqual(self.titles(), ['이철수 · CT · 2026-12-20', 'PARK MINSU · CT · 2026-11-01'])
            self.assertEqual(len(win._series_list), 2)

    def test_tabs_stay_put_while_a_study_is_loading(self):
        win = self.win
        win._load_path(self.a)
        tab_a = win._session
        win._load_path(self.b)
        tab_b = win._session
        win._loading = True                                      # as during a load
        try:
            self.assertFalse(win._load_path(self.c))
            self.click_tab(tab_a)
            self.assertIs(win._session, tab_b)
            self.assertEqual(self.current_title(), '이철수 · CT · 2026-12-20')
            win._close_current_tab()
            self.assertIn(tab_b, win._sessions)
        finally:
            win._loading = False
        self.assertEqual(len(self.titles()), 2)

    # ── with the library ──────────────────────────────────────
    def test_library_studies_open_in_tabs_and_w_switches(self):
        win, page = self.win, self.win.library_page
        win._show_library(True)
        page.add_folders([self.data])
        self.wait_idle()
        self.assertEqual(page.model.rowCount(), 3)
        open_study = self.open_study

        open_study(self.uid_a)
        tab_a = win._session
        self.assertFalse(self.on_library())
        self.assertTrue(tab_a.source.startswith(f"study:{self.uid_a}@"))
        self.assertEqual(self.titles(), ['KIM YOUNGHEE · MR · 2026-12-24'])

        win.toggle_library()                                     # W
        self.assertTrue(self.on_library())
        self.assertEqual(win._tabs.tabData(win._tabs.currentIndex()), 'library')
        self.assertFalse(any(a.isEnabled() for a in win._viewer_actions()))
        open_study(self.uid_b)
        self.assertEqual(len(self.titles()), 2)
        win.toggle_library()
        win.toggle_library()                                     # back to the tab that was showing
        self.assertEqual(self.current_title(), '이철수 · CT · 2026-12-20')
        self.assertTrue(all(a.isEnabled() for a in win._viewer_actions()))

        # Opening A again from the list, at one of its series: its tab, that series active.
        win.toggle_library()
        open_study(self.uid_a, self.series_a[2])
        self.assertIs(win._session, tab_a)
        self.assertEqual(len(self.titles()), 2)
        active = win.viewer_grid.active_panel
        self.assertEqual(str(active.series[0][1].SeriesInstanceUID), self.series_a[2])

        # Enter on a selection of several studies: one tab each.
        win.toggle_library()
        page.table.selectAll()
        self.pump(0.1)
        page.open_selected()
        self.pump(0.1)
        self.assertEqual(len(self.titles()), 3)

        # Closing the last tab goes back to the list.
        for session in list(win._sessions):
            win._close_session(session)
        self.assertEqual(self.titles(), ['뷰어'])
        self.assertTrue(self.on_library())
        self.assertEqual(win._tabs.tabData(win._tabs.currentIndex()), 'library')

    def test_exporting_next_to_the_program_leaves_the_open_tabs_alone(self):
        win, page = self.win, self.win.library_page
        win._show_library(True)
        page.add_folders([self.data])
        self.wait_idle()
        self.open_study(self.uid_a)
        tab_a = win._session
        panel = win.viewer_grid.panels[0]
        panel.wl, panel.zoom = 77.0, 1.5
        win.toggle_library()

        # Exported into the program's folder, the window carries on in that file.
        dest = os.path.join(self.program, dv.PORTABLE_NAME)
        self.assertEqual(page.export_library(dest), dest)
        self.wait_idle()
        self.assertEqual(page._library.db_path, dest)
        self.assertEqual(page.model.rowCount(), 3)
        self.assertEqual(self.titles(), ['KIM YOUNGHEE · MR · 2026-12-24'])

        # The study that was open is still known as open: its tab, as it was.
        self.open_study(self.uid_a)
        self.assertIs(win._session, tab_a)
        self.assertEqual(len(self.titles()), 1)
        self.assertEqual((panel.wl, panel.zoom), (77.0, 1.5))
        # ...and another one opens from the new file into a tab of its own.
        win.toggle_library()
        self.open_study(self.uid_b)
        self.assertEqual(self.titles(), ['KIM YOUNGHEE · MR · 2026-12-24', '이철수 · CT · 2026-12-20'])

    def press_c(self):
        """C in the viewer -> the popup it opens (None if it opened nothing)."""
        win = self.win
        win.activateWindow()
        panel = win.viewer_grid.active_panel
        if panel is not None:
            panel.setFocus()
        self.pump(0.1)
        if win.isActiveWindow() and panel is not None:
            QTest.keyClick(panel, Qt.Key.Key_C)          # the key itself, through the shortcut
        else:
            win._close_ask_action.trigger()
        self.pump(0.05)
        return QApplication.activePopupWidget()

    def test_taking_a_study_out_of_a_collection_closes_its_tab(self):
        page = self.win.library_page
        page.add_folders([self.a, self.b])
        self.wait_idle()
        src = {r['name']: r['id'] for r in page._library.roots()}
        rid, _problem = page.new_collection('set', os.path.join(self.tmp, 'home'))
        page.add_to_collection([self.uid_a, self.uid_b], rid)
        while page.copier.busy():
            self.pump(0.02)
        self.wait_idle()
        page._trash = lambda path: shutil.rmtree(path) or True       # never the real recycle bin

        for view in (('root', rid), ('root', src[os.path.basename(self.a)])):
            page._view = page.proxy.view = view
            page._refilter()
            self.open_study(self.uid_a)
        page._view = page.proxy.view = ('root', rid)
        page._refilter()
        self.open_study(self.uid_b)
        self.assertEqual(len(self.titles()), 3)       # the copy of a, a itself, the copy of b
        self.win._show_library(True)
        page.take_out(rid, [self.uid_a])
        self.assertEqual([s.source for s in self.win._sessions],
                         [f'study:{self.uid_a}@{src[os.path.basename(self.a)]}',
                          f'study:{self.uid_b}@{rid}'])
        self.assertTrue(self.on_library())
        page.delete_collection(rid)
        self.assertEqual(len(self.win._sessions), 1)
        self.assertTrue(self.on_library())
        self.assertFalse([k for k in dv._header_cache if k.endswith(f'@{rid}')])

    def test_a_case_whose_diagnosis_is_hidden(self):
        page = self.win.library_page
        page.add_folders([self.data])
        self.wait_idle()
        rid, _ = page.new_collection('Cases', os.path.join(self.tmp, 'home'), purpose='teaching')
        page.add_to_collection([self.uid_a], rid)
        end = time.time() + 20
        while page.copier.busy() and time.time() < end:
            self.pump(0.02)
        self.wait_idle()
        named = lambda s: 'Test study' in s.tip                                     # noqa: E731

        def overlay(session):
            """What the panels of a tab write over the images."""
            out = []
            real = dv.build_overlay
            with mock.patch.object(dv, 'build_overlay',
                                   side_effect=lambda *a: out.append(real(*a)) or out[-1]):
                for p in session.grid.panels:
                    p.grab()
            self.assertGreaterEqual(len(out), sum(bool(p.series) for p in session.grid.panels))
            return str(out)
        page._library.set_setting('hide_diagnoses', '1')
        page.reload()
        self.open_study(self.uid_a)                         # from 'All studies': the folder's
        page._view = page.proxy.view = ('root', rid)
        page.reload()
        self.pump(0.1)
        self.win._show_library(True)
        self.open_study(self.uid_a)                         # the collection's
        folder, case = self.win._sessions
        self.assertNotEqual(folder.source, case.source)
        self.assertTrue(named(folder) and 'Test study' in overlay(folder))
        self.assertFalse(named(case) or 'Test study' in overlay(case))
        self.assertIn('T2', overlay(case))
        case.grid.set_layout('2x2' if case.grid._mode != '2x2' else '1x3')
        self.assertNotIn('Test study', overlay(case))
        page.hide_diagnoses(False)
        self.assertTrue(named(case) and 'Test study' in overlay(case))
        page.hide_diagnoses(True)
        self.assertFalse(named(case) or 'Test study' in overlay(case))
        self.assertTrue(named(folder) and 'Test study' in overlay(folder))

    def test_what_the_overlay_leaves_out(self):
        ds = pydicom.Dataset()
        ds.StudyDescription, ds.ProtocolName, ds.SeriesDescription = 'HCC follow-up', 'Liver HCC', 'Arterial'
        self.assertIn('HCC follow-up', str(dv.build_overlay(ds, 0, 1)))
        self.assertIn('Liver HCC', str(dv.build_overlay(ds, 0, 1)))
        self.assertNotIn('HCC', str(dv.build_overlay(ds, 0, 1, True)))
        self.assertIn('Arterial', str(dv.build_overlay(ds, 0, 1, True)))

    def test_slices_being_read_ahead_do_not_keep_a_copy_from_the_bin(self):
        page = self.win.library_page
        page.add_folders([self.a])
        self.wait_idle()
        rid, _problem = page.new_collection('set', os.path.join(self.tmp, 'home'))
        page.add_to_collection([self.uid_a], rid)
        while page.copier.busy():
            self.pump(0.02)
        self.wait_idle()
        reading, tries = [], []

        def slow_read(path):
            reading.append(path)
            time.sleep(0.5)
            reading.remove(path)

        def trash(path):                              # Windows does not move an open file
            tries.append(path)
            if any(p.startswith(path + os.sep) for p in reading):
                return False
            shutil.rmtree(path)
            return True
        page._trash = trash
        for closed_before in (False, True):           # with its tab open, and just closed
            page._view = page.proxy.view = ('root', rid)
            page._refilter()
            self.open_study(self.uid_a)
            with mock.patch.object(dv, '_read_pixel_array', slow_read):
                panel = self.win.viewer_grid.panels[0]
                panel._reset_pixel_cache()
                panel._schedule_prefetch()
                self.pump(0.1)
                self.assertTrue([p for p in reading if os.sep + 'home' + os.sep in p])
                if closed_before:
                    self.win._close_session(self.win._session)
                self.assertTrue(page.take_out(rid, [self.uid_a]))
            self.assertEqual((len(tries), reading), (1, []))
            del tries[:]
            page.add_to_collection([self.uid_a], rid)
            while page.copier.busy():
                self.pump(0.02)
            self.wait_idle()

    def test_c_asks_to_close_this_patient_or_all_of_them(self):
        win = self.win
        self.assertEqual(win._close_ask_action.shortcut().toString(), 'C')
        self.assertIsNone(self.press_c())                    # nothing is open: nothing to ask
        for path in (self.a, self.b, self.c):
            win._load_path(path)
        tab_a, tab_b, tab_c = win._sessions
        self.click_tab(tab_b)

        menu = self.press_c()
        self.assertEqual([a.text() for a in menu.actions()],
                         ['이 환자만 닫기\tC', '모든 환자 닫기 (3)\tA'])
        QTest.keyClick(menu, Qt.Key.Key_Escape)              # changed my mind
        self.pump(0.05)
        self.assertEqual(win._sessions, [tab_a, tab_b, tab_c])

        QTest.keyClick(self.press_c(), Qt.Key.Key_C)         # C, C: this patient only
        self.pump(0.05)
        self.assertIsNone(QApplication.activePopupWidget())
        self.assertEqual(win._sessions, [tab_a, tab_c])
        self.assertIs(win._session, tab_c)                   # the tab to the right is showing
        self.assertIs(win.focusWidget(), win.viewer_grid.active_panel)   # arrow keys go on working

        QTest.keyClick(self.press_c(), Qt.Key.Key_Return)    # Enter takes the first choice
        self.pump(0.05)
        self.assertEqual(win._sessions, [tab_a])

        menu = self.press_c()                                # one study left: "all" is greyed out
        self.assertFalse(menu.actions()[1].isEnabled())
        QTest.keyClick(menu, Qt.Key.Key_A)
        self.pump(0.05)
        self.assertEqual(win._sessions, [tab_a])
        QTest.keyClick(menu, Qt.Key.Key_Escape)
        self.pump(0.05)

        win._load_path(self.b)
        win._load_path(self.c)
        win._loading = True                                  # not while a study is loading
        win._close_ask_action.trigger()
        self.assertIsNone(QApplication.activePopupWidget())
        win._loading = False
        QTest.keyClick(self.press_c(), Qt.Key.Key_A)         # C, A: every patient
        self.pump(0.05)
        self.assertEqual(self.titles(), ['뷰어'])

        # On the library page the letter belongs to the search box.
        win._load_path(self.a)
        win._show_library(True)
        self.assertFalse(win._close_ask_action.isEnabled())
        win._close_ask_action.trigger()
        self.assertIsNone(QApplication.activePopupWidget())
        self.assertEqual(len(self.titles()), 1)

    def test_tab_shortcuts(self):
        win = self.win
        win._load_path(self.a)
        win._load_path(self.b)
        order = [win._tabs.tabData(i) for i in range(win._tabs.count())]
        win._step_tab(1)                                         # past the last tab: the library
        self.assertTrue(self.on_library())
        win._step_tab(1)
        self.assertIs(win._session, order[1])
        self.assertFalse(self.on_library())
        win._step_tab(-1)
        self.assertTrue(self.on_library())
        win._step_tab(-1)
        self.assertIs(win._session, order[2])
        close = next(a for a in win.findChildren(type(win._library_action)) if a.text() == 'Close Tab')
        self.assertEqual(close.shortcut().toString(), 'Ctrl+W')
        close.trigger()
        self.assertEqual(self.titles(), ['KIM YOUNGHEE · MR · 2026-12-24'])


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class StringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Kept: when the application goes, LocaleManager goes with it.
        cls.app = QApplication.instance() or QApplication(sys.argv[:1])

    def test_dialog_buttons_are_in_the_language_of_the_app(self):
        app = self.app
        texts = dv._ButtonTexts()
        app.installTranslator(texts)
        self.addCleanup(app.removeTranslator, texts)
        loc = dv.LocaleManager.instance()
        self.addCleanup(setattr, loc, '_lang', loc._lang)
        B = QMessageBox.StandardButton
        shown = {}
        for lang in dv._TRANSLATIONS:
            loc._lang = lang
            box = QMessageBox(QMessageBox.Icon.Question, 't', 'q', B.Ok | B.Yes | B.No | B.Cancel)
            shown[lang] = [box.button(b).text() for b in (B.Ok, B.Yes, B.No, B.Cancel)]
            box.deleteLater()
        self.assertEqual(shown['ko'], ['확인', '예(&Y)', '아니요(&N)', '취소'])
        self.assertEqual(shown['en'], ['OK', '&Yes', '&No', 'Cancel'])
        self.assertEqual([len(set(v)) for v in shown.values()], [4] * 5)
        # Everything else keeps Qt's text.
        self.assertEqual(app.translate('QPlatformTheme', 'Save'), 'Save')
        self.assertEqual(app.translate('Other', 'Cancel'), 'Cancel')

    def test_every_language_has_the_tab_strings(self):
        ref = {k for k in dv._TRANSLATIONS['ko'] if k.startswith('tab_')}
        self.assertIn('tab_limit_body', ref)
        for lang, table in dv._TRANSLATIONS.items():
            self.assertEqual({k for k in table if k.startswith('tab_')}, ref, lang)
            for key in ('status_tab_switched', 'status_loading_busy'):
                self.assertIn(key, table, lang)
            self.assertEqual(table['tab_limit_body'].count('{n}'), 1, lang)
            self.assertEqual(table['tab_limit_body'].count('{name}'), 1, lang)
            self.assertEqual(table['tab_close_every'].count('{n}'), 1, lang)


if __name__ == '__main__':
    unittest.main()
