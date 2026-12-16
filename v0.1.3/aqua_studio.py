"""
Aqua Studio - a small DAW for guitar (Windows).  Round 1: record, amp sim, mix, export.

Run:     python aqua_studio.py
Build:   pip install pyinstaller
         pyinstaller --noconfirm --onefile --windowed --name AquaStudio --hidden-import mido.backends.rtmidi aqua_studio.py
"""
from __future__ import annotations

import json
import ctypes
import math
import os
import queue
import sys
import traceback
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal, QLine
from PySide6.QtGui import (QAction, QBrush, QColor, QFont, QIcon, QKeySequence, QPainter, QPen, QPixmap,
                           QRadialGradient, QLinearGradient)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QMainWindow, QMenu, QMessageBox, QProgressDialog, QPushButton,
                               QScrollArea, QScrollBar, QSizePolicy, QSlider, QSpinBox, QSplitter, QStackedWidget, QVBoxLayout,
                               QWidget)

import dsp
import engine as eng
from dsp import CAB_CHOICES, KNOBS, PRESETS, detect_pitch, freq_to_note, preset_params

try:
    import mido
    MIDO_ERROR = ""
except Exception as _e:  # pragma: no cover
    mido = None
    MIDO_ERROR = str(_e)

APP_NAME = "Aqua Studio"

# Aqua Studio v0.1.3 palette, adapted from the supplied reference.
BG, PANEL, EDGE, ACCENT = "#20282B", "#293539", "#405256", "#55D6C2"
TEXT, DIM = "#F4F0EE", "#AAB7B5"
REC, WARN, SOLO = "#B5277C", "#E0A17B", "#D7C890"
PLUM, DEEP_PLUM, DEEP_TEAL = "#B5277C", "#532B3B", "#1B4B4A"

STYLE = f"""
QWidget {{ background:transparent; color:{TEXT}; font-family:'Segoe UI','Inter',sans-serif; font-size:12px; }}
QMainWindow, QDialog {{ background:transparent; }}
QWidget#workspaceRoot {{ background:rgba(24,34,36,232); }}
QFrame#panel, QFrame#header, QFrame#group {{ background:rgba(40,56,58,218); border:1px solid rgba(180,220,214,42); border-radius:10px; }}
QFrame#glass {{ background:rgba(208,240,232,15); border:1px solid rgba(206,244,236,40); border-radius:18px; }}
QWidget#homeRoot {{ background:transparent; }}
QFrame#header[selected="true"] {{ border:1px solid {ACCENT}; }}
QLabel {{ background:transparent; }}
QLabel#dim {{ color:{DIM}; }}
QLabel#time {{ font-family:'Consolas','Cascadia Mono',monospace; font-size:22px; color:{ACCENT}; }}
QLabel#groupTitle {{ color:{ACCENT}; font-weight:600; letter-spacing:1px; }}
QPushButton {{ background:{PANEL}; border:1px solid {EDGE}; border-radius:7px; padding:6px 11px; }}
QPushButton:hover {{ border-color:{ACCENT}; }}
QPushButton:checked {{ background:{DEEP_TEAL}; color:{TEXT}; border-color:{ACCENT}; }}
QPushButton#rec:checked {{ background:{REC}; border-color:{REC}; color:white; }}
QPushButton#arm:checked {{ background:{REC}; border-color:{REC}; color:white; }}
QPushButton#mute:checked {{ background:{WARN}; border-color:{WARN}; color:{BG}; }}
QPushButton#solo:checked {{ background:{SOLO}; border-color:{SOLO}; color:{BG}; }}
QPushButton#arm, QPushButton#mute, QPushButton#solo, QPushButton#mini {{ padding:3px 0; font-weight:700; }}
QPushButton#transport {{ font-size:16px; min-width:44px; padding:6px 8px; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ background:{BG}; border:1px solid {EDGE}; border-radius:5px; padding:3px 6px; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color:{ACCENT}; }}
QComboBox QAbstractItemView {{ background:{PANEL}; selection-background-color:{ACCENT}; selection-color:{BG}; }}
QCheckBox::indicator {{ width:14px; height:14px; border:1px solid {EDGE}; border-radius:3px; background:{BG}; }}
QCheckBox::indicator:checked {{ background:{ACCENT}; border-color:{ACCENT}; }}
QSlider::groove:horizontal {{ height:4px; background:{EDGE}; border-radius:2px; }}
QSlider::sub-page:horizontal {{ background:{ACCENT}; border-radius:2px; }}
QSlider::handle:horizontal {{ width:12px; margin:-5px 0; border-radius:6px; background:{TEXT}; }}
QScrollArea {{ border:none; }}
QScrollBar:vertical {{ width:10px; background:{BG}; }}
QScrollBar:horizontal {{ height:10px; background:{BG}; }}
QScrollBar::handle {{ background:{EDGE}; border-radius:4px; min-width:30px; min-height:30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; }}
QMenuBar, QMenu {{ background:{PANEL}; }}
QMenu::item:selected, QMenuBar::item:selected {{ background:{ACCENT}; color:{BG}; }}
QToolTip {{ background:{PANEL}; color:{TEXT}; border:1px solid {ACCENT}; }}
QStatusBar {{ background:{PANEL}; color:{DIM}; }}
QSplitter::handle {{ background:{EDGE}; height:2px; }}
QStatusBar {{ border-top:1px solid {EDGE}; }}
"""


class HomeBackdrop(QWidget):
    """Quiet studio backdrop with soft aqua and berry light blooms."""
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = self.rect()
        grad = QLinearGradient(0, 0, area.width(), area.height())
        grad.setColorAt(0, QColor("#111B1C"))
        grad.setColorAt(.52, QColor("#1B292A"))
        grad.setColorAt(1, QColor("#211B22"))
        p.fillRect(area, grad)
        glow = QRadialGradient(area.width()*.78, area.height()*.20, area.width()*.48)
        glow.setColorAt(0, QColor(33, 125, 112, 65))
        glow.setColorAt(1, QColor(33, 125, 112, 0))
        p.fillRect(area, glow)
        bloom = QRadialGradient(area.width()*.98, area.height()*.84, area.width()*.34)
        bloom.setColorAt(0, QColor(139, 43, 91, 36))
        bloom.setColorAt(1, QColor(139, 43, 91, 0))
        p.fillRect(area, bloom)
        p.setPen(QPen(QColor(210, 245, 238, 10), 1))
        step = 44
        start_x = int(area.width()*.60)
        for x in range(start_x, area.width(), step):
            p.drawLine(x, 0, x, area.height())
        for y in range(0, area.height(), step):
            p.drawLine(start_x, y, area.width(), y)


class HomeVinyl(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(230, 230)
        self.setMaximumSize(310, 310)

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        d = min(self.width(), self.height()) - 26
        x, y = (self.width()-d)/2, (self.height()-d)/2
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(85, 214, 194, 16)); p.drawEllipse(QRectF(x-9, y-9, d+18, d+18))
        p.setBrush(QColor("#101718")); p.drawEllipse(QRectF(x, y, d, d))
        for inset, alpha in ((12, 35), (20, 48), (29, 30), (38, 26), (d*.34, 22), (d*.39, 28)):
            r = d/2 - inset
            if r > 0:
                p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(105, 183, 171, alpha), 1))
                p.drawEllipse(QRectF(self.width()/2-r, self.height()/2-r, r*2, r*2))
        lab = d*.34
        p.setPen(Qt.NoPen); p.setBrush(QColor(71, 179, 163)); p.drawEllipse(QRectF(self.width()/2-lab/2, self.height()/2-lab/2, lab, lab))
        p.setBrush(QColor("#172425")); p.drawEllipse(QRectF(self.width()/2-4, self.height()/2-4, 8, 8))


def vinyl_icon():
    """Draw the aqua vinyl mark as a scalable application icon."""
    pm = QPixmap(128, 128)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#111719"))
    p.drawEllipse(4, 4, 120, 120)
    p.setPen(QPen(QColor(DEEP_TEAL), 2))
    p.setBrush(Qt.NoBrush)
    for r in (48, 56):
        p.drawEllipse(64-r, 64-r, r*2, r*2)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(ACCENT))
    p.drawEllipse(42, 42, 44, 44)
    p.setBrush(QColor(BG))
    p.drawEllipse(59, 59, 10, 10)
    p.end()
    return QIcon(pm)


class VinylSplash(QWidget):
    """Small non-blocking animated welcome screen with an aqua record."""
    def __init__(self):
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setFixedSize(430, 270)
        self.angle = 0
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(32)
        self.close_timer = QTimer(self)
        self.close_timer.setSingleShot(True)
        self.close_timer.timeout.connect(self.finish)
        self.close_timer.start(1850)
        self.show()

    def _tick(self):
        self.angle = (self.angle + 3) % 360
        self.update()

    def finish(self):
        self.timer.stop()
        self.close()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(BG))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 20, 20)
        p.setPen(QPen(QColor(ACCENT), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 20, 20)
        cx, cy = 215, 112
        p.save()
        p.translate(cx, cy)
        p.rotate(self.angle)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#101719"))
        p.drawEllipse(-67, -67, 134, 134)
        p.setPen(QPen(QColor(DEEP_TEAL), 1.5))
        for radius in (51, 56, 61):
            p.drawEllipse(-radius, -radius, radius * 2, radius * 2)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ACCENT))
        p.drawEllipse(-24, -24, 48, 48)
        p.setBrush(QColor(BG))
        p.drawEllipse(-4, -4, 8, 8)
        p.restore()
        p.setPen(QColor(TEXT))
        f = p.font(); f.setPointSize(19); f.setBold(True); p.setFont(f)
        p.drawText(QRectF(0, 190, 430, 30), Qt.AlignCenter, "AQUA STUDIO")
        p.setPen(QColor(DIM))
        f = p.font(); f.setPointSize(9); f.setBold(False); p.setFont(f)
        p.drawText(QRectF(0, 222, 430, 20), Qt.AlignCenter, "RECORD  ·  ARRANGE  ·  MIX")


