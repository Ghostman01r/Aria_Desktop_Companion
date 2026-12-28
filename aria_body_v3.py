"""
aria — Free-roaming Windows Desktop Flame Companion
Body + Tray-Only Menu + Dark Control Panel + Live Windows Reflexes + 15-Move Dance Engine

Flame geometry, morphing eyes, mood tinting, and spring physics ported from
"Mac Island & Dock" by caliberda (https://github.com/cesarkali), GPL-3.0.
"""

import ctypes
import ctypes.wintypes
import json
import math
import os
import random
import signal
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QTransform,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSlider,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from aria_dance import DanceEngine
from aria_sensors import ariaSensorWorker, SystemSnapshot
from aria_wellness import StretchWaterGuard, pick_stretch_quip
from aria_screenshot import FlashEffect, ScreenshotWatcher, pick_screenshot_quip
from aria_life import LifeEngine, NetWatcher, OFFLINE_QUIPS, ONLINE_QUIPS       # <-- NEW
from aria_interact import (
    InteractEngine,
    pick_chomp_quip,
    pick_dizzy_quip,
    send_files_to_recycle_bin,
)

SETTINGS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aria_settings.json")


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def ease_smooth(t: float) -> float:
    t = clamp(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def ease_in_out_cubic(t: float) -> float:
    t = clamp(t, 0.0, 1.0)
    if t < 0.5:
        return 4.0 * t * t * t
    u = -2.0 * t + 2.0
    return 1.0 - (u * u * u) / 2.0


def rgb_mix(a: Tuple[float, float, float], b: Tuple[float, float, float], t: float):
    t = clamp(t, 0.0, 1.0)
    return (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    )


def rgb_gray(a: Tuple[float, float, float], t: float):
    g = a[0] * 0.3 + a[1] * 0.59 + a[2] * 0.11
    return rgb_mix(a, (g, g, g), t)


def qcolor(rgb: Tuple[float, float, float], alpha: float = 1.0) -> QColor:
    return QColor.fromRgbF(
        clamp(rgb[0], 0.0, 1.0),
        clamp(rgb[1], 0.0, 1.0),
        clamp(rgb[2], 0.0, 1.0),
        clamp(alpha, 0.0, 1.0),
    )


def get_windows_idle_seconds() -> float:
    if sys.platform != "win32":
        return 0.0

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.wintypes.UINT),
            ("dwTime", ctypes.wintypes.DWORD),
        ]

    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
        return 0.0
    tick = ctypes.windll.kernel32.GetTickCount()
    elapsed_ms = (tick - lii.dwTime) & 0xFFFFFFFF
    return elapsed_ms / 1000.0


def get_window_title(hwnd: int) -> str:
    if sys.platform != "win32" or not hwnd:
        return ""
    length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


# ---------------------------------------------------------------------------
# Look & Mood Parameters
# ---------------------------------------------------------------------------

@dataclass
class LookParams:
    glow: float = 0.85
    size: float = 1.0
    y: float = 0.0
    open: float = 1.0
    slant: float = 0.0
    happy: float = 0.0
    sat: float = 0.0
    cool: float = 0.0
    warm: float = 0.0
    lid: float = 0.0
    red: float = 0.0
    squeeze: float = 0.0
    wide: float = 0.0

    def copy(self) -> "LookParams":
        return LookParams(**self.__dict__)

    def blend_towards(self, target: "LookParams", rate: float) -> None:
        for k in self.__dict__:
            cur = getattr(self, k)
            tgt = getattr(target, k)
            setattr(self, k, cur + (tgt - cur) * rate)


MOOD_LOOKS: Dict[str, LookParams] = {
    "idle": LookParams(glow=0.88),
    "focus": LookParams(glow=0.82, size=0.96, open=0.75, slant=0.10, cool=0.88, lid=0.25),
    "music": LookParams(glow=0.95),
    "cpu": LookParams(glow=1.05, open=0.78, slant=0.16, warm=0.55, lid=0.28),
    "tired": LookParams(glow=0.45, size=0.92, y=0.04, open=0.60, sat=0.35, lid=0.50),
    "sleep": LookParams(glow=0.34, size=0.90, y=0.05, open=1.0, sat=0.20, cool=0.15, lid=1.0),
    "lonely": LookParams(glow=0.58, size=0.92, y=0.08, open=0.90, slant=-0.50, cool=0.55, lid=0.18),
    "bored": LookParams(glow=0.70, size=0.96, y=0.03, open=0.80, sat=0.15, lid=0.42),
}

EMOTION_LIFE: Dict[str, float] = {
    "smile": 1.6,
    "giggle": 1.3,
    "proud": 2.0,
    "angry": 2.6,
    "frustrated": 2.2,
    "startled": 1.0,
    "sad": 2.4,
    "yawn": 1.7,
    "curious": 2.0,
    "bliss": 2.5,
    "hydrate": 6.0,
}


def apply_emotion_look(look: LookParams, emotion: str) -> None:
    if emotion in ("smile", "giggle"):
        look.happy = 1.0
    elif emotion == "proud":
        look.happy = 1.0
        look.glow = 1.25
        look.size = 1.06
    elif emotion == "angry":
        look.slant = 0.9
        look.lid = 0.32
        look.open = 1.0
        look.red = 0.65
        look.glow = 1.05
    elif emotion == "frustrated":
        look.squeeze = 1.0
        look.open = 0.45
        look.slant = 0.25
        look.sat = 0.15
    elif emotion == "startled":
        look.wide = 1.0
        look.open = 1.2
        look.lid = 0.0
        look.glow = 1.15
    elif emotion == "sad":
        look.slant = -0.55
        look.lid = 0.22
        look.open = 0.85
        look.cool = 0.45
    elif emotion == "yawn":
        look.open = 0.14
        look.lid = 0.4
    elif emotion == "curious":
        look.wide = 0.45
        look.open = 1.08
        look.slant = -0.1
    elif emotion == "bliss":
        look.happy = 1.0
        look.glow = 1.15
        look.red = 0.15
    elif emotion == "hydrate":  
        look.happy = 1.0        
        look.cool = 0.0         # <-- NEW (clears cyan Focus tint temporarily)
        look.warm = 0.30        # <-- NEW (cozy warm orange)
        look.glow = 1.15        # <-- NEW
        look.size = 1.06        # <-- NEW


# ---------------------------------------------------------------------------
# Particles & Animation State
# ---------------------------------------------------------------------------

@dataclass
class Spark:
    at: float
    life: float
    angle: float
    speed: float


@dataclass
class Heart:
    at: float
    life: float
    x: float


@dataclass
class Puff:
    at: float
    life: float
    x: float
    steam: bool


class ariaAnim:
    def __init__(self) -> None:
        self.look = MOOD_LOOKS["idle"].copy()
        self.mood = "idle"
        self.emotion: Optional[str] = None
        self.emotion_at = 0.0
        self.emotion_life = 0.0

        self.look_x = self.look_y = 0.0
        self.eye_x = self.eye_y = 0.0
        self.eye_vx = self.eye_vy = 0.0
        self.body_x = self.body_y = 0.0
        self.body_vx = self.body_vy = 0.0

        now = time.perf_counter()
        self.blink_at = now + random.uniform(2.0, 5.5)
        self.blink_start = -1.0
        self.blink_twice = False
        self.blink = 1.0

        self.gust_at = now + random.uniform(0.8, 2.2)
        self.gust_start = -10.0
        self.gust_len = 0.0
        self.flare = 0.25
        self.fphase = 0.0

        self.stroke = 0.0
        self.love_at = -10.0
        self.puff_at = 0.0
        self.sparks: List[Spark] = []
        self.hearts: List[Heart] = []
        self.puffs: List[Puff] = []
        self.move_lean = 0.0

    @staticmethod
    def _spring(val: float, vel: float, target: float, k: float, d: float, dt: float):
        steps = max(1, min(30, int(math.ceil(dt * 120.0))))
        h = dt / steps
        for _ in range(steps):
            vel += (k * (target - val) - d * vel) * h
            val += vel * h
        return val, vel

    def emote(self, emotion: str, life: float = 0.0) -> None:
        now = time.perf_counter()
        self.emotion = emotion
        self.emotion_at = now
        self.emotion_life = life if life > 0 else EMOTION_LIFE.get(emotion, 1.8)
        self.puff_at = now
        if emotion in ("proud", "giggle"):
            self.burst(now, 7, 0.9, 1.0)
        elif emotion == "bliss":
            self.love_at = now
            for i in range(4):
                self.hearts.append(Heart(now + i * 0.16, 1.4, random.uniform(-0.7, 0.7)))

    def burst(self, now: float, count: int, life: float, spread: float) -> None:
        for i in range(count):
            ang = i * 2.0 * math.pi / count + random.uniform(0.0, 0.4)
            spd = random.uniform(1.2, 2.0) * spread
            self.sparks.append(Spark(now, life * random.uniform(0.8, 1.2), ang, spd))

    def pet(self, dt: float) -> None:
        self.stroke = min(1.2, self.stroke + clamp(dt, 0.0, 0.25) * 2.2)

    def emotion_active(self, now: float) -> bool:
        return self.emotion is not None and (now - self.emotion_at) < self.emotion_life

    def step(self, now: float, dt: float, look_x: float, look_y: float) -> None:
        dt = clamp(dt, 0.0, 0.1)
        feeling = self.emotion_active(now)
        if not feeling:
            self.emotion = None

        target = MOOD_LOOKS.get(self.mood, MOOD_LOOKS["idle"]).copy()
        if feeling and self.emotion:
            apply_emotion_look(target, self.emotion)

        rate = 1.0 - math.exp(-dt * (11.0 if feeling else 7.0))
        self.look.blend_towards(target, rate)

        if self.mood == "sleep":
            look_x, look_y = 0.0, 0.2
        elif self.mood == "focus":
            look_x *= 0.35
            look_y = 0.25
        elif self.mood == "lonely":
            look_x *= 0.4
            look_y = 0.55

        self.look_x, self.look_y = look_x, look_y
        self.eye_x, self.eye_vx = self._spring(self.eye_x, self.eye_vx, look_x, 95.0, 13.0, dt)
        self.eye_y, self.eye_vy = self._spring(self.eye_y, self.eye_vy, look_y, 95.0, 13.0, dt)
        self.body_x, self.body_vx = self._spring(self.body_x, self.body_vx, look_x, 26.0, 8.5, dt)
        self.body_y, self.body_vy = self._spring(self.body_y, self.body_vy, look_y, 26.0, 8.5, dt)

        if self.blink_start < 0 and now >= self.blink_at and self.mood != "sleep":
            self.blink_start = now
        self.blink = 1.0
        if self.blink_start >= 0:
            since = now - self.blink_start
            if since < 0.07:
                self.blink = 1.0 - ease_smooth(since / 0.07)
            elif since < 0.10:
                self.blink = 0.0
            elif since < 0.23:
                self.blink = ease_smooth((since - 0.10) / 0.13)
            else:
                self.blink_start = -1.0
                if not self.blink_twice and random.random() < 0.18:
                    self.blink_twice = True
                    self.blink_at = now + 0.12
                else:
                    self.blink_twice = False
                    self.blink_at = now + random.uniform(2.2, 6.0)

        sleepy = self.mood == "sleep"
        if now >= self.gust_at and (now - self.gust_start) >= self.gust_len:
            self.gust_start = now
            self.gust_len = random.uniform(1.6, 2.4) if sleepy else random.uniform(0.7, 1.3)
            self.gust_at = now + self.gust_len + (
                random.uniform(5.0, 9.0) if sleepy else random.uniform(2.0, 4.5)
            )
        gust = 0.0
        if self.gust_len > 0 and (now - self.gust_start) < self.gust_len:
            k = math.sin(math.pi * (now - self.gust_start) / self.gust_len)
            gust = k * k * (0.45 if sleepy else 1.0)

        lively = (
            feeling
            or self.stroke > 0.05
            or abs(self.move_lean) > 0.05
            or self.mood in ("music", "cpu")
        )
        wanted = max(0.32 if not sleepy else 0.15, gust, 1.0 if lively else 0.0)
        self.flare += (wanted - self.flare) * (1.0 - math.exp(-dt * (10.0 if wanted > self.flare else 7.0)))

        speed = (
            0.45 if sleepy
            else 1.5 if self.mood == "cpu"
            else 1.2 if self.mood == "music"
            else 0.75 if self.mood in ("tired", "bored")
            else 1.0
        )
        if feeling and self.emotion == "angry":
            speed = 1.85
        elif feeling and self.emotion == "startled":
            speed = 1.45
        self.fphase += dt * speed

        if feeling and self.emotion in ("angry", "frustrated") and now >= self.puff_at:
            angry = self.emotion == "angry"
            self.puffs.append(Puff(now, 0.8 if angry else 1.0, random.uniform(-0.4, 0.4), angry))
            self.puff_at = now + (0.42 if angry else 0.55)

        if self.stroke > 0.4 and random.random() < dt * 2.6:
            self.hearts.append(Heart(now, 1.3, random.uniform(-0.7, 0.7)))

        self.sparks = [s for s in self.sparks if now - s.at < s.life]
        self.hearts = [h for h in self.hearts if now - h.at < h.life]
        self.puffs = [p for p in self.puffs if now - p.at < p.life]
        self.stroke = max(0.0, self.stroke - dt * 0.85)


