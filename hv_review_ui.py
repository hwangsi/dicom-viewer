"""The screen on which somebody looks at ultrasound images before de-identified
copies of them are made: each as it will be in the copy, with everything around
the image blackened (hv_anonymize.erased_frame).

Only what has been on the screen goes in, and what is written is made in the
same way from the same rectangles.
"""

import functools
import math
from concurrent.futures import BrokenExecutor, CancelledError, ThreadPoolExecutor

from PyQt6.QtCore import QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QKeySequence, QPainter, QPen, QShortcut
from PyQt6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

import numpy as np

import hv_anonymize as hva

_KEPT_BYTES = 150_000_000   # decoded pictures kept while the dialog is open
_AHEAD = 6                  # frames of a clip asked for before their turn
_DEFAULT_RATE = 15.0
_AGAIN = object()           # instead of a result: the workers are gone


@functools.lru_cache(maxsize=256)
def _hardly_erased(rows, columns, keep, black):
    """Whether the file says that all of the screen, or nearly, is the image:
    then whatever is written on it is still there."""
    kept = np.zeros((rows, columns), bool)
    for x0, y0, x1, y1 in keep:
        kept[y0:y1, x0:x1] = True
    for x0, y0, x1, y1 in black:
        kept[y0:y1, x0:x1] = False
    return bool(kept.mean() > 0.97)


class Item:
    """An image under review."""
    __slots__ = ('about', 'keep', 'black', 'frames', 'source', 'rate', 'seen', 'refused', 'broken')

    def __init__(self, about):
        self.about = about              # of res['review'] of hv_anonymize.anonymize_studies
        self.keep = about['keep']
        self.black = []                 # what the user blackened besides
        self.frames = about['frames']
        self.source = self.rate = None
        self.seen = self.refused = self.broken = False

    @property
    def path(self):
        return self.about['file']['path']

    def goes_in(self):
        return self.seen and not self.refused and not self.broken


class _Canvas(QWidget):
    """The picture, as large as it fits.  Dragging over it blackens a part."""
    dragged = pyqtSignal(tuple)         # (left, top, right, bottom) in pixels of the image
    turned = pyqtSignal(int)            # wheel: steps

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.image = None               # QImage
        self.text = ''                  # where there is no picture
        self.keep, self.black, self.off = (), (), False
        self._from = self._to = None
        self._wheel = 0

    def show_picture(self, image, item, text=''):
        self.image, self.text = image, text
        self.keep, self.black, self.off = item.keep, item.black, item.refused
        self.update()

    def _box(self):
        """Where the picture is."""
        w, h = self.image.width(), self.image.height()
        k = min(self.width() / w, self.height() / h)
        return QRectF((self.width() - w * k) / 2, (self.height() - h * k) / 2, w * k, h * k)

    def _on_screen(self, rect):
        box = self._box()
        k = box.width() / self.image.width()
        x0, y0, x1, y1 = rect
        return QRectF(box.x() + x0 * k, box.y() + y0 * k, (x1 - x0) * k, (y1 - y0) * k)

    def _drawn(self):
        """What is being dragged, as whole pixels of the image; None if it is nothing."""
        if self._from is None or self.image is None:
            return None
        box = self._box()
        k = box.width() / self.image.width()
        xs = sorted((p.x() - box.x()) / k for p in (self._from, self._to))
        ys = sorted((p.y() - box.y()) / k for p in (self._from, self._to))
        x0, y0 = max(0, math.floor(xs[0])), max(0, math.floor(ys[0]))
        x1, y1 = min(self.image.width(), math.ceil(xs[1])), min(self.image.height(), math.ceil(ys[1]))
        return (x0, y0, x1, y1) if x1 - x0 >= 3 and y1 - y0 >= 3 else None

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton and self.image is not None:
            self._from = self._to = ev.position()

    def mouseMoveEvent(self, ev):
        if self._from is not None:
            self._to = ev.position()
            self.update()

    def mouseReleaseEvent(self, ev):
        if self._from is None:
            return
        self._to = ev.position()
        rect = self._drawn()
        self._from = self._to = None
        self.update()
        if rect:
            self.dragged.emit(rect)

    def wheelEvent(self, ev):
        self._wheel += ev.angleDelta().y()
        steps = int(self._wheel / 120)
        if steps:
            self._wheel -= steps * 120
            self.turned.emit(-steps)
        ev.accept()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor('#101010'))
        if self.image is None:
            p.setPen(QColor('#9a9a9a'))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.text)
            return
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(self._box(), self.image)
        for rect in self.black:
            p.fillRect(self._on_screen(rect), QColor(0, 0, 0))
        p.setPen(QPen(QColor(70, 120, 170), 1))              # what stays, and what was taken out of it
        for rect in self.keep:
            p.drawRect(self._on_screen(rect))
        p.setPen(QPen(QColor(200, 130, 40), 1, Qt.PenStyle.DashLine))
        for rect in self.black:
            p.drawRect(self._on_screen(rect))
        drawn = self._drawn()
        if drawn:
            p.fillRect(self._on_screen(drawn), QColor(0, 0, 0, 170))
            p.drawRect(self._on_screen(drawn))
        if self.off:
            p.fillRect(self._box(), QColor(20, 20, 20, 170))
            p.setPen(QPen(QColor(220, 90, 80), 3))
            box = self._box()
            p.drawLine(box.topLeft(), box.bottomRight())
            p.drawLine(box.topRight(), box.bottomLeft())