def settings_path():
    base = Path(os.environ.get("APPDATA") or (Path.home() / ".config"))
    return base / "AquaStudio" / "settings.json"


DEFAULT_MIDI_BINDINGS = {
    # MPK Mini knobs K1-K8 send CC 70-77 in its default program
    "cc:70": "fx:gain", "cc:71": "fx:bass", "cc:72": "fx:mid", "cc:73": "fx:treble",
    "cc:74": "fx:presence", "cc:75": "fx:master", "cc:76": "fx:delay_mix", "cc:77": "fx:rev_mix",
    # pads: a starting guess - right-click a transport button and hit a pad to re-learn
    "note:36": "act:playstop", "note:37": "act:record", "note:38": "act:rewind", "note:39": "act:metronome",
    "note:40": "act:undo",
}


def load_settings():
    s = dict(input=None, output=None, block=256, exclusive=False, in_mode="mix", extra_latency_ms=0.0,
             midi_port="", midi=dict(DEFAULT_MIDI_BINDINGS), user_presets={}, sr=48000, last_dir="", recent_projects=[])
    try:
        s.update(json.loads(settings_path().read_text(encoding="utf-8")))
    except Exception:
        pass
    return s


def save_settings(s):
    try:
        settings_path().parent.mkdir(parents=True, exist_ok=True)
        settings_path().write_text(json.dumps(s, indent=1), encoding="utf-8")
    except Exception:
        pass


def db_to_frac(pk, floor=-60.0):
    if pk <= 1e-6:
        return 0.0
    return max(0.0, min(1.0, (20 * math.log10(pk) - floor) / -floor))


# --------------------------------------------------------------------------- #
#  Small widgets
# --------------------------------------------------------------------------- #


class Knob(QWidget):
    valueChanged = Signal(float)
    learnRequested = Signal(str)
    clearRequested = Signal(str)

    def __init__(self, key, label, vmin, vmax, default, fmt="{:.1f}"):
        super().__init__()
        self.key, self.label, self.vmin, self.vmax, self.default, self.fmt = key, label, vmin, vmax, default, fmt
        self.value = default
        self.learning = False
        self.bound = False
        self.setFixedSize(66, 94)
        self.setCursor(Qt.SizeVerCursor)
        self._press = None

    def frac(self):
        return (self.value - self.vmin) / (self.vmax - self.vmin)

    def setValue(self, v, emit=False):
        v = max(self.vmin, min(self.vmax, float(v)))
        if v != self.value:
            self.value = v
            self.update()
            if emit:
                self.valueChanged.emit(v)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(11, 8, 44, 44)
        pen = QPen(QColor(EDGE), 4)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(r, 225 * 16, -270 * 16)
        f = self.frac()
        p.setPen(QPen(QColor(WARN if self.learning else ACCENT), 4, Qt.SolidLine, Qt.RoundCap))
        if f > 0.001:
            p.drawArc(r, 225 * 16, int(-270 * 16 * f))
        ang = math.radians(225 - 270 * f)
        c = r.center()
        p.setPen(QPen(QColor(TEXT), 2, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(c + QPointF(math.cos(ang) * 7, -math.sin(ang) * 7), c + QPointF(math.cos(ang) * 17, -math.sin(ang) * 17))
        if self.bound or self.learning:
            p.setBrush(QColor(WARN if self.learning else ACCENT))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(58, 8), 3, 3)
        p.setPen(QColor(TEXT))
        font = p.font()
        font.setPointSize(8)
        p.setFont(font)
        p.drawText(QRectF(0, 54, 66, 16), Qt.AlignCenter, self.fmt.format(self.value))
        p.setPen(QColor(DIM))
        p.drawText(QRectF(0, 70, 66, 16), Qt.AlignCenter, self.label)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = (e.position().y(), self.value)

    def mouseMoveEvent(self, e):
        if self._press and e.buttons() & Qt.LeftButton:
            y0, v0 = self._press
            span = (self.vmax - self.vmin)
            k = 0.2 if e.modifiers() & Qt.ShiftModifier else 1.0
            self.setValue(v0 + (y0 - e.position().y()) / 160.0 * span * k, emit=True)

    def mouseReleaseEvent(self, e):
        self._press = None

    def mouseDoubleClickEvent(self, e):
        self.setValue(self.default, emit=True)

    def wheelEvent(self, e):
        step = (self.vmax - self.vmin) / (200 if e.modifiers() & Qt.ShiftModifier else 40)
        self.setValue(self.value + (step if e.angleDelta().y() > 0 else -step), emit=True)

    def contextMenuEvent(self, e):
        m = QMenu(self)
        m.addAction("MIDI learn (then move a knob)", lambda: self.learnRequested.emit(f"fx:{self.key}"))
        m.addAction("Clear MIDI mapping", lambda: self.clearRequested.emit(f"fx:{self.key}"))
        m.addAction("Reset to default", lambda: self.setValue(self.default, emit=True))
        m.exec(e.globalPos())


class Meter(QWidget):
    def __init__(self, vertical=False):
        super().__init__()
        self.vertical = vertical
        self.levels = [0.0, 0.0]
        self.hold = [0.0, 0.0]
        if vertical:
            self.setFixedWidth(26)
        else:
            self.setFixedHeight(9)

    def set_levels(self, l, r):
        self.levels = [db_to_frac(l), db_to_frac(r)]
        for i in range(2):
            self.hold[i] = max(self.levels[i], self.hold[i] - 0.01)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(BG))
        w, h = self.width(), self.height()
        chans = 2
        for i in range(chans):
            if self.vertical:
                bw = (w - 4) / 2
                x = 1 + i * (bw + 2)
                full = QRectF(x, 1, bw, h - 2)
                lvl = self.levels[i]
                bar = QRectF(x, 1 + (h - 2) * (1 - lvl), bw, (h - 2) * lvl)
            else:
                bh = (h - 3) / 2
                y = 1 + i * (bh + 1)
                full = QRectF(1, y, w - 2, bh)
                bar = QRectF(1, y, (w - 2) * self.levels[i], bh)
            p.fillRect(full, QColor(PANEL))
            col = QColor(REC) if self.levels[i] > 0.97 else QColor(WARN) if self.levels[i] > 0.85 else QColor(ACCENT)
            p.fillRect(bar, col)


# --------------------------------------------------------------------------- #
#  Timeline
# --------------------------------------------------------------------------- #


class View:
    """Shared horizontal zoom/scroll state for ruler + lanes."""

    def __init__(self):
        self.pps = 60.0  # pixels per second
        self.x0 = 0.0  # seconds at the left edge
        self.listeners = []

    def changed(self):
        for f in self.listeners:
            f()


HEADER_W = 276
LANE_H = 98