# ---------------------------------------------------------------------------
# Flame & Eye Geometry
# ---------------------------------------------------------------------------

FLAME_CY = 0.30
FLAME_RX = 0.86
FLAME_HT = 1.80
FLAME_HB = 0.95
FLAME_EYE_X = 0.31
FLAME_EYE_Y = 0.42

FLAME_OUT_COLORS = [
    (1.0, 0.86, 0.39),
    (1.0, 0.70, 0.26),
    (0.985, 0.50, 0.27),
    (0.925, 0.365, 0.29),
]
FLAME_IN_COLORS = [
    (1.0, 0.975, 0.86),
    (1.0, 0.90, 0.50),
    (1.0, 0.79, 0.33),
]
FLAME_HALO_COLOR = (1.0, 0.60, 0.24)


def flame_tint(rgb: Tuple[float, float, float], a: LookParams, love: float, edge: float):
    k = rgb
    k = rgb_mix(k, (0.32, 0.74, 1.0), min(0.92, a.cool * (0.55 + 0.9 * edge)))
    k = rgb_mix(k, (1.0, 0.58, 0.18), a.warm * 0.3 * edge)
    k = rgb_gray(k, a.sat * 0.92)
    k = rgb_mix(k, (1.0, 0.27, 0.20), min(0.95, clamp(a.red, 0.0, 1.0) * 1.5) * (0.3 + 0.7 * edge))
    if love > 0.0:
        k = rgb_mix(k, (1.0, 0.494, 0.714), love * (0.25 + 0.55 * edge))
    return k


def build_tongue_points(
    cx: float, cy: float, rx: float, ht: float, hb: float,
    m: float, lean: float, waist: float, rot: float, n: int = 40
) -> List[QPointF]:
    widest = 0.01
    for i in range(1, 64):
        t = math.pi * i / 64.0
        widest = max(widest, math.sin(t) * (math.sin(t * 0.5) ** m))

    cr, sr = math.cos(rot), math.sin(rot)
    pts: List[QPointF] = []
    for i in range(n):
        t = 2.0 * math.pi * i / n
        half = abs(math.sin(t * 0.5))
        x = math.sin(t) * (half ** m) / widest * rx
        c = math.cos(t)
        tall = hb + (ht - hb) * ease_smooth((c + 0.3) / 0.9)
        y = -c * tall
        up = clamp(-y / ht, 0.0, 1.0)
        x *= 1.0 - waist * math.sin(math.pi * min(1.0, up * 1.1))
        x += lean * up * up
        pts.append(QPointF(cx + x * cr - y * sr, cy + x * sr + y * cr))
    return pts


def build_flame_path(figures: List[List[QPointF]]) -> QPainterPath:
    path = QPainterPath()
    path.setFillRule(Qt.WindingFill)
    for pts in figures:
        n = len(pts)
        start = QPointF((pts[-1].x() + pts[0].x()) * 0.5, (pts[-1].y() + pts[0].y()) * 0.5)
        path.moveTo(start)
        for i in range(n):
            nxt = pts[(i + 1) % n]
            mid = QPointF((pts[i].x() + nxt.x()) * 0.5, (pts[i].y() + nxt.y()) * 0.5)
            path.quadTo(pts[i], mid)
        path.closeSubpath()
    return path


def build_eye_path(
    side: float, ew: float, eh: float, a: LookParams, happy: float, blink: float
) -> Tuple[QPainterPath, float, float, float]:
    n = 19
    wide_a = ew * 0.5 * (1.0 + a.wide * 0.25)
    wide_b = max(0.01, eh * 0.5 * clamp(a.open, 0.0, 1.35) * blink * (1.0 + a.wide * 0.18))
    thin = ew * 0.30
    top: List[QPointF] = []
    bottom: List[QPointF] = []

    for i in range(n):
        u = -1.0 + 2.0 * i / (n - 1)
        x = u * wide_a
        e = math.sqrt(max(0.0, 1.0 - u * u))
        y_top = -wide_b * e
        y_bot = wide_b * e
        lid_y = -wide_b + a.lid * 2.0 * wide_b + a.slant * wide_b * (-side * u) * 1.1
        low_y = wide_b - happy * 2.4 * wide_b * (1.0 - u * u * 0.78)
        t0 = max(y_top, lid_y)
        b0 = min(y_bot, low_y)
        if a.squeeze > 0.01:
            v = a.squeeze * wide_b * 0.7 * (1.0 - abs(u))
            t0 += v
            b0 += v
        thick = thin * math.sqrt(e) + 0.3
        if b0 - t0 < thick:
            if happy >= a.lid:
                mid = y_top + thick * 0.5
            elif a.lid > 0.5:
                mid = y_bot - thick * 0.5
            else:
                mid = (t0 + b0) * 0.5
            t0 = mid - thick * 0.5
            b0 = mid + thick * 0.5
        top.append(QPointF(x, t0))
        bottom.append(QPointF(x, b0))

    path = QPainterPath()
    path.moveTo(top[0])
    for pt in top[1:]:
        path.lineTo(pt)
    for pt in reversed(bottom):
        path.lineTo(pt)
    path.closeSubpath()

    mid_i = n // 2
    eye_top = top[mid_i].y()
    eye_open = bottom[mid_i].y() - eye_top
    eye_half = abs(top[0].x())
    return path, eye_top, eye_open, eye_half


def build_heart_path() -> QPainterPath:
    p = QPainterPath()
    p.moveTo(0.0, 0.35)
    p.cubicTo(-0.55, 0.0, -0.30, -0.45, 0.0, -0.15)
    p.cubicTo(0.30, -0.45, 0.55, 0.0, 0.0, 0.35)
    p.closeSubpath()
    return p


def create_flame_tray_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.translate(32.0, 38.0)
    p.scale(19.0, 19.0)

    outer = build_flame_path([
        build_tongue_points(0.0, FLAME_CY, FLAME_RX, FLAME_HT, FLAME_HB, 1.25, 0.05, 0.24, 0.0),
        build_tongue_points(0.40, FLAME_CY + 0.02, 0.33, 0.80, 0.33, 1.3, -0.14, 0.10, 0.50),
        build_tongue_points(-0.42, FLAME_CY - 0.04, 0.35, 0.94, 0.35, 1.3, 0.14, 0.10, -0.44),
    ])
    grad = QRadialGradient(0.0, 0.1, 1.5)
    grad.setColorAt(0.0, QColor(255, 245, 180))
    grad.setColorAt(0.45, QColor(255, 165, 60))
    grad.setColorAt(1.0, QColor(235, 85, 65))
    p.setBrush(grad)
    p.drawPath(outer)

    p.setBrush(QColor(25, 18, 16))
    p.drawEllipse(QPointF(-0.30, 0.42), 0.11, 0.22)
    p.drawEllipse(QPointF(0.30, 0.42), 0.11, 0.22)
    p.end()
    return QIcon(pix)


# ---------------------------------------------------------------------------
# Dark Settings & Status Panel
# ---------------------------------------------------------------------------

