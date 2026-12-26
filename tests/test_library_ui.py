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
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from PyQt6.QtCore import QEvent, QPointF, Qt
    from PyQt6.QtGui import QInputMethodEvent, QInputMethodQueryEvent, QMouseEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QInputDialog, QMenu, QMessageBox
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

    def entries(self):
        """{view: (text, count)} of the tree, what is highlighted in it."""
        tree, out = self.page.tree, {}

        def walk(item):
            for k in range(item.childCount()):
                kid = item.child(k)
                out[kid.data(0, Qt.ItemDataRole.UserRole)] = (kid.text(0), kid.text(1))
                walk(kid)
        walk(tree.invisibleRootItem())
        now = tree.currentItem()
        return out, now and now.data(0, Qt.ItemDataRole.UserRole)

    def choose(self, view):
        """Click on an entry of the tree."""
        tree = self.page.tree

        def find(item):
            for k in range(item.childCount()):
                kid = item.child(k)
                if kid.data(0, Qt.ItemDataRole.UserRole) == view:
                    return kid
                if find(kid) is not None:
                    return find(kid)
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                         pos=tree.visualItemRect(find(tree.invisibleRootItem())).center())
        self.pump(0.12)

    def answer(self, *names, replace=True):
        """Answer the questions for a name, and whether to replace."""
        names = list(names)
        yes = QMessageBox.StandardButton.Yes if replace else QMessageBox.StandardButton.No
        asked = []

        def text(_parent, _title, label, text=''):
            asked.append((label, text))
            name = names.pop(0) if names else None
            return (text if name is ... else name or '', name is not None)
        for what in (mock.patch.object(QInputDialog, 'getText', text),
                     mock.patch.object(QMessageBox, 'question', side_effect=lambda *a: asked.append(
                         a[2]) or yes)):
            what.start()
            self.addCleanup(what.stop)
        return asked

    def state(self):
        page = self.page
        return (page._view, page.search.text(),
                next(b.property('days') for b in page._date_chips if b.isChecked()),
                {m for m, b in page._mod_chips.items() if b.isChecked()})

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

    # ── saved filters ─────────────────────────────────────────
    def test_save_a_filter_and_use_it(self):
        page = self.page
        self.assertFalse(page.save_act.isVisible())               # nothing to save
        QTest.keyClicks(page.search, 'chest')
        page._mod_chips['CT'].click()
        page._date_chips[2].click()                               # 7 days
        self.assertTrue(page.save_act.isVisible())
        asked = self.answer(...)
        page.save_act.trigger()
        self.assertEqual(asked, [('Name shown in the list on the left', 'reading · chest · CT · 7 days')]
                         if page._view[0] == 'root' else
                         [('Name shown in the list on the left', 'chest · CT · 7 days')])
        name = asked[0][1]
        entries, now = self.entries()
        self.assertEqual((entries[('saved', name)], now), ((name, '1'), ('saved', name)))
        self.assertFalse(page.save_act.isVisible())               # that is saved now
        saved = self.state()
        # leaving it takes its conditions along
        self.choose(('quick', 'all'))
        self.assertEqual(self.state(), (('quick', 'all'), '', None, set()))
        self.assertEqual(self.shown(), [self.kim, self.lee, self.old])
        self.choose(('saved', name))
        self.assertEqual((self.state(), self.shown()), (saved, [self.lee]))
        self.choose(saved[0])                                     # also to the view it is in
        self.assertEqual(self.state(), (saved[0], '', None, set()))
        self.assertEqual(self.entries()[1], saved[0])

    def test_a_filter_that_is_changed_is_no_longer_the_saved_one(self):
        page = self.page
        page._show_view(('quick', 'all'))
        page.search.setText('chest')
        page.save_filter('Chest')
        QTest.keyClicks(page.search, ' ct')
        self.pump(0.1)
        self.assertEqual((self.entries()[1], self.shown()), (('quick', 'all'), [self.lee]))
        self.assertTrue(page.save_act.isVisible())
        # what was typed stays when another view is chosen now
        self.choose(('quick', '7d'))
        self.assertEqual(self.state()[:2], (('quick', '7d'), 'chest ct'))
        # saved again: the same name is offered while it is a change of that one
        self.choose(('saved', 'Chest'))
        QTest.keyClicks(page.search, ' ct')
        asked = self.answer(..., replace=True)
        page.save_act.trigger()
        self.assertEqual([a if isinstance(a, str) else a[1] for a in asked],
                         ['Chest', "There is a filter 'Chest' already. Replace it with what is set now?"])
        self.assertEqual([(f['name'], f['text']) for f in self.lib.filters()], [('Chest', 'chest ct')])
        self.assertEqual(self.entries()[1], ('saved', 'Chest'))

    def test_a_name_that_is_taken_and_not_to_be_replaced(self):
        self.page.search.setText('one')
        self.page.save_filter('Mine')
        self.page.search.setText('two')
        asked = self.answer('Mine', '  Other   name ', replace=False)
        self.page.save_act.trigger()
        self.assertEqual(len(asked), 3)
        self.assertEqual([(f['name'], f['text']) for f in self.lib.filters()],
                         [('Mine', 'one'), ('Other name', 'two')])
        self.page.search.setText('three')
        self.answer(None)                                         # cancelled
        self.page.save_act.trigger()
        self.answer('   ')
        self.page.save_act.trigger()
        self.assertEqual(len(self.lib.filters()), 2)

    def test_the_same_conditions_are_not_offered_twice(self):
        page = self.page
        page._show_view(('quick', 'all'))
        page.search.setText('Chest  CT')
        page.save_filter('x')
        for text, offered in (('chest', True), ('chest ct ', False), ('', False)):
            page.search.setText(text)
            self.assertEqual(page.save_act.isVisible(), offered, text)
        page.search.setText('chest ct')
        page._show_view(('quick', 'today'))                       # another view, another filter
        self.assertTrue(page.save_act.isVisible())

    def test_rename_and_delete_a_filter(self):
        page = self.page
        page.search.setText('chest')
        page.save_filter('A')
        page.search.setText('liver')
        page.save_filter('B')

        def menu(name, action):
            item = next(i for i in self.items() if i.data(0, Qt.ItemDataRole.UserRole) == ('saved', name))
            with mock.patch.object(QMenu, 'exec', lambda m, *_a: next(
                    a for a in m.actions() if a.text() == action)):
                page._source_menu(page.tree.visualItemRect(item).center())
        asked = self.answer('A', 'C')
        menu('B', 'Rename…')                                      # to one that is taken, first
        self.assertEqual([label for label, _t in asked],
                         ['Name shown in the list on the left',
                          'There is a filter with this name already. Choose another one.'])
        self.assertEqual([f['name'] for f in self.lib.filters()], ['A', 'C'])
        self.assertEqual(self.entries()[1], ('saved', 'C'))        # it is still in use
        menu('C', 'Delete filter')
        entries, now = self.entries()
        self.assertEqual(([v for v in entries if v and v[0] == 'saved'], now), ([('saved', 'A')], page._view))
        self.assertEqual(page.search.text(), 'liver')             # the list stays as it is
        menu('A', 'Delete filter')
        self.assertNotIn('Saved filters', [page.tree.topLevelItem(i).text(0)
                                           for i in range(page.tree.topLevelItemCount())])

    def items(self):
        tree = self.page.tree
        return [tree.topLevelItem(i).child(k) for i in range(tree.topLevelItemCount())
                for k in range(tree.topLevelItem(i).childCount())]

    def test_filter_of_a_subfolder(self):
        page, rid = self.page, self.lib.roots()[0]['id']
        page._show_view(('dir', rid, 'lee'))
        page._mod_chips['CT'].click()
        page.save_filter('Lee')
        item = next(i for i in self.items() if i.data(0, Qt.ItemDataRole.UserRole) == ('saved', 'Lee'))
        self.assertEqual((item.text(1), item.toolTip(0)), ('1', 'reading › lee · CT'))
        self.choose(('quick', 'all'))
        self.choose(('saved', 'Lee'))
        self.assertEqual((self.state(), self.shown()), ((('dir', rid, 'lee'), '', None, {'CT'}), [self.lee]))
        # its folder is taken off the list, and comes back
        page.remove_folder(rid)
        self.assertNotIn(('saved', 'Lee'), self.entries()[0])
        self.assertEqual((page._view, page._applied), (('quick', 'all'), None))
        page.add_folders([self.data])
        self.wait_idle()
        self.assertIn(('saved', 'Lee'), self.entries()[0])

    def test_counts_of_filters_follow_the_studies(self):
        page = self.page
        page._show_view(('quick', 'unread'))
        page._mod_chips['CT'].click()
        page.save_filter('to read')
        self.assertEqual(self.entries()[0][('saved', 'to read')][1], '1')
        write_study(os.path.join(self.data, 'new'), series=[(1, 'x', 2)], modality='CT')
        page.rescan()
        self.wait_idle()
        self.assertEqual(self.entries()[0][('saved', 'to read')][1], '2')
        self.assertEqual(self.entries()[1], ('saved', 'to read'))
        self.assertEqual(len(self.shown()), 2)

    def test_modality_buttons_for_a_filter(self):
        """There is a button for what the list is limited to, however rare, and
        never more of them than fit."""
        for k, m in enumerate(('AA', 'BB', 'CC', 'DD', 'EE', 'FF', 'GG')):
            for n in range(2):
                write_study(os.path.join(self.data, f'{m}{n}'), series=[(1, 'x', 1)], modality=m)
        page = self.page
        page.rescan()
        self.wait_idle()
        self.assertEqual(list(page._mod_chips), ['AA', 'BB', 'CC', 'DD', 'EE', 'FF', 'GG'])
        self.lib.save_filter('rare', ('quick', 'all'), mods={'CR', 'AA'})
        page.reload()
        self.choose(('saved', 'rare'))
        self.assertEqual(list(page._mod_chips), ['AA', 'BB', 'CC', 'DD', 'EE', 'FF', 'CR'])
        self.assertEqual(self.state()[3], {'AA', 'CR'})
        self.assertIn(self.old, self.shown())
        page._mod_chips['CR'].click()                             # and it can be switched off
        self.assertEqual(page.proxy.mods, {'AA'})

    def test_filter_applied_while_a_syllable_is_composed(self):
        page = self.page
        page.search.setText('chest')
        page.save_filter('x')
        self.choose(('quick', 'all'))
        page.table.setFocus()
        self.app.sendEvent(page.table, QInputMethodEvent('김', []))
        self.assertEqual(page.search.text(), '김')
        self.choose(('saved', 'x'))
        self.assertEqual((page.search.text(), page._ime_tail), ('chest', ''))

    def test_filter_button_does_not_widen_the_page(self):
        page = self.page
        least = page.minimumSizeHint().width()
        page.search.setText('chest')
        self.pump(0.05)
        self.assertTrue(page.save_act.isVisible())
        self.assertEqual(page.minimumSizeHint().width(), least)
        page.save_filter('a name that is a good deal longer than the list on the left is wide')
        self.pump(0.05)
        self.assertEqual(page.minimumSizeHint().width(), least)

    def test_the_description_has_room_in_a_narrow_window(self):
        page, hh = self.page, self.page.table.horizontalHeader()

        def widths(room):
            """with a list that is so much wider than the columns with a fixed width"""
            fixed = sum(hh.sectionSize(c) for c in range(hh.count())
                        if c not in (hv_library_ui.C_DESC, hv_library_ui.C_MEMO, hv_library_ui.C_LOC))
            for _ in range(3):
                page.resize(page.width() + fixed + room - page.table.viewport().width(), page.height())
                self.pump(0.03)
            self.assertEqual(page.table.viewport().width(), fixed + room)
            return [hh.sectionSize(c) for c in (hv_library_ui.C_DESC, hv_library_ui.C_MEMO, hv_library_ui.C_LOC)]
        aside, desc = page.table.horizontalScrollBar(), hv_library_ui._DESC_WIDTH
        memo, loc = (page._least[c] for c in (hv_library_ui.C_MEMO, hv_library_ui.C_LOC))
        least = desc + memo + loc
        self.assertEqual((widths(least), aside.maximum()), ([desc, memo, loc], 0))
        self.assertEqual((widths(least - 80), aside.maximum()), ([desc, memo, loc], 80))
        for more in (1, 2, 3, 50, 101):                # what there is goes to the two, to the pixel
            got = widths(least + more)
            self.assertEqual((got[0], sum(got), aside.maximum()), (desc, least + more, 0))
            self.assertTrue(got[1] >= memo and got[2] >= loc)
        self.assertEqual((widths(900), aside.maximum()), ([510, 220, 170], 0))
        # Back from a collection with columns of its own.
        cid = self.lib.create_collection('Cases', os.path.join(self.tmp, 'home'), purpose='teaching')
        page.reload()
        self.choose(('root', cid))
        self.assertEqual(hh.sectionSize(hv_library_ui.C_MEMO), 220)
        self.choose(('quick', 'all'))
        self.assertEqual(widths(least), [desc, memo, loc])
        # A width that the user chose stays, and the others make up for it at once.
        hh.resizeSection(hv_library_ui.C_MEMO, 160)
        self.pump(0.03)
        self.assertEqual((hh.sectionSize(hv_library_ui.C_DESC), aside.maximum()), (desc, 160 - memo))
        self.assertEqual(widths(900), [570, 160, 170])
        self.assertEqual((widths(desc + 160 + loc - 44), aside.maximum()), ([desc, 160, loc], 44))
        hh.resizeSection(hv_library_ui.C_DESC, 300)
        self.assertEqual(widths(430), [300, 160, loc])
        self.assertEqual(widths(900), [570, 160, 170])

    def test_nothing_moves_that_the_mouse_does_not_drag(self):
        """The list is painted between two moves of the mouse: with widths that fit already."""
        page, hh = self.page, self.page.table.horizontalHeader()
        C_DESC, C_MEMO, C_LOC = hv_library_ui.C_DESC, hv_library_ui.C_MEMO, hv_library_ui.C_LOC
        desc = hv_library_ui._DESC_WIDTH
        fixed = sum(hh.sectionSize(c) for c in range(hh.count()) if c not in (C_DESC, C_MEMO, C_LOC))
        for _ in range(3):
            page.resize(page.width() + fixed + desc + sum(page._least.values()) + 40
                        - page.table.viewport().width(), page.height())
            self.pump(0.03)
        memo, loc = hh.sectionSize(C_MEMO), hh.sectionSize(C_LOC)
        self.assertEqual(hh.sectionSize(C_DESC), desc)
        x, y = hh.sectionViewportPosition(C_MEMO) + memo - 1, hh.height() // 2

        def mouse(kind, dx, button, buttons):
            at = QPointF(x + dx, y)
            QApplication.sendEvent(hh.viewport(), QMouseEvent(
                kind, at, QPointF(hh.viewport().mapToGlobal(at.toPoint())), button, buttons,
                Qt.KeyboardModifier.NoModifier))
        left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        mouse(QEvent.Type.MouseMove, 0, none, none)
        mouse(QEvent.Type.MouseButtonPress, 0, left, left)
        for dx in (*range(1, 16), *range(14, 3, -1)):
            mouse(QEvent.Type.MouseMove, dx, none, left)
            self.assertEqual([hh.sectionSize(c) for c in (C_MEMO, C_DESC)], [memo + dx, desc])
            if dx % 5 == 0:
                self.pump(0.01)
                self.assertEqual([hh.sectionSize(c) for c in (C_MEMO, C_DESC)], [memo + dx, desc])
        mouse(QEvent.Type.MouseButtonRelease, 4, left, none)
        self.pump(0.03)
        self.assertEqual([hh.sectionSize(c) for c in (C_DESC, C_MEMO, C_LOC)], [desc, memo + 4, loc - 4])
        # Dragged back past the width it had: it is still the user's.
        x += 4
        mouse(QEvent.Type.MouseMove, 0, none, none)
        mouse(QEvent.Type.MouseButtonPress, 0, left, left)
        page.resize(page.width() + 200, page.height())
        self.pump(0.03)
        for dx in range(-1, -8, -1):
            mouse(QEvent.Type.MouseMove, dx, none, left)
            self.assertEqual(hh.sectionSize(C_MEMO), memo + 4 + dx)
        mouse(QEvent.Type.MouseButtonRelease, -7, left, none)
        self.pump(0.03)
        self.assertEqual(hh.sectionSize(C_MEMO), memo - 3)

    def speak(self, lang):
        strings = hv_library_ui.STRINGS[lang]
        self.page._tr = self.page.model._tr = lambda k: strings.get(k, k)
        self.page.retranslate()
        self.pump(0.02)

    def test_the_titles_of_the_columns_are_whole_in_every_language(self):
        page, hh = self.page, self.page.table.horizontalHeader()
        views = [('quick', 'all')] + [('root', self.lib.create_collection(
            p, os.path.join(self.tmp, 'home'), purpose=p)) for p in ('research', 'teaching')]
        page.reload()
        for view in views:
            self.choose(view)
            for lang in (*hv_library_ui.STRINGS, 'en'):
                with self.subTest(view=view, lang=lang):
                    self.speak(lang)
                    page.resize(page.minimumSizeHint().width(), page.height())      # the narrowest window
                    self.pump(0.02)
                    self.assertEqual([page.model.headerData(c, Qt.Orientation.Horizontal)
                                      for c in range(hh.count()) if not hh.isSectionHidden(c)
                                      and hh.sectionSize(c) < hh.title_width(c)], [])
                    self.assertGreaterEqual(hh.sectionSize(hv_library_ui.C_DATE),
                                            page.table.sizeHintForColumn(hv_library_ui.C_DATE))
        # A width that the user chose stays in another language.
        self.choose(('quick', 'all'))
        hh.resizeSection(hv_library_ui.C_COUNTS, 90)
        self.speak('es')
        self.assertEqual(hh.sectionSize(hv_library_ui.C_COUNTS), 90)

    def test_the_buttons_of_the_details_are_whole_in_every_language(self):
        page = self.page
        self.choose(('quick', 'all'))
        page.table.selectRow(0)
        for lang in (*hv_library_ui.STRINGS, 'es', 'en'):        # also one after the other
            self.speak(lang)
            for b in (*page._status_btns.values(), page.star_btn, page.open_btn, page.reveal_btn):
                self.assertGreaterEqual(b.width(), b.sizeHint().width(), (lang, b.text()))

    def test_the_sort_arrow_is_not_on_the_title(self):
        page, hh = self.page, self.page.table.horizontalHeader()
        self.addCleanup(self.app.setStyle, self.app.style().name())
        self.app.setStyle('Fusion')                    # as the program does; others put it elsewhere

        def title(c, column, order):
            """What is seen above and in the title of c when the list is sorted by the column."""
            page.table.sortByColumn(column, order)
            self.pump(0.02)
            image, r = hh.grab().toImage(), hh.devicePixelRatioF()
            x, wide = hh.sectionViewportPosition(c), hh.sectionSize(c)
            return [image.copy(int(x * r), int(y * r), int(wide * r), int(n * r))
                    for y, n in ((0, 7), (7, hh.height() - 7))]
        for c in (hv_library_ui.C_SEXAGE, hv_library_ui.C_COUNTS):
            above, plain = title(c, hv_library_ui.C_DATE, Qt.SortOrder.DescendingOrder)
            up, text_up = title(c, c, Qt.SortOrder.AscendingOrder)
            down, text_down = title(c, c, Qt.SortOrder.DescendingOrder)
            self.assertTrue(text_up == plain == text_down)
            self.assertTrue(above != up and up != down and down != above)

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