class Lane(QWidget):
    def __init__(self, win, track):
        super().__init__()
        self.win, self.track = win, track
        self.setMinimumHeight(LANE_H)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._cache = None
        self._cache_key = None
        self._drag = None
        self.setMouseTracking(False)

    def invalidate(self):
        self._cache = None
        self.update()

    # ---- painting ---------------------------------------------------------------
    def _render(self):
        w, h = self.width(), self.height()
        pm = QPixmap(w, h)
        pm.fill(QColor(PANEL if self.win.tracks.index(self.track) % 2 == 0 else DEEP_TEAL))
        p = QPainter(pm)
        v, proj = self.win.view, self.win.project
        sr = proj.sr
        beat_s = 60.0 / proj.bpm
        t0, t1 = v.x0, v.x0 + w / v.pps
        # grid
        b = max(0, int(t0 / beat_s) - 1)
        while b * beat_s <= t1:
            x = (b * beat_s - v.x0) * v.pps
            bar = b % proj.beats_per_bar == 0
            if bar or beat_s * v.pps > 14:
                p.setPen(QPen(QColor(EDGE if bar else BG), 1))
                p.drawLine(int(x), 0, int(x), h)
            b += 1
        # clips
        for c in self.track.clips:
            x = (c.start / sr - v.x0) * v.pps
            cw = c.length / sr * v.pps
            if x + cw < 0 or x > w:
                continue
            sel = c is self.win.sel_clip
            r = QRectF(x, 4, max(cw, 2), h - 8)
            p.setPen(QPen(QColor(TEXT if sel else ACCENT), 2 if sel else 1))
            p.setBrush(QColor(91, 192, 190, 60 if not sel else 95))
            p.drawRoundedRect(r, 5, 5)
            mins, maxs = c.peaks(128)
            mid = h / 2
            amp = (h - 22) / 2
            lines = []
            px0, px1 = max(0, int(x)), min(w, int(x + cw))
            spp = sr / v.pps
            for px in range(px0, px1):
                i0 = int(((px - x) * spp) / 128)
                i1 = max(i0 + 1, int(((px + 1 - x) * spp) / 128))
                if i0 >= len(mins):
                    break
                lo, hi = float(mins[i0:i1].min()), float(maxs[i0:i1].max())
                lines.append(QLine(px, int(mid - min(1, hi) * amp), px, int(mid - max(-1, lo) * amp) + 1))
            p.setPen(QPen(QColor(ACCENT), 1))
            p.drawLines(lines)
            p.setPen(QColor(TEXT))
            p.drawText(QRectF(x + 6, 6, max(cw - 8, 0), 14), Qt.AlignLeft | Qt.AlignVCenter, c.name)
        p.end()
        return pm

    def paintEvent(self, _):
        key = (self.width(), self.height(), self.win.view.pps, self.win.view.x0, self.win.project.bpm)
        if self._cache is None or self._cache_key != key:
            self._cache, self._cache_key = self._render(), key
        p = QPainter(self)
        p.drawPixmap(0, 0, self._cache)
        v = self.win.view
        x = (self.win.engine.pos / self.win.project.sr - v.x0) * v.pps
        if 0 <= x <= self.width():
            p.setPen(QPen(QColor(REC if self.win.engine.recording else TEXT), 1))
            p.drawLine(int(x), 0, int(x), self.height())

    # ---- mouse ----------------------------------------------------------------------
    def _sample_at(self, x):
        return int((self.win.view.x0 + x / self.win.view.pps) * self.win.project.sr)

    def _clip_at(self, s):
        for c in reversed(self.track.clips):
            if c.start <= s < c.end:
                return c
        return None

    def mousePressEvent(self, e):
        self.win.select_track(self.track)
        s = self._sample_at(e.position().x())
        c = self._clip_at(s)
        if e.button() == Qt.LeftButton:
            if c:
                self.win.select_clip(c)
                self.win.begin_edit()
                self._drag = [c, s - c.start, False]
            else:
                self.win.select_clip(None)
                self.win.engine.seek(self.win.snap(s))
        self.win.refresh_lanes()

    def mouseMoveEvent(self, e):
        if self._drag:
            c, grab, _ = self._drag
            s = self._sample_at(e.position().x()) - grab
            c.start = max(0, self.win.snap(s))
            self._drag[2] = True
            self.invalidate()

    def mouseReleaseEvent(self, e):
        if self._drag:
            if self._drag[2]:
                self.win.commit_edit()
            else:
                self.win.discard_edit()
            self._drag = None

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.win.zoom(1.25 if e.angleDelta().y() > 0 else 0.8, anchor_px=e.position().x())
        else:
            self.win.hbar.setValue(self.win.hbar.value() - e.angleDelta().y() * 2)


class Ruler(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setFixedHeight(24)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(PANEL))
        v, proj = self.win.view, self.win.project
        beat_s = 60.0 / proj.bpm
        bar_s = beat_s * proj.beats_per_bar
        w = self.width()
        t0, t1 = v.x0, v.x0 + w / v.pps
        step = 1
        while bar_s * step * v.pps < 56:
            step *= 2
        b = max(0, int(t0 / bar_s / step) * step)
        p.setPen(QColor(DIM))
        while b * bar_s <= t1:
            x = int((b * bar_s - v.x0) * v.pps)
            p.drawLine(x, 12, x, 24)
            p.drawText(x + 4, 4, 60, 18, Qt.AlignLeft | Qt.AlignVCenter, str(b + 1))
            b += step
        x = (self.win.engine.pos / proj.sr - v.x0) * v.pps
        p.setPen(QPen(QColor(ACCENT), 2))
        p.drawLine(int(x), 0, int(x), 24)

    def mousePressEvent(self, e):
        self._seek(e)

    def mouseMoveEvent(self, e):
        self._seek(e)

    def _seek(self, e):
        v = self.win.view
        s = int((v.x0 + e.position().x() / v.pps) * self.win.project.sr)
        self.win.engine.seek(self.win.snap(s))
        self.win.refresh_lanes()


class TrackHeader(QFrame):
    def __init__(self, win, track):
        super().__init__()
        self.win, self.track = win, track
        self.setObjectName("header")
        self.setProperty("selected", False)
        self.setFixedSize(HEADER_W, LANE_H)
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 6, 8, 6)
        v.setSpacing(4)
        top = QHBoxLayout()
        self.name = QLineEdit(track.name)
        self.name.editingFinished.connect(self._rename)
        kind = QLabel("GTR" if track.kind == "guitar" else "AUDIO")
        kind.setObjectName("dim")
        top.addWidget(self.name, 1)
        top.addWidget(kind)
        v.addLayout(top)
        mid = QHBoxLayout()
        mid.setSpacing(4)
        self.btn = {}
        for key, txt, tip, objn in (("armed", "R", "Record arm", "arm"), ("monitor", "I", "Input monitoring: hear yourself through the amp sim (use headphones)", "mini"),
                                    ("mute", "M", "Mute", "mute"), ("solo", "S", "Solo", "solo")):
            b = QPushButton(txt)
            b.setObjectName(objn)
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setChecked(bool(getattr(track, key)))
            b.setFixedWidth(28)
            b.toggled.connect(lambda on, k=key: self._flag(k, on))
            self.btn[key] = b
            mid.addWidget(b)
        self.meter = Meter()
        mid.addWidget(self.meter, 1)
        v.addLayout(mid)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(-600, 60)
        self.vol.setValue(int(track.gain_db * 10))
        self.vol.setToolTip("Volume (double-click: 0 dB)")
        self.vol.valueChanged.connect(self._vol)
        self.pan = QSlider(Qt.Horizontal)
        self.pan.setRange(-100, 100)
        self.pan.setValue(int(track.pan * 100))
        self.pan.setToolTip("Pan")
        self.pan.valueChanged.connect(self._pan)
        self.vol_l = QLabel(f"{track.gain_db:+.1f} dB")
        self.vol_l.setObjectName("dim")
        self.vol_l.setFixedWidth(52)
        row.addWidget(self.vol, 3)
        row.addWidget(self.vol_l)
        row.addWidget(self.pan, 2)
        v.addLayout(row)

    def _rename(self):
        self.track.name = self.name.text() or self.track.name
        self.name.clearFocus()
        self.win.dirty()

    def _flag(self, key, on):
        setattr(self.track, key, on)
        if key == "armed" and on:
            self.win.select_track(self.track)
        self.win.dirty()

    def _vol(self, v):
        self.track.gain_db = v / 10.0
        self.vol_l.setText(f"{self.track.gain_db:+.1f} dB")
        self.win.dirty()

    def _pan(self, v):
        self.track.pan = v / 100.0
        self.win.dirty()

    def set_selected(self, on):
        self.setProperty("selected", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, e):
        self.win.select_track(self.track)

    def mouseDoubleClickEvent(self, e):
        if self.childAt(e.position().toPoint()) is None:
            self.vol.setValue(0)


# --------------------------------------------------------------------------- #
#  FX panel
# --------------------------------------------------------------------------- #