class ariaControlPanel(QWidget):
    def __init__(self, aria: "ariaCompanion") -> None:
        super().__init__()
        self.aria = aria
        self.setWindowTitle("aria — Control Panel")
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)
        self.setFixedWidth(385)
        self.setStyleSheet("""
            QWidget {
                background-color: #0e0e12;
                color: #f4f4f5;
                font-family: 'Segoe UI';
                font-size: 13px;
            }
            QLabel#title {
                font-size: 20px;
                font-weight: 700;
                color: #ffffff;
            }
            QLabel#subtitle {
                font-size: 12px;
                color: #a1a1aa;
            }
            QLabel#section {
                font-size: 11px;
                font-weight: 700;
                color: #71717a;
                letter-spacing: 0.6px;
            }
            QFrame#card {
                background-color: #16161c;
                border: 1px solid #27272f;
                border-radius: 12px;
            }
            QPushButton {
                background-color: #1c1c24;
                color: #f4f4f5;
                border: 1px solid #2e2e38;
                border-radius: 9px;
                padding: 8px 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #262632;
                border-color: #4b4b5c;
            }
            QPushButton#primary {
                background-color: #f97316;
                color: #0e0e12;
                border: none;
            }
            QPushButton#primary:hover {
                background-color: #fb923c;
            }
            QComboBox {
                background-color: #1c1c24;
                border: 1px solid #2e2e38;
                border-radius: 8px;
                padding: 6px 10px;
                color: #f4f4f5;
            }
            QComboBox::drop-down {
                border: none;
                width: 24px;
            }
            QComboBox QAbstractItemView {
                background-color: #18181f;
                color: #f4f4f5;
                selection-background-color: #2e2e3d;
                border: 1px solid #3f3f4e;
            }
            QSlider::groove:horizontal {
                height: 6px;
                background: #272730;
                border-radius: 3px;
            }
            QSlider::handle:horizontal {
                background: #fb923c;
                width: 14px;
                height: 14px;
                margin: -4px 0;
                border-radius: 7px;
            }
            QCheckBox {
                spacing: 8px;
                color: #e4e4e7;
            }
        """)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        header_row = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("aria")
        title.setObjectName("title")
        self.status_label = QLabel("Idle · Ready on your desktop")
        self.status_label.setObjectName("subtitle")
        title_box.addWidget(title)
        title_box.addWidget(self.status_label)
        header_row.addLayout(title_box)
        header_row.addStretch()

        test_btn = QPushButton("Say Hi")
        test_btn.setObjectName("primary")
        test_btn.clicked.connect(self._test_speech)
        header_row.addWidget(test_btn)
        root.addLayout(header_row)

        log_card = QFrame()
        log_card.setObjectName("card")
        log_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(12, 10, 12, 10)
        log_layout.setSpacing(4)
        log_hdr = QLabel("RECENT ACTIVITY")
        log_hdr.setObjectName("section")
        log_layout.addWidget(log_hdr)

        self.log_labels: List[QLabel] = []
        for _ in range(4):
            lbl = QLabel("—")
            lbl.setStyleSheet("color: #a1a1aa; font-size: 12px;")
            log_layout.addWidget(lbl)
            self.log_labels.append(lbl)
        root.addWidget(log_card)

        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        cuddle_btn = QPushButton("Cuddle")
        cuddle_btn.clicked.connect(self.aria.trigger_cuddle)
        self.sleep_btn = QPushButton("Sleep")
        self.sleep_btn.clicked.connect(self._toggle_sleep)
        zip_btn = QPushButton("Zip")
        zip_btn.clicked.connect(lambda: (self.aria.flee_cursor(), self.aria.log_event("Zipped across desktop")))
        action_row.addWidget(cuddle_btn)
        action_row.addWidget(self.sleep_btn)
        action_row.addWidget(zip_btn)
        root.addLayout(action_row)

        settings_card = QFrame()
        settings_card.setObjectName("card")
        sl = QVBoxLayout(settings_card)
        sl.setContentsMargins(12, 12, 12, 12)
        sl.setSpacing(10)

        sec = QLabel("BEHAVIOR & APPEARANCE")
        sec.setObjectName("section")
        sl.addWidget(sec)

        move_row = QHBoxLayout()
        move_row.addWidget(QLabel("Movement"))
        self.move_combo = QComboBox()
        self.move_combo.addItem("Free Roam", "wander")
        self.move_combo.addItem("Perch on Active Window", "perch")
        self.move_combo.addItem("Stay Put", "stay")
        self.move_combo.currentIndexChanged.connect(self._on_move_changed)
        move_row.addWidget(self.move_combo, 1)
        sl.addLayout(move_row)

        mood_row = QHBoxLayout()
        mood_row.addWidget(QLabel("Mood"))
        self.mood_combo = QComboBox()
        for label, key in [
            ("Idle (Auto Reflexes)", "idle"),
            ("Focus (Cyan · Locked)", "focus"),
            ("Music Dance", "music"),
            ("CPU Overworked", "cpu"),
            ("Tired / Low Battery", "tired"),
            ("Sleep (Locked)", "sleep"),
        ]:
            self.mood_combo.addItem(label, key)
        self.mood_combo.currentIndexChanged.connect(self._on_mood_changed)
        mood_row.addWidget(self.mood_combo, 1)
        sl.addLayout(mood_row)

        size_hdr = QHBoxLayout()
        size_hdr.addWidget(QLabel("Flame Size"))
        self.size_val = QLabel("108 px")
        self.size_val.setStyleSheet("color: #a1a1aa;")
        size_hdr.addStretch()
        size_hdr.addWidget(self.size_val)
        sl.addLayout(size_hdr)

        self.size_slider = QSlider(Qt.Horizontal)
        self.size_slider.setRange(64, 148)
        self.size_slider.valueChanged.connect(self._on_size_changed)
        sl.addWidget(self.size_slider)

        roam_hdr = QHBoxLayout()
        roam_hdr.addWidget(QLabel("Free Roam Interval"))
        self.roam_val = QLabel("20 s")
        self.roam_val.setStyleSheet("color: #a1a1aa;")
        roam_hdr.addStretch()
        roam_hdr.addWidget(self.roam_val)
        sl.addLayout(roam_hdr)

        self.roam_slider = QSlider(Qt.Horizontal)
        self.roam_slider.setRange(6, 60)
        self.roam_slider.valueChanged.connect(self._on_roam_interval_changed)
        sl.addWidget(self.roam_slider)

        idle_row = QHBoxLayout()
        idle_row.addWidget(QLabel("Auto-Sleep (Idle)"))
        self.idle_combo = QComboBox()
        self.idle_combo.addItem("Off", 0)
        self.idle_combo.addItem("1 minute", 60)
        self.idle_combo.addItem("3 minutes", 180)
        self.idle_combo.addItem("5 minutes", 300)
        self.idle_combo.currentIndexChanged.connect(self._on_idle_changed)
        idle_row.addWidget(self.idle_combo, 1)
        sl.addLayout(idle_row)

        self.bubble_cb = QCheckBox("Show speech bubbles")
        self.bubble_cb.toggled.connect(self._on_bubbles_toggled)
        sl.addWidget(self.bubble_cb)

        self.track_cb = QCheckBox("Eyes follow cursor & hover petting")
        self.track_cb.toggled.connect(self._on_track_toggled)
        sl.addWidget(self.track_cb)

        reflex_sec = QLabel("SYSTEM REFLEXES")
        reflex_sec.setObjectName("section")
        sl.addWidget(reflex_sec)

        self.vitals_label = QLabel("Bat: —  ·  CPU: —  ·  RAM: —")
        self.vitals_label.setStyleSheet("color: #fb923c; font-size: 12px; font-weight: 600;")
        sl.addWidget(self.vitals_label)

        self.reflex_bat_cb = QCheckBox("React to battery & charger")
        self.reflex_bat_cb.toggled.connect(lambda c: self._set_reflex("battery", c))
        sl.addWidget(self.reflex_bat_cb)

        self.reflex_load_cb = QCheckBox("React to high CPU / RAM load")
        self.reflex_load_cb.toggled.connect(lambda c: self._set_reflex("load", c))
        sl.addWidget(self.reflex_load_cb)

        self.reflex_music_cb = QCheckBox("Dance when music plays (Zen & media)")
        self.reflex_music_cb.toggled.connect(lambda c: self._set_reflex("music", c))
        sl.addWidget(self.reflex_music_cb)

        self.reflex_beat_cb = QCheckBox("Sync dance to live beat & energy")          # <-- NEW
        self.reflex_beat_cb.toggled.connect(lambda c: self._set_reflex("beat", c))   # <-- NEW
        sl.addWidget(self.reflex_beat_cb)                                            # <-- NEW

        self.beat_status_label = QLabel("Audio sync: Standby (0% CPU)")              # <-- NEW
        self.beat_status_label.setStyleSheet("color: #a1a1aa; font-size: 11px;")     # <-- NEW
        sl.addWidget(self.beat_status_label)

        shot_row = QHBoxLayout()                                                # <-- NEW
        self.reflex_shot_cb = QCheckBox("React to screenshots (Win+Shift+S)")   # <-- NEW
        self.reflex_shot_cb.toggled.connect(                                    # <-- NEW
            lambda c: self._set_reflex("screenshot", c)                         # <-- NEW
        )                                                                       # <-- NEW
        shot_row.addWidget(self.reflex_shot_cb, 1)                              # <-- NEW
        test_shot_btn = QPushButton("Test")                                     # <-- NEW
        test_shot_btn.setFixedWidth(60)                                         # <-- NEW
        test_shot_btn.clicked.connect(                                          # <-- NEW
            lambda: self.aria._on_screenshot_taken("test")                      # <-- NEW
        )                                                                       # <-- NEW
        shot_row.addWidget(test_shot_btn)                                       # <-- NEW
        sl.addLayout(shot_row)                                                  # <-- NEW

        # Stretch & Water Guard Section                                          # <-- NEW
        stretch_sec = QLabel("STRETCH & WATER GUARD")                            # <-- NEW
        stretch_sec.setObjectName("section")                                     # <-- NEW
        sl.addWidget(stretch_sec)                                                # <-- NEW

        self.stretch_cb = QCheckBox("Remind me to stretch & drink water")        # <-- NEW
        self.stretch_cb.toggled.connect(self._on_stretch_toggled)                # <-- NEW
        sl.addWidget(self.stretch_cb)                                            # <-- NEW

        stretch_row = QHBoxLayout()                                              # <-- NEW
        stretch_row.addWidget(QLabel("Break every"))                             # <-- NEW
        self.stretch_combo = QComboBox()                                         # <-- NEW
        for mins in (25, 45, 50, 60, 90):                                        # <-- NEW
            self.stretch_combo.addItem(f"{mins} min", mins)                      # <-- NEW
        self.stretch_combo.currentIndexChanged.connect(                          # <-- NEW
            self._on_stretch_interval_changed                                    # <-- NEW
        )                                                                        # <-- NEW
        stretch_row.addWidget(self.stretch_combo, 1)                             # <-- NEW

        test_stretch_btn = QPushButton("Test")                                   # <-- NEW
        test_stretch_btn.setFixedWidth(60)                                       # <-- NEW
        test_stretch_btn.clicked.connect(                                        # <-- NEW
            lambda: self.aria.trigger_stretch_reminder(is_test=True)             # <-- NEW
        )                                                                        # <-- NEW
        stretch_row.addWidget(test_stretch_btn)                                  # <-- NEW
        sl.addLayout(stretch_row)                                                # <-- NEW

        self.streak_label = QLabel("Active streak: 0m / 50m")                    # <-- NEW
        self.streak_label.setStyleSheet("color: #a1a1aa; font-size: 12px;")      # <-- NEW
        sl.addWidget(self.streak_label)

        # Life & Tactile Controls (compact 2-row grid)                          # <-- NEW
        life_sec = QLabel("LIFE & INTERACTIONS")                                # <-- NEW
        life_sec.setObjectName("section")                                       # <-- NEW
        sl.addWidget(life_sec)                                                  # <-- NEW

        life_r1 = QHBoxLayout()                                                 # <-- NEW
        self.reflex_time_cb = QCheckBox("Time-of-day")                          # <-- NEW
        self.reflex_time_cb.toggled.connect(lambda c: self._set_reflex("time", c))  # <-- NEW
        self.reflex_wifi_cb = QCheckBox("Wi-Fi watch")                          # <-- NEW
        self.reflex_wifi_cb.toggled.connect(lambda c: self._set_reflex("wifi", c))  # <-- NEW
        life_r1.addWidget(self.reflex_time_cb)                                  # <-- NEW
        life_r1.addWidget(self.reflex_wifi_cb)                                  # <-- NEW
        sl.addLayout(life_r1)                                                   # <-- NEW

        life_r2 = QHBoxLayout()                                                 # <-- NEW
        self.reflex_trash_cb = QCheckBox("Trash drop")                          # <-- NEW
        self.reflex_trash_cb.toggled.connect(lambda c: self._set_reflex("trash", c))  # <-- NEW
        self.reflex_quirks_cb = QCheckBox("Idle quirks")                        # <-- NEW
        self.reflex_quirks_cb.toggled.connect(lambda c: self._set_reflex("quirks", c))  # <-- NEW
        quirk_btn = QPushButton("Quirk")                                        # <-- NEW
        quirk_btn.setFixedWidth(58)                                             # <-- NEW
        quirk_btn.clicked.connect(self.aria.trigger_test_quirk)                 # <-- NEW
        life_r2.addWidget(self.reflex_trash_cb)                                 # <-- NEW
        life_r2.addWidget(self.reflex_quirks_cb)                                # <-- NEW
        life_r2.addWidget(quirk_btn)                                            # <-- NEW
        sl.addLayout(life_r2)                                                   # <-- NEW

        gestures_hint = QLabel("Right-click: Pin · Shift+Click: Focus · Shake: Dizzy · Scroll: Size · Mid: Cuddle")  # <-- NEW
        gestures_hint.setStyleSheet("color: #71717a; font-size: 11px;")         # <-- NEW
        sl.addWidget(gestures_hint)                                             # <-- NEW

        root.addWidget(settings_card)

        footer = QHBoxLayout()
        hide_btn = QPushButton("Hide Panel")
        hide_btn.clicked.connect(self.hide)
        quit_btn = QPushButton("Quit aria")
        quit_btn.setStyleSheet("color: #fca5a5;")
        quit_btn.clicked.connect(QApplication.quit)
        footer.addWidget(hide_btn)
        footer.addWidget(quit_btn)
        root.addLayout(footer)

        self.sync_from_aria()

    def sync_from_aria(self) -> None:
        self._syncing = True
        try:
            idx = self.move_combo.findData(self.aria.roam_mode)
            if idx >= 0:
                self.move_combo.setCurrentIndex(idx)

            midx = self.mood_combo.findData(self.aria.anim.mood)
            if midx >= 0:
                self.mood_combo.setCurrentIndex(midx)

            self.size_slider.setValue(int(self.aria.pet_height))
            self.size_val.setText(f"{int(self.aria.pet_height)} px")

            self.roam_slider.setValue(int(self.aria.roam_interval))
            self.roam_val.setText(f"{int(self.aria.roam_interval)} s")

            iidx = self.idle_combo.findData(int(self.aria.auto_sleep_sec))
            if iidx >= 0:
                self.idle_combo.setCurrentIndex(iidx)

            self.bubble_cb.setChecked(self.aria.show_bubbles)
            self.track_cb.setChecked(self.aria.track_cursor)

            self.reflex_bat_cb.setChecked(self.aria.reflex_battery)
            self.reflex_load_cb.setChecked(self.aria.reflex_load)
            self.reflex_music_cb.setChecked(self.aria.reflex_music)
            self.reflex_beat_cb.setChecked(self.aria.reflex_beat_sync)               # <-- NEW
            self.beat_status_label.setText(self.aria.dance.status_text())
            self.reflex_shot_cb.setChecked(self.aria.reflex_screenshot)
            self.reflex_time_cb.setChecked(self.aria.reflex_time_rhythm)        # <-- NEW
            self.reflex_wifi_cb.setChecked(self.aria.reflex_wifi)               # <-- NEW
            self.reflex_trash_cb.setChecked(self.aria.reflex_trash)             # <-- NEW
            self.reflex_quirks_cb.setChecked(self.aria.reflex_quirks)
            self.stretch_cb.setChecked(self.aria.stretch_guard_on)               # <-- NEW
            sidx = self.stretch_combo.findData(self.aria.stretch_interval_min)   # <-- NEW
            if sidx >= 0:                                                        # <-- NEW
                self.stretch_combo.setCurrentIndex(sidx)                         # <-- NEW
            self.streak_label.setText(self.aria.stretch_guard.status_text())

            snap = self.aria.latest_snap
            bat_str = (
                f"{snap.battery_pct}%{'⚡' if snap.plugged else ''}"
                if snap.battery_pct is not None
                else "AC"
            )
            music_str = f" · ♪ {snap.media_app}" if snap.music_playing else ""
            self.vitals_label.setText(
                f"Bat: {bat_str}  ·  CPU: {int(snap.cpu_pct)}%  ·  RAM: {int(snap.ram_pct)}%{music_str}"
            )

            is_sleep = self.aria.anim.mood == "sleep"
            self.sleep_btn.setText("Wake Up" if is_sleep else "Sleep")
            mode_names = {"wander": "Free Roam", "perch": "Perching", "stay": "Stay Put"}
            self.status_label.setText(
                f"{self.aria.anim.mood.capitalize()} · {mode_names.get(self.aria.roam_mode, 'Active')}"
            )

            logs = self.aria.activity_log[-4:][::-1]
            for i, lbl in enumerate(self.log_labels):
                if i < len(logs):
                    lbl.setText(logs[i])
                    lbl.setStyleSheet(
                        "color: #e4e4e7; font-size: 12px;" if i == 0 else "color: #71717a; font-size: 12px;"
                    )
                else:
                    lbl.setText("—")
                    lbl.setStyleSheet("color: #3f3f46; font-size: 12px;")
        finally:
            self._syncing = False

    def _test_speech(self) -> None:
        self.aria.react_from_ai({
            "emotion": "proud",
            "speech": "Speech bubbles are loud and clear, boss!",
            "duration": 4.5,
        })

    def _toggle_sleep(self) -> None:
        if self.aria.anim.mood == "sleep":
            self.aria.wake_up("Woken from panel")
        else:
            self.aria.set_mood("sleep", log_note="Went to sleep")

    def _on_move_changed(self) -> None:
        if getattr(self, "_syncing", False):
            return
        self.aria.set_roam_mode(self.move_combo.currentData())

    def _on_mood_changed(self) -> None:
        if getattr(self, "_syncing", False):
            return
        self.aria.set_mood(self.mood_combo.currentData())

    def _on_size_changed(self, val: int) -> None:
        self.size_val.setText(f"{val} px")
        if getattr(self, "_syncing", False):
            return
        self.aria.pet_height = float(val)
        self.aria.save_settings()

    def _on_roam_interval_changed(self, val: int) -> None:
        self.roam_val.setText(f"{val} s")
        if getattr(self, "_syncing", False):
            return
        self.aria.roam_interval = float(val)
        self.aria.next_wander_at = time.perf_counter() + float(val)
        self.aria.save_settings()

    def _on_idle_changed(self) -> None:
        if getattr(self, "_syncing", False):
            return
        self.aria.auto_sleep_sec = int(self.idle_combo.currentData())
        self.aria.save_settings()

    def _on_bubbles_toggled(self, checked: bool) -> None:
        if getattr(self, "_syncing", False):
            return
        self.aria.show_bubbles = checked
        if not checked:
            self.aria.speech_text = ""
        self.aria.save_settings()

    def _on_track_toggled(self, checked: bool) -> None:
        if getattr(self, "_syncing", False):
            return
        self.aria.track_cursor = checked
        self.aria.save_settings()

    def _set_reflex(self, kind: str, checked: bool) -> None:
        if getattr(self, "_syncing", False):
            return
        if kind == "battery":
            self.aria.reflex_battery = checked
            self.aria.sensors.enable_battery = checked
        elif kind == "load":
            self.aria.reflex_load = checked
            self.aria.sensors.enable_load = checked
        elif kind == "music":
            self.aria.reflex_music = checked
            self.aria.sensors.enable_music = checked
        elif kind == "beat":                                                         # <-- NEW
            self.aria.reflex_beat_sync = checked                                     # <-- NEW
            self.aria.dance.set_beat_sync_enabled(checked)                           # <-- NEW
            self.beat_status_label.setText(self.aria.dance.status_text())
        elif kind == "screenshot":                                      # <-- NEW
            self.aria.reflex_screenshot = checked                       # <-- NEW
            self.aria.screenshot_watcher.enabled = checked
        elif kind == "time":                                                    # <-- NEW
            self.aria.reflex_time_rhythm = checked                              # <-- NEW
            self.aria.life.enable_time_rhythm = checked                         # <-- NEW
        elif kind == "wifi":                                                    # <-- NEW
            self.aria.reflex_wifi = checked                                     # <-- NEW
            self.aria.life.enable_wifi = checked                                # <-- NEW
            self.aria.net_watcher.enabled = checked                             # <-- NEW
        elif kind == "trash":                                                   # <-- NEW
            self.aria.reflex_trash = checked                                    # <-- NEW
            self.aria.interact.trash_enabled = checked                          # <-- NEW
        elif kind == "quirks":                                                  # <-- NEW
            self.aria.reflex_quirks = checked                                   # <-- NEW
            self.aria.life.enable_quirks = checked
        self.aria.save_settings()

    def _on_stretch_toggled(self, checked: bool) -> None:                        # <-- NEW
        if getattr(self, "_syncing", False):                                     
            return                                                               # <-- NEW
        self.aria.stretch_guard_on = checked                                     # <-- NEW
        self.aria.stretch_guard.enabled = checked                                # <-- NEW
        if not checked:                                                          # <-- NEW
            self.aria.stretch_guard.reset()                                      # <-- NEW
        self.aria.save_settings()                                                # <-- NEW
        self.streak_label.setText(self.aria.stretch_guard.status_text())         # <-- NEW

    def _on_stretch_interval_changed(self) -> None:                              # <-- NEW
        if getattr(self, "_syncing", False):                                     # <-- NEW
            return                                                               # <-- NEW
        mins = int(self.stretch_combo.currentData())                             # <-- NEW
        self.aria.stretch_interval_min = mins                                    # <-- NEW
        self.aria.stretch_guard.set_interval_minutes(mins)                       # <-- NEW
        self.aria.stretch_guard.reset()                                          # <-- NEW
        self.aria.save_settings()                                                # <-- NEW
        self.aria.log_event(f"Break timer set to {mins} min")


