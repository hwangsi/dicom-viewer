"""Candidate boxes drawn over DicomPanel, kept apart from normal annotations.

DicomPanel asks its window for `_ai_overlay` while painting and handling the
mouse.  Candidates never enter panel._annotations, so group sync, DWI propagation
and "CLR Ann" cannot touch them before the user approves one.
"""
from dataclasses import dataclass, field

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPen

PENDING, APPROVED, EXCLUDED = "pending", "approved", "excluded"


@dataclass
class Candidate:
    finding: object               # ai_schema.Finding
    frame: object = None          # ai_export.FrameRef, None without a valid frame
    box: list = None              # [x, y, w, h] in original image pixels
    status: str = PENDING
    annotation: dict = field(default=None, repr=False)   # ROI made on approval

    @property
    def moved(self):
        return self.box is not None and tuple(self.box) != tuple(self.finding.bbox)


def map_findings(response, selection):
    """Attach each finding to its original slice through the frame table.

    Images are sent unscaled and unflipped, so box pixels are original pixels."""
    by_number = {f.number: f for f in selection.frames}
    return [Candidate(f, by_number.get(f.frame), list(f.bbox) if f.bbox else None)
            for f in response.findings]


class CandidateOverlay:
    COLOR = QColor(255, 90, 210)
    HIT = 7          # px around the outline that grabs it
    MIN_SIZE = 2     # smallest box side after editing, image px

    def __init__(self, on_edited=None):
        self.candidates = []
        self.selected = None
        self.on_edited = on_edited
        self.hidden = False      # follows the panel, so closing it hides the boxes
        self._drag = None

    def set_candidates(self, candidates):
        self.candidates, self.selected, self._drag = list(candidates), None, None

    def visible_on(self, panel):
        key = panel._slice_key()
        return [c for c in self.candidates
                if key is not None and not self.hidden and c.box and c.status == PENDING
                and c.frame.slice_key == key]

    @staticmethod
    def _screen_rect(panel, box):
        x, y, w, h = box
        a = panel._image_to_screen(y, x)
        b = panel._image_to_screen(y + h, x + w)
        return None if a is None or b is None else QRectF(a[0], a[1], b[0] - a[0], b[1] - a[1])

    # ── painting ────────────────────────────────────────────
    def paint(self, panel, painter):
        for c in self.visible_on(panel):
            rect = self._screen_rect(panel, c.box)
            if rect is None:
                continue
            chosen = c is self.selected
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(self.COLOR, 3 if chosen else 2, Qt.PenStyle.DashLine))
            painter.drawRect(rect)
            if chosen:
                for p in (rect.topLeft(), rect.topRight(),
                          rect.bottomLeft(), rect.bottomRight()):
                    painter.fillRect(QRectF(p.x() - 3, p.y() - 3, 6, 6), self.COLOR)
            font = QFont("Arial")
            font.setPixelSize(12)
            painter.setFont(font)
            text = f"AI {c.finding.id} ?"
            tw = QFontMetrics(font).horizontalAdvance(text) + 6
            tag = QRectF(rect.left(), rect.top() - 18, tw, 16)
            painter.fillRect(tag, QColor(0, 0, 0, 170))
            painter.setPen(self.COLOR)
            painter.drawText(tag, Qt.AlignmentFlag.AlignCenter, text)

    # ── editing (selected candidate only) ───────────────────
    def _grip(self, panel, pos):
        """'move', a corner such as 'lt', or None.  Only the outline grabs, so
        W/L drags keep working inside the box."""
        c = self.selected
        if c is None or c not in self.visible_on(panel):
            return None
        r = self._screen_rect(panel, c.box)
        if r is None:
            return None
        x, y, t = pos.x(), pos.y(), self.HIT
        near = {"l": abs(x - r.left()) <= t, "r": abs(x - r.right()) <= t,
                "t": abs(y - r.top()) <= t, "b": abs(y - r.bottom()) <= t}
        for corner in ("rb", "lt", "rt", "lb"):      # rb first: easiest on tiny boxes
            if near[corner[0]] and near[corner[1]]:
                return corner
        if not r.adjusted(-t, -t, t, t).contains(x, y):
            return None
        return "move" if any(near.values()) else None

    def press(self, panel, pos):
        win = panel.window()
        if (not panel.show_annotations or getattr(win, "_pan_mode", False)
                or getattr(win, "_annotation_tool", "none") != "none"):
            return False
        grip = self._grip(panel, pos)
        if grip is None:
            return False
        row, col = panel._screen_to_image(pos.x(), pos.y())
        if row is None:
            return False
        self._drag = (panel, grip, row, col, list(self.selected.box))
        return True

    def move(self, panel, pos):
        if self._drag is None or self._drag[0] is not panel:
            return False
        _, grip, row0, col0, (x, y, w, h) = self._drag
        row, col = panel._screen_to_image(pos.x(), pos.y())
        if row is None or self.selected is None:
            return True
        iw, ih = panel._raw_pix.width(), panel._raw_pix.height()
        dx, dy = round(col - col0), round(row - row0)
        if grip == "move":
            x = min(max(0, x + dx), iw - w)
            y = min(max(0, y + dy), ih - h)
        else:
            right, bottom, m = x + w, y + h, self.MIN_SIZE
            if grip[0] == "l":
                x = min(max(0, x + dx), right - m)
            else:
                right = max(min(iw, right + dx), x + m)
            if grip[1] == "t":
                y = min(max(0, y + dy), bottom - m)
            else:
                bottom = max(min(ih, bottom + dy), y + m)
            w, h = right - x, bottom - y
        self.selected.box = [x, y, w, h]
        panel.update()
        return True

    def release(self, panel, pos):
        if self._drag is None:
            return False
        if self._drag[0] is panel:
            self.move(panel, pos)
        self._drag = None
        if self.on_edited:
            self.on_edited(self.selected)
        return True


def approve(candidate, panel):
    """Turn the box into a normal ellipse ROI measured on the original pixels.

    The panel must be showing the candidate's slice.  Returns False when the ROI
    cannot be measured."""
    x, y, w, h = candidate.box
    p1, p2 = (y, x), (y + h, x + w)
    stats = panel._roi_stats(p1, p2)
    if stats is None:
        return False
    item = {"type": "roi", "slice": candidate.frame.slice_key,
            "p1": p1, "p2": p2, "stats": stats}
    panel._annotations.append(item)
    candidate.annotation, candidate.status = item, APPROVED
    return True


def withdraw(candidate, panels):
    """Remove the ROI made by approve(), wherever a layout change has put it."""
    item, candidate.annotation = candidate.annotation, None
    if item is None:
        return
    for p in panels:
        p._annotations[:] = [a for a in p._annotations if a is not item]