class FxPanel(QWidget):
    changed = Signal()

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.track = None
        self.knobs = {}
        self.toggles = {}
        self.combos = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(4)

        top = QHBoxLayout()
        self.title = QLabel("No track selected")
        self.title.setObjectName("groupTitle")
        top.addWidget(self.title)
        top.addStretch(1)
        top.addWidget(QLabel("Preset"))
        self.preset = QComboBox()
        self.preset.setMinimumWidth(180)
        self.preset.activated.connect(self._preset_chosen)
        top.addWidget(self.preset)
        b = QPushButton("Save preset")
        b.clicked.connect(self._save_preset)
        top.addWidget(b)
        outer.addLayout(top)

        area = QScrollArea()
        area.setWidgetResizable(True)
        inner = QWidget()
        row = QHBoxLayout(inner)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        area.setWidget(inner)
        outer.addWidget(area, 1)

        row.addWidget(self._group("INPUT", [("knob", "in_trim"), ("toggle", "gate_on", "Gate"), ("knob", "gate_thresh")]))
        row.addWidget(self._group("DRIVE", [("toggle", "drive_on", "On"), ("knob", "drive_amt"), ("knob", "drive_tone"), ("knob", "drive_level")]))
        row.addWidget(self._group("AMP", [("toggle", "amp_on", "On"), ("combo", "amp_model", ["clean", "crunch", "lead"]),
                                          ("knob", "gain"), ("knob", "bass"), ("knob", "mid"), ("knob", "treble"),
                                          ("knob", "presence"), ("knob", "master")]))
        cab = self._group("CABINET", [("combo", "cab", CAB_CHOICES)])
        self.ir_btn = QPushButton("Load IR (.wav)...")
        self.ir_btn.clicked.connect(self._load_ir)
        self.ir_lbl = QLabel("")
        self.ir_lbl.setObjectName("dim")
        self.ir_lbl.setWordWrap(True)
        cab.layout().addWidget(self.ir_btn)
        cab.layout().addWidget(self.ir_lbl)
        cab.layout().addStretch(1)
        row.addWidget(cab)
        delay = self._group("DELAY", [("toggle", "delay_on", "On"), ("knob", "delay_time"), ("knob", "delay_fb"), ("knob", "delay_mix"), ("knob", "delay_tone")])
        self.sync = QComboBox()
        self.sync.addItems(["Time in ms", "1/4 note", "Dotted 1/8", "1/8 note", "1/2 note"])
        self.sync.setToolTip("Lock the delay time to the project tempo")
        self.sync.activated.connect(lambda _: self.apply_sync())
        delay.layout().addWidget(self.sync)
        row.addWidget(delay)
        row.addWidget(self._group("REVERB", [("toggle", "reverb_on", "On"), ("knob", "rev_size"), ("knob", "rev_damp"), ("knob", "rev_mix")]))
        row.addStretch(1)
        self.setEnabled(False)
        self.refresh_presets()

    def _group(self, title, items):
        f = QFrame()
        f.setObjectName("group")
        v = QVBoxLayout(f)
        v.setContentsMargins(8, 6, 8, 6)
        v.setSpacing(2)
        t = QLabel(title)
        t.setObjectName("groupTitle")
        v.addWidget(t)
        grid = QGridLayout()
        grid.setSpacing(2)
        grid.setRowMinimumHeight(0, 24)
        col = 0
        for it in items:
            kind, key = it[0], it[1]
            if kind == "knob":
                lab, lo, hi, de, fmt = KNOBS[key]
                k = Knob(key, lab, lo, hi, de, fmt)
                k.valueChanged.connect(lambda val, kk=key: self._set(kk, val))
                k.learnRequested.connect(self.win.start_learn)
                k.clearRequested.connect(self.win.clear_binding)
                self.knobs[key] = k
                grid.addWidget(k, 1, col)
                col += 1
            elif kind == "toggle":
                c = QCheckBox(it[2])
                c.toggled.connect(lambda on, kk=key: self._set(kk, on))
                self.toggles[key] = c
                grid.addWidget(c, 0, col, Qt.AlignLeft)
            elif kind == "combo":
                c = QComboBox()
                c.addItems(it[2])
                c.activated.connect(lambda _, kk=key, cc=c: self._set(kk, cc.currentText()))
                self.combos[key] = c
                has_toggle = any(i[0] == "toggle" for i in items)
                grid.addWidget(c, 0, 1 if has_toggle else col, 1, 3)
        v.addLayout(grid)
        v.addStretch(1)
        return f

    # ---- binding --------------------------------------------------------------------
    def bind(self, track):
        self.track = track
        self.preset.setCurrentIndex(0)
        self.setEnabled(track is not None and track.kind == "guitar")
        if track is None:
            self.title.setText("No track selected")
            return
        self.title.setText(f"{track.name.upper()}  -  GUITAR CHAIN" if track.kind == "guitar" else f"{track.name.upper()}  -  (audio track: no amp)")
        for k, w in self.knobs.items():
            w.blockSignals(True)
            w.setValue(track.fx.get(k, KNOBS[k][3]))
            w.blockSignals(False)
        for k, w in self.toggles.items():
            w.blockSignals(True)
            w.setChecked(bool(track.fx.get(k)))
            w.blockSignals(False)
        for k, w in self.combos.items():
            w.setCurrentText(str(track.fx.get(k)))
        self.ir_lbl.setText(os.path.basename(track.ir_path) if track.ir_path else "")

    def _set(self, key, val):
        if self.track is None:
            return
        self.track.fx[key] = val
        self.track.apply_fx()
        if key == "delay_time":
            self.sync.setCurrentIndex(0)
        self.win.dirty()

    def set_from_midi(self, key, norm):
        if self.track is None or self.track.kind != "guitar" or key not in self.knobs:
            return
        k = self.knobs[key]
        k.setValue(k.vmin + norm * (k.vmax - k.vmin), emit=True)

    def apply_sync(self):
        i = self.sync.currentIndex()
        if i == 0 or self.track is None:
            return
        beat_ms = 60000.0 / self.win.project.bpm
        ms = {1: beat_ms, 2: beat_ms * 0.75, 3: beat_ms * 0.5, 4: beat_ms * 2}[i]
        ms = max(60, min(1000, ms))
        self.knobs["delay_time"].setValue(ms, emit=True)
        self.sync.setCurrentIndex(i)

    # ---- presets ----------------------------------------------------------------------
    def refresh_presets(self):
        self.preset.clear()
        self.preset.addItem("- choose -")
        self.preset.addItems(list(PRESETS))
        for n in self.win.settings["user_presets"]:
            self.preset.addItem("* " + n)

    def _preset_chosen(self, i):
        if self.track is None or i == 0:
            return
        name = self.preset.currentText()
        if name.startswith("* "):
            p = dict(dsp.DEFAULT_FX)
            p.update(self.win.settings["user_presets"].get(name[2:], {}))
        else:
            p = preset_params(name)
        self.track.fx.update(p)
        self.track.apply_fx()
        self.bind(self.track)
        self.win.dirty()

    def _save_preset(self):
        if self.track is None:
            return
        name, ok = QInputDialog.getText(self, "Save preset", "Preset name:")
        if ok and name.strip():
            self.win.settings["user_presets"][name.strip()] = {k: v for k, v in self.track.fx.items()}
            save_settings(self.win.settings)
            self.refresh_presets()
            self.preset.setCurrentText("* " + name.strip())

    def _load_ir(self):
        if self.track is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Load cabinet impulse response", self.win.settings.get("last_dir", ""), "Audio (*.wav *.flac *.aif *.aiff)")
        if not path:
            return
        self.track.ir_path = path
        self.track.reload_ir()
        self.track.fx["cab"] = "Custom IR"
        self.track.apply_fx()
        self.bind(self.track)
        self.win.dirty()


# --------------------------------------------------------------------------- #
#  Dialogs
# --------------------------------------------------------------------------- #


class SettingsDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Audio & MIDI settings")
        self.setMinimumWidth(520)
        s = win.settings
        self.devs = eng.list_devices()
        form = QFormLayout(self)
        self.api = QComboBox()
        apis = []
        for d in self.devs:
            if d["hostapi"] not in apis:
                apis.append(d["hostapi"])
        self.api.addItems(apis)
        self.inp, self.out = QComboBox(), QComboBox()
        self.api.currentTextChanged.connect(self._fill)
        form.addRow("Driver type", self.api)
        form.addRow("Input device", self.inp)
        form.addRow("Output device", self.out)
        self.block = QComboBox()
        self.block.addItems(["64", "128", "256", "512", "1024"])
        self.block.setCurrentText(str(s.get("block", 256)))
        form.addRow("Buffer size (samples)", self.block)
        self.excl = QCheckBox("WASAPI exclusive mode (lower latency)")
        self.excl.setChecked(bool(s.get("exclusive")))
        form.addRow("", self.excl)
        self.inmode = QComboBox()
        self.inmode.addItems(["Mix of both channels", "Left channel", "Right channel"])
        self.inmode.setCurrentIndex({"mix": 0, "L": 1, "R": 2}.get(s.get("in_mode", "mix"), 0))
        form.addRow("Guitar input", self.inmode)
        self.extra = QDoubleSpinBox()
        self.extra.setRange(-100, 200)
        self.extra.setSuffix(" ms")
        self.extra.setValue(float(s.get("extra_latency_ms", 0)))
        self.extra.setToolTip("Extra shift for recorded takes if they land slightly late/early")
        form.addRow("Recording offset", self.extra)
        self.midi = QComboBox()
        self.midi.addItem("(none)")
        if mido is not None:
            try:
                self.midi.addItems(mido.get_input_names())
            except Exception:
                pass
        self.midi.setCurrentText(s.get("midi_port") or "(none)")
        form.addRow("MIDI input (MPK Mini)", self.midi)
        note = QLabel("ASIO: pick the Blackstar ASIO driver for the lowest latency. The ASIO buffer size is set in the "
                      "driver's own control panel; for the other driver types use the buffer size above.\n"
                      "To use the Aqua Studio amp, put the Blackstar on a clean voice with its effects off, otherwise the two amps stack.")
        note.setObjectName("dim")
        note.setWordWrap(True)
        form.addRow(note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        # preselect
        cur_in = next((d for d in self.devs if d["index"] == s.get("input")), None)
        if cur_in:
            self.api.setCurrentText(cur_in["hostapi"])
        self._fill(self.api.currentText())
        for combo, idx in ((self.inp, s.get("input")), (self.out, s.get("output"))):
            for i in range(combo.count()):
                if combo.itemData(i) == idx:
                    combo.setCurrentIndex(i)
        self.inp.currentIndexChanged.connect(self._tie_asio)

    def _fill(self, api):
        self.inp.clear()
        self.out.clear()
        for d in self.devs:
            if d["hostapi"] != api:
                continue
            if d["max_in"] > 0:
                self.inp.addItem(d["name"], d["index"])
            if d["max_out"] > 0:
                self.out.addItem(d["name"], d["index"])

    def _tie_asio(self):
        if "ASIO" in self.api.currentText().upper():
            name = self.inp.currentText()
            i = self.out.findText(name)
            if i >= 0:
                self.out.setCurrentIndex(i)

    def values(self):
        return dict(input=self.inp.currentData(), output=self.out.currentData(), block=int(self.block.currentText()),
                    exclusive=self.excl.isChecked(), in_mode={0: "mix", 1: "L", 2: "R"}[self.inmode.currentIndex()],
                    extra_latency_ms=self.extra.value(), midi_port="" if self.midi.currentIndex() == 0 else self.midi.currentText())


class TunerDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Tuner")
        self.setMinimumSize(380, 260)
        self.note, self.cents, self.freq = "-", 0.0, None
        v = QVBoxLayout(self)
        self.hint = QLabel("Mute the amp speaker or use headphones. Play one string at a time.")
        self.hint.setObjectName("dim")
        self.hint.setWordWrap(True)
        v.addWidget(self.hint)
        self.canvas = QWidget()
        self.canvas.setMinimumHeight(180)
        self.canvas.paintEvent = self._paint
        v.addWidget(self.canvas, 1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(70)
        self._miss = 0

    def _tick(self):
        f = detect_pitch(self.win.engine.tuner_snapshot(), self.win.project.sr)
        if f and 60 < f < 1100:
            self.freq = f
            self.note, self.cents, _ = freq_to_note(f)
            self._miss = 0
        else:
            self._miss += 1
            if self._miss > 6:
                self.freq = None
        self.canvas.update()

    def _paint(self, _):
        p = QPainter(self.canvas)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.canvas.width(), self.canvas.height()
        p.fillRect(self.canvas.rect(), QColor(PANEL))
        ok = self.freq is not None and abs(self.cents) < 5
        col = QColor(ACCENT) if ok else QColor(ACCENT) if self.freq else QColor(EDGE)
        f = QFont(self.font())
        f.setPointSize(54)
        f.setBold(True)
        p.setFont(f)
        p.setPen(col)
        p.drawText(QRectF(0, 0, w, h * 0.55), Qt.AlignCenter, self.note if self.freq else "-")
        f.setPointSize(11)
        f.setBold(False)
        p.setFont(f)
        p.setPen(QColor(DIM))
        p.drawText(QRectF(0, h * 0.5, w, 22), Qt.AlignCenter, f"{self.freq:.1f} Hz   {self.cents:+.0f} cents" if self.freq else "play a string")
        y = h * 0.82
        p.setPen(QPen(QColor(EDGE), 2))
        p.drawLine(int(w * 0.1), int(y), int(w * 0.9), int(y))
        for c in range(-50, 51, 10):
            x = w * 0.5 + c / 50 * w * 0.4
            p.drawLine(int(x), int(y - (12 if c == 0 else 6)), int(x), int(y + (12 if c == 0 else 6)))
        if self.freq:
            x = w * 0.5 + max(-50, min(50, self.cents)) / 50 * w * 0.4
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawEllipse(QPointF(x, y), 9, 9)

    def closeEvent(self, e):
        self.timer.stop()
        super().closeEvent(e)


# --------------------------------------------------------------------------- #
#  Main window
# --------------------------------------------------------------------------- #


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = load_settings()
        self.project = eng.Project(int(self.settings.get("sr", 48000)))
        self.engine = eng.Engine(self.project)
        self.view = View()
        self.view.listeners.append(self.refresh_lanes)
        self.sel_track = None
        self.sel_clip = None
        self.undo_stack, self.redo_stack = [], []
        self._pending_snap = None
        self._dirty = False
        self.rows = {}
        self.midi_in = None
        self.midi_q = queue.Queue()
        self.learn_target = None
        self.cc_state = {}
        self.resize(1400, 860)

        self._build_ui()
        self._build_menu()
        t = self.project.add_track("guitar")
        t.armed = True
        self.add_row(t)
        self.select_track(t)
        self.open_audio()
        self.open_midi()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(33)
        self.update_title()
        self.show_home()
        QTimer.singleShot(0, self._apply_native_glass)

    def _apply_native_glass(self):
        """Ask Windows 11 for its native translucent window backdrop when available."""
        if sys.platform != "win32":
            return
        try:
            value = ctypes.c_int(3)  # DWMSBT_TRANSIENTWINDOW (acrylic-style backdrop)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(int(self.winId())), ctypes.c_uint(38),
                ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            pass

    # ---- ui build ---------------------------------------------------------------------
    @property
    def tracks(self):
        return self.project.tracks

    def _build_ui(self):
        self.pages = QStackedWidget()
        self.setCentralWidget(self.pages)
        self.home_page = self._build_home_page()
        self.pages.addWidget(self.home_page)
        central = QWidget()
        central.setObjectName("workspaceRoot")
        self.pages.addWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(8, 8, 8, 4)
        root.setSpacing(6)

        # transport
        bar = QFrame()
        bar.setObjectName("panel")
        h = QHBoxLayout(bar)
        h.setContentsMargins(10, 6, 10, 6)
        h.setSpacing(8)
        brand = QLabel("AQUA STUDIO")
        brand.setObjectName("groupTitle")
        brand.setStyleSheet("font-size:14px; font-weight:700; letter-spacing:1px; padding:0 8px;")
        h.addWidget(brand)
        h.addSpacing(4)
        self.home_button = QPushButton("⌂  Home")
        self.home_button.clicked.connect(self.show_home)
        h.addWidget(self.home_button)
        self.b_rew = QPushButton("⏮")
        self.b_play = QPushButton("▶")
        self.b_stop = QPushButton("■")
        self.b_rec = QPushButton("●")
        for b, tip, key in ((self.b_rew, "Go to start (Home)", "rewind"), (self.b_play, "Play / stop (Space)", "playstop"),
                            (self.b_stop, "Stop", "stop"), (self.b_rec, "Record (R)", "record")):
            b.setObjectName("transport")
            b.setToolTip(tip + "  |  right-click to MIDI learn a pad")
            b.setContextMenuPolicy(Qt.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda pos, bb=b, kk=key: self._action_menu(bb, kk))
            h.addWidget(b)
        self.b_rec.setObjectName("rec")
        self.b_rec.setCheckable(True)
        self.b_rec.setStyleSheet("font-size:16px; min-width:44px; padding:6px 8px; color:%s;" % REC)
        self.b_rew.clicked.connect(self.rewind)
        self.b_play.clicked.connect(self.play_stop)
        self.b_stop.clicked.connect(self.stop)
        self.b_rec.clicked.connect(self.record)
        self.time = QLabel("001.1.00   0:00.000")
        self.time.setObjectName("time")
        self.time.setMinimumWidth(270)
        h.addSpacing(8)
        h.addWidget(self.time)
        h.addSpacing(8)
        h.addWidget(QLabel("BPM"))
        self.bpm = QDoubleSpinBox()
        self.bpm.setRange(30, 300)
        self.bpm.setDecimals(1)
        self.bpm.setValue(self.project.bpm)
        self.bpm.valueChanged.connect(self._bpm)
        h.addWidget(self.bpm)
        self.beats = QSpinBox()
        self.beats.setRange(1, 12)
        self.beats.setValue(self.project.beats_per_bar)
        self.beats.setSuffix(" /4")
        self.beats.valueChanged.connect(self._beats)
        h.addWidget(self.beats)
        self.b_metro = QPushButton("Click")
        self.b_metro.setCheckable(True)
        self.b_metro.setToolTip("Metronome  |  right-click to MIDI learn a pad")
        self.b_metro.toggled.connect(lambda on: setattr(self.engine, "metronome", on))
        self.b_metro.setContextMenuPolicy(Qt.CustomContextMenu)
        self.b_metro.customContextMenuRequested.connect(lambda pos: self._action_menu(self.b_metro, "metronome"))
        h.addWidget(self.b_metro)
        h.addWidget(QLabel("Count-in"))
        self.countin = QSpinBox()
        self.countin.setRange(0, 4)
        self.countin.setValue(1)
        self.countin.setSuffix(" bar")
        self.countin.valueChanged.connect(lambda v: setattr(self.engine, "count_in_bars", v))
        h.addWidget(self.countin)
        self.b_snap = QPushButton("Snap")
        self.b_snap.setCheckable(True)
        self.b_snap.setChecked(True)
        h.addWidget(self.b_snap)
        self.b_follow = QPushButton("Follow")
        self.b_follow.setCheckable(True)
        self.b_follow.setChecked(True)
        h.addWidget(self.b_follow)
        h.addStretch(1)
        b = QPushButton("Tuner")
        b.clicked.connect(self.open_tuner)
        h.addWidget(b)
        b = QPushButton("Audio / MIDI")
        b.clicked.connect(self.open_settings)
        h.addWidget(b)
        h.addWidget(QLabel("IN"))
        self.in_meter = Meter(vertical=True)
        self.in_meter.setFixedHeight(34)
        h.addWidget(self.in_meter)
        h.addWidget(QLabel("OUT"))
        self.out_meter = Meter(vertical=True)
        self.out_meter.setFixedHeight(34)
        h.addWidget(self.out_meter)
        root.addWidget(bar)

        # timeline + fx
        split = QSplitter(Qt.Vertical)
        tl = QWidget()
        tv = QVBoxLayout(tl)
        tv.setContentsMargins(0, 0, 0, 0)
        tv.setSpacing(2)
        rr = QHBoxLayout()
        rr.setContentsMargins(0, 0, 0, 0)
        rr.setSpacing(0)
        corner = QLabel("  TRACKS")
        corner.setObjectName("groupTitle")
        corner.setFixedWidth(HEADER_W + 6)
        rr.addWidget(corner)
        self.ruler = Ruler(self)
        rr.addWidget(self.ruler, 1)
        tv.addLayout(rr)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.rows_host = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_host)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(2)
        self.rows_layout.addStretch(1)
        self.scroll.setWidget(self.rows_host)
        tv.addWidget(self.scroll, 1)
        hb = QHBoxLayout()
        hb.setContentsMargins(HEADER_W + 6, 0, 0, 0)
        self.hbar = QScrollBar(Qt.Horizontal)
        self.hbar.setRange(0, 600000)
        self.hbar.valueChanged.connect(self._hscroll)
        hb.addWidget(self.hbar)
        tv.addLayout(hb)
        split.addWidget(tl)
        self.fx = FxPanel(self)
        fxf = QFrame()
        fxf.setObjectName("panel")
        QVBoxLayout(fxf).addWidget(self.fx)
        fxf.layout().setContentsMargins(0, 0, 0, 0)
        split.addWidget(fxf)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([520, 270])
        root.addWidget(split, 1)
        self.statusBar().showMessage("Ready")

    def _build_home_page(self):
        page = HomeBackdrop()
        page.setObjectName("homeRoot")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(58, 30, 58, 26)
        outer.setSpacing(16)
        mast = QHBoxLayout()
        logo = QLabel("A Q U A   S T U D I O")
        logo.setObjectName("groupTitle")
        logo.setStyleSheet("font-size:12px; font-weight:700; letter-spacing:2px;")
        mast.addWidget(logo)
        mast.addStretch(1)
        version = QLabel("v0.1.3")
        version.setObjectName("dim")
        mast.addWidget(version)
        outer.addLayout(mast)
        hero = QFrame(); hero.setObjectName("glass")
        hv = QHBoxLayout(hero); hv.setContentsMargins(30, 24, 28, 24); hv.setSpacing(20)
        copy = QVBoxLayout(); copy.setSpacing(10)
        eyebrow = QLabel("YOUR STUDIO"); eyebrow.setObjectName("groupTitle")
        copy.addWidget(eyebrow)
        title = QLabel("Start a new session.")
        title.setStyleSheet(f"font-size:30px; font-weight:600; color:{TEXT};")
        copy.addWidget(title)
        sub = QLabel("Record guitar. Arrange takes. Find your sound.")
        sub.setObjectName("dim"); sub.setStyleSheet("font-size:14px;")
        copy.addWidget(sub)
        copy.addSpacing(8)
        actions = QHBoxLayout(); actions.setSpacing(10)
        create = QPushButton("＋   New project")
        create.setStyleSheet(f"QPushButton {{ background:{ACCENT}; color:#10201E; border:0; font-weight:700; padding:10px 16px; }} QPushButton:hover {{ background:#79E4D2; }}")
        create.clicked.connect(self.new_project)
        open_btn = QPushButton("Open project…")
        open_btn.setStyleSheet("padding:10px 16px; background:rgba(235,250,246,18); border:1px solid rgba(230,250,245,55);")
        open_btn.clicked.connect(self.open_project)
        actions.addWidget(create); actions.addWidget(open_btn); actions.addStretch(1)
        copy.addLayout(actions); copy.addStretch(1)
        hv.addLayout(copy, 1)
        hv.addWidget(HomeVinyl(), 0, Qt.AlignRight | Qt.AlignVCenter)
        outer.addWidget(hero, 5)

        lower = QHBoxLayout(); lower.setSpacing(14)
        recent = QFrame(); recent.setObjectName("glass")
        rv = QVBoxLayout(recent); rv.setContentsMargins(22, 18, 22, 18); rv.setSpacing(10)
        rhead = QHBoxLayout()
        recent_title = QLabel("Recent projects"); recent_title.setStyleSheet("font-size:16px; font-weight:600;")
        rhead.addWidget(recent_title); rhead.addStretch(1)
        rv.addLayout(rhead)
        self.recent_layout = QVBoxLayout(); self.recent_layout.setSpacing(5)
        rv.addLayout(self.recent_layout)
        rv.addStretch(1)
        lower.addWidget(recent, 3)

        setup = QFrame(); setup.setObjectName("glass")
        qv = QVBoxLayout(setup); qv.setContentsMargins(22, 18, 22, 18); qv.setSpacing(11)
        qtitle = QLabel("Recording setup"); qtitle.setStyleSheet("font-size:16px; font-weight:600;"); qv.addWidget(qtitle)
        qv.addWidget(QLabel("Blackstar ID:CORE V3  ·  USB audio input"))
        qv.addWidget(QLabel("MPK Mini  ·  MIDI control surface"))
        qv.addStretch(1)
        settings = QPushButton("Configure audio & MIDI")
        settings.setStyleSheet("padding:9px 12px; background:rgba(235,250,246,18); border:1px solid rgba(230,250,245,55);")
        settings.clicked.connect(self.open_settings)
        qv.addWidget(settings)
        lower.addWidget(setup, 2)
        outer.addLayout(lower, 3)
        footer = QLabel("AQUA STUDIO     /     RECORD  ·  ARRANGE  ·  MIX")
        footer.setObjectName("dim")
        outer.addWidget(footer)
        self._refresh_recent_projects()
        return page

    def _refresh_recent_projects(self):
        if not hasattr(self, "recent_layout"):
            return
        while self.recent_layout.count():
            item = self.recent_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        existing = [p for p in self.settings.get("recent_projects", []) if Path(p).exists()]
        self.settings["recent_projects"] = existing[:8]
        if not existing:
            note = QLabel("Your saved projects will appear here.")
            note.setObjectName("dim")
            self.recent_layout.addWidget(note)
        for path in existing:
            row = QHBoxLayout()
            name = Path(path).stem
            button = QPushButton(f"◉   {name}")
            button.setToolTip(path)
            button.setStyleSheet("text-align:left; padding:9px 12px; background:rgba(235,250,246,12); border:1px solid rgba(230,250,245,24);")
            button.clicked.connect(lambda checked=False, p=path: self._open_project_path(p))
            row.addWidget(button, 1)
            open_btn = QPushButton("Open")
            open_btn.setStyleSheet("background:rgba(235,250,246,12); border:1px solid rgba(230,250,245,24);")
            open_btn.clicked.connect(lambda checked=False, p=path: self._open_project_path(p))
            row.addWidget(open_btn)
            self.recent_layout.addLayout(row)

    def _remember_project(self, path):
        if not path:
            return
        recent = [str(path)] + [p for p in self.settings.get("recent_projects", []) if str(p) != str(path)]
        self.settings["recent_projects"] = recent[:8]
        save_settings(self.settings)
        self._refresh_recent_projects()

    def show_home(self):
        self.engine.stop()
        self._refresh_recent_projects()
        self.pages.setCurrentWidget(self.home_page)
        self.statusBar().showMessage("Home  ·  Create a new session or open a recent project")

    def _build_menu(self):
        mb = self.menuBar()

        def act(menu, text, fn, key=None):
            a = QAction(text, self)
            if key:
                a.setShortcut(QKeySequence(key))
            a.triggered.connect(fn)
            menu.addAction(a)
            return a

        m = mb.addMenu("&File")
        act(m, "Home", self.show_home, "Ctrl+H")
        m.addSeparator()
        act(m, "New project", self.new_project, "Ctrl+N")
        act(m, "Open project...", self.open_project, "Ctrl+O")
        act(m, "Save", self.save_project, "Ctrl+S")
        act(m, "Save as...", lambda: self.save_project(True), "Ctrl+Shift+S")
        m.addSeparator()
        act(m, "Import audio...", self.import_audio, "Ctrl+I")
        act(m, "Export mixdown...", self.export_mix, "Ctrl+E")
        m.addSeparator()
        act(m, "Quit", self.close, "Ctrl+Q")
        m = mb.addMenu("&Edit")
        act(m, "Undo", self.undo, "Ctrl+Z")
        act(m, "Redo", self.redo, "Ctrl+Y")
        m.addSeparator()
        act(m, "Split clip at playhead", self.split_clip, "S")
        act(m, "Delete clip", self.delete_clip, "Delete")
        m = mb.addMenu("&Track")
        act(m, "New guitar track", lambda: self.new_track("guitar"), "Ctrl+T")
        act(m, "New audio track", lambda: self.new_track("audio"), "Ctrl+Shift+T")
        act(m, "Delete selected track", self.delete_track)
        m = mb.addMenu("&Transport")
        act(m, "Play / stop", self.play_stop, "Space")
        act(m, "Record", self.record, "R")
        act(m, "Go to start", self.rewind, "Home")
        m = mb.addMenu("&View")
        act(m, "Zoom in", lambda: self.zoom(1.4), "Ctrl+=")
        act(m, "Zoom out", lambda: self.zoom(1 / 1.4), "Ctrl+-")
        m = mb.addMenu("T&ools")
        act(m, "Tuner", self.open_tuner, "Ctrl+U")
        act(m, "Audio / MIDI settings...", self.open_settings, "Ctrl+,")

    # ---- tracks / rows -----------------------------------------------------------------
    def add_row(self, t):
        row = QWidget()
        hl = QHBoxLayout(row)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(6)
        hd = TrackHeader(self, t)
        ln = Lane(self, t)
        hl.addWidget(hd)
        hl.addWidget(ln, 1)
        self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
        self.rows[t.uid] = (row, hd, ln)
        return row

    def refresh_lanes(self):
        for _, hd, ln in self.rows.values():
            ln.update()
        self.ruler.update()

    def invalidate_lanes(self):
        for _, hd, ln in self.rows.values():
            ln.invalidate()

    def select_track(self, t):
        self.sel_track = t
        for uid, (_, hd, _) in self.rows.items():
            hd.set_selected(t is not None and uid == t.uid)
        self.fx.bind(t)

    def select_clip(self, c):
        self.sel_clip = c
        self.invalidate_lanes()

    def new_track(self, kind):
        t = self.project.add_track(kind)
        t.armed = False
        self.add_row(t)
        self.select_track(t)
        self.dirty()

    def delete_track(self):
        t = self.sel_track
        if t is None:
            return
        if QMessageBox.question(self, "Delete track", f"Delete '{t.name}' and its recordings? This can't be undone.") != QMessageBox.Yes:
            return
        self.engine.stop()
        self.project.remove_track(t)
        row, _, _ = self.rows.pop(t.uid)
        row.setParent(None)
        row.deleteLater()
        self.select_track(self.tracks[0] if self.tracks else None)
        self.invalidate_lanes()
        self.dirty()

    # ---- undo (clip arrangement) ---------------------------------------------------------
    def _snapshot(self):
        return {t.uid: [c.copy() for c in t.clips] for t in self.tracks}

    def begin_edit(self):
        self._pending_snap = self._snapshot()

    def commit_edit(self):
        if self._pending_snap is not None:
            self.undo_stack.append(self._pending_snap)
            self.undo_stack = self.undo_stack[-60:]
            self.redo_stack.clear()
            self._pending_snap = None
            self.dirty()

    def discard_edit(self):
        self._pending_snap = None

    def _restore(self, snap):
        for t in self.tracks:
            if t.uid in snap:
                t.clips = [c.copy() for c in snap[t.uid]]
        self.sel_clip = None
        self.invalidate_lanes()
        self.dirty()

    def undo(self):
        if self.undo_stack:
            self.redo_stack.append(self._snapshot())
            self._restore(self.undo_stack.pop())

    def redo(self):
        if self.redo_stack:
            self.undo_stack.append(self._snapshot())
            self._restore(self.redo_stack.pop())

    def split_clip(self):
        pos = self.engine.pos
        for t in ([self.sel_track] if self.sel_clip is None else self.tracks):
            if t is None:
                continue
            for c in list(t.clips):
                if self.sel_clip is not None and c is not self.sel_clip:
                    continue
                parts = c.split(pos)
                if parts:
                    self.begin_edit()
                    t.clips = [x for x in t.clips if x is not c] + list(parts)
                    self.commit_edit()
        self.sel_clip = None
        self.invalidate_lanes()

    def delete_clip(self):
        c = self.sel_clip
        if c is None:
            return
        for t in self.tracks:
            if c in t.clips:
                self.begin_edit()
                t.clips = [x for x in t.clips if x is not c]
                self.commit_edit()
        self.sel_clip = None
        self.invalidate_lanes()

    # ---- transport ----------------------------------------------------------------------------
    def snap(self, s):
        if not self.b_snap.isChecked():
            return s
        step = self.engine.spb / 4.0
        return int(round(s / step) * step)

    def rewind(self):
        self.engine.seek(0)
        self.view.x0 = 0
        self.hbar.setValue(0)
        self.refresh_lanes()

    def play_stop(self):
        if self.engine.playing:
            self.stop()
        else:
            self.play()

    def play(self):
        if not self.engine.start(False):
            self.statusBar().showMessage("No audio device is open - choose one under Audio / MIDI.", 6000)

    def record(self):
        if self.engine.playing and self.engine.recording:
            self.stop()
            return
        if self.engine.playing:
            self.stop()
        if not any(t.armed for t in self.tracks):
            self.statusBar().showMessage("Arm a track first (the R button on a track).", 5000)
        elif not self.engine.start(True):
            self.statusBar().showMessage("No audio device is open - choose one under Audio / MIDI.", 6000)

    def stop(self):
        self.engine.stop()

    def _bpm(self, v):
        self.project.bpm = v
        self.invalidate_lanes()
        self.ruler.update()
        self.dirty()
        if self.fx.sync.currentIndex():
            self.fx.apply_sync()

    def _beats(self, v):
        self.project.beats_per_bar = v
        self.invalidate_lanes()
        self.dirty()

    # ---- view ------------------------------------------------------------------------------------
    def _hscroll(self, v):
        self.view.x0 = v / 1000.0
        self.view.changed()

    def zoom(self, factor, anchor_px=None):
        v = self.view
        lane_w = max(200, self.width() - HEADER_W - 40)
        a = lane_w / 2 if anchor_px is None else anchor_px
        t_anchor = v.x0 + a / v.pps
        v.pps = max(6.0, min(1500.0, v.pps * factor))
        v.x0 = max(0.0, t_anchor - a / v.pps)
        self.hbar.blockSignals(True)
        self.hbar.setValue(int(v.x0 * 1000))
        self.hbar.blockSignals(False)
        v.changed()

    def _follow(self):
        v = self.view
        w = max(200, self.width() - HEADER_W - 40)
        t = self.engine.pos / self.project.sr
        if t > v.x0 + w / v.pps * 0.92 or t < v.x0:
            v.x0 = max(0.0, t - 0.5)
            self.hbar.blockSignals(True)
            self.hbar.setValue(int(v.x0 * 1000))
            self.hbar.blockSignals(False)
            v.changed()

    # ---- periodic ---------------------------------------------------------------------------------
    def tick(self):
        e = self.engine
        for ev in e.poll_events():
            if ev[0] == "take":
                self._add_takes(ev[1], ev[2])
        self.b_rec.setChecked(e.recording)
        self.b_play.setText("⏸" if e.playing and not e.recording else "▶")
        sr = self.project.sr
        proj = self.project
        beat = e.pos / e.spb
        bar, bt = int(beat // proj.beats_per_bar) + 1, int(beat % proj.beats_per_bar) + 1
        tick = int((beat % 1) * 100)
        sec = e.pos / sr
        label = f"{bar:03d}.{bt}.{tick:02d}   {int(sec // 60)}:{sec % 60:06.3f}"
        if e.playing and e.countin > 0:
            label = "COUNT-IN  " + str(int(math.ceil(e.countin / e.spb)))
        self.time.setText(label)
        self.in_meter.set_levels(e.in_peak, e.in_peak)
        self.out_meter.set_levels(*e.master_peak)
        for t in self.tracks:
            row = self.rows.get(t.uid)
            if row:
                row[1].meter.set_levels(*t.peak)
        if e.playing and self.b_follow.isChecked():
            self._follow()
        if e.playing or self._was_playing_changed(e.playing):
            self.refresh_lanes()
        self._midi_poll()
        if e.last_error:
            self.statusBar().showMessage("Audio error: " + e.last_error.strip().splitlines()[-1], 8000)
            print(e.last_error, file=sys.stderr)
            e.last_error = ""
        elif e.running:
            self._status_counter = getattr(self, "_status_counter", 0) + 1
            if self._status_counter % 30 == 0 and not self.learn_target:
                self.statusBar().showMessage(
                    f"{e.sr} Hz  |  round-trip latency ~{e.comp_samples / e.sr * 1000:.1f} ms  |  dropouts: {e.xruns}"
                    + (f"  |  MIDI: {self._last_midi}" if getattr(self, "_last_midi", "") else ""))

    _was = False

    def _was_playing_changed(self, now):
        ch = now != self._was
        self._was = now
        return ch

    def _add_takes(self, start, takes):
        self.begin_edit()
        shift = self.engine.comp_samples
        n_added = 0
        for uid, data in takes.items():
            t = next((x for x in self.tracks if x.uid == uid), None)
            if t is None or len(data) < 64:
                continue
            s = start - shift
            if s < 0:
                data = data[-s:]
                s = 0
            n = sum(1 for _ in t.clips) + 1
            t.clips = t.clips + [eng.Clip(np.ascontiguousarray(data, dtype=np.float32), s, f"Take {n}")]
            n_added += 1
        if n_added:
            self.commit_edit()
            self.statusBar().showMessage(f"Recorded {n_added} take(s), shifted {shift / self.project.sr * 1000:.1f} ms for latency.", 6000)
        else:
            self.discard_edit()
        self.invalidate_lanes()

    # ---- audio / midi setup -----------------------------------------------------------------------------
    def open_audio(self):
        s = self.settings
        e = self.engine
        e.in_mode = s.get("in_mode", "mix")
        e.extra_latency_ms = float(s.get("extra_latency_ms", 0))
        if eng.sd is None:
            self.statusBar().showMessage("Audio drivers unavailable (" + eng.SD_ERROR[:60] + "). You can still edit and export.")
            return
        di, do = s.get("input"), s.get("output")
        if di is None or do is None:
            di, do = eng.guess_devices(eng.list_devices())
            s["input"], s["output"] = di, do
        try:
            e.open_stream(di, do, int(s.get("block", 256)), bool(s.get("exclusive")))
        except Exception as ex:
            self.statusBar().showMessage("Couldn't open the audio device: " + str(ex)[:110], 10000)

    def open_settings(self):
        if eng.sd is None:
            QMessageBox.information(self, "Audio", "Audio drivers (PortAudio) aren't available in this environment.")
            return
        d = SettingsDialog(self)
        if d.exec() == QDialog.Accepted:
            self.settings.update(d.values())
            save_settings(self.settings)
            self.open_audio()
            self.open_midi()

    def open_tuner(self):
        if not hasattr(self, "_tuner") or not self._tuner.isVisible():
            self._tuner = TunerDialog(self)
        self._tuner.show()
        self._tuner.raise_()

    def open_midi(self):
        if self.midi_in is not None:
            try:
                self.midi_in.close()
            except Exception:
                pass
            self.midi_in = None
        port = self.settings.get("midi_port", "")
        if mido is None:
            return
        try:
            names = mido.get_input_names()
        except Exception:
            return
        if not port:  # auto-pick an MPK if present
            port = next((n for n in names if "mpk" in n.lower() or "akai" in n.lower()), "")
            if port:
                self.settings["midi_port"] = port
        if port and port in names:
            try:
                self.midi_in = mido.open_input(port, callback=self.midi_q.put)
            except Exception as ex:
                self.statusBar().showMessage("Couldn't open MIDI input: " + str(ex)[:100], 8000)

    # ---- MIDI mapping --------------------------------------------------------------------------------------
    def start_learn(self, target):
        self.learn_target = target
        self.statusBar().showMessage(f"MIDI learn: move a knob / hit a pad on your controller for '{target.split(':')[1]}'...")
        for k in self.fx.knobs.values():
            k.learning = (f"fx:{k.key}" == target)
            k.update()

    def clear_binding(self, target):
        b = self.settings["midi"]
        for k in [k for k, v in b.items() if v == target]:
            del b[k]
        save_settings(self.settings)
        self._mark_bound()

    def _action_menu(self, btn, action):
        m = QMenu(self)
        m.addAction("MIDI learn (hit a pad)", lambda: self.start_learn(f"act:{action}"))
        m.addAction("Clear MIDI mapping", lambda: self.clear_binding(f"act:{action}"))
        m.exec(btn.mapToGlobal(btn.rect().bottomLeft()))

    def _mark_bound(self):
        bound = set(self.settings["midi"].values())
        for k in self.fx.knobs.values():
            k.bound = f"fx:{k.key}" in bound
            k.learning = False
            k.update()

    def _midi_poll(self):
        self._mark_bound_once()
        while True:
            try:
                msg = self.midi_q.get_nowait()
            except queue.Empty:
                break
            if msg.type == "control_change":
                key, val = f"cc:{msg.control}", msg.value
            elif msg.type == "note_on" and msg.velocity > 0:
                key, val = f"note:{msg.note}", msg.velocity
            else:
                continue
            self._last_midi = key.replace(":", " ")
            if self.learn_target:
                b = self.settings["midi"]
                for k in [k for k, v in b.items() if v == self.learn_target or k == key]:
                    del b[k]
                b[key] = self.learn_target
                self.statusBar().showMessage(f"Mapped {key.replace(':', ' ')} to {self.learn_target.split(':')[1]}", 5000)
                self.learn_target = None
                save_settings(self.settings)
                self._mark_bound()
                continue
            target = self.settings["midi"].get(key)
            if not target:
                continue
            kind, name = target.split(":", 1)
            if kind == "fx":
                self.fx.set_from_midi(name, val / 127.0)
            elif kind == "act":
                prev = self.cc_state.get(key, 0)
                self.cc_state[key] = val
                if key.startswith("cc:") and not (val >= 64 > prev):
                    continue
                self.do_action(name)

    def _mark_bound_once(self):
        if not getattr(self, "_marked", False):
            self._marked = True
            self._mark_bound()

    def do_action(self, name):
        {"playstop": self.play_stop, "play": self.play, "stop": self.stop, "record": self.record,
         "rewind": self.rewind, "undo": self.undo, "metronome": self.b_metro.toggle}.get(name, lambda: None)()

    # ---- files ------------------------------------------------------------------------------------------------
    def dirty(self, on=True):
        self._dirty = on
        self.update_title()

    def update_title(self):
        self.setWindowTitle(f"{self.project.name}{' *' if self._dirty else ''} - {APP_NAME}")

    def _confirm_discard(self):
        if not self._dirty:
            return True
        r = QMessageBox.question(self, APP_NAME, "Save changes to this project first?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Cancel:
            return False
        if r == QMessageBox.Save:
            return self.save_project()
        return True

    def _reset_rows(self):
        for row, _, _ in self.rows.values():
            row.setParent(None)
            row.deleteLater()
        self.rows.clear()
        for t in self.tracks:
            self.add_row(t)
        self.select_track(self.tracks[0] if self.tracks else None)
        self.sel_clip = None
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.bpm.blockSignals(True)
        self.bpm.setValue(self.project.bpm)
        self.bpm.blockSignals(False)
        self.beats.blockSignals(True)
        self.beats.setValue(self.project.beats_per_bar)
        self.beats.blockSignals(False)
        self.invalidate_lanes()

    def _swap_project(self, p):
        self.engine.stop()
        self.project = p
        self.engine.set_project(p)
        if self.engine.running and getattr(self.engine.stream, "samplerate", p.sr) != p.sr and eng.sd is not None:
            self.open_audio()
        self._reset_rows()
        self.rewind()
        self.dirty(False)
        self.pages.setCurrentIndex(1)
        if p.path:
            self._remember_project(p.path)

    def new_project(self):
        if not self._confirm_discard():
            return
        p = eng.Project(int(self.settings.get("sr", 48000)))
        t = p.add_track("guitar")
        t.armed = True
        self._swap_project(p)

    def open_project(self):
        d = QFileDialog.getExistingDirectory(self, "Open project folder", self.settings.get("last_dir", ""))
        if not d:
            return
        self._open_project_path(d)

    def _open_project_path(self, d):
        if not self._confirm_discard():
            return
        try:
            p = eng.Project.load(d)
        except Exception as ex:
            QMessageBox.warning(self, APP_NAME, f"Couldn't open that project:\n{ex}")
            return
        self.settings["last_dir"] = str(Path(d).parent)
        self._swap_project(p)

    def save_project(self, as_new=False):
        p = self.project
        if as_new or p.path is None:
            start = str(Path(self.settings.get("last_dir") or Path.home() / "Documents") / f"{p.name}.aqstudio")
            path, _ = QFileDialog.getSaveFileName(self, "Save project", start, "Aqua Studio project (*.aqstudio)")
            if not path:
                return False
            if not path.endswith(".aqstudio"):
                path += ".aqstudio"
            p.name = Path(path).stem
            folder = path
            self.settings["last_dir"] = str(Path(path).parent)
        else:
            folder = p.path
        try:
            p.save(folder)
        except Exception as ex:
            QMessageBox.warning(self, APP_NAME, f"Couldn't save:\n{ex}")
            return False
        save_settings(self.settings)
        self._remember_project(folder)
        self.dirty(False)
        self.statusBar().showMessage(f"Saved to {folder}", 4000)
        return True

    def import_audio(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Import audio", self.settings.get("last_dir", ""), "Audio (*.wav *.flac *.ogg *.aif *.aiff)")
        for path in paths:
            try:
                data = eng.read_audio_file(path, self.project.sr)
            except Exception as ex:
                QMessageBox.warning(self, APP_NAME, f"Couldn't read {path}:\n{ex}")
                continue
            t = self.sel_track if (self.sel_track and self.sel_track.kind == "audio") else None
            if t is None:
                t = self.project.add_track("audio", Path(path).stem[:24])
                t.armed = False
                self.add_row(t)
                self.select_track(t)
            self.begin_edit()
            t.clips = t.clips + [eng.Clip(data, self.engine.pos, Path(path).stem)]
            self.commit_edit()
        self.invalidate_lanes()

    def export_mix(self):
        if self.project.end_sample() == 0:
            QMessageBox.information(self, APP_NAME, "Nothing to export yet - record something first.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export mixdown", str(Path(self.settings.get("last_dir") or Path.home()) / f"{self.project.name}.wav"),
                                              "WAV 24-bit (*.wav);;FLAC (*.flac)")
        if not path:
            return
        norm = QMessageBox.question(self, "Export", "Normalize the peak to -1 dBFS?") == QMessageBox.Yes
        self.engine.stop()
        dlg = QProgressDialog("Rendering mixdown...", "Cancel", 0, 1000, self)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)

        def prog(f):
            dlg.setValue(int(f * 1000))
            QApplication.processEvents()
            return not dlg.wasCanceled()

        audio = eng.render_mix(self.project, progress=prog)
        dlg.close()
        if audio is None:
            return
        eng.write_mix(path, audio, self.project.sr, norm)
        self.statusBar().showMessage(f"Exported {path}", 6000)

    def closeEvent(self, e):
        if not self._confirm_discard():
            e.ignore()
            return
        self.engine.stop()
        self.timer.stop()
        self.engine.close_stream()
        if self.midi_in is not None:
            try:
                self.midi_in.close()
            except Exception:
                pass
        self.settings["sr"] = self.project.sr
        save_settings(self.settings)
        e.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(vinyl_icon())
    app.setStyleSheet(STYLE)
    splash = VinylSplash()
    app.processEvents()
    w = MainWindow()
    w.setWindowIcon(vinyl_icon())
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