class ReviewDialog(QDialog):
    """items: res['review'] of hv_anonymize.anonymize_studies.  After exec():
    approved() and left_out()."""
    _loaded = pyqtSignal(object, object, object)       # item, frame or None (the header), result

    def __init__(self, tr, items, heading, get_executor=None, parent=None):
        super().__init__(parent)
        self._tr = tr
        self.items = [Item(about) for about in items]
        self._get_executor = get_executor
        self._threads = ThreadPoolExecutor(2)          # where there are no workers
        self._jobs = {}                                # (item, frame) -> future that is wanted
        self._reads = set()                            # all that have not ended
        self._over = False
        self._pictures = {}                            # (item, frame) -> QImage, oldest first
        self._frame = 0
        self._playing = False
        self.setWindowTitle(tr('lib_rv_title'))
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)     # else a third too slow on Windows
        self._timer.timeout.connect(self._play_on)

        about = QLabel(tr('lib_rv_about'))
        about.setWordWrap(True)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._rows = []                                # list row -> item or None (a heading)
        for item, text, first in zip(self.items, *self._names(heading)):
            if first:
                title = QListWidgetItem(first)
                title.setFlags(Qt.ItemFlag.NoItemFlags)
                title.setToolTip(first)
                self.list.addItem(title)
                self._rows.append(None)
            self.list.addItem(QListWidgetItem(text))
            self._rows.append(item)
        self._texts = {id(item): self.list.item(r).text()
                       for r, item in enumerate(self._rows) if item is not None}
        self.canvas = _Canvas()
        self.careful = QLabel(tr('lib_rv_careful'))
        self.careful.setWordWrap(True)
        self.careful.setStyleSheet("color:#e0a040;")
        self.play = QPushButton()
        self.play.setFixedWidth(44)
        self.play.setAutoDefault(False)
        self.play.setToolTip(tr('lib_rv_play'))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.where = QLabel()
        self.where.setMinimumWidth(80)
        self.refuse = QPushButton()
        self.undo = QPushButton(tr('lib_rv_undo'))
        self.everywhere = QPushButton(tr('lib_rv_everywhere'))
        self.everywhere.setToolTip(tr('lib_rv_everywhere_tip'))
        self.count = QLabel()
        self.cancel = QPushButton(tr('lib_rv_cancel'))
        self.ok = QPushButton()
        for b in (self.play, self.refuse, self.undo, self.everywhere, self.cancel, self.ok):
            b.setAutoDefault(False)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)       # the arrow keys stay with the list

        clip = QHBoxLayout()
        clip.setSpacing(8)
        for w in (self.play, self.slider, self.where):
            clip.addWidget(w, w is self.slider)
            policy = w.sizePolicy()
            policy.setRetainSizeWhenHidden(True)           # the picture stays as large as it is
            w.setSizePolicy(policy)
        tools = QHBoxLayout()
        for w in (self.refuse, self.undo, self.everywhere):
            tools.addWidget(w)
        tools.addStretch(1)
        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(self.careful)
        right.addWidget(self.canvas, 1)
        right.addLayout(clip)
        right.addLayout(tools)
        middle = QHBoxLayout()
        middle.setSpacing(12)
        middle.addWidget(self.list)
        middle.addLayout(right, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(self.count)
        bottom.addStretch(1)
        bottom.addWidget(self.cancel)
        bottom.addWidget(self.ok)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(12)
        box.addWidget(about)
        box.addLayout(middle, 1)
        box.addLayout(bottom)

        # Queued always: a result that is there at once would come in the middle of _refresh.
        self._loaded.connect(self._on_loaded, Qt.ConnectionType.QueuedConnection)
        self.list.currentRowChanged.connect(self._on_row)
        self.canvas.dragged.connect(self._blacken)
        self.canvas.turned.connect(self._turn)
        self.play.clicked.connect(self._toggle_play)
        self.slider.valueChanged.connect(self._seek)
        self.refuse.clicked.connect(self._toggle_refused)
        self.undo.clicked.connect(self._undo)
        self.everywhere.clicked.connect(self._to_all)
        self.cancel.clicked.connect(self.reject)
        self.ok.clicked.connect(self.accept)
        self.finished.connect(self._end)
        for keys, what in ((('X', 'Del'), self._toggle_refused), (('S',), self._toggle_play),
                           (('Ctrl+Z',), self._undo), (('Right',), lambda: self._by_key(1)),
                           (('Left',), lambda: self._by_key(-1))):
            for key in keys:                     # (the list takes letters for the start of a name)
                QShortcut(QKeySequence(key), self, activated=what)
        self.list.setCurrentRow(next(r for r, item in enumerate(self._rows) if item is not None))
        self.list.setFocus()
        self._fit_list()
        size = parent.window().size() if parent is not None else QSize(1200, 860)
        self.resize(int(size.width() * 0.92), int(size.height() * 0.92))

    # ── what came of it ───────────────────────────────────────
    def approved(self):
        """[(entry of res['review'], what the job needs to know of it)]"""
        return [(i.about, {'keep': i.keep, 'stamp': i.about['stamp'], 'black': tuple(i.black)})
                for i in self.items if self.result() and i.goes_in()]

    def left_out(self):
        """Those that were taken out or not looked at: [entry of res['review']]"""
        return [i.about for i in self.items if not (i.broken or self.result() and i.goes_in())]

    def unreadable(self):
        return sum(i.broken for i in self.items)

    # ── the list ──────────────────────────────────────────────
    def _names(self, heading):
        """-> ([text of an item], [heading above it or ''])"""
        texts, heads, last, n = [], [], None, 0
        for item in self.items:
            study = id(item.about['plan'])
            n = n + 1 if study == last else 1
            heads.append('' if study == last else heading(item.about['plan']))
            last = study
            kind = 'lib_rv_clip' if item.frames > 1 else 'lib_rv_image'
            texts.append(self._tr(kind).format(n=n, frames=item.frames))
        return texts, heads

    def _fit_list(self):
        """As wide as the longest line; the headings, which can be long, have tooltips."""
        self.list.ensurePolished()
        wide = max(self.list.sizeHintForIndex(self.list.model().index(r, 0)).width()
                   for r, item in enumerate(self._rows) if item is not None)
        bar = self.list.verticalScrollBar().sizeHint().width()
        self.list.setFixedWidth(max(250, min(wide + bar + 2 * self.list.frameWidth() + 12, 340)))

    @property
    def item(self):
        r = self.list.currentRow()
        return self._rows[r] if r >= 0 else None

    def _step(self, by):
        """To the next or the previous image."""
        rows = [r for r, item in enumerate(self._rows) if item is not None]
        at = rows.index(self.list.currentRow()) + by
        if 0 <= at < len(rows):
            self.list.setCurrentRow(rows[at])

    def _on_row(self, _row):
        item = self.item
        if item is None:
            return
        self._playing = item.frames > 1
        self._timer.stop()
        self._frame = 0
        self._refresh()

    def _refresh(self):
        """Show the current frame if it is there, and ask for what comes next."""
        item = self.item
        picture = self._pictures.get((id(item), self._frame))
        if picture is not None:
            item.seen = True
        self._want()
        self.canvas.show_picture(picture, item, '' if picture is not None else self._tr(
            'lib_rv_broken' if item.broken else 'lib_rv_loading'))
        clip = item.frames > 1
        for w in (self.play, self.slider, self.where):
            w.setVisible(clip)
        self.careful.setVisible(_hardly_erased(
            item.about['rows'], item.about['columns'], item.keep, tuple(item.black)))
        self.slider.blockSignals(True)
        self.slider.setRange(0, item.frames - 1)
        self.slider.setValue(self._frame)
        self.slider.blockSignals(False)
        self.where.setText(f"{self._frame + 1} / {item.frames}")
        self.play.setText('❚❚' if self._playing else '▶')
        if self._playing and not self._timer.isActive() and picture is not None:
            self._timer.start(max(10, round(1000 / (item.rate or _DEFAULT_RATE))))
        elif not self._playing:
            self._timer.stop()
        self.refuse.setText(self._tr('lib_rv_take' if item.refused else 'lib_rv_refuse'))
        self.refuse.setEnabled(not item.broken)
        self.undo.setEnabled(bool(item.black))
        self.everywhere.setEnabled(bool(item.black) and any(
            i is not item and self._same_size(i, item) for i in self.items))
        self._count()

    def _count(self):
        for r, item in enumerate(self._rows):
            if item is not None:
                mark = ('✕' if item.refused or item.broken else '✓' if item.seen else '•')
                text = f"{mark}  {self._texts[id(item)]}"
                if self.list.item(r).text() != text:
                    self.list.item(r).setText(text)
        going = sum(i.goes_in() for i in self.items)
        unseen = sum(not (i.seen or i.refused or i.broken) for i in self.items)
        self.count.setText(self._tr('lib_rv_count').format(
            all=len(self.items), going=going, unseen=unseen,
            refused=len(self.items) - going - unseen))
        self.ok.setText(self._tr('lib_rv_ok').format(n=going))
        self.ok.setEnabled(going > 0)

    # ── pictures ──────────────────────────────────────────────
    def _submit(self, work, *args):
        if self._get_executor is not None:
            try:
                return self._get_executor().submit(work, *args)
            except Exception:                    # no workers, or one has died
                pass
        return self._threads.submit(work, *args)

    def _want(self):
        """Ask for the pictures that are needed now and those that will be."""
        rows = [item for item in self._rows if item is not None]
        item = self.item
        wanted = [(item, (self._frame + k) % item.frames)
                  for k in range(min(_AHEAD + 1 if self._playing else 2, item.frames))]
        after = rows.index(item) + 1
        wanted += [(other, 0) for other in rows[after:after + 2]]
        keys = {(id(i), f) for i, f in wanted} | {(id(i), None) for i, _f in wanted}
        for key in [k for k in self._jobs if k not in keys]:
            self._jobs.pop(key).cancel()
        for i, f in wanted:
            if i.broken or (id(i), f) in self._pictures:
                continue
            if i.frames > 1 and i.source is None:
                self._ask(i, None, hva.frames_of_file, i.path)
            else:
                args = (i.path, f, i.source) if i.frames > 1 else (i.path,)
                self._ask(i, f, hva.erased_picture, args, i.keep, (), i.about['white'])

    def _ask(self, item, frame, work, *args):
        key = id(item), frame
        if key in self._jobs:
            return
        fut = self._jobs[key] = self._submit(work, *args)
        self._reads.add(fut)
        fut.add_done_callback(self._reads.discard)

        def tell(fut):
            # On a thread of the pool: only hand the result over.
            if self._jobs.get(key) is not fut:
                return                           # not wanted any more
            trouble = CancelledError() if fut.cancelled() else fut.exception()
            result = (fut.result() if trouble is None else
                      _AGAIN if isinstance(trouble, (BrokenExecutor, CancelledError)) else None)
            try:
                self._loaded.emit(item, frame, result)
            except RuntimeError:
                pass                             # the dialog is gone
        fut.add_done_callback(tell)

    def _on_loaded(self, item, frame, result):
        if self._over:
            return
        self._jobs.pop((id(item), frame), None)
        if result is _AGAIN:
            self._get_executor = None            # the threads do the rest
            self._want()
            return
        if result is None or (frame is None and result[0] != item.frames):
            item.broken = True
        elif frame is None:
            _n, item.source, item.rate = result
        else:
            w, h, data = result
            colour = len(data) == 3 * w * h
            self._pictures[id(item), frame] = QImage(
                data, w, h, w * (3 if colour else 1),
                QImage.Format.Format_RGB888 if colour else QImage.Format.Format_Grayscale8).copy()
            while sum(p.sizeInBytes() for p in self._pictures.values()) > _KEPT_BYTES:
                self._pictures.pop(next(iter(self._pictures)))
        if item is self.item:
            if self.canvas.image is None or item.broken or frame is None:
                self._refresh()
        else:
            self._count() if item.broken else self._want()

    # ── clips ─────────────────────────────────────────────────
    def _show_frame(self, frame):
        self._frame = frame % self.item.frames
        self._refresh()

    def _play_on(self):
        item = self.item
        after = (self._frame + 1) % item.frames
        if (id(item), after) in self._pictures:
            self._show_frame(after)
        else:
            self._want()                         # not there yet: look again next time

    def _toggle_play(self):
        if self.item.frames > 1:
            self._playing = not self._playing
            self._refresh()

    def _by_key(self, by):
        if self.item.frames > 1:
            self._playing = False
            self._show_frame(self._frame + by)

    def _seek(self, frame):
        self._playing = False
        self._show_frame(frame)

    def _turn(self, steps):
        """The wheel: through the frames of a clip, then to the next image."""
        item = self.item
        to = self._frame + steps
        if item.frames > 1 and 0 <= to < item.frames:
            self._playing = False
            self._show_frame(to)
        elif not self._playing or item.frames < 2:
            self._step(1 if steps > 0 else -1)

    # ── decisions ─────────────────────────────────────────────
    @staticmethod
    def _same_size(a, b):
        return (a.about['rows'], a.about['columns']) == (b.about['rows'], b.about['columns'])

    def _toggle_refused(self):
        item = self.item
        if not item.broken:
            item.refused = not item.refused
            self._refresh()

    def _blacken(self, rect):
        self.item.black.append(rect)
        self._refresh()

    def _undo(self):
        if self.item.black:
            self.item.black.pop()
            self._refresh()

    def _to_all(self):
        """Blacken the same places in all images of this size."""
        for other in self.items:
            if other is not self.item and self._same_size(other, self.item):
                other.black += [r for r in self.item.black if r not in other.black]
        self._refresh()

    def keyPressEvent(self, ev):
        if ev.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter):      # nothing goes in by accident
            super().keyPressEvent(ev)

    def reject(self):
        """Cancel, Esc and the window's own button: not without asking when the
        work of looking at them would be lost."""
        going = sum(i.goes_in() for i in self.items)
        if going < 2 or QMessageBox.question(
                self, self._tr('lib_rv_title'), self._tr('lib_rv_really').format(n=going),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            super().reject()

    def _end(self):
        self._over = True
        self._timer.stop()
        jobs, self._jobs = self._jobs, {}
        for fut in jobs.values():
            fut.cancel()
        self._threads.shutdown(wait=False)

    def reading(self):
        """Reads of the originals that cannot be stopped any more."""
        return [f for f in tuple(self._reads) if not f.cancel()]
