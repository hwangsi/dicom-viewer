"""Tests for the library page (hv_library_ui).  Needs PyQt6; no display.

    python -m unittest discover -s tests
"""

import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QInputMethodEvent, QInputMethodQueryEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication
    import hv_library_ui
    from hv_library_ui import LibraryPage
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

import hv_library                                   # noqa: E402
from hv_library import Library                      # noqa: E402
from make_dicom import write_study                  # noqa: E402


def _day(n):
    return (date.today() - timedelta(days=n)).strftime('%Y%m%d')


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class LibraryPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv[:1])

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvui-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data = os.path.join(self.tmp, 'reading')
        self.kim, self.kim_series = write_study(
            os.path.join(self.data, 'kim'), series=[(2, 'T2', 3), (9, 'Arterial', 4)],
            patient_name='김영희', patient_id='10458821', sex='F', modality='MR',
            study_date=_day(0), study_description='Liver MRI')
        self.lee, _ = write_study(
            os.path.join(self.data, 'lee'), series=[(2, 'Lung', 5)],
            patient_name='이철수', patient_id='10099312', sex='M', modality='CT',
            study_date=_day(3), study_description='Chest CT')
        self.old, _ = write_study(
            os.path.join(self.data, 'old'), series=[(1, 'PA', 1)],
            patient_name='PARK^MINSU', patient_id='10377140', sex='M', modality='CR',
            study_date=_day(90), study_description='Chest PA')

        self.lib = Library(os.path.join(self.tmp, 'db', 'library.db'))
        self.messages, self.opened = [], []
        strings = hv_library_ui.STRINGS['en']
        self.page = LibraryPage(self.lib, lambda k: strings.get(k, k),
                                os.path.join(self.tmp, 'thumbs'))
        self.page.message.connect(self.messages.append)
        self.page.open_files.connect(lambda *a: self.opened.append(a))
        self.page.resize(1400, 900)
        self.page.show()
        self.addCleanup(self._close)
        self.page.add_folders([self.data])
        self.wait_idle()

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

    def wait_idle(self):
        self.pump(0.1)
        end = time.time() + 30
        while self.page.scanner.busy() and time.time() < end:
            self.pump(0.02)
        self.pump(0.2)

    def shown(self):
        proxy = self.page.proxy
        return [self.page._row_at(proxy.index(i, 0))['study_uid']
                for i in range(proxy.rowCount())]

    def select(self, uid):
        src = self.page.model.index(self.page.model.row_of(uid), 0)
        self.page.table.selectRow(self.page.proxy.mapFromSource(src).row())
        self.pump(0.15)

    def stored(self, uid):
        return next(s for s in self.lib.studies() if s['study_uid'] == uid)

    # ── list ──────────────────────────────────────────────────
    def test_lists_newest_first_with_counts(self):
        self.assertEqual(self.shown(), [self.kim, self.lee, self.old])
        counts = {}
        tree = self.page.tree
        for i in range(tree.topLevelItemCount()):
            top = tree.topLevelItem(i)
            for k in range(top.childCount()):
                view = top.child(k).data(0, Qt.ItemDataRole.UserRole)
                counts[view] = top.child(k).text(1)
        self.assertEqual(counts[('quick', 'all')], '3')
        self.assertEqual(counts[('quick', 'today')], '1')
        self.assertEqual(counts[('quick', '7d')], '2')
        self.assertEqual(counts[('quick', 'unread')], '3')
        self.assertEqual(counts[('quick', 'flagged')], '0')
        self.assertEqual(self.page.stack.currentIndex(), 0)

    def test_search_and_chips(self):
        self.page.table.setFocus()
        QTest.keyClicks(self.page.table, 'chest')        # typing in the list searches
        self.pump(0.1)
        self.assertEqual(self.page.search.text(), 'chest')
        self.assertEqual(self.shown(), [self.lee, self.old])
        QTest.keyClicks(self.page.search, ' 1037')        # every word must match
        self.pump(0.1)
        self.assertEqual(self.shown(), [self.old])
        QTest.keyClick(self.page.search, Qt.Key.Key_Escape)
        self.pump(0.1)
        self.assertEqual(len(self.shown()), 3)

        self.page._mod_chips['CT'].click()
        self.assertEqual(self.shown(), [self.lee])
        self.page._mod_chips['MR'].click()                # either modality
        self.assertEqual(self.shown(), [self.kim, self.lee])
        self.page._mod_chips['CT'].click()
        self.page._mod_chips['MR'].click()

        self.page._date_chips[2].click()                  # 7 days
        self.assertEqual(self.shown(), [self.kim, self.lee])
        self.page._date_chips[1].click()                  # today
        self.assertEqual(self.shown(), [self.kim])
        self.page.search.setText('nothing like this')
        self.pump(0.1)
        self.assertEqual(self.page.stack.currentIndex(), 2)   # "no studies match"

    def compose(self, commit='', preedit=''):
        """What an input method sends to the list while Hangul is typed."""
        ev = QInputMethodEvent(preedit, [])
        ev.setCommitString(commit)
        QApplication.sendEvent(self.page.table, ev)
        self.pump(0.02)

    def test_hangul_typed_on_the_list_searches_from_the_first_letter(self):
        page = self.page
        page.window().activateWindow()
        page.table.setFocus()
        self.pump(0.1)
        ask = QInputMethodQueryEvent(Qt.InputMethodQuery.ImEnabled)
        QApplication.sendEvent(page.table, ask)              # the input method stays on for the list
        self.assertTrue(ask.value(Qt.InputMethodQuery.ImEnabled))

        # 김영희, as the Korean keyboard composes it: each event replaces the
        # syllable in progress; a finished syllable comes with the next one.
        for preedit in ('ㄱ', '기', '김'):
            self.compose(preedit=preedit)
            self.assertEqual(page.search.text(), preedit)
            # "ㄱ" and "기" match nothing.  The list stays where it is all the
            # same: swapping it for the "no studies match" page hid the widget
            # with the focus, and with the real Windows input method that
            # broke the syllable up and left the keyboard dead.
            self.assertEqual(self.shown(), [self.kim] if preedit == '김' else [])
            self.assertEqual(page.stack.currentIndex(), 0)
            self.assertTrue(page.table.isVisible())
            self.assertIs(page.focusWidget(), page.table)
        self.assertEqual(self.shown(), [self.kim])           # filtered while the syllable is composed
        self.assertIs(page.focusWidget(), page.table)        # the focus has not moved: it would break the syllable
        self.compose(commit='김', preedit='ㅇ')
        self.assertEqual(page.search.text(), '김ㅇ')
        self.compose(preedit='영')
        self.assertIs(page.focusWidget(), page.table)
        self.compose(commit='영')                            # finished (Space, Enter, another key...)
        self.assertEqual(page.search.text(), '김영')
        self.assertIs(page.focusWidget(), page.search)       # ...then on in the search box, as after "kim"
        self.assertEqual(self.shown(), [self.kim])

        # Some input methods finish the syllable first and start the next one
        # in a second event: nothing is lost or doubled either way.
        page.search.clear()
        page.table.setFocus()
        self.compose(preedit='이')
        self.compose(commit='이')
        self.compose(preedit='ㅊ')
        self.compose(preedit='철')
        self.compose(commit='철')
        self.assertEqual(page.search.text(), '이철')
        self.assertEqual(self.shown(), [self.lee])

        # A syllable that still matches nothing when it is finished: only
        # then the "no studies match" page -- and the keys go on working, in
        # the search box.
        page.search.clear()
        page.table.setFocus()
        self.pump(0.05)
        self.compose(preedit='ㅋ')
        self.compose(preedit='쿄')
        self.assertEqual(page.stack.currentIndex(), 0)
        self.assertIs(page.focusWidget(), page.table)
        self.compose(commit='쿄')
        self.assertEqual(page.search.text(), '쿄')
        self.assertEqual(page.stack.currentIndex(), 2)
        self.assertIs(page.focusWidget(), page.search)
        QTest.keyClick(page.focusWidget(), Qt.Key.Key_Return)   # no list to go to...
        QTest.keyClick(page.focusWidget(), Qt.Key.Key_Backspace)
        self.pump(0.05)
        self.assertEqual(page.search.text(), '')
        self.assertEqual(page.stack.currentIndex(), 0)
        self.assertEqual(len(self.shown()), 3)
        self.assertIs(page.focusWidget(), page.search)          # ...and none that takes the focus when it is back
        QTest.keyClick(page.focusWidget(), Qt.Key.Key_Down)  # back to the list, as ever
        self.assertIs(page.focusWidget(), page.table)

        # A syllable taken back with Backspace leaves nothing behind...
        page.search.clear()
        page.table.setFocus()
        self.compose(preedit='ㅊ')
        self.compose()
        self.assertEqual(page.search.text(), '')
        self.assertIs(page.focusWidget(), page.table)
        self.assertEqual(len(self.shown()), 3)
        # The composition ended because the focus went elsewhere (a click on
        # the folder list): the text is kept, the focus is not pulled back.
        page.search.clear()
        page.table.setFocus()
        self.compose(preedit='박')
        page.tree.setFocus()
        self.compose(commit='박')
        self.assertEqual(page.search.text(), '박')
        self.assertIs(page.focusWidget(), page.tree)
        page.table.setFocus()
        # ...and Backspace on the list takes back what was typed there.
        page.search.setText('kim')
        QTest.keyClick(page.table, Qt.Key.Key_Backspace)
        self.assertEqual(page.search.text(), 'ki')
        self.assertIs(page.focusWidget(), page.search)

    # ── opening ───────────────────────────────────────────────
    def test_enter_opens_the_study_and_marks_it_in_progress(self):
        self.select(self.kim)
        QTest.keyClick(self.page.table, Qt.Key.Key_Return)
        self.pump(0.1)
        self.assertEqual(len(self.opened), 1)
        paths, key, series_uid = self.opened[0]
        self.assertEqual(len(paths), 7)
        self.assertTrue(all(os.path.isfile(p) for p in paths))
        self.assertTrue(key.startswith(f"study:{self.kim}@"))
        self.assertEqual(series_uid, '')
        self.assertEqual(self.stored(self.kim)['status'], hv_library.STATUS_ACTIVE)
        self.assertEqual(self.stored(self.lee)['status'], hv_library.STATUS_UNREAD)

    def test_series_strip_opens_at_that_series(self):
        self.select(self.kim)
        self.assertEqual(self.page.series.count(), 2)
        item = self.page.series.item(1)
        self.assertEqual(item.text(), '[9] Arterial')
        self.page.series.itemDoubleClicked.emit(item)
        self.assertEqual(self.opened[0][2], self.kim_series[1])
        self.pump(1.0)                                    # thumbnails land in the cache
        self.assertEqual(len(os.listdir(os.path.join(self.tmp, 'thumbs'))), 2)

    def test_unplugged_folder_is_kept_and_cannot_be_opened(self):
        os.rename(self.data, self.data + '-gone')
        self.page.rescan()
        self.wait_idle()
        self.assertEqual(len(self.shown()), 3)
        self.assertFalse(any(r['online'] for r in self.page.model.rows))
        self.select(self.kim)
        self.assertFalse(self.page.open_btn.isEnabled())
        self.assertEqual(self.page.series.count(), 2)     # still listed from the index
        self.page.open_current()
        self.assertEqual(self.opened, [])
        self.assertIn('not connected', self.messages[-1])

        os.rename(self.data + '-gone', self.data)
        self.page.rescan()
        self.wait_idle()
        self.assertTrue(all(r['online'] for r in self.page.model.rows))

    def test_drive_pulled_after_the_last_scan(self):
        self.select(self.kim)
        os.rename(self.data, self.data + '-gone')
        self.page.open_current()                          # the index still says online
        self.pump(0.1)
        self.assertEqual(self.opened, [])
        self.assertFalse(any(r['online'] for r in self.page.model.rows))

    # ── what the user enters ──────────────────────────────────
    def test_status_star_tags_and_memo_are_saved(self):
        self.select(self.lee)
        self.page._status_btns[hv_library.STATUS_DONE].click()
        self.page.star_btn.click()
        self.page.tags.setFocus()
        QTest.keyClicks(self.page.tags, 'nodule; follow-up, nodule')
        QTest.keyClick(self.page.tags, Qt.Key.Key_Return)
        self.page.memo.setFocus()
        QTest.keyClicks(self.page.memo, 'window width 1500')   # W types, it is not a shortcut
        self.select(self.kim)                             # leaving the study saves the memo
        st = self.stored(self.lee)
        self.assertEqual(st['status'], hv_library.STATUS_DONE)
        self.assertTrue(st['flagged'])
        self.assertEqual(st['tags'], 'nodule, follow-up')
        self.assertEqual(st['comment'], 'window width 1500')
        self.assertEqual(self.stored(self.kim)['comment'], '')

        self.page.search.setText('follow-up')             # memo and tags are searchable
        self.pump(0.1)
        self.assertEqual(self.shown(), [self.lee])

    def test_status_applies_to_every_selected_study(self):
        self.page.table.selectAll()
        self.pump(0.15)
        self.page._status_btns[hv_library.STATUS_DONE].click()
        self.assertEqual({s['status'] for s in self.lib.studies()}, {hv_library.STATUS_DONE})

    def test_rescan_while_typing_leaves_the_field_alone(self):
        self.select(self.lee)
        self.page.activateWindow()
        self.page.tags.setFocus()
        QTest.keyClicks(self.page.tags, 'nodule, ')
        self.assertTrue(self.page.tags.hasFocus())
        self.page.reload()                                # what a background scan does
        self.pump(0.2)
        self.assertEqual(self.page.tags.text(), 'nodule, ')

    def test_enter_opens_every_selected_study_the_focused_one_last(self):
        self.page.table.selectAll()
        cur = self.page.proxy.mapFromSource(
            self.page.model.index(self.page.model.row_of(self.lee), 0))
        self.page.table.selectionModel().setCurrentIndex(
            cur, self.page.table.selectionModel().SelectionFlag.NoUpdate)
        self.pump(0.2)
        QTest.keyClick(self.page.table, Qt.Key.Key_Return)
        self.pump(0.1)
        keys = [key.split('@')[0] for _paths, key, _series in self.opened]
        self.assertEqual(sorted(keys), sorted(f"study:{u}" for u in (self.kim, self.lee, self.old)))
        self.assertEqual(keys[-1], f"study:{self.lee}")
        self.assertTrue(all(self.stored(u)['status'] == hv_library.STATUS_ACTIVE
                            for u in (self.kim, self.lee, self.old)))

    # ── folder hierarchy ──────────────────────────────────────
    def source(self, view):
        """The source-tree item of a view, looking only at what is filled in."""
        def walk(item):
            if item.data(0, Qt.ItemDataRole.UserRole) == view:
                return item
            for i in range(item.childCount()):
                found = walk(item.child(i))
                if found is not None:
                    return found
            return None
        tree = self.page.tree
        for i in range(tree.topLevelItemCount()):
            found = walk(tree.topLevelItem(i))
            if found is not None:
                return found
        return None

    def below(self, item):
        return [(item.child(i).text(0), item.child(i).text(1)) for i in range(item.childCount())]

    def add_research_folder(self):
        base = os.path.join(self.tmp, 'research')
        uids = {}
        for group, case in (('benign', 'case 2'), ('benign', 'case 10'), ('cancer', 'case 9')):
            uids[case], _ = write_study(os.path.join(base, group, case),
                                        series=[(1, 'T2', 2), (2, 'ADC', 2)],
                                        patient_name='ANON', patient_id=case, modality='MR',
                                        study_date=_day(5))
        self.page.add_folders([base])
        self.wait_idle()
        rid = next(r['id'] for r in self.lib.roots() if r['path'].endswith('research'))
        return rid, uids

    def test_subfolders_are_listed_and_filter_the_list(self):
        rid, uids = self.add_research_folder()
        root = self.source(('root', rid))
        self.assertEqual(root.text(1), '3')
        self.assertEqual(self.below(root), [])            # filled in when opened
        root.setExpanded(True)
        self.pump(0.05)
        self.assertEqual(self.below(root), [('benign', '2'), ('cancer', '1')])

        benign = self.source(('dir', rid, 'benign'))
        self.page.tree.setCurrentItem(benign)
        self.pump(0.1)
        self.assertEqual(sorted(self.shown()), sorted([uids['case 2'], uids['case 10']]))
        benign.setExpanded(True)
        self.pump(0.05)
        self.assertEqual(self.below(benign), [('case 2', '1'), ('case 10', '1')])   # 2 before 10

        self.page.tree.setCurrentItem(self.source(('dir', rid, 'benign/case 10')))
        self.pump(0.1)
        self.assertEqual(self.shown(), [uids['case 10']])
        self.select(uids['case 10'])
        self.page.open_current()                          # opened from the folder it is shown in
        self.assertTrue(self.opened[-1][1].endswith(f"@{rid}"))

        # A rescan rebuilds the tree: what was open stays open, the choice stays.
        self.page.rescan()
        self.wait_idle()
        self.assertEqual(self.page._view, ('dir', rid, 'benign/case 10'))
        self.assertEqual(self.page.tree.currentItem().text(0), 'case 10')
        self.assertEqual(self.below(self.source(('root', rid))), [('benign', '2'), ('cancer', '1')])
        self.assertEqual(self.shown(), [uids['case 10']])

        # The folder goes away: fall back to the registered folder.
        shutil.rmtree(os.path.join(self.tmp, 'research', 'benign', 'case 10'))
        self.page.rescan()
        self.wait_idle()
        self.assertEqual(self.page._view, ('root', rid))
        self.assertEqual(sorted(self.shown()), sorted([uids['case 2'], uids['case 9']]))

    def test_a_long_folder_tree_stays_where_it_was_scrolled(self):
        base = os.path.join(self.tmp, 'many')
        for k in range(1, 46):
            write_study(os.path.join(base, f"case {k}"), series=[(1, 'A', 1), (2, 'B', 1)],
                        patient_id=f"M{k}", study_date=_day(8))
        self.page.add_folders([base])
        self.wait_idle()
        rid = next(r['id'] for r in self.lib.roots() if r['path'].endswith('many'))
        self.source(('root', rid)).setExpanded(True)
        self.pump(0.1)
        bar = self.page.tree.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(bar.maximum())
        self.pump(0.05)
        where = bar.value()
        self.page.reload()                                # as a scan in progress does
        self.assertEqual(bar.value(), where)
        self.pump(0.1)
        self.assertEqual(bar.value(), where)
        self.select(self.kim)
        self.page._on_status_clicked(hv_library.STATUS_DONE)     # rebuilds the counts
        self.pump(0.1)
        self.assertEqual(bar.value(), where)

    def test_series_folders_are_not_listed_below_a_study(self):
        rid = self.lib.roots()[0]['id']
        root = self.source(('root', rid))
        root.setExpanded(True)
        self.pump(0.05)
        self.assertEqual([name for name, _n in self.below(root)], ['kim', 'lee', 'old'])
        kim = self.source(('dir', rid, 'kim'))            # two series folders inside
        self.assertEqual(kim.childIndicatorPolicy(),
                         kim.ChildIndicatorPolicy.DontShowIndicatorWhenChildless)
        self.assertEqual(kim.childCount(), 0)

    def test_folder_names_are_shown_and_searchable(self):
        rid, uids = self.add_research_folder()
        row = next(r for r in self.page.model.rows if r['study_uid'] == uids['case 9'])
        self.assertEqual(row['loc_text'], 'research › cancer › case 9')
        self.assertTrue(row['loc_tip'].endswith(os.path.join('research', 'cancer', 'case 9')))
        self.page.tree.setCurrentItem(self.source(('quick', 'all')))
        self.page.search.setText('cancer')
        self.pump(0.1)
        self.assertEqual(self.shown(), [uids['case 9']])

    # ── folders ───────────────────────────────────────────────
    def test_remove_rebuild_and_wipe(self):
        self.select(self.kim)
        QTest.keyClicks(self.page.memo, 'keep this')
        self.page.rebuild_index()                         # memo typed just before is saved
        self.wait_idle()
        self.assertEqual(len(self.shown()), 3)
        self.assertEqual(self.stored(self.kim)['comment'], 'keep this')

        self.select(self.kim)
        self.pump(1.0)
        self.assertTrue(os.listdir(os.path.join(self.tmp, 'thumbs')))
        rid = self.lib.roots()[0]['id']
        self.page.remove_folder(rid)
        self.assertEqual(self.shown(), [])
        self.assertEqual(self.page.stack.currentIndex(), 1)   # "no folders yet"

        self.page.add_folders([self.data])
        self.wait_idle()
        self.assertEqual(self.stored(self.kim)['comment'], 'keep this')
        self.page.wipe_all()
        self.assertEqual((self.lib.roots(), self.lib.studies()), ([], []))
        self.assertEqual(os.listdir(os.path.join(self.tmp, 'thumbs')), [])
        self.assertEqual(self.page.stack.currentIndex(), 1)
        self.assertTrue(os.path.isdir(os.path.join(self.data, 'kim', 'S002')))   # files untouched

        self.page.add_folders([self.data])
        self.wait_idle()
        self.assertEqual(self.stored(self.kim)['comment'], '')

    def test_export_then_import_into_an_empty_library(self):
        self.lib.set_comment(self.kim, 'from the first PC')
        dest = os.path.join(self.tmp, 'usb', hv_library.PORTABLE_NAME)
        self.assertEqual(self.page.export_library(dest), dest)
        self.assertIn('exported', self.messages[-1])
        self.assertIsNone(self.page.export_library(self.lib.db_path))
        self.assertIn('in use', self.messages[-1])

        self.page.wipe_all()
        self.assertEqual(self.shown(), [])
        self.assertTrue(self.page.import_library(dest))
        self.assertEqual(len(self.shown()), 3)                # listed at once, from the file
        self.assertIn('1 folder', self.messages[-1])
        self.wait_idle()
        self.assertEqual(len(self.shown()), 3)
        self.assertEqual(self.stored(self.kim)['comment'], 'from the first PC')

        self.assertFalse(self.page.import_library(os.path.join(self.tmp, 'nothing.db')))
        self.assertIn('could not be imported', self.messages[-1])

    def test_export_next_to_the_program_carries_on_in_that_file(self):
        program = os.path.join(self.tmp, 'program')
        self.page._export_dir = program
        dest = os.path.join(program, hv_library.PORTABLE_NAME)
        self.assertEqual(self.page.export_library(dest), dest)
        self.assertIn('Now using', self.messages[-1])
        self.lib = self.page._library                         # closed by _close()
        self.assertEqual(self.lib.db_path, dest)
        self.wait_idle()
        self.assertEqual(len(self.shown()), 3)
        self.select(self.kim)
        QTest.keyClicks(self.page.memo, 'after the export')
        self.page._flush_edits()
        reopened = Library(dest)
        self.addCleanup(reopened.close)
        self.assertEqual(next(s for s in reopened.studies()
                              if s['study_uid'] == self.kim)['comment'], 'after the export')

    def test_folder_tree_in_an_exported_and_in_an_imported_library(self):
        rid, uids = self.add_research_folder()
        self.source(('root', rid)).setExpanded(True)
        self.pump(0.05)
        self.page.tree.setCurrentItem(self.source(('dir', rid, 'benign')))
        self.pump(0.1)

        # Carrying on in the file exported next to the program: the tree is
        # as it was opened and the chosen subfolder still filters the list.
        program = os.path.join(self.tmp, 'program')
        self.page._export_dir = program
        dest = os.path.join(program, hv_library.PORTABLE_NAME)
        self.assertEqual(self.page.export_library(dest), dest)
        self.lib = self.page._library                         # closed by _close()
        self.wait_idle()
        self.assertEqual(self.page._view, ('dir', rid, 'benign'))
        self.assertEqual(self.below(self.source(('root', rid))), [('benign', '2'), ('cancer', '1')])
        self.assertEqual(sorted(self.shown()), sorted([uids['case 2'], uids['case 10']]))

        # Imported into an emptied library: the subfolders come with the index.
        usb = os.path.join(self.tmp, 'usb', hv_library.PORTABLE_NAME)
        self.assertEqual(self.page.export_library(usb), usb)
        self.page.wipe_all()
        self.assertTrue(self.page.import_library(usb))
        rid = next(r['id'] for r in self.lib.roots() if r['path'].endswith('research'))
        root = self.source(('root', rid))
        root.setExpanded(True)                                # the scan has not reported yet
        self.assertEqual(self.below(root), [('benign', '2'), ('cancer', '1')])
        self.wait_idle()                                      # ...and it rebuilds the tree
        self.assertEqual(self.below(self.source(('root', rid))), [('benign', '2'), ('cancer', '1')])
        self.page.tree.setCurrentItem(self.source(('dir', rid, 'cancer')))
        self.pump(0.1)
        self.assertEqual(self.shown(), [uids['case 9']])

    def test_rescan_right_after_stop_is_not_lost(self):
        big, _ = write_study(os.path.join(self.data, 'big'), series=[(1, 'Ax', 400)],
                             patient_id='BIG')
        self.page.rescan()
        self.page.scanner.stop()                          # "Stop", then "Rescan" at once
        self.page.rescan()
        self.wait_idle()
        self.assertEqual(self.stored(big)['n_images'], 400)
        self.assertFalse(self.page.scanner.busy())
        self.assertFalse(self.page.scan_box.isVisible())

    def test_adding_the_same_or_a_nested_folder_adds_nothing(self):
        self.page.add_folders([self.data, os.path.join(self.data, 'kim')])
        self.wait_idle()
        self.assertEqual(len(self.lib.roots()), 1)
        self.assertIn('already in the list', self.messages[-2])
        self.assertIn('inside the folder', self.messages[-1])
        self.assertEqual(len(self.shown()), 3)


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class StringTests(unittest.TestCase):
    def test_every_language_has_every_string_with_the_same_fields(self):
        ref = hv_library_ui.STRINGS['ko']
        fields = lambda text: sorted(re.findall(r'\{(\w+)\}', text))
        for lang, table in hv_library_ui.STRINGS.items():
            self.assertEqual(set(table), set(ref), lang)
            for key, text in table.items():
                self.assertEqual(fields(text), fields(ref[key]), f"{lang}:{key}")


if __name__ == '__main__':
    unittest.main()
