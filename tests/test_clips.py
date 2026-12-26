"""Tests for colour images, clips and ultrasound distances in the viewer (the
real main window).  Needs PyQt6; no display.

    python -m unittest discover -s tests
"""

import os
import pickle
import shutil
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication
    import dicom_viewer as dv
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

import numpy as np                                                       # noqa: E402
import hv_dicom as hd                                                    # noqa: E402
from make_dicom import QUARTERS, region, us_frame, write_file, write_us  # noqa: E402
from test_jpeg import jpeg                                              # noqa: E402
import pydicom                                                           # noqa: E402
from pydicom.encaps import encapsulate                                   # noqa: E402
from pydicom.pixels import get_decoder                                   # noqa: E402
from pydicom.uid import JPEGBaseline8Bit, RLELossless, generate_uid      # noqa: E402


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class ClipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv[:1])

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='hvclips-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patch = mock.patch.dict(os.environ, {
            'LOCALAPPDATA': os.path.join(self.tmp, 'local'),
            'APPDATA': os.path.join(self.tmp, 'roaming')})
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(dv, '_program_dir', lambda: Path(self.tmp, 'program'))
        patch.start()
        self.addCleanup(patch.stop)
        # The texts the tests look for are Korean, whatever the viewer on this PC is set to.
        patch = mock.patch.object(dv.LocaleManager.instance(), '_lang', 'ko')
        patch.start()
        self.addCleanup(patch.stop)
        self.study = generate_uid()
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
            time.sleep(0.002)

    def pump_until(self, done, seconds=10):
        end = time.time() + seconds
        while not done() and time.time() < end:
            self.app.processEvents()
            time.sleep(0.001)
        self.assertTrue(done())

    def series(self, *images, number=1, folder='us', **kwargs):
        """One series: an image per dictionary of arguments for write_us."""
        uid = generate_uid()
        for k, how in enumerate(images, 1):
            write_us(os.path.join(self.tmp, folder, f'{number}-{k}.dcm'), study_uid=self.study, series_uid=uid,
                     series_number=number, instance_number=k, **{**kwargs, **how})
        return uid

    def open(self, folder='us'):
        self.assertTrue(self.win._load_path(os.path.join(self.tmp, folder)))
        self.pump(0.05)
        return self.win.viewer_grid.panels

    def colour_at(self, panel, x, y):
        """Colour on the screen at a place given as parts of the image's width and height."""
        box = panel.letterbox()
        img = panel.grab().toImage()
        r = img.devicePixelRatio()
        c = img.pixelColor(int((box.x() + box.width() * x) * r), int((box.y() + box.height() * y) * r))
        return c.red(), c.green(), c.blue()

    def frame_on_screen(self, panel):
        """Which frame the picture itself shows: us_frame draws a bar that moves."""
        img = panel._raw_pix.toImage()
        row = [img.pixelColor(x, img.height() // 2 - 5) for x in range(img.width())]
        return next(x for x, c in enumerate(row) if min(c.red(), c.green(), c.blue()) > 240)

    def text(self, panel):
        ds = panel._get_ds()
        return dv.build_overlay(ds, *panel._virtual_idx_total())[2]

    # ── colour ──
    def test_colours_on_the_screen_in_copies_and_in_the_thumbnail(self):
        for k, kind in enumerate(('RGB', 'YBR_FULL_422', 'PALETTE COLOR'), 1):
            self.series(dict(colour=kind), number=k)
        panels = self.open()
        places = {'top left': (.25, .25), 'top right': (.75, .25),
                  'bottom left': (.25, .7), 'bottom right': (.75, .7)}
        self.win._toggle_tags()                               # nothing drawn over the image
        for k in range(3):
            for name, at in places.items():
                got = self.colour_at(panels[k], *at)
                self.assertLessEqual(max(abs(a - b) for a, b in zip(got, QUARTERS[name])), 3, (k, name, got))
            icon = self.win.sidebar.lw.item(k).icon().pixmap(144, 144).toImage()
            c = icon.pixelColor(icon.width() // 4, icon.height() // 4)
            self.assertLessEqual(abs(c.red() - 220) + abs(c.green() - 40) + abs(c.blue() - 20), 9)
        self.win.viewer_grid._activate(panels[0])
        self.win.copy_active()
        copied = QApplication.clipboard().pixmap().toImage()
        box, r = panels[0].letterbox(), copied.width() / panels[0].width()
        c = copied.pixelColor(int((box.x() + box.width() * .25) * r), int((box.y() + box.height() * .25) * r))
        self.assertEqual((c.red(), c.green(), c.blue()), QUARTERS['top left'])
        path = os.path.join(self.tmp, 'saved.png')
        with mock.patch.object(dv.QFileDialog, 'getSaveFileName', return_value=(path, '')):
            self.win.save_active()
        c = dv.QImage(path).pixelColor(int((box.x() + box.width() * .75) * r),
                                       int((box.y() + box.height() * .25) * r))
        self.assertEqual((c.red(), c.green(), c.blue()), QUARTERS['top right'])

    def test_window_on_colours_and_reset(self):
        self.series({})
        panel = self.open()[0]
        self.assertEqual((panel.wl, panel.ww), (127.5, 255.0))
        panel.ww = 100
        panel._render()
        self.assertEqual(self.colour_at(panel, .25, .3)[1:], (0, 0))
        self.win._reset_active()
        self.assertEqual(self.colour_at(panel, .25, .3), QUARTERS['top left'])

    def test_a_colour_picture_among_ct_images(self):
        uid = generate_uid()
        folder = os.path.join(self.tmp, 'ct')
        write_us(os.path.join(folder, '2.dcm'), study_uid=self.study, series_uid=uid, instance_number=2)
        for k in (1, 3):
            write_file(os.path.join(folder, f'{k}.dcm'), study_uid=self.study, series_uid=uid, instance_number=k)
        panel = self.open('ct')[0]
        self.assertEqual(panel.idx, 1)                          # it opens at the colour one
        self.assertEqual(self.colour_at(panel, .25, .3), QUARTERS['top left'])
        wl, ww = panel.wl, panel.ww
        panel._navigate_slice(1)
        self.assertEqual((panel.wl, panel.ww), (wl, ww))
        self.assertLess(wl, 1500)
        self.assertGreater(ww, 300)                             # that of the CT images
        shown = panel._raw_pix.toImage()
        greys = {shown.pixelColor(x, 32).red() for x in range(64)}
        self.assertGreater(len(greys), 5)

    # ── frames ──
    def test_wheel_and_keys_go_through_the_frames(self):
        self.series({}, dict(frames=5, tags={'CineRate': 24}), {})
        panel = self.open()[0]
        self.assertEqual(panel.idx, 1)                          # the middle image, its first frame
        self.assertEqual(self.text(panel)[:2], ['Img 2 / 3', 'Frame 1 / 5   24 fps'])
        for k in range(1, 5):
            panel._handle_wheel(-120, Qt.KeyboardModifier.NoModifier)
            self.assertEqual(self.frame_on_screen(panel), k)
        self.assertEqual(self.text(panel)[:2], ['Img 2 / 3', 'Frame 5 / 5   24 fps'])
        QTest.keyClick(panel, Qt.Key.Key_Down)                  # on to the next image
        self.assertEqual(self.text(panel)[0], 'Img 3 / 3')
        self.assertNotIn('Frame', str(self.text(panel)))
        QTest.keyClick(panel, Qt.Key.Key_PageUp)                # the clip from its beginning
        self.assertEqual((panel.idx, self.frame_on_screen(panel)), (1, 0))
        QTest.keyClick(panel, Qt.Key.Key_PageUp)
        self.assertEqual(panel.idx, 0)
        QTest.keyClick(panel, Qt.Key.Key_PageUp)
        QTest.keyClick(panel, Qt.Key.Key_PageDown)
        self.assertEqual(panel.idx, 1)
        panel._handle_wheel(-120, Qt.KeyboardModifier.NoModifier)
        QTest.keyClick(panel, Qt.Key.Key_PageDown)
        self.assertEqual(panel.idx, 6)
        QTest.keyClick(panel, Qt.Key.Key_PageDown)
        self.assertEqual(panel.idx, 6)

    def test_the_list_counts_images_and_clips(self):
        self.series({}, dict(frames=5), dict(frames=2), number=1)
        self.series({}, number=2)
        self.open()
        lines = [self.win.sidebar.lw.item(i).text().split('\n')[1:] for i in range(2)]
        self.assertEqual([[x.strip() for x in t] for t in lines],
                         [['3 images  US', '2 clips'], ['1 image  US']])
        self.assertIn('2 series, 4 images', self.win._session.tip)

    def test_panels_share_one_clip_or_one_series(self):
        self.series(dict(frames=9))
        self.open()
        self.win._change_layout('2x2')
        self.win._fill_grid_with_series()
        self.assertEqual([p.idx for p in self.win.viewer_grid.panels], [1, 3, 5, 7])
        self.win._close_session(self.win._session)
        self.series(dict(frames=4), dict(frames=9), dict(frames=9), {}, folder='more')
        self.open('more')
        self.win._change_layout('1x2')
        self.win._fill_grid_with_series()
        self.assertEqual([p.idx for p in self.win.viewer_grid.panels], [4, 13])     # images 2 and 3

    def test_page_down_on_the_last_clip_does_not_go_back_to_its_beginning(self):
        self.series({}, dict(frames=5))
        panel = self.open()[0]
        panel.show_frame(3)
        QTest.keyClick(panel, Qt.Key.Key_PageDown)
        self.assertEqual(panel.idx, 3)

    def test_the_thumbnail_is_the_middle_frame(self):
        self.series({}, dict(frames=9), {})
        with mock.patch.object(dv, '_thumbnail', return_value=None) as made:
            self.open()
        self.assertEqual(made.call_args.args[:2], (os.path.join(self.tmp, 'us', '1-2.dcm'), 4))

    def test_images_of_another_shape_are_put_where_they_belong(self):
        self.series(dict(columns=160), dict(columns=60), number=1)
        self.series({}, number=2)
        panel = self.open()[0]
        grid = self.win.viewer_grid
        grid.set_image_offset(-60, 0)                           # images moved towards the middle
        for step in (-1, 1):
            panel._navigate_slice(step)
            self.pump(0.01)
            now = [(p._paint_offset_x, p.x()) for p in grid.panels]
            grid._relayout_panels()
            self.assertEqual([(p._paint_offset_x, p.x()) for p in grid.panels], now)

    def test_a_beating_heart_beside_another_series_of_the_same_plane(self):
        """All frames of a cine image are in one place: a panel that follows by
        position would always go to the first one."""
        place = {'ImagePositionPatient': [0, 0, 6], 'ImageOrientationPatient': [1, 0, 0, 0, 1, 0],
                 'PixelSpacing': [1, 1], 'CineRate': 25}
        for number in (1, 2):
            self.series(dict(frames=8, tags=place, colour='MONOCHROME2'), number=number)
        a, b = self.open()[:2]
        self.win.sync_manager.ctrl_toggle(a)
        self.win.sync_manager.ctrl_toggle(b)
        for k in (1, 2, 3):
            a._navigate_slice(1)
            self.assertEqual((a.idx, b.idx), (k, k))
        b.set_crosshair_from_world(dv._pixel_to_world(a._get_ds(), 20, 20))      # cross-reference
        self.assertEqual((b.idx, b._crosshair), (3, (20.0, 20.0)))
        b.sync_scroll_to_world(a._slice_centers[0])
        self.assertEqual(b.idx, 3)

    # ── playing ──
    def clip(self, *before, frames=12, rate=40, **more):
        self.series(*before, dict(frames=frames, tags={'CineRate': rate}), **more)
        panel = self.open(more.get('folder', 'us'))[0]
        if before:
            panel._navigate_slice(9, images=True)
        return panel

    def watch(self, panel, seconds):
        """Frames as they appear, in order."""
        seen, end = [panel.idx], time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            if panel.idx != seen[-1]:
                seen.append(panel.idx)
            time.sleep(0.001)
        return seen

    def test_it_plays_round_and_round_at_the_recorded_rate(self):
        panel = self.clip(rate=40)
        self.assertEqual(self.win._always_actions.count(None), 0)
        play = next(a for a in self.win.findChildren(dv.QAction) if a.shortcut().toString() == 'S')
        play.trigger()
        self.assertTrue(panel.player.on)
        begin = time.perf_counter()
        turns, last = 0, panel.idx
        while time.perf_counter() - begin < 1.0:
            self.app.processEvents()
            if panel.idx != last:
                turns += (panel.idx - last) % 12
                last = panel.idx
            time.sleep(0.001)
        self.assertGreaterEqual(turns, 30)                      # 40, on a computer that keeps up
        self.assertLessEqual(turns, 42)                         # never faster
        self.assertEqual(self.frame_on_screen(panel), panel.idx)
        play.trigger()
        self.assertFalse(panel.player.on)
        self.assertEqual(len(self.watch(panel, 0.15)), 1)

    def test_the_memory_limit_holds_while_it_plays(self):
        with mock.patch.object(dv.DicomPanel, '_CACHE_MAX_SLICES', 10):
            panel = self.clip(frames=30, rate=200)
            panel.player.start()
            most = 0
            rounds, last = 0, panel.idx
            end = time.time() + 10
            while rounds < 2 and time.time() < end:
                self.app.processEvents()
                most = max(most, len(panel._pixel_cache) + len(panel._prefetch))
                rounds += panel.idx < last
                last = panel.idx
            self.assertEqual(rounds, 2)
            self.assertLessEqual(most, 10)
            self.assertLessEqual(len(panel._prefetch), panel._PREFETCH_PLAYING)

    def test_slow_decoding_slows_it_down_and_skips_nothing(self):
        real = hd._read_pixel_array

        def slow(*args):
            time.sleep(0.05)
            return real(*args)
        panel = self.clip(rate=100, frames=30)
        panel._reset_pixel_cache()
        with mock.patch.object(dv, '_read_pixel_array', slow):
            panel.player.start()
            self.pump_until(lambda: panel.idx > 5)
            panel.player.stop()
            self.pump(0.1)
        # Which frames appear and when, by a clock of our own: on a busy computer
        # the timer is late, and then frames are left out as they should be.
        now, player = 1000.0, panel.player
        first, seen, ticks = panel.idx, [panel.idx], []

        def ready(idx):                 # four at a time, every 50 ms: 80 per second
            return (idx - first) % 30 - (seen[-1] - first) % 30 + len(seen) - 1 <= int((now - 1000) / 0.05) * 4
        with mock.patch.object(dv, 'time', mock.Mock(wraps=time, perf_counter=lambda: now)), \
                mock.patch.object(player, '_timer', mock.Mock(start=ticks.append)), \
                mock.patch.object(panel, 'is_ready', ready):
            player.start()
            while now < 1000.6:
                now += ticks[-1] / 1000
                player._tick()
                if panel.idx != seen[-1]:
                    seen.append(panel.idx)
            player.stop()
        self.assertEqual(seen, [(first + k) % 30 for k in range(len(seen))])
        self.assertGreater(len(seen), 42)
        self.assertLess(len(seen), 52)

    def test_kinds_that_block_the_program_are_decoded_elsewhere(self):
        self.series(dict(frames=30, compress=RLELossless, tags={'CineRate': 100}), {}, {}, folder='rle')
        self.series(dict(compress=RLELossless), dict(compress=RLELossless), folder='stills')
        elsewhere = ThreadPoolExecutor(1)
        self.addCleanup(elsewhere.shutdown)
        workers = mock.Mock(submit=mock.Mock(side_effect=lambda f, *args: elsewhere.submit(
            f, *pickle.loads(pickle.dumps(args)))))
        with mock.patch.object(dv, '_POOL', workers), mock.patch.object(dv, '_ensure_pool_warm'):
            panel = self.open('rle')[0]
            panel._navigate_slice(-9, images=True)
            workers.submit.reset_mock()
            panel.player.start()
            self.pump_until(lambda: panel.idx > 5)
            self.assertGreater(workers.submit.call_count, 5)
            self.assertEqual(self.frame_on_screen(panel), panel.idx)
            workers.submit.side_effect = BrokenProcessPool     # and if a worker has died:
            self.pump_until(lambda: panel.idx < 5)             # it goes on without
            self.pump_until(lambda: panel.idx > 5)
            self.assertIsNone(dv._POOL)
            panel.player.stop()
        for folder, slow in (('stills', True), ('jpeg', False), ('us', False)):
            if folder == 'jpeg':
                self.series(dict(frames=9, colour='YBR_FULL', compress=jpeg), folder=folder)
            elif folder == 'us':
                self.series(dict(frames=9), folder=folder)
            panel = self.open(folder)[0]
            with mock.patch.object(dv, '_POOL', workers):
                workers.submit.reset_mock()
                self.assertEqual(hd.is_slow(panel._get_ds()), slow)
                panel._reset_pixel_cache()
                panel._schedule_prefetch()
                self.assertTrue(panel._prefetch)
                workers.submit.assert_not_called()

    def test_the_workers_are_called_for_a_slow_clip(self):
        """Whenever something is to be read: they go home after a few idle minutes."""
        with mock.patch.object(dv, '_ensure_pool_warm') as warm, mock.patch.object(dv, '_POOL', None):
            for how, called in (({}, False), (dict(compress=RLELossless), True)):
                def was_called():
                    self.pump(0.02)
                    self.assertEqual(warm.called, called)
                    warm.reset_mock()
                    panel._reset_pixel_cache()
                panel = self.clip(folder='slow' if called else 'us', frames=60, **how)
                was_called()                                    # opened
                panel._navigate_slice(1)
                was_called()                                    # paged with the wheel
                panel.player.start()
                was_called()
                self.win._show_library(True)
                self.pump(0.05)
                panel._reset_pixel_cache()
                warm.reset_mock()
                self.win._show_library(False)                   # back again: it goes on playing
                was_called()
                panel.player.stop()
                for k in range(60):
                    panel._pixel_cache[k] = panel._get_pixel(0)
                warm.reset_mock()
                panel.player.start()
                self.pump(0.05)
                warm.assert_not_called()                        # nothing to read
                panel.player.stop()

    def test_paging_does_not_wait_for_workers_that_are_starting(self):
        for how, waits in ((dict(compress=RLELossless), False), ({}, True)):
            panel = self.clip(folder='us' if waits else 'slow', **how)
            panel._reset_pixel_cache()
            late = Future()
            late.set_running_or_notify_cancel()
            timer = threading.Timer(0.8, late.set_result, [np.zeros((4, 4), np.float32)])
            timer.start()
            self.addCleanup(timer.join)
            panel._prefetch[5] = late
            begin = time.perf_counter()
            arr = panel._get_pixel(5)
            self.assertEqual(time.perf_counter() - begin > 0.75, waits)     # a disk that takes long is waited for
            self.assertEqual(arr.shape == (4, 4), waits)

    def test_the_viewer_decodes_jpeg_with_qt(self):
        self.assertEqual(get_decoder(JPEGBaseline8Bit).available_plugins, ('hv_jpeg',))

    def test_slow_drawing_leaves_frames_out_and_keeps_the_speed(self):
        panel = self.clip(rate=100, frames=30)
        for k in range(30):
            panel._get_pixel(k)                                 # all decoded
        real = panel._make_display

        def slow():
            time.sleep(0.03)
            real()
        with mock.patch.object(panel, '_make_display', slow):
            panel.player.start()
            begin, last, turns, shown = time.perf_counter(), panel.idx, 0, 0
            while time.perf_counter() - begin < 0.6:
                self.app.processEvents()
                if panel.idx != last:
                    turns, last, shown = turns + (panel.idx - last) % 30, panel.idx, shown + 1
            panel.player.stop()
        self.assertGreater(turns, 40)
        self.assertLess(shown, turns / 2)

    def test_it_does_not_hurry_after_a_delay(self):
        panel = self.clip(rate=20)
        panel.player.start()
        for ready in (0, 1):                                    # nothing is decoded; only the next one is
            before = panel.idx
            with mock.patch.object(panel, 'is_ready', lambda idx: ready and idx == before + 1):
                panel.player._due = time.perf_counter() - 0.3   # six frames late
                panel.player._tick()
            self.assertEqual(panel.idx, before + ready)
            self.assertGreater(panel.player._due, time.perf_counter() - 0.1)

    def test_what_stops_it_and_what_does_not(self):
        panel = self.clip({}, dict(frames=8, tags={'CineRate': 40}))
        self.assertEqual(panel.idx, 9)
        player = panel.player
        QTest.keyClick(panel, Qt.Key.Key_PageUp)                # not playing: it does not begin to
        self.assertFalse(player.on)
        player.start()
        QTest.keyClick(panel, Qt.Key.Key_PageDown)              # the next clip plays on
        self.assertTrue(player.on)
        self.assertGreater(len(self.watch(panel, 0.2)), 1)
        self.assertGreaterEqual(panel.idx, 9)
        panel._handle_wheel(-120, Qt.KeyboardModifier.NoModifier)
        self.assertFalse(player.on)
        player.start()
        QTest.keyClick(panel, Qt.Key.Key_PageUp)
        QTest.keyClick(panel, Qt.Key.Key_PageUp)                # a still image: nothing to play
        self.assertEqual((panel.idx, player.on), (0, False))
        self.assertFalse(player.start())
        self.win._toggle_play()
        self.assertEqual(self.win.statusBar().currentMessage(), dv.tr('status_no_clip'))
        # measuring belongs to one frame
        panel._navigate_slice(1, images=True)
        player.start()
        self.win._set_annotation_tool('measure')
        QTest.mousePress(panel, Qt.MouseButton.LeftButton, pos=panel.rect().center())
        self.assertFalse(player.on)
        QTest.mouseRelease(panel, Qt.MouseButton.LeftButton, pos=panel.rect().center())
        self.win._set_annotation_tool('none')
        # another series
        player.start()
        self.win._on_series_double_click(0)
        self.assertFalse(player.on)

    def test_it_waits_while_nobody_can_see_it(self):
        panel = self.clip()
        panel.player.start()
        self.win.toggle_library()
        self.pump(0.05)
        idx = panel.idx
        self.pump(0.15)
        self.assertEqual((panel.idx, panel.player.on), (idx, True))
        self.win.toggle_library()
        self.assertGreater(len(self.watch(panel, 0.2)), 1)

    def test_space_goes_on_playing(self):
        self.series(dict(frames=12, tags={'CineRate': 40}), number=1)
        self.series({}, number=2)
        grid = self.win.viewer_grid
        self.open()
        grid._activate(grid.panels[0])
        grid.panels[0].player.start()
        self.pump(0.1)
        for n_panels in (1, 2):
            self.win._toggle_panel_zoom()
            self.assertEqual(len(grid.panels), n_panels)
            self.assertTrue(grid.panels[0].player.on)
            self.assertGreater(len(self.watch(grid.panels[0], 0.2)), 1)

    def test_synchronised_panels_play_and_page_together(self):
        for number in (1, 2, 3):
            self.series(dict(frames=6, tags={'CineRate': 40}), dict(frames=6, tags={'CineRate': 40}),
                        number=number)
        self.open()
        a, b, c = self.win.viewer_grid.panels[:3]
        self.win.viewer_grid._activate(a)
        self.win.sync_manager.ctrl_toggle(a)
        self.win.sync_manager.ctrl_toggle(b)
        self.win._toggle_play()
        self.assertEqual([p.player.on for p in (a, b, c)], [True, True, False])
        self.win._toggle_play()
        self.assertEqual([p.player.on for p in (a, b, c)], [False] * 3)
        for p in (a, b, c):
            p.show_frame(2)
        a._navigate_slice(1, images=True)
        self.assertEqual([p.idx for p in (a, b, c)], [6, 6, 2])
        a._navigate_slice(2)
        self.assertEqual([p.idx for p in (a, b, c)], [8, 8, 2])

    # ── the bar ──
    def mouse(self, bar, kind, x, y=10):
        pos = QPointF(x, y)
        left = Qt.MouseButton.LeftButton
        event = QMouseEvent(kind, pos, bar.mapToGlobal(pos), left, left, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(bar, event)

    def test_the_bar(self):
        panel = self.clip({}, frames=11)
        bar = panel._clip_bar
        self.assertTrue(bar.isVisible())
        self.assertTrue(panel.letterbox().contains(bar.geometry()))
        self.mouse(bar, QEvent.Type.MouseButtonPress, 8)
        self.mouse(bar, QEvent.Type.MouseButtonRelease, 8)
        self.assertTrue(panel.player.on)
        left, width = bar._track()
        self.mouse(bar, QEvent.Type.MouseButtonPress, left + width)
        self.assertEqual(panel.idx, 11)                         # the last frame, and it stays there
        self.assertEqual(self.watch(panel, 0.1), [11])
        self.mouse(bar, QEvent.Type.MouseMove, left + width // 2)
        self.assertEqual(panel.idx, 6)
        self.mouse(bar, QEvent.Type.MouseButtonRelease, left + width // 2)
        self.assertGreater(len(self.watch(panel, 0.2)), 1)      # and goes on
        self.mouse(bar, QEvent.Type.MouseButtonPress, 8)
        self.mouse(bar, QEvent.Type.MouseButtonRelease, 8)
        self.assertFalse(panel.player.on)
        panel._navigate_slice(-1, images=True)
        self.assertFalse(bar.isVisible())                       # a still image
        panel._navigate_slice(1, images=True)
        self.assertTrue(bar.isVisible())
        self.win._toggle_tags()
        self.assertFalse(bar.isVisible())

    def test_the_bar_keeps_clear_of_the_text(self):
        self.series(dict(frames=150, rows=600, columns=800, tags={'CineRate': 30}))
        panel = self.open()[0]
        bar = panel._clip_bar
        self.assertLessEqual(abs(bar.geometry().center().x() - panel.letterbox().center().x()), 1)
        grid, beside, above = self.win.viewer_grid, 0, 0
        self.win.viewer_grid.set_layout('3x3')
        panel = grid.panels[0]
        for width in range(1400, 500, -60):
            self.win.resize(width, 900)
            self.pump(0.01)
            box, bar = panel.letterbox(), panel._clip_bar
            if not bar.isVisible():
                self.assertLess(box.width(), 140)
                continue
            left, right, height = panel.bottom_text(box.width())
            self.assertGreater(left, 60)
            self.assertTrue(box.contains(bar.geometry()))
            if bar.y() + bar.height() <= box.bottom() - height + 1:
                above += 1
            else:
                beside += 1
                self.assertGreaterEqual(bar.x() - box.x(), left)
                self.assertLessEqual(bar.x() + bar.width() - box.x(), box.width() - right)
        self.assertTrue(beside and above, (beside, above))
        panel.wl = 1234567890.0
        self.assertGreater(panel.bottom_text(box.width())[0], left)

    def test_the_bar_goes_where_the_image_goes(self):
        self.series(dict(frames=5))
        self.series(dict(frames=5), number=2)
        self.open()
        self.win.viewer_grid.set_layout('2x2')
        self.pump(0.05)
        panel = self.win.viewer_grid.panels[0]
        before, was = panel.letterbox(), panel._clip_bar.x()
        self.win.viewer_grid.set_image_offset(-20, 0)           # both towards the middle
        moved = panel.letterbox().x() - before.x()
        self.assertGreater(moved, 5)
        self.assertEqual(panel._clip_bar.x() - was, moved)

    def test_dragging_an_image_slowly(self):
        self.series({}, folder='two')
        self.series({}, number=2, folder='two')
        panels = self.open('two')
        self.win._toggle_pan_mode()
        self.assertTrue(self.win._pan_mode)
        a, at = panels[0], panels[0].letterbox().center()
        self.mouse(a, QEvent.Type.MouseButtonPress, at.x(), at.y())
        seen = []
        for k in range(1, 13):                                  # one pixel at a time, away from the edges
            self.mouse(a, QEvent.Type.MouseMove, at.x() + k, at.y() + k)
            seen.append(a._pan_offset_x)
        self.assertLessEqual(max(seen[:3]), 1)                  # the edge nearby holds it for 3 pixels
        self.assertEqual(seen[4:], list(range(5, 13)))          # and lets go
        self.assertEqual(a._pan_offset_y, 12)
        for k in range(12, -1, -1):
            self.mouse(a, QEvent.Type.MouseMove, at.x() + k, at.y() + k)
        self.assertLessEqual(max(a._pan_offset_x, a._pan_offset_y), 1)
        self.mouse(a, QEvent.Type.MouseMove, at.x() + 9, at.y())
        self.mouse(a, QEvent.Type.MouseButtonRelease, at.x() + 9, at.y())
        self.win.reset_image_offset()
        self.mouse(a, QEvent.Type.MouseButtonPress, at.x(), at.y())
        self.mouse(a, QEvent.Type.MouseMove, at.x() + 5, at.y())
        self.assertEqual(a._pan_offset_x, 5)                    # nothing left of the drag before
        self.mouse(a, QEvent.Type.MouseButtonRelease, at.x() + 5, at.y())

    def test_the_first_size_is_large_enough_to_be_maximised(self):
        sizes = []
        with mock.patch.object(dv.DicomViewer, 'showMaximized', lambda win: sizes.append(win.size())):
            win = dv.DicomViewer()
        self.addCleanup(win.library_page._library.close)
        self.addCleanup(win._shutdown_library)
        room = win.screen().availableGeometry().size()
        self.assertAlmostEqual(sizes[0].width(), room.width() * 0.8, delta=2)
        self.assertGreaterEqual(sizes[0].height(), int(room.height() * 0.8))

    def test_it_is_not_in_copied_pictures(self):
        panel = self.clip()
        panel.player.start()
        self.pump(0.1)
        at = panel._clip_bar.geometry().center() - QPoint(40, 0)
        shown = panel.grab().toImage().pixelColor(at)
        for copy in (self.win.copy_active, self.win.copy_all):
            copy()
            self.assertTrue(panel._clip_bar.isVisible())
            self.assertTrue(panel.player.on)
            got = QApplication.clipboard().pixmap().toImage().pixelColor(at)
            self.assertNotEqual(got.getRgb(), shown.getRgb())
            self.assertEqual(got.getRgb()[:3], QUARTERS['bottom left'])
        # choosing an area: the picture stands still until it is taken
        self.win.copy_area()
        idx = panel.idx
        self.pump(0.1)
        self.assertEqual((panel.idx, panel._clip_bar.isVisible()), (idx, False))
        selector = self.win.viewer_grid.findChild(dv._AreaSelector)
        QTest.keyClick(selector, Qt.Key.Key_Escape)
        self.assertGreater(len(self.watch(panel, 0.2)), 1)
        self.assertTrue(panel._clip_bar.isVisible())

    # ── annotations and distances ──
    def test_what_is_drawn_on_a_frame_stays_on_it(self):
        panel = self.clip(frames=4)
        panel._annotations.append({'type': 'measure', 'slice': panel._slice_key(), 'p1': (10, 10), 'p2': (20, 20)})
        middle = QPoint(*(int(v) for v in panel._image_to_screen(15, 15)))
        self.assertIsNotNone(panel._annotation_body_at(middle))
        panel._navigate_slice(1)
        self.assertIsNone(panel._annotation_body_at(middle))
        self.assertFalse(panel.delete_last_annotation())
        panel._navigate_slice(-1)
        self.assertTrue(panel.delete_last_annotation())

    def test_distances(self):
        left = region(0, 0, 79, 119, 0.05, 0.02)
        self.series(dict(regions=[left]), dict(regions=[left], frames=3), {}, tags={})
        panel = self.open()[0]
        self.assertEqual(panel._format_length((10, 10), (10, 50)), '20.0 mm')
        self.assertEqual(panel._format_length((10, 10), (60, 10)), '10.0 mm')
        self.assertEqual(panel._format_length((10, 10), (10, 110)), '100.0 px')       # out of the region
        self.assertEqual(panel._format_length((10, 90), (10, 110)), '20.0 px')
        self.assertTrue(panel._roi_stats((10, 10), (40, 40))['area'].endswith(' mm2'))
        self.assertTrue(panel._roi_stats((10, 60), (40, 100))['area'].endswith(' px2'))
        area = float(panel._roi_stats((10, 10), (50, 50))['area'].split()[0])
        self.assertAlmostEqual(area, 3.14159 * 20 * 20 * 0.5 * 0.2, delta=2)
        panel._navigate_slice(1, images=True)                   # not calibrated
        self.assertEqual(panel._format_length((10, 10), (10, 50)), '40.0 px')

    def test_no_scale_for_the_whole_image_where_regions_have_their_own(self):
        tags = {'PixelSpacing': [0.3, 0.3]}
        self.series(dict(regions=[region(0, 0, 79, 119)], tags=tags), number=1)
        self.series(dict(tags=tags), number=2)
        a, b = self.open()[:2]
        self.assertNotIn('Pixel', str(self.text(a)))
        self.assertIn('Pixel 0.30 x 0.30 mm', self.text(b))

    # ── images that cannot be shown ──
    def test_it_says_so(self):
        self.series({}, {}, {})
        path = os.path.join(self.tmp, 'us', '1-2.dcm')
        ds = pydicom.dcmread(path)
        ds.file_meta.TransferSyntaxUID = '1.2.840.10008.1.2.4.102'
        ds.PixelData = encapsulate([b'not really a film '])
        ds['PixelData'].is_undefined_length = True
        ds.save_as(path)
        os.truncate(os.path.join(self.tmp, 'us', '1-3.dcm'), 1500)
        panel = self.open()[0]
        said = []
        with mock.patch.object(dv, 'tr', lambda key: said.append(key) or key):
            for key in ('panel_video', 'panel_unreadable'):
                del said[:]
                self.assertIsNone(panel._disp_pix)
                self.assertFalse(panel._clip_bar.isVisible())
                panel.repaint()
                self.assertIn(key, said)
                panel._navigate_slice(1)
        panel._navigate_slice(-5)
        self.assertIsNotNone(panel._disp_pix)

    # ── the library's thumbnails ──
    def test_library_thumbnails_are_made_again_in_colour(self):
        uid = self.series(dict(frames=3))
        page = self.win.library_page
        grey = dv.QPixmap(144, 108)
        grey.fill(Qt.GlobalColor.gray)
        os.makedirs(page._thumbs_dir, exist_ok=True)
        grey.save(page._thumb_file(uid, grey=True), 'PNG')      # left by v4.7
        page.add_folders([os.path.join(self.tmp, 'us')])
        self.pump_until(lambda: not page.scanner.busy() and page.model.rowCount() == 1, 20)
        self.win._show_library(True)

        def later(*args):
            time.sleep(0.4)
            return hd._thumbnail(*args)
        with mock.patch('hv_library_ui._thumbnail', later):
            page.table.selectRow(0)
            self.pump_until(page.series.count)
            icon = page.series.item(0).icon().pixmap(144, 144).toImage()     # the old one meanwhile
            self.assertEqual(icon.pixelColor(72, 54), dv.QColor(Qt.GlobalColor.gray))
        self.pump_until(lambda: os.path.exists(page._thumb_file(uid)))
        self.pump(0.05)
        icon = page.series.item(0).icon().pixmap(144, 144).toImage()
        c = icon.pixelColor(icon.width() // 4, icon.height() // 4)
        self.assertGreater(c.red() - c.blue(), 150)
        self.assertFalse(os.path.exists(page._thumb_file(uid, grey=True)))


if __name__ == '__main__':
    unittest.main()
