"""The screen on which ultrasound images are looked at before de-identified
copies are made (hv_review_ui), and what the library page does with it.  Runs
without a display."""

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from PyQt6.QtCore import QPoint, QPointF, Qt
    from PyQt6.QtGui import QWheelEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QLabel, QMessageBox
    import hv_library_ui
    import hv_review_ui
    from hv_library_ui import LibraryPage, _LeftOutDialog
    from hv_review_ui import ReviewDialog
    HAVE_QT = True
except ImportError:
    HAVE_QT = False
import hv_anonymize as hva                          # noqa: E402
import hv_collection as hvc                         # noqa: E402
import hv_dicom as hvd                              # noqa: E402
from hv_library import Library                      # noqa: E402
from make_dicom import region, write_study, write_us      # noqa: E402
import pydicom                                      # noqa: E402
from pydicom.uid import generate_uid                # noqa: E402


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv[:1])

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvrev-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data = os.path.join(self.tmp, 'reading')
        self.lib = Library(os.path.join(self.tmp, 'db', 'library.db'))
        self.messages, self.warnings, self.logged = [], [], []
        strings = hv_library_ui.STRINGS['en']
        self.page = LibraryPage(self.lib, lambda k: strings.get(k, k),
                                os.path.join(self.tmp, 'thumbs'), log=self.logged.append)
        self.page._warn = self.warnings.append
        self.page.message.connect(self.messages.append)
        self.page.resize(1400, 900)
        self.page.show()
        self.addCleanup(self._close)

    def _close(self):
        for w in self.app.topLevelWidgets():
            if isinstance(w, ReviewDialog) and w.isVisible():
                w.done(0)
        self.page.shutdown()
        self.page.close()
        self.page.deleteLater()
        self.pump(0.05)
        self.lib.close()

    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.002)

    def pump_until(self, done, seconds=20):
        end = time.time() + seconds
        while not done() and time.time() < end:
            self.app.processEvents()
            time.sleep(0.002)
        self.assertTrue(done())

    def wait(self):
        self.pump(0.05)
        for _ in range(2):
            self.pump_until(lambda: not (self.page.scanner.busy() or self.page.copier.busy()))
            self.pump(0.1)

    def study(self, folder, *images, name='HONG^GILDONG', pid='12345678'):
        uid, series = generate_uid(), generate_uid()
        for k, how in enumerate(images, 1):
            write_us(os.path.join(self.data, folder, f'{k}.dcm'), study_uid=uid, series_uid=series,
                     instance_number=k, patient_name=name, patient_id=pid,
                     **{'regions': [region(20, 30, 139, 99)], **how})
        return uid

    def add(self, *uids, name='US'):
        """Drop studies on a new collection of de-identified copies -> the dialog, if there is one."""
        self.page.add_folders([self.data])
        self.page.rescan(list(self.page._roots))            # (when it was there already)
        self.wait()
        self.col, problem = self.page.new_collection(name, os.path.join(self.tmp, 'home'), ('US', 'shift'))
        self.assertEqual(problem, '')
        return self.again(*uids)

    def again(self, *uids):
        self.page.add_to_collection(list(uids), self.col)
        self.wait()
        return self.dialog()

    def dialog(self):
        return next((w for w in self.app.topLevelWidgets()
                     if isinstance(w, ReviewDialog) and w.isVisible()), None)

    def shown(self, dlg):
        self.pump_until(lambda: dlg.canvas.image is not None)

    def down(self, dlg):
        QTest.keyClick(dlg.list, Qt.Key.Key_Down)
        self.shown(dlg)

    def drag(self, dlg, x0, y0, x1, y1):
        """Over a part of the picture, in pixels of the image."""
        c, box = dlg.canvas, dlg.canvas._box()
        k = box.width() / c.image.width()
        at = lambda x, y: QPoint(round(box.x() + x * k), round(box.y() + y * k))
        QTest.mousePress(c, Qt.MouseButton.LeftButton, pos=at(x0, y0))
        QTest.mouseMove(c, at((x0 + x1) / 2, y1))
        QTest.mouseRelease(c, Qt.MouseButton.LeftButton, pos=at(x1, y1))

    def wheel(self, dlg, delta):
        c = dlg.canvas
        at = QPointF(c.rect().center())
        self.app.sendEvent(c, QWheelEvent(at, c.mapToGlobal(at), QPoint(), QPoint(0, delta), Qt.MouseButton.NoButton,
                                          Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))

    def copies(self):
        """{instance number: dataset} of what is in the collection."""
        out = {}
        for d, _s, names in os.walk(self.lib.root_path(self.col)):
            for n in names:
                if n.endswith('.dcm'):
                    ds = pydicom.dcmread(os.path.join(d, n))
                    out[int(ds.InstanceNumber)] = ds
        return out

    def left_out(self):
        """[(images, reason)] of the list, which is closed; what it says goes to self.told."""
        self.pump(0.1)
        out, self.told = [], []
        for w in self.app.topLevelWidgets():
            if isinstance(w, _LeftOutDialog) and w.isVisible() and w.parent() is self.page:
                for table in w.lists:
                    out += [(table.topLevelItem(i).text(2), table.topLevelItem(i).text(3))
                            for i in range(table.topLevelItemCount())]
                self.told += [label.text() for label in w.findChildren(QLabel)]
                w.accept()
        return out

    def text(self, key):
        return hv_library_ui.STRINGS['en'][key]

    # ── the whole way ──
    def test_only_images_that_were_looked_at_go_in(self):
        uid = self.study('us', {}, {}, {}, dict(regions=[]), {})
        dlg = self.add(uid)
        self.assertEqual(self.copies(), {})
        self.shown(dlg)                                     # the first
        self.down(dlg)
        QTest.keyClick(dlg.list, Qt.Key.Key_X)              # the second: not that one
        self.down(dlg)                                      # the third; the fifth is not looked at
        self.assertIn('Add the 2', dlg.ok.text())
        self.assertEqual(dlg.count.text(), self.text('lib_rv_count').format(all=4, going=2, unseen=1, refused=1))
        QTest.keyClick(dlg.list, Qt.Key.Key_Return)         # not by accident
        self.assertTrue(dlg.isVisible())
        dlg.ok.click()
        self.wait()
        self.assertIsNone(self.dialog())                    # nobody is asked about the others again
        got = self.copies()
        self.assertEqual(sorted(got), [1, 3])
        self.assertEqual({str(ds.PatientName) for ds in got.values()}, {'US-001'})
        self.assertEqual(sorted(self.left_out()), sorted([
            ('1', self.text('lib_an_r_regions')), ('2', self.text('lib_an_r_refused'))]))
        self.assertIn(self.text('lib_an_left').format(name='US', new=2, n=3), self.told)     # told once, of both rounds
        self.assertIn('4 to look at', ' '.join(self.logged))
        self.assertNotIn('HONG', ' '.join(self.logged))
        dlg = self.again(uid)                               # later: only those that are not in yet
        self.assertEqual([i.path[-5:] for i in dlg.items], ['2.dcm', '5.dcm'])

    def test_nothing_goes_in_without_a_yes(self):
        uid = self.study('us', {}, {}, {})
        ct = write_study(os.path.join(self.data, 'ct'), series=[(1, 'Axial', 4)], patient_name='KIM',
                         patient_id='7')[0]
        dlg = self.add(uid, ct)
        self.assertEqual(len(self.copies()), 4)             # the CT does not wait for it
        self.shown(dlg)
        self.down(dlg)
        for answer, still_there in (('No', True), ('Yes', False)):
            with mock.patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton[answer]) as ask:
                QTest.keyClick(dlg, Qt.Key.Key_Escape)
            self.assertIn('2 images', ask.call_args.args[2])
            self.assertEqual(self.dialog() is not None, still_there)
        self.wait()
        self.assertEqual({str(ds.PatientName) for ds in self.copies().values()}, {'US-001'})
        self.assertEqual(len(self.lib.linking_table(self.col)), 1)
        self.assertEqual(self.left_out(), [('3', self.text('lib_an_r_refused'))])

    def test_a_copy_that_was_stopped_does_not_go_on_with_it(self):
        self.add()
        res = {**hvc.new_result(), 'cancelled': True, 'skipped': [], 'review': [{}], 'new': 3}
        for how in ({}, {'cancelled': False, 'error': 'EIO'}):
            self.page._on_copied(self.col, {**res, **how})
            self.assertIsNone(self.dialog())
        self.assertIn(self.text('lib_cl_msg_stopped').format(name='US', new=3), self.messages)
        self.wait()

    def test_stopped_while_they_are_looked_through(self):
        """In the first round, with the only batch there is: no window."""
        uid, real = self.study('us', {}, {}), hva._one_file

        def one(*args):
            self.page.copier.stop()
            return real(*args)
        with mock.patch.object(hva, '_one_file', one):
            self.assertIsNone(self.add(uid))
        self.assertIn(self.text('lib_cl_msg_stopped').format(name='US', new=0), self.messages)
        self.assertEqual(len(self.again(uid).items), 2)

    def test_stopped_while_they_are_copied(self):
        """In the second round, in the middle of a clip: with and without a list
        of what was left out, it says that it was stopped."""
        for taken_out in (0, 1):
            with self.subTest(taken_out=taken_out):
                uid = self.study(f'us{taken_out}', {}, dict(frames=30), *[{}] * taken_out)
                name = f'US{taken_out}'
                dlg = self.add(uid, name=name)
                self.shown(dlg)
                self.down(dlg)
                real = hva._erase

                def erase(ds, path, look, syntax, stop):
                    if path.endswith('2.dcm'):
                        self.page.copier.stop()
                        end = time.time() + 10
                        while not os.path.exists(stop) and time.time() < end:
                            time.sleep(0.01)
                    return real(ds, path, look, syntax, stop)
                self.messages.clear()
                with mock.patch.object(hva, '_erase', erase):
                    dlg.accept()
                    self.wait()
                self.assertEqual(sorted(self.copies()), [1])
                self.assertEqual(self.left_out(), [('1', self.text('lib_an_r_refused'))] * taken_out)
                stopped = self.text('lib_cl_msg_stopped').format(name=name, new=1)
                self.assertEqual((self.messages.count(stopped), self.told.count(stopped)),
                                 (1 - taken_out, taken_out))
                self.assertEqual(self.warnings, [])

    def test_originals_that_are_no_longer_there(self):
        """Moved or gone, and the library has read the folder again meanwhile."""
        for how, copied in (('gone', []), ('renamed', []), ('one gone', [2])):
            with self.subTest(how):
                folder = how.replace(' ', '-')
                dlg = self.add(self.study(folder, {}, {}), name=folder)
                self.shown(dlg)
                self.down(dlg)
                src = os.path.join(self.data, folder)
                if how == 'one gone':
                    os.remove(os.path.join(src, '1.dcm'))
                elif how == 'gone':
                    shutil.rmtree(src)
                else:
                    shutil.move(src, src + '-2')
                self.page.rescan(list(self.page._roots))
                self.wait()
                self.warnings.clear()
                with mock.patch.object(self.page.copier, 'enqueue', wraps=self.page.copier.enqueue) as jobs:
                    dlg.accept()
                    self.wait()
                self.assertEqual(sorted(self.copies()), copied)
                self.assertEqual([len(p['files']) for c in jobs.call_args_list for p in c.args[1]], [1] * len(copied))
                self.assertEqual(self.warnings, [self.text('lib_an_failed').format(failed=2 - len(copied))])

    def test_a_dim_image_is_shown_brighter(self):
        dlg = self.add(self.study('us', dict(colour='MONOCHROME2', tags={'WindowCenter': 60, 'WindowWidth': 100})))
        self.shown(dlg)
        self.assertEqual(dlg.items[0].about['white'], 110)
        self.assertEqual(max(dlg.canvas.image.pixelColor(x, y).lightness()
                             for x in range(20, 140, 3) for y in range(30, 100, 3)), 255)     # 220 as stored

    def test_what_happened_in_both_rounds_is_told(self):
        uid = self.study('us', {})
        write_study(os.path.join(self.data, 'ct'), study_uid=uid, series=[(2, 'Axial', 3)],
                    patient_name='HONG^GILDONG', patient_id='12345678')
        dlg = self.add(uid)
        self.shown(dlg)
        self.messages.clear()
        dlg.accept()
        self.wait()
        self.assertIn(self.text('lib_cl_msg_copied').format(name='US', new=4, old=0),
                      ' '.join(self.messages))

    def test_text_that_is_dragged_over_is_black_in_the_copy(self):
        dlg = self.add(self.study('us', {}, {}, dict(rows=240, columns=320, regions=[region(20, 30, 299, 199)])))
        self.shown(dlg)
        self.assertFalse(dlg.undo.isEnabled() or dlg.everywhere.isEnabled())
        self.drag(dlg, 40, 40, 60, 50)
        self.drag(dlg, 100, 60, 101, 61)                    # a click, or nearly: nothing
        self.drag(dlg, 100, 60, 200, 300)                   # beyond the edge
        (first, second) = dlg.items[0].black
        for got, meant in zip(first, (40, 40, 60, 50)):
            self.assertLessEqual(abs(got - meant), 1)
        box, seen = dlg.canvas._box(), dlg.canvas.grab().toImage()
        k, r = box.width() / 160, seen.devicePixelRatio()
        at = lambda x, y: seen.pixelColor(int((box.x() + x * k) * r), int((box.y() + y * k) * r))
        self.assertEqual(at(50, 45).lightness(), 0)         # and it is seen to be
        self.assertGreater(at(70, 45).lightness(), 20)
        self.assertEqual(second[2:], (160, 120))
        QTest.keyClick(dlg.list, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(dlg.items[0].black, [first])
        dlg.everywhere.click()
        self.assertEqual([i.black for i in dlg.items], [[first], [first], []])    # the third is of another size
        dlg.everywhere.click()
        self.assertEqual(dlg.items[1].black, [first])
        self.down(dlg)
        self.down(dlg)
        self.assertFalse(dlg.everywhere.isEnabled())
        dlg.accept()
        self.wait()
        copies = self.copies()
        x0, y0, x1, y1 = first
        for k in (1, 2):
            self.assertFalse(copies[k].pixel_array[y0:y1, x0:x1].any())
            self.assertTrue(copies[k].pixel_array[y1 + 1:80, x0:x1].any())
        self.assertTrue(copies[3].pixel_array[40:50, 40:60].any())

    # ── the screen ──
    def test_the_picture_is_the_erased_one(self):
        dlg = self.add(self.study('us', dict(colour='YBR_FULL_422')))
        self.shown(dlg)
        image = dlg.canvas.image
        self.assertEqual((image.width(), image.height()), (160, 120))
        self.assertEqual(image.pixelColor(10, 10).lightness(), 0)
        self.assertGreater(image.pixelColor(30, 40).lightness(), 0)
        box, seen = dlg.canvas._box(), dlg.canvas.grab().toImage()
        r = seen.devicePixelRatio()
        at = lambda x, y: seen.pixelColor(int((box.x() + box.width() * x / 160) * r),
                                          int((box.y() + box.height() * y / 120) * r))
        self.assertEqual(at(10, 10).lightness(), 0)
        self.assertGreater(at(30, 40).lightness(), 20)
        self.assertTrue(dlg.careful.isHidden())

    def test_it_says_when_hardly_anything_was_erased(self):
        dlg = self.add(self.study('us', dict(regions=[region(0, 0, 159, 119)]), {}))
        self.shown(dlg)
        self.assertFalse(dlg.careful.isHidden())
        self.drag(dlg, 0, 0, 160, 12)
        self.assertTrue(dlg.careful.isHidden())
        self.down(dlg)
        self.assertTrue(dlg.careful.isHidden())

    def test_a_clip_plays_and_can_be_paged_through(self):
        dlg = self.add(self.study('us', dict(frames=12, tags={'CineRate': 60},
                                              regions=[region(0, 30, 139, 99)]), {}))
        self.shown(dlg)
        self.assertFalse(dlg.slider.isHidden())
        self.pump_until(lambda: dlg._frame > 3)
        self.assertTrue(dlg.canvas.image is not None)
        QTest.keyClick(dlg.list, Qt.Key.Key_S)
        at = dlg._frame
        self.pump(0.1)
        self.assertEqual(dlg._frame, at)
        dlg.slider.setValue(5)
        self.shown(dlg)
        self.assertEqual((dlg._frame, dlg.where.text()), (5, '6 / 12'))
        QTest.keyClick(dlg.list, Qt.Key.Key_Right)
        QTest.keyClick(dlg.list, Qt.Key.Key_Right)
        QTest.keyClick(dlg.list, Qt.Key.Key_Left)
        self.assertEqual(dlg._frame, 6)
        self.shown(dlg)
        w = dlg.canvas.image.width()
        row = [dlg.canvas.image.pixelColor(x, 55) for x in range(w)]     # us_frame draws a bar that moves
        self.assertEqual(next(x for x, c in enumerate(row) if min(c.red(), c.green(), c.blue()) > 240), 6)
        self.wheel(dlg, -60)                                             # half a notch, twice
        self.assertEqual(dlg._frame, 6)
        self.wheel(dlg, -60)
        self.assertEqual(dlg._frame, 7)
        self.wheel(dlg, -120 * 9)                                        # past the last frame
        self.assertIs(dlg.item, dlg.items[1])
        self.assertTrue(dlg.slider.isHidden())
        self.wheel(dlg, 120)
        self.assertIs(dlg.item, dlg.items[0])
        self.shown(dlg)
        dlg.accept()
        self.wait()
        self.assertEqual(self.copies()[1].NumberOfFrames, 12)

    def test_what_is_not_on_the_screen_yet_does_not_count(self):
        uid = self.study('us', dict(frames=6, tags={'CineRate': 100}), {})
        go_on, real = threading.Event(), hva.erased_picture
        self.addCleanup(go_on.set)

        def slow(args, *rest):
            if args[0].endswith('2.dcm') or args[1] > 1:
                go_on.wait(20)
            return real(args, *rest)
        with mock.patch.object(hva, 'erased_picture', slow):
            dlg = self.add(uid)
            self.shown(dlg)
            self.pump(0.3)
            self.assertEqual(dlg._frame, 1)                 # it waits, and shows what it has
            self.assertIsNotNone(dlg.canvas.image)
            QTest.keyClick(dlg.list, Qt.Key.Key_Down)
            self.pump(0.1)
            self.assertEqual(dlg.canvas.text, self.text('lib_rv_loading'))
            self.assertEqual([i.seen for i in dlg.items], [True, False])
            dlg.reject()
            self.pump(0.05)
            running = [f for f in self.page._thumb_jobs if not f.done()]
            self.assertTrue(running)                        # the originals are still being read
            go_on.set()
        self.pump_until(lambda: all(f.done() for f in running))
        self.assertEqual(self.copies(), {})

    def test_images_that_cannot_be_read_do_not_go_in(self):
        uid = self.study('us', {}, dict(frames=3), {})
        real = hvd._read_pixel_array

        def broken(path, *args):
            return None if path.endswith(('1.dcm', '2.dcm')) else real(path, *args)
        with mock.patch.object(hvd, '_read_pixel_array', broken):
            dlg = self.add(uid)
            self.pump_until(lambda: dlg.items[0].broken and dlg.items[1].broken)
            self.assertFalse(dlg.ok.isEnabled())
            self.assertFalse(dlg.refuse.isEnabled())
            self.assertEqual(dlg.canvas.text, self.text('lib_rv_broken'))
            QTest.keyClick(dlg.list, Qt.Key.Key_Down)
            self.down(dlg)
            self.assertTrue(dlg.ok.isEnabled())
            dlg.accept()
            self.wait()
        self.assertEqual(sorted(self.copies()), [3])
        self.assertEqual(self.left_out(), [])               # nobody took them out
        self.assertIn(self.text('lib_an_failed').format(failed=2), ' '.join(self.warnings))

    def test_a_worker_that_dies_while_it_reads(self):
        class Dying:
            asked = 0

            def submit(self, *_args):
                self.asked += 1
                fut = Future()
                fut.set_exception(BrokenProcessPool('killed'))
                return fut
        pool = Dying()
        dlg = self.add(self.study('us', {}))
        self.shown(dlg)
        dlg._get_executor = lambda: pool
        dlg._pictures.clear()
        dlg.canvas.image = None
        dlg._refresh()
        self.shown(dlg)
        self.assertEqual((pool.asked, dlg.items[0].broken), (1, False))

    def test_going_through_them_fast_keeps_the_workers(self):
        """Reads that are called back because nobody wants them any more are no
        sign that the workers are gone."""
        dlg = self.add(self.study('us', *[{}] * 8))
        self.shown(dlg)
        waiting = []

        class Slow:
            def submit(self, *_args):
                waiting.append(Future())
                return waiting[-1]
        dlg._get_executor = Slow
        dlg._pictures.clear()
        for _ in range(7):
            QTest.keyClick(dlg.list, Qt.Key.Key_Down)
        self.pump(0.05)
        self.assertGreater(sum(f.cancelled() for f in waiting), 3)
        self.assertIs(dlg._get_executor, Slow)
        dlg.done(0)

    def test_a_picture_that_is_there_at_once(self):
        """Ready before anybody could wait for it: it must not come in while the
        screen is being brought up to date, and be painted over."""
        class Quick:
            def submit(self, work, *args):
                fut = Future()
                fut.set_result(work(*args))
                return fut
        dlg = self.add(self.study('us', {}, dict(frames=4)))
        self.shown(dlg)
        dlg._get_executor = Quick
        dlg._pictures.clear()
        dlg.canvas.image = None
        dlg._refresh()
        self.shown(dlg)
        self.down(dlg)
        self.pump_until(lambda: dlg._frame > 1)

    def test_reads_that_were_called_back_are_asked_for_again(self):
        waiting = []

        class Idle:                                         # sent home before it got to it
            def submit(self, *_args):
                waiting.append(Future())
                return waiting[-1]
        dlg = self.add(self.study('us', {}))
        self.shown(dlg)
        dlg._get_executor = Idle
        dlg._pictures.clear()
        dlg.canvas.image = None
        dlg._refresh()
        waiting[0].cancel()
        self.shown(dlg)
        # Results that arrive after the end start nothing.
        dlg._get_executor = Idle
        dlg._pictures.clear()
        dlg._refresh()
        late = threading.Thread(target=waiting[1].set_exception, args=(BrokenProcessPool('killed'),))
        late.start()
        late.join()
        dlg.done(0)
        self.pump(0.05)
        self.assertEqual(len(waiting), 2)

    def test_a_worker_that_dies_is_replaced_by_a_thread(self):
        pool = ThreadPoolExecutor(1)
        pool.shutdown()
        asked = mock.Mock(return_value=pool)
        with mock.patch.object(self.page.copier, '_get_executor', asked):
            dlg = self.add(self.study('us', {}))
            self.shown(dlg)
        self.assertTrue(asked.called)

    def test_workers_are_given_nothing_that_needs_qt(self):
        given = set()

        class Pool(ThreadPoolExecutor):
            def submit(self, work, *args):
                given.add((work.__module__, work.__name__))
                return super().submit(work, *args)
        with Pool(1) as pool, mock.patch.object(self.page.copier, '_get_executor', lambda: pool):
            dlg = self.add(self.study('us', dict(frames=3), {}))
            self.shown(dlg)
            self.assertEqual({w for w in given if w[0] == 'hv_review_ui'}, set())
            self.assertIn(('hv_anonymize', 'frames_of_file'), given)
            self.assertIn(('hv_anonymize', 'erased_picture'), given)
            dlg.reject()

    def test_the_pictures_do_not_pile_up(self):
        with mock.patch.object(hv_review_ui, '_KEPT_BYTES', 160 * 120 * 3 * 9):
            dlg = self.add(self.study('us', dict(frames=30, tags={'CineRate': 200})))
            seen = set()
            self.pump_until(lambda: seen.add(dlg._frame) or len(seen) == 30)
            self.assertLessEqual(len(dlg._pictures), 9)

    def test_a_clip_is_played_as_fast_as_it_was_recorded(self):
        dlg = self.add(self.study('us', dict(frames=3)))
        self.assertEqual(dlg._timer.timerType(), Qt.TimerType.PreciseTimer)    # on Windows 21 frames/s, not 30

    def test_the_lines_of_the_list_fit(self):
        about = {'keep': ((20, 30, 140, 100),), 'stamp': None, 'rows': 120, 'columns': 160, 'white': 255, 'series': 's',
                 'plan': {}, 'file': {'path': os.path.join(self.tmp, 'gone.dcm')}}
        for lang, strings in hv_library_ui.STRINGS.items():
            with self.subTest(lang):
                dlg = ReviewDialog(strings.get, [{**about, 'frames': 1240}] * 28, lambda _plan: 'X' * 90)
                dlg.show()
                self.pump(0.02)
                room = dlg.list.viewport().width()
                for r in range(1, dlg.list.count()):
                    self.assertLessEqual(dlg.list.visualItemRect(dlg.list.item(r)).width(), room)
                    self.assertLessEqual(dlg.list.sizeHintForIndex(dlg.list.model().index(r, 0)).width(), room)
                self.assertLessEqual(dlg.list.width(), 340)
                dlg.done(0)
                dlg.deleteLater()
        dlg = ReviewDialog(strings.get, [{**about, 'frames': 1}], lambda _plan: 'X' * 90)
        self.assertEqual(dlg.list.width(), 250)                                # whatever the heading
        dlg.done(0)

    def test_two_studies_have_a_heading_each(self):
        a = self.study('a', {}, {})
        b = self.study('b', {}, name='KIM^YOUNGHEE', pid='777')
        dlg = self.add(a, b)
        texts = [dlg.list.item(r).text() for r in range(dlg.list.count())]
        self.assertEqual(len(texts), 5)
        self.assertIn('HONG GILDONG', texts[0])
        self.assertIn('KIM YOUNGHEE', texts[3])
        self.shown(dlg)
        self.down(dlg)
        self.down(dlg)                                      # over the heading
        self.assertIs(dlg.item, dlg.items[2])
        dlg.accept()
        self.wait()
        self.assertEqual([r[0] for r in self.lib.linking_table(self.col)], ['US-001', 'US-002'])


if __name__ == '__main__':
    unittest.main()