# ---------------------------------------------------------------------------
# Free-Roaming Windows Desktop Widget
# ---------------------------------------------------------------------------

class ariaCompanion(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setContextMenuPolicy(Qt.NoContextMenu)  # Tray-only menu
        self.setAcceptDrops(True)
        self.setFixedSize(340, 300)

        self.anim = ariaAnim()
        self.dance = DanceEngine(bpm=114.0)
        self.dance_pose = self.dance.idle_pose()
        self.flash_fx = FlashEffect()
        self.heart_path = build_heart_path()
        self.center = QPointF(170.0, 212.0)

        # Configurable settings (defaults before JSON load)
        self.pet_height = 108.0
        self.roam_mode = "wander"  # "wander", "perch", "stay"
        self.roam_interval = 20.0
        self.auto_sleep_sec = 0
        self.show_bubbles = True
        self.track_cursor = True
        self.reflex_battery = True
        self.reflex_load = True
        self.reflex_music = True
        self.reflex_beat_sync = True
        self.reflex_screenshot = True
        self.reflex_time_rhythm = True               # <-- NEW (#12)
        self.reflex_wifi = True                      # <-- NEW (#13)
        self.reflex_trash = True                     # <-- NEW (#14)
        self.reflex_quirks = True                    # <-- NEW (#15)
        self.prev_roam_mode = "wander"
        self.stretch_guard_on = True      # <-- NEW (default before load_settings)
        self.stretch_interval_min = 50
        self.load_settings()

        # Life (#12, #13, #15) & Interaction (#14, #16) Engines           # <-- NEW
        self.life = LifeEngine(                                         # <-- NEW
            enable_time_rhythm=self.reflex_time_rhythm,                 # <-- NEW
            enable_wifi=self.reflex_wifi,                               # <-- NEW
            enable_quirks=self.reflex_quirks,                           # <-- NEW
        )                                                               # <-- NEW
        self.life_pose = self.life.step(                                # <-- NEW
            time.perf_counter(), 0.016, self.pet_height,                # <-- NEW
            "idle", self.roam_mode, True, 0.0                           # <-- NEW
        )[0]                                                            # <-- NEW
        self.interact = InteractEngine(trash_enabled=self.reflex_trash) # <-- NEW
        self.interact_pose = self.interact.step(                        # <-- NEW
            time.perf_counter(), 0.016, self.pet_height                 # <-- NEW
        )                                                               # <-- NEW
        self._ignore_next_release = False                               # <-- NEW (#16 double-click)
        self._peek_return_pos: Optional[QPointF] = None                 # <-- NEW (#15 edge peek)
        self._peek_until = 0.0                                          # <-- NEW (#15 edge peek)
        self._save_timer = QTimer(self)                                 # <-- NEW (#16 scroll resize)
        self._save_timer.setSingleShot(True)                            # <-- NEW
        self._save_timer.setInterval(400)                               # <-- NEW
        self._save_timer.timeout.connect(self.save_settings)            # <-- NEW

        self.net_watcher = NetWatcher(enabled=self.reflex_wifi, parent=self)  # <-- NEW (#13)
        self.net_watcher.status_changed.connect(self._on_net_status_changed)  # <-- NEW (#13)
        self.net_watcher.start()

        # Dance Engine Beat Sync (after load_settings so it gets your saved reflex_beat_sync)
        self.dance.set_beat_sync_enabled(self.reflex_beat_sync)  # <-- NEW
        self.last_song_title = ""

        # Screenshot Watcher (created AFTER load_settings so it gets your saved reflex_screenshot)
        self.screenshot_watcher = ScreenshotWatcher(                    # <-- NEW
            enabled=self.reflex_screenshot, parent=self                 # <-- NEW
        )                                                               # <-- NEW
        self.screenshot_watcher.screenshot_taken.connect(               # <-- NEW
            self._on_screenshot_taken                                   # <-- NEW
        )

        # Stretch & Water Guard (created AFTER load_settings so it gets your saved interval)
        self.stretch_guard = StretchWaterGuard(             # <-- NEW
            interval_min=self.stretch_interval_min,         # <-- NEW
            enabled=self.stretch_guard_on,                  # <-- NEW
        )                                                   # <-- NEW
        self.last_guard_check = time.perf_counter()

        # Status & log
        self.activity_log: List[str] = []
        self.panel: Optional[ariaControlPanel] = None
        self.last_pet_log = 0.0
        self.auto_slept = False
        self.manual_mood_lock = False
        self.latest_snap = SystemSnapshot()

        # Speech bubble state
        self.speech_text = ""
        self.speech_until = 0.0

        # Roaming & perching state
        self.glide_start = QPointF(0, 0)
        self.glide_target = QPointF(0, 0)
        self.glide_t0 = 0.0
        self.glide_dur = 0.0
        self.next_wander_at = time.perf_counter() + self.roam_interval
        self.last_perch_check = 0.0
        self.last_perched_title = ""

        # Mouse interaction
        self.dragging = False
        self.drag_offset = QPoint()
        self.press_global = QPoint()
        self.tap_times: List[float] = []
        self.last_cursor = QCursor.pos()
        self.last_frame = time.perf_counter()

        # Start in bottom-right above taskbar
        screen = QGuiApplication.primaryScreen().availableGeometry()
        start_x = screen.right() - self.width() + 55
        start_y = screen.bottom() - self.height() + 34
        self.move(start_x, start_y)

        # System Tray Icon (only place menu opens)
        self.tray = QSystemTrayIcon(create_flame_tray_icon(), self)
        self.tray.setToolTip("aria — Left-click for Panel, Right-click for Menu")
        self.tray.activated.connect(self._on_tray_activated)
        self.tray_menu = QMenu(self)
        self.tray_menu.aboutToShow.connect(self._refresh_tray_menu)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.show()

        self.log_event("aria woke up on your desktop")

        # Background Windows Sensor Thread
        self.sensors = ariaSensorWorker(cpu_limit=85, ram_limit=88, low_battery=20, parent=self)
        self.sensors.enable_battery = self.reflex_battery
        self.sensors.enable_load = self.reflex_load
        self.sensors.enable_music = self.reflex_music
        self.sensors.snapshot_updated.connect(self._on_sensor_snapshot)
        self.sensors.reflex_triggered.connect(self._on_sensor_reflex)
        self.sensors.start()

        # 30 FPS animation loop
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(33)

        QTimer.singleShot(
            900,
            lambda: self.react_from_ai({
                "emotion": "smile",
                "speech": "aria online! Click the tray flame anytime for settings.",
                "duration": 5.0,
            }),
        )

    # -----------------------------------------------------------------------
    # Settings Persistence & Activity Log
    # -----------------------------------------------------------------------
    def load_settings(self) -> None:
        if not os.path.exists(SETTINGS_PATH):
            return
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.pet_height = clamp(float(data.get("pet_height", 108.0)), 64.0, 148.0)
            if data.get("roam_mode") in ("wander", "perch", "stay"):
                self.roam_mode = data["roam_mode"]
            self.roam_interval = clamp(float(data.get("roam_interval", 20.0)), 6.0, 60.0)
            self.auto_sleep_sec = int(data.get("auto_sleep_sec", 0))
            self.show_bubbles = bool(data.get("show_bubbles", True))
            self.track_cursor = bool(data.get("track_cursor", True))
            self.reflex_battery = bool(data.get("reflex_battery", True))
            self.reflex_load = bool(data.get("reflex_load", True))
            self.reflex_music = bool(data.get("reflex_music", True))
            self.reflex_beat_sync = bool(data.get("reflex_beat_sync", True))
            self.reflex_screenshot = bool(data.get("reflex_screenshot", True))
            self.reflex_time_rhythm = bool(data.get("reflex_time_rhythm", True))  # <-- NEW
            self.reflex_wifi = bool(data.get("reflex_wifi", True))                # <-- NEW
            self.reflex_trash = bool(data.get("reflex_trash", True))              # <-- NEW
            self.reflex_quirks = bool(data.get("reflex_quirks", True))
            self.stretch_guard_on = bool(data.get("stretch_guard_on", True))  # <-- NEW
            self.stretch_interval_min = int(                                  # <-- NEW
                clamp(int(data.get("stretch_interval_min", 50)), 10, 180)     # <-- NEW
            )
        except Exception:
            pass

    def save_settings(self) -> None:
        data = {
            "pet_height": self.pet_height,
            "roam_mode": self.roam_mode,
            "roam_interval": self.roam_interval,
            "auto_sleep_sec": self.auto_sleep_sec,
            "show_bubbles": self.show_bubbles,
            "track_cursor": self.track_cursor,
            "reflex_battery": self.reflex_battery,
            "reflex_load": self.reflex_load,
            "reflex_music": self.reflex_music,
            "reflex_beat_sync": self.reflex_beat_sync,
            "reflex_screenshot": self.reflex_screenshot,
            "stretch_guard_on": self.stretch_guard_on, 
            "reflex_time_rhythm": self.reflex_time_rhythm,  # <-- NEW
            "reflex_wifi": self.reflex_wifi,                # <-- NEW
            "reflex_trash": self.reflex_trash,              # <-- NEW
            "reflex_quirks": self.reflex_quirks,         # <-- NEW
            "stretch_interval_min": self.stretch_interval_min,
        }
        try:
            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass

    def log_event(self, text: str) -> None:
        stamp = datetime.now().strftime("%I:%M %p").lstrip("0")
        self.activity_log.append(f"{stamp}  ·  {text}")
        if len(self.activity_log) > 30:
            self.activity_log = self.activity_log[-30:]
        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def open_panel(self) -> None:
        if self.panel is None:
            self.panel = ariaControlPanel(self)
        self.panel.sync_from_aria()
        self.panel.show()
        self.panel.raise_()
        self.panel.activateWindow()

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            if self.panel and self.panel.isVisible():
                self.panel.hide()
            else:
                self.open_panel()

    # -----------------------------------------------------------------------
    # Reflex & AI Reaction Hooks
    # -----------------------------------------------------------------------
    def react_from_ai(self, payload: dict) -> None:
        mood = payload.get("mood")
        if mood in MOOD_LOOKS:
            self.anim.mood = mood

        emotion = payload.get("emotion")
        if emotion in EMOTION_LIFE:
            self.anim.emote(emotion)

        move_cmd = payload.get("move")
        if move_cmd == "flee_cursor":
            self.flee_cursor()
        elif move_cmd == "wander":
            self.glide_to_random_spot()
        elif move_cmd == "perch":
            self.try_perch_on_active_window()
        elif move_cmd == "corner":
            screen = QGuiApplication.primaryScreen().availableGeometry()
            self.glide_to(screen.right() - self.width() + 55, screen.bottom() - self.height() + 34, 1.1)

        speech = payload.get("speech", "")
        duration = float(payload.get("duration", 5.0))
        if speech:
            self.say(speech, duration)

        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def _on_sensor_reflex(self, payload: dict) -> None:
        if payload.get("log"):
            self.log_event(payload["log"])
        if self.anim.mood == "sleep":
            log_text = payload.get("log", "").lower()
            if "critical" not in log_text and "plugged in" not in log_text:
                return
        self.react_from_ai(payload)

    def _on_sensor_snapshot(self, snap: SystemSnapshot) -> None:
        self.latest_snap = snap

        # Feature #10: Track-change spin + note (no speech bubble spam)             # <-- NEW
        if self.reflex_music and snap.music_playing and snap.media_title:           # <-- NEW
            if self.last_song_title and snap.media_title != self.last_song_title:   # <-- NEW
                if self.anim.mood == "music":                                       # <-- NEW
                    self.dance.trigger_track_change(time.perf_counter())            # <-- NEW
                short = (                                                           # <-- NEW
                    snap.media_title[:32] + "…"                                     # <-- NEW
                    if len(snap.media_title) > 32                                   # <-- NEW
                    else snap.media_title                                           # <-- NEW
                )                                                                   # <-- NEW
                self.log_event(f"Next track: {short}")                              # <-- NEW
            self.last_song_title = snap.media_title                                 # <-- NEW
        elif not snap.music_playing:                                                # <-- NEW
            self.last_song_title = ""

        if self.manual_mood_lock or self.auto_slept:
            if self.panel and self.panel.isVisible():
                self.panel.sync_from_aria()
            return

        if self.reflex_load and snap.busy_reason:
            target = "cpu"
        elif (
            self.reflex_battery
            and snap.battery_pct is not None
            and snap.plugged is False
            and snap.battery_pct <= 20
        ):
            target = "tired"
        elif self.reflex_music and snap.music_playing:
            target = "music"
        else:
            target = "idle"

        if self.anim.mood != target:
            self.anim.mood = target

        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def say(self, text: str, duration: float = 5.0) -> None:
        if not self.show_bubbles:
            return
        self.speech_text = text
        self.speech_until = time.perf_counter() + max(1.5, duration)

    def set_mood(self, mood: str, log_note: Optional[str] = None) -> None:
        if mood not in MOOD_LOOKS:
            return
        self.anim.mood = mood
        self.manual_mood_lock = mood in ("focus", "sleep")
        self.auto_slept = False
        if mood == "sleep":
            self.glide_dur = 0.0
            self.say("Zzz... poke me when you need me.", 3.0)
        elif mood == "focus":
            self.say("Focus mode on. Keeping it cool and quiet.", 3.5)
        elif mood == "music":
            self.say("Time to groove!", 3.0)
        elif mood == "cpu":
            self.say("Fans spinning up! Working hard here.", 3.5)
        elif mood == "tired":
            self.say("Running low on energy...", 3.5)
        self.log_event(log_note or f"Mood switched to {mood}")
        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def wake_up(self, note: str = "Woke up") -> None:
        self.anim.mood = "idle"
        self.manual_mood_lock = False
        self.auto_slept = False
        self.anim.emote("startled")
        self.say("Whoa! I'm awake, I'm awake!", 3.5)
        self.log_event(note)
        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def trigger_cuddle(self) -> None:
        if self.anim.mood == "sleep":
            self.anim.mood = "idle"
            self.manual_mood_lock = False
            self.auto_slept = False
        self.react_from_ai({
            "emotion": "bliss",
            "speech": "Feeling warm! +1 cuddle score.",
            "duration": 4.0,
        })
        self.log_event("You cuddled aria")

    def trigger_stretch_reminder(self, is_test: bool = False) -> None:   # <-- NEW
        if self.anim.mood == "sleep":                                    # <-- NEW
            if not is_test:                                              # <-- NEW
                return                                                   # <-- NEW
            self.anim.mood = "idle"                                      # <-- NEW
            self.manual_mood_lock = False                                # <-- NEW
            self.auto_slept = False                                      # <-- NEW
        mins = self.stretch_interval_min                                 # <-- NEW
        self.react_from_ai({                                             # <-- NEW
            "emotion": "hydrate",                                        # <-- NEW
            "speech": pick_stretch_quip(mins),                           # <-- NEW
            "duration": 6.0,                                             # <-- NEW
        })                                                               # <-- NEW
        note = (                                                         # <-- NEW
            "Tested stretch & water reminder"                            # <-- NEW
            if is_test                                                   # <-- NEW
            else f"Stretch & water reminder ({mins}m active)"            # <-- NEW
        )                                                                # <-- NEW
        self.log_event(note)

    def _on_screenshot_taken(self, source: str = "clipboard") -> None:  # <-- NEW
        if self.anim.mood == "sleep" and source != "test":              # <-- NEW
            return                                                      # <-- NEW
        now = time.perf_counter()                                       # <-- NEW
        self.flash_fx.trigger(now)                                      # <-- NEW
        self.anim.burst(now, 6, 0.7, 1.1)                               # <-- NEW
        self.react_from_ai({                                            # <-- NEW
            "emotion": "startled",                                      # <-- NEW
            "speech": pick_screenshot_quip(),                           # <-- NEW
            "duration": 3.8,                                            # <-- NEW
        })                                                              # <-- NEW
        note = "Tested screenshot flash" if source == "test" else "Caught in a screenshot!"  # <-- NEW
        self.log_event(note)

    def _on_net_status_changed(self, online: bool) -> None:             # <-- NEW (#13)
        self.life.set_offline(not online)                               # <-- NEW
        if self.anim.mood == "sleep":                                   # <-- NEW
            self.log_event("Internet reconnected" if online else "Internet dropped")  # <-- NEW
            return                                                      # <-- NEW
        if online:                                                      # <-- NEW
            self.anim.burst(time.perf_counter(), 8, 0.9, 1.15)          # <-- NEW
            self.react_from_ai({                                        # <-- NEW
                "emotion": "proud",                                     # <-- NEW
                "speech": random.choice(ONLINE_QUIPS),                  # <-- NEW
                "duration": 3.8,                                        # <-- NEW
            })                                                          # <-- NEW
            self.log_event("Wi-Fi / hotspot reconnected")               # <-- NEW
        else:                                                           # <-- NEW
            self.react_from_ai({                                        # <-- NEW
                "emotion": "curious",                                   # <-- NEW
                "speech": random.choice(OFFLINE_QUIPS),                 # <-- NEW
                "duration": 4.2,                                        # <-- NEW
            })                                                          # <-- NEW
            self.log_event("Wi-Fi / hotspot dropped")                   # <-- NEW

    def _start_edge_peek(self, now: float) -> None:                     # <-- NEW (#15)
        screen = QGuiApplication.primaryScreen().availableGeometry()    # <-- NEW
        self._peek_return_pos = QPointF(self.x(), self.y())             # <-- NEW
        on_left = self.x() + self.center.x() < screen.center().x()      # <-- NEW
        tx = (                                                          # <-- NEW
            screen.left() - self.center.x() + 26                        # <-- NEW
            if on_left                                                  # <-- NEW
            else screen.right() - self.center.x() - 26                  # <-- NEW
        )                                                               # <-- NEW
        ty = clamp(self.y(), screen.top() + 30, screen.bottom() - self.height() + 20)  # <-- NEW
        self.glide_to(tx, ty, 0.85)                                     # <-- NEW
        self.anim.emote("curious", 3.6)                                 # <-- NEW
        self._peek_until = now + 3.4                                    # <-- NEW
        self.next_wander_at = now + self.roam_interval                  # <-- NEW
        self.log_event("Peeked out from the screen edge")               # <-- NEW

    def toggle_pin(self) -> None:                                       # <-- NEW (#16)
        if self.roam_mode != "stay":                                    # <-- NEW
            self.prev_roam_mode = self.roam_mode                        # <-- NEW
            self.roam_mode = "stay"                                     # <-- NEW
            self.glide_dur = 0.0                                        # <-- NEW
            self._peek_return_pos = None                                # <-- NEW
            self.save_settings()                                        # <-- NEW
            self.anim.emote("smile", 1.1)                               # <-- NEW
            self.say("Pinned right here!", 2.2)                         # <-- NEW
            self.log_event("Pinned in place (right-click)")             # <-- NEW
        else:                                                           # <-- NEW
            target = self.prev_roam_mode if self.prev_roam_mode in ("wander", "perch") else "wander"  # <-- NEW
            self.set_roam_mode(target)                                  # <-- NEW
            self.say("Unpinned—free to roam!", 2.2)                     # <-- NEW
        if self.panel and self.panel.isVisible():                       # <-- NEW
            self.panel.sync_from_aria()

    def _on_shaken(self) -> None:
        now = time.perf_counter()
        self.interact.start_dizzy(now)
        self.anim.burst(now, 8, 0.9, 1.3)
        self.react_from_ai({
            "emotion": "startled",
            "speech": pick_dizzy_quip(),
            "duration": 3.8,
        })
        self.log_event("Got shaken dizzy!")                              # <-- NEW

    def trigger_test_quirk(self) -> None:                               # <-- NEW (#15)
        now = time.perf_counter()                                       # <-- NEW
        picked = self.life.trigger_quirk(now, can_peek=(self.roam_mode == "wander"))  # <-- NEW
        if picked == "peek":                                            # <-- NEW
            self._start_edge_peek(now)                                  # <-- NEW
        elif picked:                                                    # <-- NEW
            self.log_event(f"Micro-quirk: {picked}")


    def set_roam_mode(self, mode: str) -> None:
        self.roam_mode = mode
        self.save_settings()
        if mode == "perch":
            self.log_event("Movement set to Perch on Active Window")
            self.say("Hopping onto your active window!", 3.0)
            self.try_perch_on_active_window()
        elif mode == "wander":
            self.log_event("Movement set to Free Roam")
            self.next_wander_at = time.perf_counter() + self.roam_interval
            self.glide_to_random_spot()
        else:
            self.glide_dur = 0.0
            self.log_event("Movement set to Stay Put")
            self.say("Staying right here.", 2.5)
        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    # -----------------------------------------------------------------------
    # Movement & Perching
    # -----------------------------------------------------------------------
    def glide_to(self, x: float, y: float, duration: float = 1.4) -> None:
        self.glide_start = QPointF(self.x(), self.y())
        self.glide_target = QPointF(x, y)
        self.glide_t0 = time.perf_counter()
        self.glide_dur = max(0.15, duration)

    def glide_to_random_spot(self) -> None:
        screen = QGuiApplication.primaryScreen().availableGeometry()
        edge = random.choice(["bottom", "right", "left", "top_right"])
        if edge == "bottom":
            tx = random.uniform(screen.left() + 10, screen.right() - self.width() + 45)
            ty = screen.bottom() - self.height() + 34
        elif edge == "right":
            tx = screen.right() - self.width() + 55
            ty = random.uniform(screen.top() + 30, screen.bottom() - self.height() + 34)
        elif edge == "left":
            tx = screen.left() - 45
            ty = random.uniform(screen.top() + 70, screen.bottom() - self.height() + 34)
        else:
            tx = screen.right() - self.width() + 35
            ty = screen.top() - 45
        dist = math.hypot(tx - self.x(), ty - self.y())
        self.glide_to(tx, ty, clamp(dist / 420.0, 0.9, 2.4))

    def flee_cursor(self) -> None:
        screen = QGuiApplication.primaryScreen().availableGeometry()
        cur = QCursor.pos()
        mid_x = screen.center().x()
        tx = (screen.left() - 10) if cur.x() > mid_x else (screen.right() - self.width() + 50)
        ty = random.uniform(screen.top() + 30, screen.bottom() - self.height() + 30)
        self.glide_to(tx, ty, 0.65)
        self.next_wander_at = time.perf_counter() + self.roam_interval

    def try_perch_on_active_window(self) -> None:
        if sys.platform != "win32":
            return
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        own_ids = {int(self.winId())}
        if self.panel is not None:
            own_ids.add(int(self.panel.winId()))
        if not hwnd or hwnd in own_ids or user32.IsIconic(hwnd):
            return

        rect = ctypes.wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w < 260 or h < 180:
            return

        screen = QGuiApplication.primaryScreen().availableGeometry()
        r = self.pet_height * 0.30
        flame_bottom_y = self.center.y() + r * (FLAME_CY + FLAME_HB)

        if rect.top < screen.top() + 90:
            tx = screen.right() - self.width() + 55
            ty = screen.bottom() - self.height() + 34
        else:
            tx = clamp(rect.right - self.center.x() - 165, screen.left() - 40, screen.right() - self.width() + 50)
            ty = rect.top - flame_bottom_y + 10

        title = get_window_title(hwnd)
        if title and title != self.last_perched_title:
            self.last_perched_title = title
            short = title[:28] + ("…" if len(title) > 28 else "")
            self.log_event(f"Perching on {short}")

        if math.hypot(tx - self.x(), ty - self.y()) > 16:
            self.glide_to(tx, ty, 0.9)

    # -----------------------------------------------------------------------
    # Main Tick
    # -----------------------------------------------------------------------
    def tick(self) -> None:
        now = time.perf_counter()
        dt = clamp(now - self.last_frame, 0.001, 0.1)
        self.last_frame = now

        if self.auto_sleep_sec > 0:
            idle_s = get_windows_idle_seconds()
            if idle_s >= self.auto_sleep_sec and self.anim.mood != "sleep":
                self.anim.mood = "sleep"
                self.auto_slept = True
                self.glide_dur = 0.0
                self.log_event("Fell asleep while you were away")
            elif idle_s < 2.0 and self.auto_slept and self.anim.mood == "sleep":
                self.wake_up("Woke up: you came back")

        vx_lean = 0.0
        if not self.dragging and self.glide_dur > 0:
            p = (now - self.glide_t0) / self.glide_dur
            if p >= 1.0:
                self.move(int(self.glide_target.x()), int(self.glide_target.y()))
                self.glide_dur = 0.0
            else:
                k = ease_in_out_cubic(p)
                nx = self.glide_start.x() + (self.glide_target.x() - self.glide_start.x()) * k
                ny = self.glide_start.y() + (self.glide_target.y() - self.glide_start.y()) * k
                vx = (nx - self.x()) / max(dt, 0.01)
                vx_lean = clamp(-vx / 900.0, -0.55, 0.55)
                self.move(int(nx), int(ny))

        self.anim.move_lean += (vx_lean - self.anim.move_lean) * (1.0 - math.exp(-dt * 10.0))

        if not self.dragging and self.anim.mood != "sleep":
            if self.roam_mode == "wander" and self.glide_dur == 0 and now >= self.next_wander_at:
                self.glide_to_random_spot()
                jitter = random.uniform(0.8, 1.3)
                self.next_wander_at = now + self.roam_interval * jitter
            elif self.roam_mode == "perch" and now - self.last_perch_check > 1.0:
                self.last_perch_check = now
                self.try_perch_on_active_window()

        look_x, look_y = 0.0, 0.0
        if self.track_cursor:
            cur = QCursor.pos()
            flame_global = self.mapToGlobal(self.center.toPoint())
            dx = cur.x() - flame_global.x()
            dy = cur.y() - flame_global.y()
            dist = math.hypot(dx, dy)

            reach = 190.0
            if dist >= 1.0:
                share = min(1.0, dist / reach)
                look_x, look_y = (dx / dist) * share, (dy / dist) * share

            mouse_move = math.hypot(cur.x() - self.last_cursor.x(), cur.y() - self.last_cursor.y())
            self.last_cursor = cur
            pet_radius = max(48.0, self.pet_height * 0.52)
            if not self.dragging and dist < pet_radius and 1.5 < mouse_move < 40.0 and self.anim.mood != "sleep":
                self.anim.pet(dt)
                if now - self.last_pet_log > 8.0 and self.anim.stroke > 0.55:
                    self.last_pet_log = now
                    self.log_event("You petted aria")

        if self.speech_text and now > self.speech_until:
            self.speech_text = ""

        # Stretch & Water Guard (runs once every 1.0s)                   # <-- NEW
        if now - self.last_guard_check >= 1.0:                           # <-- NEW
            guard_dt = now - self.last_guard_check                       # <-- NEW
            self.last_guard_check = now                                  # <-- NEW
            event = self.stretch_guard.update(                           # <-- NEW
                dt=guard_dt,                                             # <-- NEW
                idle_sec=get_windows_idle_seconds(),                     # <-- NEW
                paused=(self.anim.mood == "sleep" or self.auto_slept),   # <-- NEW
            )                                                            # <-- NEW
            if event == "remind":                                        # <-- NEW
                self.trigger_stretch_reminder(is_test=False)             # <-- NEW
            elif event == "break_reset":                                 # <-- NEW
                self.log_event("Break taken — stretch timer reset")

        low_bat = (                                                         # <-- NEW
            self.latest_snap.battery_pct is not None                        # <-- NEW
            and self.latest_snap.plugged is False                           # <-- NEW
            and self.latest_snap.battery_pct <= 20                          # <-- NEW
        )                                                                   # <-- NEW
        self.dance_pose = self.dance.step(                                  # <-- NEW
            now,                                                            # <-- NEW
            dt,                                                             # <-- NEW
            self.anim.mood == "music",                                      # <-- NEW
            self.pet_height,                                                # <-- NEW
            allow_audio=(self.reflex_beat_sync and not low_bat),            # <-- NEW
        )

        if self.dance.just_sparkled:
            self.anim.burst(now, 7, 0.9, 1.0)

        # Return from #15 Edge Peek after holding for 3.4s              # <-- NEW
        if self._peek_return_pos is not None and now >= self._peek_until:  # <-- NEW
            if not self.dragging:                                       # <-- NEW
                self.glide_to(self._peek_return_pos.x(), self._peek_return_pos.y(), 0.8)  # <-- NEW
            self._peek_return_pos = None                                # <-- NEW

        # Step #12/#13/#15 Life Engine & #14 Interact Engine            # <-- NEW
        is_busy = (                                                     # <-- NEW
            self.dragging                                               # <-- NEW
            or self.glide_dur > 0                                       # <-- NEW
            or self.anim.emotion_active(now)                            # <-- NEW
            or self.interact.drop_hover                                 # <-- NEW
            or self._peek_return_pos is not None                        # <-- NEW
        )                                                               # <-- NEW
        self.life_pose, life_evt = self.life.step(                      # <-- NEW
            now=now,                                                    # <-- NEW
            dt=dt,                                                      # <-- NEW
            h=self.pet_height,                                          # <-- NEW
            mood=self.anim.mood,                                        # <-- NEW
            roam_mode=self.roam_mode,                                   # <-- NEW
            is_busy=is_busy,                                            # <-- NEW
            idle_sec=get_windows_idle_seconds(),                        # <-- NEW
        )                                                               # <-- NEW
        if life_evt:                                                    # <-- NEW
            etype = life_evt.get("type")                                # <-- NEW
            if etype == "late_yawn":                                    # <-- NEW
                self.react_from_ai({                                    # <-- NEW
                    "emotion": "yawn",                                  # <-- NEW
                    "speech": life_evt.get("speech", ""),               # <-- NEW
                    "duration": 4.5,                                    # <-- NEW
                })                                                      # <-- NEW
                self.log_event("Late-night sleepy yawn")                # <-- NEW
            elif etype == "sneeze_burst":                               # <-- NEW
                self.anim.burst(now, 5, 0.85, 1.25)                     # <-- NEW
                if life_evt.get("speech"):                              # <-- NEW
                    self.say(life_evt["speech"], 3.2)                   # <-- NEW
                self.log_event("Spark sneeze!")                         # <-- NEW
            elif etype == "peek":                                       # <-- NEW
                self._start_edge_peek(now)                              # <-- NEW

        self.interact_pose = self.interact.step(now, dt, self.pet_height)  # <-- NEW

        self.anim.step(now, dt, look_x, look_y)
        self.update()

    # -----------------------------------------------------------------------
    # Tray Menu & Mouse Input (Tray-Only Menu)
    # -----------------------------------------------------------------------
    def _refresh_tray_menu(self) -> None:
        menu = self.tray_menu
        menu.clear()
        menu.setStyleSheet("""
            QMenu {
                background-color: #16161c;
                color: #f4f4f5;
                border: 1px solid #32323e;
                border-radius: 8px;
                padding: 4px;
                font-family: 'Segoe UI';
                font-size: 12px;
            }
            QMenu::item {
                padding: 6px 18px;
                border-radius: 5px;
            }
            QMenu::item:selected {
                background-color: #2c2c38;
            }
        """)

        panel_act = QAction("Open Control Panel...", menu)
        panel_act.triggered.connect(self.open_panel)
        menu.addAction(panel_act)
        menu.addSeparator()

        mood_menu = menu.addMenu("Mood")
        for label, key in [
            ("Idle (Auto Reflexes)", "idle"),
            ("Focus Mode (Cyan)", "focus"),
            ("Music Dance", "music"),
            ("CPU Overworked", "cpu"),
            ("Tired / Low Battery", "tired"),
            ("Sleep", "sleep"),
        ]:
            act = QAction(label, mood_menu)
            act.setCheckable(True)
            act.setChecked(self.anim.mood == key)
            act.triggered.connect(lambda _=False, k=key: self.set_mood(k))
            mood_menu.addAction(act)

        move_menu = menu.addMenu("Movement")
        for label, mode in [
            ("Free Roam", "wander"),
            ("Perch on Active Window", "perch"),
            ("Stay Put", "stay"),
        ]:
            act = QAction(label, move_menu)
            act.setCheckable(True)
            act.setChecked(self.roam_mode == mode)
            act.triggered.connect(lambda _=False, m=mode: self.set_roam_mode(m))
            move_menu.addAction(act)

        cuddle_act = QAction("Cuddle (Bliss)", menu)
        cuddle_act.triggered.connect(self.trigger_cuddle)
        flee_act = QAction("Zip Across Desktop", menu)
        flee_act.triggered.connect(self.flee_cursor)

        quit_act = QAction("Quit aria", menu)
        quit_act.triggered.connect(QApplication.quit)

        menu.addSeparator()
        menu.addAction(cuddle_act)
        menu.addAction(flee_act)
        menu.addSeparator()
        menu.addAction(quit_act)

    def mousePressEvent(self, event) -> None:
        btn = event.button()
        if btn == Qt.RightButton:                   # <-- #16 Right-Click: Pin / Unpin
            self.toggle_pin()
            event.accept()
            return
        if btn == Qt.MiddleButton:                  # <-- #16 Middle-Click: Instant Cuddle
            self.trigger_cuddle()
            event.accept()
            return
        if btn == Qt.LeftButton:
            if event.modifiers() & Qt.ShiftModifier:  # Shift+Click: Toggle Focus Mode
                if self.anim.mood == "focus":
                    self.set_mood("idle", log_note="Focus mode off (Shift+Click)")
                    self.say("Back to warm flame!", 2.5)
                else:
                    self.set_mood("focus", log_note="Focus mode on (Shift+Click)")
                event.accept()
                return
            self.press_global = event.globalPosition().toPoint()
            self.drag_offset = self.press_global - self.frameGeometry().topLeft()
            self.dragging = False
            self.interact.reset_drag()
            event.accept()


    def mouseMoveEvent(self, event) -> None:
        if event.buttons() & Qt.LeftButton:
            gpos = event.globalPosition().toPoint()
            if not self.dragging and (gpos - self.press_global).manhattanLength() > 6:
                self.dragging = True
                self.glide_dur = 0.0
                self._peek_return_pos = None
            if self.dragging:
                self.move(gpos - self.drag_offset)
                if self.interact.on_drag_move(float(gpos.x()), time.perf_counter()):
                    self._on_shaken()
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if not self.dragging:
                self._on_tapped()
            self.dragging = False
            self.interact.reset_drag()
            event.accept()

    # def mouseDoubleClickEvent(self, event) -> None:  # <-- #16 Double-Click: Toggle Focus Mode
    #     if event.button() == Qt.LeftButton:
    #         self._ignore_next_release = True
    #         self.tap_times.clear()
    #         if self.anim.mood == "focus":
    #             self.set_mood("idle", log_note="Focus mode off (double-click)")
    #             self.say("Back to warm flame!", 2.5)
    #         else:
    #             self.set_mood("focus", log_note="Focus mode on (double-click)")
    #         event.accept()

    def wheelEvent(self, event) -> None:             # <-- #16 Scroll Wheel: Live Resize
        dy = event.angleDelta().y()
        if dy == 0:
            return
        step = 6.0 if dy > 0 else -6.0
        new_h = clamp(self.pet_height + step, 64.0, 148.0)
        if new_h != self.pet_height:
            self.pet_height = new_h
            self._save_timer.start()
            if self.panel and self.panel.isVisible():
                self.panel.sync_from_aria()
        event.accept()

    # --- #14 Fiery Trash Can (Drag & Drop local files to Recycle Bin) ---
    def dragEnterEvent(self, event) -> None:
        if not self.reflex_trash:
            event.ignore()
            return
        mime = event.mimeData()
        if mime.hasUrls() and any(u.isLocalFile() for u in mime.urls()):
            self.interact.drop_hover = True
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, _event) -> None:
        self.interact.drop_hover = False

    def dropEvent(self, event) -> None:
        self.interact.drop_hover = False
        if not self.reflex_trash:
            event.ignore()
            return
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if not paths:
            event.ignore()
            return
        recycled, skipped = send_files_to_recycle_bin(paths)
        now = time.perf_counter()
        if recycled:
            self.interact.start_chomp(now)
            self.anim.burst(now, 10, 0.95, 1.35)
            self.react_from_ai({
                "emotion": "proud",
                "speech": pick_chomp_quip(recycled),
                "duration": 4.2,
            })
            first = os.path.basename(recycled[0].rstrip("\\/"))
            label = first if len(recycled) == 1 else f"{len(recycled)} items"
            self.log_event(f"Recycled {label}")
            event.acceptProposedAction()
        elif skipped:
            self.react_from_ai({
                "emotion": "startled",
                "speech": "Whoa—that looks too important to recycle!",
                "duration": 3.5,
            })
            event.ignore()

    def _on_tapped(self) -> None:
        now = time.perf_counter()
        self.tap_times = [t for t in self.tap_times if now - t < 3.5]
        self.tap_times.append(now)

        if self.anim.mood == "sleep":
            self.wake_up("Woken by a tap")
            return

        if len(self.tap_times) >= 4:
            self.tap_times.clear()
            self.anim.emote("angry", 2.8)
            self.say("Hey! Four pokes is the limit—hands off!", 4.0)
            self.log_event("Got poked too many times and fled")
            self.flee_cursor()
        elif len(self.tap_times) == 3:
            self.anim.emote("frustrated", 1.8)
            self.say("Easy on the tapping, boss...", 2.8)
        else:
            self.anim.emote("giggle", 1.2)

    # -----------------------------------------------------------------------
    # Rendering (with DanceEngine + 3D Spin Face Wrap + Safe Painter Cleanup)
    # -----------------------------------------------------------------------
    def paintEvent(self, _event) -> None:
        now = time.perf_counter()
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(Qt.NoPen)

            a = self.anim.look.copy()               # <-- NEW (safe non-destructive copy)
            self.life.apply_to_look(a)              # <-- NEW (#12 & #13 tint/lids/grey)
            self.interact.apply_to_look(a)
            h = self.pet_height
            r = h * 0.30 * a.size

            x = 0.0
            y = a.y * h
            sx = 1.0
            sy = 1.0
            rot = 0.0
            glow = a.glow

            breath = math.sin(now * 1.6)
            y += breath * h * 0.014
            sx += breath * 0.015
            sy -= breath * 0.015
            glow *= 0.94 + 0.06 * breath

            # Apply dynamic dance choreography (fades cleanly to 0 when not dancing)
            dp = self.dance_pose
            x += dp.x
            y += dp.y
            sx *= dp.sx
            sy *= dp.sy
            rot += dp.rot
            glow += dp.glow_boost

            # Apply #12/#13/#15 Life & #14 Chomp transforms             # <-- NEW
            lp = self.life_pose
            ip = self.interact_pose
            x += lp.x + ip.x
            y += lp.y + ip.y
            sx *= lp.sx * ip.sx
            sy *= lp.sy * ip.sy
            rot += lp.rot + ip.rot                                 # <-- NEW
            glow += lp.glow_delta + ip.glow_delta                       # <-- NEW
            a.wide = clamp(max(a.wide, lp.wide_boost, ip.wide_boost), 0.0, 1.0)

            if self.anim.mood == "cpu":
                y += math.sin(now * 38.0) * h * 0.008
                pant = math.sin(now * 9.0) * 0.035
                sx += pant
                sy -= pant

            feeling = self.anim.emotion_active(now)
            if feeling and self.anim.emotion:
                e = now - self.anim.emotion_at
                fade = 1.0 - ease_smooth((e - self.anim.emotion_life + 0.3) / 0.3)
                emo = self.anim.emotion
                if emo == "angry":
                    x += math.sin(e * 46.0) * h * 0.03 * fade
                    sy -= 0.04 * fade
                elif emo == "frustrated":
                    y += h * 0.04 * fade
                    sx += 0.06 * fade
                    sy -= 0.06 * fade
                elif emo == "proud":
                    y -= abs(math.sin(e * 7.0)) * h * 0.12 * fade
                elif emo == "bliss":
                    rot += math.sin(e * 3.0) * 0.12 * fade
                    y -= math.sin(e * 3.0) * h * 0.03
                elif emo == "startled":
                    if e < 0.1:
                        sy -= 0.2 * e / 0.1
                        sx += 0.14 * e / 0.1
                    else:
                        q = e - 0.1
                        sp = math.exp(-q * 6.0) * math.cos(q * 18.0)
                        sy += 0.22 * sp
                        sx -= 0.12 * sp
                        y -= h * 0.18 * max(0.0, math.sin(min(1.0, q / 0.5) * math.pi))
                elif emo == "giggle":
                    y -= abs(math.sin(e * 22.0)) * h * 0.05 * fade
                    rot += math.sin(e * 22.0) * 0.06 * fade
                elif emo == "yawn":
                    k = math.sin(clamp(e / 1.4, 0.0, 1.0) * math.pi)
                    sy += 0.14 * k
                    sx -= 0.08 * k
                elif emo == "curious":
                    rot += math.sin(clamp(e / 0.4, 0.0, 1.0) * math.pi * 0.5) * 0.22 * fade
                elif emo == "hydrate":  # <-- NEW (single calm hop over 0.7s)
                    if e < 0.70:        # <-- NEW
                        y -= math.sin((e / 0.70) * math.pi) * h * 0.16  # <-- NEW

            happy = max(a.happy, dp.happy_boost, lp.happy_boost, ip.happy_boost)  # <-- NEW
            if self.anim.stroke > 0.0:
                happy = max(happy, min(1.0, self.anim.stroke * 2.0))
                sx += 0.03 * math.sin(now * 8.0) * self.anim.stroke
            happy = clamp(happy, 0.0, 1.0)

            cx = self.center.x() + self.anim.body_x * h * 0.06 + x
            cy = self.center.y() + self.anim.body_y * h * 0.035 + y

            fl = self.anim.flare
            ph = self.anim.fphase
            n1 = math.sin(ph * 2.3) * 0.62 + math.sin(ph * 5.9 + 1.3) * 0.38
            n2 = math.sin(ph * 7.1 + 0.4) * math.sin(ph * 3.3 + 2.1)
            n3 = math.sin(ph * 6.3 + 2.7) * math.sin(ph * 4.1 + 0.9)
            n4 = math.sin(ph * 9.7 + 1.1) * 0.6 + math.sin(ph * 13.3) * 0.4

            glow_c = clamp(glow, 0.2, 1.5)
            tilt = (
                clamp(math.sin(rot) * 0.9, -0.32, 0.32)
                * clamp((1.4 - abs(rot)) / 0.8, 0.0, 1.0)
            )
            cos_t = math.cos(rot)
            body_sx = sx * (0.86 + 0.14 * abs(cos_t))
            eye_shift = math.sin(rot) * r * 0.50
            eye_scale_x = math.sqrt(max(0.05, abs(cos_t)))
            eye_alpha = clamp((cos_t + 0.15) / 0.30, 0.0, 1.0)

            tall = (0.62 + 0.38 * glow_c) * (1.0 + fl * 0.08 * n4)
            lean = (
                0.07 + fl * 0.20 * n1 + self.anim.body_x * 0.12
                + tilt * 0.4 + self.anim.move_lean + dp.flame_lean
            )
            lick = (0.55 + 0.45 * clamp(glow_c, 0.2, 1.3)) * min(1.15, tall)

            love = 0.0
            if now - self.anim.love_at < 1.6:
                love = 0.35 * math.sin(min(1.0, (now - self.anim.love_at) / 1.6) * math.pi)

            base_col = flame_tint(FLAME_HALO_COLOR, a, love, 0.5)

            # 0. Dance Back Layer (rhythm rings + back orbiting motes)
            self.dance.draw_back(p, cx, cy, r, h, base_col, now)

            # 1. Soft Halo
            p.save()
            p.translate(cx + lean * 0.3 * r, cy - 0.35 * r)
            halo_rgb = flame_tint(FLAME_HALO_COLOR, a, love, 0.7)
            halo_rx = 1.95 * r
            halo_ry = 2.45 * r * (0.75 + 0.25 * tall)
            halo_grad = QRadialGradient(0.0, 0.0, 1.0)
            halo_op = clamp(0.45 * glow_c, 0.0, 0.72)
            halo_grad.setColorAt(0.0, qcolor(halo_rgb, 0.85 * halo_op))
            halo_grad.setColorAt(0.45, qcolor(halo_rgb, 0.30 * halo_op))
            halo_grad.setColorAt(1.0, qcolor(halo_rgb, 0.0))
            halo_brush = QBrush(halo_grad)
            ht_xf = QTransform()
            ht_xf.scale(halo_rx, halo_ry)
            halo_brush.setTransform(ht_xf)
            p.setBrush(halo_brush)
            p.drawEllipse(QPointF(0.0, 0.0), halo_rx, halo_ry)
            p.restore()

            # 2. Outer 3-Tongue Flame & Inner Bright Core
            outer_figs = [
                build_tongue_points(0.0, FLAME_CY, FLAME_RX, FLAME_HT * tall, FLAME_HB, 1.25, lean, 0.24, 0.0),
                build_tongue_points(0.40, FLAME_CY + 0.02, 0.33, 0.80 * lick * (1.0 + fl * 0.32 * n3), 0.33, 1.3, lean * 0.35 - 0.16, 0.10, 0.50),
                build_tongue_points(-0.42, FLAME_CY - 0.04, 0.35, 0.94 * lick * (1.0 + fl * 0.32 * n2), 0.35, 1.3, lean * 0.35 + 0.16, 0.10, -0.44),
            ]
            inner_figs = [
                build_tongue_points(lean * 0.08, FLAME_CY + 0.22, 0.50, tall, 0.55, 1.2, lean * 0.55 + fl * 0.05 * n2, 0.14, 0.0),
            ]
            outer_path = build_flame_path(outer_figs)
            inner_path = build_flame_path(inner_figs)

            p.save()
            p.translate(cx, cy)
            p.rotate(math.degrees(tilt))
            p.scale(body_sx, sy)

            p.save()
            p.scale(r, r)

            out_high = (FLAME_HT * tall + FLAME_HB) * 0.6
            out_grad = QRadialGradient(0.0, 0.0, 1.0, 0.0, 0.28)
            out_alpha = clamp(0.82 + 0.25 * glow_c, 0.8, 1.0)
            for idx, stop in enumerate((0.0, 0.42, 0.74, 1.0)):
                c = flame_tint(FLAME_OUT_COLORS[idx], a, love, idx / 3.0)
                out_grad.setColorAt(stop, qcolor(c, out_alpha))
            out_brush = QBrush(out_grad)
            ot = QTransform()
            ot.translate(lean * 0.25, FLAME_CY - 0.38 * tall)
            ot.scale(FLAME_RX * 1.08, out_high)
            out_brush.setTransform(ot)
            p.setBrush(out_brush)
            p.drawPath(outer_path)

            in_high = tall * 0.62 + 0.25
            in_grad = QRadialGradient(0.0, 0.0, 1.0, 0.0, 0.30)
            in_alpha = clamp(0.55 + 0.45 * glow_c, 0.5, 1.0)
            in_grad.setColorAt(0.0, qcolor(flame_tint(FLAME_IN_COLORS[0], a, love, 0.0), in_alpha))
            in_grad.setColorAt(0.55, qcolor(flame_tint(FLAME_IN_COLORS[1], a, love, 1.0 / 6.0), 0.96 * in_alpha))
            in_grad.setColorAt(1.0, qcolor(flame_tint(FLAME_IN_COLORS[2], a, love, 2.0 / 6.0), 0.0))
            in_brush = QBrush(in_grad)
            it = QTransform()
            it.translate(lean * 0.20, FLAME_CY + 0.16)
            it.scale(0.56, in_high)
            in_brush.setTransform(it)
            p.setBrush(in_brush)
            p.drawPath(inner_path)
            p.restore()

            # 3. Expressive Eyes (with 3D spin wrapping)
            ink_col = rgb_mix(base_col, (0.016, 0.047, 0.055), 0.86)
            ex = r * FLAME_EYE_X
            ey = r * FLAME_EYE_Y
            ew = r * 0.17
            eh = r * 0.44

            if eye_alpha > 0.01:
                for side in (-1.0, 1.0):
                    eye_path, eye_top, eye_open, eye_half = build_eye_path(
                        side, ew, eh, a, happy, self.anim.blink
                    )
                    p.save()
                    p.translate(
                        side * ex * eye_scale_x + eye_shift + self.anim.eye_x * r * 0.17,
                        ey + self.anim.eye_y * r * 0.13,
                    )
                    p.scale(eye_scale_x, 1.0)
                    p.rotate(math.degrees(side * a.squeeze * 0.42))
                    p.setBrush(qcolor(ink_col, eye_alpha))
                    p.drawPath(eye_path)
                    if eye_open > ew * 0.7:
                        glint_alpha = clamp((eye_open - ew * 0.7) / (ew * 0.5), 0.0, 1.0) * 0.85 * eye_alpha
                        glint = ew * 0.19
                        p.setBrush(qcolor((1.0, 1.0, 1.0), glint_alpha))
                        p.drawEllipse(QPointF(-eye_half * 0.22, eye_top + eye_open * 0.28), glint, glint)
                    p.restore()

                if happy > 0.5:
                    p.setBrush(qcolor((1.0, 0.51, 0.588), 0.35 * happy * eye_alpha))
                    for side in (-1.0, 1.0):
                        p.drawEllipse(
                            QPointF(side * r * 0.50 * eye_scale_x + eye_shift, ey + r * 0.26),
                            r * 0.13 * eye_scale_x,
                            r * 0.08,
                        )

            p.restore()

            # 4. Particles
            p.save()
            p.translate(cx, cy)

            for sp in self.anim.sparks:
                k = (now - sp.at) / sp.life
                if 0.0 <= k < 1.0:
                    d = r * (1.1 + k * 1.7 * sp.speed)
                    dot = max(1.0, h * 0.03 * (1.0 - k * 0.5))
                    p.setBrush(qcolor(rgb_mix(base_col, (1.0, 1.0, 1.0), 0.5), 1.0 - k))
                    p.drawEllipse(QPointF(math.cos(sp.angle) * d, math.sin(sp.angle) * d), dot, dot)

            for ht in self.anim.hearts:
                k = (now - ht.at) / ht.life
                if 0.0 <= k < 1.0:
                    size = h * 0.15 * (1.0 - k * 0.3)
                    p.save()
                    p.translate(ht.x * r + math.sin(k * 6.0) * r * 0.1, -r * (1.6 + k * 1.8))
                    p.scale(size, size)
                    p.setBrush(qcolor((1.0, 0.435, 0.612), 1.0 - k))
                    p.drawPath(self.heart_path)
                    p.restore()

            for pf in self.anim.puffs:
                k = (now - pf.at) / pf.life
                if 0.0 <= k < 1.0:
                    col = (1.0, 0.549, 0.471) if pf.steam else (0.667, 0.706, 0.729)
                    px = pf.x * r * 1.4 + ((1.0 if pf.x > 0 else -1.0) * k * r * 0.8 if pf.steam else 0.0)
                    py = -r * (1.5 + k * 1.3)
                    big = r * (0.14 + k * 0.14)
                    p.setBrush(qcolor(col, 0.7 * (1.0 - k)))
                    p.drawEllipse(QPointF(px, py), big, big)

            if self.anim.mood == "sleep":
                pen = QPen(qcolor(rgb_mix(base_col, (1.0, 1.0, 1.0), 0.6), 0.85), max(1.4, h * 0.035))
                pen.setCapStyle(Qt.RoundCap)
                for i in range(2):
                    k = ((now + i * 1.2) % 2.4) / 2.4
                    sz = h * (0.12 + 0.08 * k)
                    zx = h * 0.32 + k * h * 0.25
                    zy = -h * 0.35 - k * h * 0.45 - sz
                    pen.setColor(qcolor(rgb_mix(base_col, (1.0, 1.0, 1.0), 0.6), math.sin(k * math.pi) * 0.9))
                    p.setPen(pen)
                    p.drawLine(QPointF(zx, zy), QPointF(zx + sz, zy))
                    p.drawLine(QPointF(zx + sz, zy), QPointF(zx, zy + sz))
                    p.drawLine(QPointF(zx, zy + sz), QPointF(zx + sz, zy + sz))

            p.restore()

            # 4.5 Dance Front Layer (front orbiting motes + floating music notes)
            self.dance.draw_front(p, cx, cy, r, h, base_col, now)

            # 4.8 Screenshot Camera Flash                               # <-- NEW
            self.flash_fx.draw(p, cx, cy, r, now)

            # 4.9 Life (?) & Interact (Drop Ring / Pin Dot) Overlays    # <-- NEW
            self.life.draw_overlays(p, cx, cy, r, h, now)               # <-- NEW
            self.interact.draw_overlays(                                # <-- NEW
                p, cx, cy, r, h, self.roam_mode == "stay", now          # <-- NEW
            )

            # 5. Speech Bubble
            if self.show_bubbles and self.speech_text:
                self._draw_speech_bubble(p, cx, cy - r * 2.05)
        finally:
            p.end()

    def _draw_speech_bubble(self, p: QPainter, anchor_x: float, bottom_y: float) -> None:
        p.save()
        font = QFont("Segoe UI", 9)
        p.setFont(font)
        fm = QFontMetrics(font)
        max_w = 235
        flags = int(Qt.TextWordWrap)
        text_rect = fm.boundingRect(QRect(0, 0, max_w, 120), flags, self.speech_text)
        pad_x, pad_y = 12, 8
        bw = text_rect.width() + pad_x * 2
        bh = text_rect.height() + pad_y * 2

        bx = clamp(anchor_x - bw * 0.5, 8.0, self.width() - bw - 8.0)
        by = max(6.0, bottom_y - bh - 10.0)
        rect = QRectF(bx, by, bw, bh)

        p.setPen(QPen(QColor(82, 82, 91, 215), 1.0))
        p.setBrush(QColor(20, 20, 24, 238))
        p.drawRoundedRect(rect, 11.0, 11.0)

        tip_x = clamp(anchor_x, bx + 16.0, bx + bw - 16.0)
        tri = QPainterPath()
        tri.moveTo(tip_x - 6.0, by + bh - 0.5)
        tri.lineTo(tip_x, by + bh + 6.5)
        tri.lineTo(tip_x + 6.0, by + bh - 0.5)
        p.setPen(Qt.NoPen)
        p.drawPath(tri)

        p.setPen(QColor(244, 244, 245))
        p.drawText(
            QRectF(bx + pad_x, by + pad_y, text_rect.width() + 6, text_rect.height() + 4),
            flags,
            self.speech_text,
        )
        p.restore()


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    aria = ariaCompanion()
    app.aboutToQuit.connect(aria.sensors.stop)
    app.aboutToQuit.connect(aria.dance.shutdown)
    app.aboutToQuit.connect(aria.net_watcher.stop)
    aria.show()
    sys.exit(app.exec())