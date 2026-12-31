"""
Aria — Free-roaming Windows Desktop Flame Companion
Body + Tray Menu + Dark Bento Control Panel + Context Awareness + Living Flame Physics
+ Windows Power Saver Eco Mode + Occasional Expressive Ember Hands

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
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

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
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from modules.aria_context import ContextEngine, ReelsGuard
from modules.aria_dance import DanceEngine
from modules.aria_interact import (
    InteractEngine,
    pick_chomp_quip,
    pick_dizzy_quip,
    send_files_to_recycle_bin,
)
from modules.aria_life import LifeEngine, NetWatcher, OFFLINE_QUIPS, ONLINE_QUIPS
from modules.aria_panel import AriaControlPanel
from modules.aria_physics import PhysicsEngine
from modules.aria_screenshot import FlashEffect, ScreenshotWatcher, pick_screenshot_quip
from modules.aria_sensors import SystemSnapshot, ariaSensorWorker
from modules.aria_wellness import StretchWaterGuard, pick_stretch_quip
from modules.aria_game import GameEngine, GamePose
from modules.aria_voice import VoiceEngine
from modules.aria_talk import (
    AriaWakeListener,
    GlobalHotkeyThread,
    MOD_ALT,
    MOD_CONTROL,
    TalkEngine,
    TalkPose,
    pick_wake_quip,
)
from modules.aria_brain import AriaBrain
from modules.aria_chat import AriaChatWindow

SETTINGS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "modules.aria_settings.json")

# Single source of truth for all persisted settings.
DEFAULT_SETTINGS: Dict[str, Any] = {
    "pet_height": 108.0,
    "roam_mode": "wander",        # "wander", "perch", "stay"
    "roam_interval": 20.0,
    "auto_sleep_sec": 0,
    "show_bubbles": True,
    "track_cursor": True,
    "voice_enabled": True,
    "voice_volume": 80,
    "allow_input_control": True,
    "wake_enabled": False,
    "reflex_battery": True,
    "reflex_power_saver": True,   # Windows Power Saver -> Eco Ember (15 FPS)
    "reflex_load": True,
    "reflex_music": True,
    "reflex_beat_sync": True,
    "reflex_screenshot": True,
    "reflex_time_rhythm": True,
    "reflex_wifi": True,
    "reflex_trash": True,
    "reflex_quirks": True,
    "reflex_wisdom": True,
    "ctx_fullscreen_hide": True,  # Hide on playing FS video; shrink on FS apps
    "ctx_auto_focus": True,       # Auto-Focus on code/study apps + Flow-State Halo
    "ctx_lecture_mode": True,     # Lecture/video chill mode
    "fx_physics": True,           # Drag inertia, ember trail, gravity drop bounce
    "fx_hands": True,             # Occasional expressive ember hands
    "stretch_guard_on": True,
    "ctx_reels_guard": True,
    "stretch_interval_min": 50,
}

SETTING_BOUNDS: Dict[str, Tuple[float, float]] = {
    "pet_height": (64.0, 148.0),
    "roam_interval": (6.0, 60.0),
    "stretch_interval_min": (10, 180),
}

VALID_ROAM_MODES = ("wander", "perch", "stay")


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
# Look, Mood & Shared Pose Composition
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


@dataclass
class ComposedPose:
    """Unified transform accumulator across all feature modules."""
    x: float = 0.0
    y: float = 0.0
    sx: float = 1.0
    sy: float = 1.0
    rot: float = 0.0
    flame_lean: float = 0.0
    glow_delta: float = 0.0
    happy_boost: float = 0.0
    wide_boost: float = 0.0

    def combine(self, poses: Iterable[Any]) -> "ComposedPose":
        for pose in poses:
            if pose is None:
                continue
            self.x += getattr(pose, "x", 0.0)
            self.y += getattr(pose, "y", 0.0)
            self.sx *= getattr(pose, "sx", 1.0)
            self.sy *= getattr(pose, "sy", 1.0)
            self.rot += getattr(pose, "rot", 0.0)
            self.flame_lean += getattr(pose, "flame_lean", 0.0)
            self.glow_delta += getattr(pose, "glow_delta", 0.0) + getattr(pose, "glow_boost", 0.0)
            self.happy_boost = max(self.happy_boost, getattr(pose, "happy_boost", 0.0))
            self.wide_boost = max(self.wide_boost, getattr(pose, "wide_boost", 0.0))
        return self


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
        look.cool = 0.0
        look.warm = 0.30
        look.glow = 1.15
        look.size = 1.06


# ---------------------------------------------------------------------------
# Particles & Core Animation State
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


class AriaAnim:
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

    def step(
        self,
        now: float,
        dt: float,
        look_x: float,
        look_y: float,
        eco_mode: bool = False,
    ) -> None:
        dt = clamp(dt, 0.0, 0.12)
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
            self.gust_len = random.uniform(1.6, 2.4) if (sleepy or eco_mode) else random.uniform(0.7, 1.3)
            self.gust_at = now + self.gust_len + (
                random.uniform(5.0, 9.0) if (sleepy or eco_mode) else random.uniform(2.0, 4.5)
            )
        gust = 0.0
        if self.gust_len > 0 and (now - self.gust_start) < self.gust_len:
            k = math.sin(math.pi * (now - self.gust_start) / self.gust_len)
            gust = k * k * (0.45 if (sleepy or eco_mode) else 1.0)

        lively = (
            feeling
            or self.stroke > 0.05
            or abs(self.move_lean) > 0.05
            or self.mood in ("music", "cpu")
        )
        base_flare = 0.15 if sleepy else 0.20 if eco_mode else 0.32
        wanted = max(base_flare, gust, 1.0 if lively else 0.0)
        self.flare += (wanted - self.flare) * (
            1.0 - math.exp(-dt * (10.0 if wanted > self.flare else 7.0))
        )

        speed = (
            0.45 if sleepy
            else 1.5 if self.mood == "cpu"
            else 1.2 if self.mood == "music"
            else 0.65 if eco_mode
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
    k = rgb_mix(
        k, (1.0, 0.27, 0.20), min(0.95, clamp(a.red, 0.0, 1.0) * 1.5) * (0.3 + 0.7 * edge)
    )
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
# Free-Roaming Windows Desktop Companion
# ---------------------------------------------------------------------------

class AriaCompanion(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setContextMenuPolicy(Qt.NoContextMenu)  # Tray-only menu
        self.setAcceptDrops(True)
        self.setFixedSize(340, 300)

        self.anim = AriaAnim()
        self.heart_path = build_heart_path()
        self.center = QPointF(170.0, 212.0)

        # Central config dictionary (loaded automatically from modules.aria_settings.json)
        self.cfg: Dict[str, Any] = dict(DEFAULT_SETTINGS)
        self.prev_roam_mode = "wander"
        self.load_settings()

        # Debounced settings save (for scroll resize / sliders)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self.save_settings)

        # Feature Modules
        now = time.perf_counter()
        self.dance = DanceEngine(bpm=114.0, beat_sync=self.cfg["reflex_beat_sync"])
        self.dance_pose = self.dance.idle_pose()
        self.last_song_title = ""

        self.flash_fx = FlashEffect()
        self.screenshot_watcher = ScreenshotWatcher(
            enabled=self.cfg["reflex_screenshot"], parent=self
        )
        self.screenshot_watcher.screenshot_taken.connect(self._on_screenshot_taken)

        self.stretch_guard = StretchWaterGuard(
            interval_min=self.cfg["stretch_interval_min"],
            enabled=self.cfg["stretch_guard_on"],
        )
        self.last_guard_check = now

        self.life = LifeEngine(
            enable_time_rhythm=self.cfg["reflex_time_rhythm"],
            enable_wifi=self.cfg["reflex_wifi"],
            enable_quirks=self.cfg["reflex_quirks"],
            enable_wisdom=bool(self.cfg.get("reflex_wisdom", True))
        )
        self.life_pose = self.life.step(
            now, 0.016, self.cfg["pet_height"], "idle", self.cfg["roam_mode"], True, 0.0
        )[0]

        self.interact = InteractEngine(trash_enabled=self.cfg["reflex_trash"])
        self.interact_pose = self.interact.step(now, 0.016, self.cfg["pet_height"])
        # Tip: set debug_fast=True once to test the full cycle in ~30 seconds, then set back to False
        self.reels_guard = ReelsGuard(debug_fast=False)
        self.reels_guard.enabled = bool(self.cfg.get("ctx_reels_guard", True))

        self.voice = VoiceEngine(
        enabled=bool(self.cfg.get("voice_enabled", True)),
        volume=int(self.cfg.get("voice_volume", 80)),
        base_rate=13,
        base_pitch=15,
        parent=self,
        )
        self.voice.speech_started.connect(self._on_voice_started)
        self.voice.speech_finished.connect(self._on_voice_finished)
        self.voice.speech_fallback.connect(self._on_voice_fallback)
        self._convo_active = False
        self._awaiting_voice_finish = False
        self._convo_wait_sec = 75.0  # 1.25 min silence timeout before closing mic

        self.talk = TalkEngine(enabled=bool(self.cfg.get("wake_enabled", False)))
        self.talk_pose = TalkPose()
        self.talk_listener = AriaWakeListener(
            model_paths="models/hey_aria.onnx",
            threshold=0.5,
            cooldown_sec=2.2,
            parent=self,
        )
        self.talk_listener.wake_detected.connect(self._on_wake_word)
        self.talk_listener.error_occurred.connect(self._on_wake_error)
        self.voice.speaking_changed.connect(self.talk_listener.set_muted)
        self.talk_listener.set_wake_detection(self.talk.enabled)
        self.talk_listener.set_paused(not self.talk.enabled)
        self.talk_listener.start()

        self.talk_hotkey = GlobalHotkeyThread(parent=self)
        self.talk_hotkey.triggered.connect(self._on_hotkey_listen)
        self.talk_hotkey.error_occurred.connect(self._on_wake_error)
        self.talk_hotkey.start()
        self.brain = AriaBrain(self, parent=self)
        self.brain.thinking_changed.connect(self._on_thinking_changed)
        self.brain.turn_finished.connect(self._on_brain_turn_finished)
        self.talk_listener.audio_captured.connect(self.brain.process_audio)
        self.talk_listener.capture_finished.connect(self._on_capture_finished)

        self.chat_win = AriaChatWindow(self, self.brain)
        self.chat_hotkey = GlobalHotkeyThread(
            modifiers=MOD_CONTROL | MOD_ALT,
            vk=ord("T"),
            label="Ctrl+Alt+T",
            parent=self,
        )
        self.chat_hotkey.triggered.connect(self.toggle_chat)
        self.chat_hotkey.error_occurred.connect(self._on_wake_error)
        self.chat_hotkey.start()

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.voice.shutdown)

        self.context = ContextEngine(
            enable_fullscreen_hide=self.cfg["ctx_fullscreen_hide"],
            enable_auto_focus=self.cfg["ctx_auto_focus"],
            enable_lecture_mode=self.cfg["ctx_lecture_mode"],
        )
        self.context_pose, _ = self.context.step(
            now, 0.016, set(), 0.0, "idle", False, ()
        )

        self.physics = PhysicsEngine(
            enable_physics=self.cfg["fx_physics"],
            enable_hands=self.cfg["fx_hands"],
        )
        self.physics_pose, _ = self.physics.step(
            now, 0.016, self.cfg["pet_height"], False, "idle", False, False
        )
        self.game = GameEngine()
        self.game_pose = GamePose()
        self._eco_blend = 0.0
        self._cur_timer_ms = 33
        self._hidden_for_fs = False
        self._compact_for_fs = False

        self.net_watcher = NetWatcher(enabled=self.cfg["reflex_wifi"], parent=self)
        self.net_watcher.status_changed.connect(self._on_net_status_changed)
        self.net_watcher.start()

        # Status & log
        self.activity_log: List[str] = []
        self.panel: Optional[AriaControlPanel] = None
        self.last_pet_log = 0.0
        self.auto_slept = False
        self.manual_mood_lock = False
        self.latest_snap = SystemSnapshot()

        # Speech bubble state
        self.speech_text = ""
        self.speech_at = 0.0
        self.speech_until = 0.0

        # Roaming & perching state
        self.glide_start = QPointF(0, 0)
        self.glide_target = QPointF(0, 0)
        self.glide_t0 = 0.0
        self.glide_dur = 0.0
        self.next_wander_at = now + self.cfg["roam_interval"]
        self.last_perch_check = 0.0
        self.last_perched_title = ""
        self._peek_return_pos: Optional[QPointF] = None
        self._peek_until = 0.0

        # Mouse interaction
        self.dragging = False
        self.drag_offset = QPoint()
        self.press_global = QPoint()
        self.tap_times: List[float] = []
        self.last_cursor = QCursor.pos()
        self.last_frame = now

        # Start in bottom-right above taskbar
        screen = QGuiApplication.primaryScreen().availableGeometry()
        start_x = screen.right() - self.width() + 55
        start_y = screen.bottom() - self.height() + 34
        self.move(start_x, start_y)

        # System Tray Icon
        self.tray = QSystemTrayIcon(create_flame_tray_icon(), self)
        self.tray.setToolTip("Aria — Left-click for Panel, Right-click for Menu")
        self.tray.activated.connect(self._on_tray_activated)
        self.tray_menu = QMenu(self)
        self.tray_menu.aboutToShow.connect(self._refresh_tray_menu)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.show()

        # Background Windows Sensor Thread
        self.sensors = ariaSensorWorker(cpu_limit=85, ram_limit=88, low_battery=20, parent=self)
        self.sensors.enable_battery = self.cfg["reflex_battery"]
        self.sensors.enable_power_saver = self.cfg["reflex_power_saver"]
        self.sensors.enable_load = self.cfg["reflex_load"]
        self.sensors.enable_music = self.cfg["reflex_music"]
        self.sensors.snapshot_updated.connect(self._on_sensor_snapshot)
        self.sensors.reflex_triggered.connect(self._on_sensor_reflex)
        self.sensors.start()

        # Single-point setting-to-module hook registry
        self._setting_hooks: Dict[str, Callable[[Any], None]] = {
            "roam_interval": self._hook_roam_interval,
            "show_bubbles": self._hook_show_bubbles,
            "reflex_battery": lambda v: setattr(self.sensors, "enable_battery", v),
            "reflex_power_saver": self._hook_power_saver,
            "reflex_load": lambda v: setattr(self.sensors, "enable_load", v),
            "reflex_music": lambda v: setattr(self.sensors, "enable_music", v),
            "reflex_beat_sync": self.dance.set_beat_sync_enabled,
            "reflex_screenshot": lambda v: setattr(self.screenshot_watcher, "enabled", v),
            "reflex_time_rhythm": lambda v: setattr(self.life, "enable_time_rhythm", v),
            "reflex_wifi": self._hook_wifi,
            "allow_input_control": self._hook_input_control,
            "reflex_trash": lambda v: setattr(self.interact, "trash_enabled", v),
            "reflex_quirks": lambda v: setattr(self.life, "enable_quirks", v),
            "ctx_fullscreen_hide": lambda v: setattr(self.context, "enable_fullscreen_hide", v),
            "ctx_auto_focus": lambda v: setattr(self.context, "enable_auto_focus", v),
            "ctx_lecture_mode": lambda v: setattr(self.context, "enable_lecture_mode", v),
            "fx_physics": lambda v: setattr(self.physics, "enable_physics", v),
            "fx_hands": lambda v: setattr(self.physics, "enable_hands", v),
            "stretch_guard_on": self._hook_stretch_on,
            "stretch_interval_min": self._hook_stretch_interval,
            "wake_enabled": self._hook_wake_enabled,
        }

        self.log_event("Aria woke up on your desktop")

        # Dynamic FPS loop (30 FPS normal, 15 FPS in Windows Power Saver Eco mode)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(self._cur_timer_ms)

        QTimer.singleShot(
            900,
            lambda: self.trigger_wave(
                speech="Aria online! Click the tray flame anytime for settings."
            ),
        )

    # -----------------------------------------------------------------------
    # Centralized Config & Setting Hooks
    # -----------------------------------------------------------------------
    def is_power_saver_active(self) -> bool:
        return bool(self.cfg["reflex_power_saver"] and self.latest_snap.power_saver)

    def _sync_fps_for_power_mode(self) -> None:
        target_ms = 66 if self.is_power_saver_active() else 33
        if target_ms != self._cur_timer_ms:
            self._cur_timer_ms = target_ms
            self.timer.setInterval(target_ms)

    def _coerce_setting(self, key: str, value: Any) -> Any:
        default = DEFAULT_SETTINGS[key]
        if isinstance(default, bool):
            val = bool(value)
        elif isinstance(default, int):
            val = int(value)
        elif isinstance(default, float):
            val = float(value)
        else:
            val = str(value)

        if key in SETTING_BOUNDS:
            lo, hi = SETTING_BOUNDS[key]
            val = type(default)(clamp(val, lo, hi))
        if key == "roam_mode" and val not in VALID_ROAM_MODES:
            val = default
        return val

    def load_settings(self) -> None:
        if not os.path.exists(SETTINGS_PATH):
            return
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if not isinstance(saved, dict):
                return
            for key in DEFAULT_SETTINGS:
                if key in saved:
                    try:
                        self.cfg[key] = self._coerce_setting(key, saved[key])
                    except Exception:
                        pass
        except Exception:
            pass

    def save_settings(self) -> None:
        try:
            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, indent=2)
        except Exception:
            pass

    def set_setting(self, key: str, value: Any, *, debounced: bool = False) -> None:
        if key not in DEFAULT_SETTINGS:
            return
        val = self._coerce_setting(key, value)
        self.cfg[key] = val

        hook = self._setting_hooks.get(key)
        if hook is not None:
            hook(val)

        if debounced:
            self._save_timer.start()
        else:
            self.save_settings()

        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

        if key == "reflex_wisdom":
         self.life.enable_wisdom = bool(value)

        if key == "voice_enabled":
         self.voice.enabled = bool(value)
         if not self.voice.enabled:
             self.voice.stop()
        elif key == "voice_volume":
            self.voice.set_volume(int(value))

        if key == "ctx_reels_guard":
         self.reels_guard.enabled = bool(value)
         if not self.reels_guard.enabled:
             self.reels_guard.overlay.stop_blocking()
             if getattr(self, "_rg_home_pos", None) is not None:
                 hx, hy = self._rg_home_pos
                 self.move(hx, hy)
                 self._rg_home_pos = None

    def _hook_roam_interval(self, val: float) -> None:
        self.next_wander_at = time.perf_counter() + float(val)

    def _hook_show_bubbles(self, enabled: bool) -> None:
        if not enabled:
            self.speech_text = ""

    def _hook_power_saver(self, enabled: bool) -> None:
        self.sensors.enable_power_saver = enabled
        self._sync_fps_for_power_mode()

    def _hook_wifi(self, enabled: bool) -> None:
        self.life.enable_wifi = enabled
        self.net_watcher.enabled = enabled

    def _hook_stretch_on(self, enabled: bool) -> None:
        self.stretch_guard.enabled = enabled
        if not enabled:
            self.stretch_guard.reset()

    def _hook_stretch_interval(self, mins: int) -> None:
        self.stretch_guard.set_interval_minutes(mins)
        self.stretch_guard.reset()
        self.log_event(f"Break timer set to {mins} min")

    def _hook_wake_enabled(self, enabled: bool) -> None:
        self.talk.enabled = enabled
        self.talk_listener.set_wake_detection(enabled)
        if not enabled:
            self.talk.end_listening()
        self._sync_wake_pause()
        self.log_event("Always-on 'Hey Aria' ON" if enabled else "Mic set to Hotkey (Ctrl+Alt+A)")

    def _hook_input_control(self, enabled: bool) -> None:
        if hasattr(self, "brain"):
            self.brain.controller.enabled = bool(enabled)
        self.log_event("Keyboard & UI control ON" if enabled else "Keyboard & UI control LOCKED")
        
    def _sync_wake_pause(self) -> None:
        if not hasattr(self, "talk_listener"):
            return
        auto_pause = self.is_power_saver_active() or self._hidden_for_fs
        self.talk.auto_paused = auto_pause
        want_mic = (self.talk.enabled or self.talk.is_listening or self._convo_active) and not auto_pause
        self.talk_listener.set_paused(not want_mic)

    def _trigger_listen_session(self, source: str = "hotkey", score: float = 0.0) -> None:
        now = time.perf_counter()
        prev_mood = self.anim.mood
        if prev_mood == "sleep":
            self.anim.mood = "idle"
            self.manual_mood_lock = False
            self.auto_slept = False

        self._convo_active = True
        self._awaiting_voice_finish = False
        self.talk.in_conversation = True
        self.talk.trigger_wake(now, listen_duration=self._convo_wait_sec + 5.0)
        self.talk_listener.start_capture(wait_sec=self._convo_wait_sec)
        self._sync_wake_pause()

        self.anim.emote("startled" if prev_mood == "sleep" else "curious", 2.2)
        self.anim.burst(now, 8, 0.85, 1.15)
        self.physics.trigger_hands("wave", now, 1.55)

        period = self.life.time_period_name()
        reply = pick_wake_quip(mood=prev_mood, time_period=period)
        self._show_bubble(reply, duration=4.0)

        note = (
            f"Heard 'Hey Aria' ({score:.2f})"
            if source == "wake"
            else f"Started conversation ({self.talk.hotkey_label})"
        )
        self.log_event(note)

        if self.chat_win.isVisible():
            self.chat_win.refresh_status()
        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def _resume_convo_listen(self) -> None:
        if not self._convo_active or self.anim.mood == "sleep":
            return
        if self.talk.is_listening or self.talk.is_thinking:
            return
        if hasattr(self, "voice") and self.voice.is_speaking:
            return
        now = time.perf_counter()
        self.talk.continue_listening(now, listen_duration=self._convo_wait_sec + 5.0)
        self.talk_listener.start_capture(wait_sec=self._convo_wait_sec)
        self._sync_wake_pause()
        if self.chat_win.isVisible():
            self.chat_win.refresh_status()
        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def end_conversation(self, reason: str = "Conversation ended", announce: bool = False) -> None:
        if not self._convo_active and not self.talk.is_listening:
            return
        self._convo_active = False
        self._awaiting_voice_finish = False
        self.talk.in_conversation = False
        self.talk.end_listening()
        self.talk_listener.cancel_capture()
        self._sync_wake_pause()
        if announce:
            self._show_bubble("Standing by—press Ctrl+Alt+A anytime!", duration=3.2)
        self.log_event(reason)
        if hasattr(self, "chat_win") and self.chat_win.isVisible():
            self.chat_win.refresh_status()
        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def _on_capture_finished(self, got_speech: bool) -> None:
        self.talk.end_listening()
        if not got_speech and self._convo_active:
            self.end_conversation("Conversation timed out (idle)", announce=True)
            return
        self._sync_wake_pause()
        if hasattr(self, "chat_win") and self.chat_win.isVisible():
            self.chat_win.refresh_status()
        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def _on_brain_turn_finished(self, source: str) -> None:
        if not self._convo_active or source != "voice":
            return
        if not self._awaiting_voice_finish:
            QTimer.singleShot(700, self._resume_convo_listen)

    def _on_thinking_changed(self, active: bool) -> None:
        self.talk.set_thinking(active, time.perf_counter())
        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def toggle_chat(self) -> None:
        self.chat_win.toggle_near_aria()

    def _on_wake_word(self, name: str, score: float) -> None:
        self._trigger_listen_session(source="wake", score=score)

    def _on_hotkey_listen(self) -> None:
        if self._convo_active or self.talk.is_listening:
            self.end_conversation("Stopped conversation (hotkey)", announce=True)
            return
        self._trigger_listen_session(source="hotkey")

    def _on_wake_error(self, msg: str) -> None:
        self.talk.last_error = msg
        print(f"[Aria Talk] {msg}", flush=True)
        self.log_event("Wake word unavailable (check model/mic)")
        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def shutdown_modules(self) -> None:
        self.sensors.stop()
        self.dance.shutdown()
        self.net_watcher.stop()
        if hasattr(self, "talk_hotkey"):
            self.talk_hotkey.stop()
        if hasattr(self, "chat_hotkey"):
            self.chat_hotkey.stop()
        if hasattr(self, "talk_listener"):
            self.talk_listener.stop()
        if hasattr(self, "brain"):
            self.brain.shutdown()
        if hasattr(self, "chat_win"):
            self.chat_win.close()

    # -----------------------------------------------------------------------
    # Activity Log & Panel
    # -----------------------------------------------------------------------
    def log_event(self, text: str) -> None:
        stamp = datetime.now().strftime("%I:%M %p").lstrip("0")
        self.activity_log.append(f"{stamp}  ·  {text}")
        if len(self.activity_log) > 30:
            self.activity_log = self.activity_log[-30:]
        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def open_panel(self) -> None:
        if self.panel is None:
            self.panel = AriaControlPanel(self)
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
        now = time.perf_counter()
        mood = payload.get("mood")
        if mood in MOOD_LOOKS:
            self.anim.mood = mood

        emotion = payload.get("emotion")
        if emotion in EMOTION_LIFE:
            self.anim.emote(emotion)
            # Trigger occasional ember hands naturally on matching emotions
            if emotion in ("proud", "bliss"):
                self.physics.trigger_hands("cheer", now, 1.55)
            elif emotion == "hydrate":
                self.physics.trigger_hands("stretch", now, 1.9)
            elif emotion == "startled":
                self.physics.trigger_hands("shield", now, 1.1)

        move_cmd = payload.get("move")
        if move_cmd == "flee_cursor":
            self.flee_cursor()
        elif move_cmd == "wander":
            self.glide_to_random_spot()
        elif move_cmd == "perch":
            self.try_perch_on_active_window()
        elif move_cmd == "corner":
            screen = QGuiApplication.primaryScreen().availableGeometry()
            self.glide_to(
                screen.right() - self.width() + 55,
                screen.bottom() - self.height() + 34,
                1.1,
            )

        speech = payload.get("speech", "")
        duration = float(payload.get("duration", 5.0))
        if speech:
            self.say(speech, duration)

        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def trigger_wave(self, speech: str = "Hey there, boss!") -> None:
        now = time.perf_counter()
        if self.anim.mood == "sleep":
            self.anim.mood = "idle"
            self.manual_mood_lock = False
            self.auto_slept = False
        self.anim.emote("smile", 1.8)
        self.physics.trigger_hands("wave", now, 1.85)
        if speech:
            self.say(speech, 4.2)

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
        self._sync_fps_for_power_mode()

        # Feature #10: Track-change spin + log note
        if self.cfg["reflex_music"] and snap.music_playing and snap.media_title:
            if self.last_song_title and snap.media_title != self.last_song_title:
                if self.anim.mood == "music":
                    self.dance.trigger_track_change(time.perf_counter())
                short = (
                    snap.media_title[:32] + "…"
                    if len(snap.media_title) > 32
                    else snap.media_title
                )
                self.log_event(f"Next track: {short}")
            self.last_song_title = snap.media_title
        elif not snap.music_playing:
            self.last_song_title = ""

        if self.manual_mood_lock or self.auto_slept or self.context.auto_focus_owned:
            if self.panel and self.panel.isVisible():
                self.panel.sync_from_aria()
            return

        target = self._compute_auto_mood(snap)
        if self.anim.mood != target:
            self.anim.mood = target

        if self.panel and self.panel.isVisible():
            self.panel.sync_from_aria()

    def _compute_auto_mood(self, snap: SystemSnapshot) -> str:
        if self.cfg["reflex_load"] and snap.busy_reason:
            return "cpu"
        if (
            self.cfg["reflex_battery"]
            and snap.battery_pct is not None
            and snap.plugged is False
            and snap.battery_pct <= 20
        ):
            return "tired"
        if self.cfg["reflex_music"] and snap.music_playing:
            return "music"
        return "idle"

    def _show_bubble(self, text: str, duration: float = 5.0) -> None:
        if not text or not self.cfg.get("show_bubbles", True):
            return
        now = time.perf_counter()
        self.speech_text = text
        self.speech_at = now
        self.speech_until = now + max(1.5, duration)

    def _on_voice_started(self, text: str, duration: float) -> None:
        # Hold the bubble open while audio is playing (closed cleanly on speech_finished)
        self._show_bubble(text, max(duration, 25.0))

    def _on_voice_finished(self) -> None:
        self._awaiting_voice_finish = False
        if self.speech_text:
            self.speech_until = min(self.speech_until, time.perf_counter() + 1.0)
        if self._convo_active:
            QTimer.singleShot(450, self._resume_convo_listen)

    def _on_voice_fallback(self, text: str, duration: float = 5.0) -> None:
        self._awaiting_voice_finish = False
        self._show_bubble(text, duration)
        if self._convo_active:
            QTimer.singleShot(700, self._resume_convo_listen)

    def say(self, text: str, duration: float = 5.0, force_voice: bool = False) -> None:
        if not text:
            return
        if hasattr(self, "voice"):
            ctx_txt = self.context.status_text() if hasattr(self, "context") else ""
            music_on = (
                self.anim.mood == "music"
                or bool(getattr(getattr(self, "latest_snap", None), "music_playing", False))
                or text.startswith(("Vibing to ", "Ooh, music!", "Nice track"))
            )
            suppress_voice = (
                not force_voice
                and (
                    self.anim.mood == "focus"
                    or music_on
                    or any(k in ctx_txt for k in ("Focus", "Flow"))
                )
            )

            cur_emo = getattr(self.anim, "emotion", "") or self.anim.mood
            handled_by_voice = self.voice.speak(
                text,
                emotion=cur_emo,
                suppress=suppress_voice,
                offline=bool(getattr(self.life, "is_offline", False)),
                duration=duration,
            )
            if handled_by_voice:
                self._awaiting_voice_finish = True
                return
        self._awaiting_voice_finish = False
        self._show_bubble(text, duration)

    def set_mood(self, mood: str, log_note: Optional[str] = None) -> None:
        if mood not in MOOD_LOOKS:
            return
        self.anim.mood = mood
        self.manual_mood_lock = mood in ("focus", "sleep")
        if mood != "focus":
            self.context.auto_focus_owned = False
        self.auto_slept = False
        if mood == "sleep":
            self.glide_dur = 0.0
            self.physics.cancel_drop()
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
        self.physics.trigger_hands("wave", time.perf_counter(), 1.5)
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
        self.log_event("You cuddled Aria")

    def trigger_stretch_reminder(self, is_test: bool = False) -> None:
        if self.anim.mood == "sleep":
            if not is_test:
                return
            self.anim.mood = "idle"
            self.manual_mood_lock = False
            self.auto_slept = False
        mins = self.cfg["stretch_interval_min"]
        self.react_from_ai({
            "emotion": "hydrate",
            "speech": pick_stretch_quip(mins),
            "duration": 6.0,
        })
        note = (
            "Tested stretch & water reminder"
            if is_test
            else f"Stretch & water reminder ({mins}m active)"
        )
        self.log_event(note)

    def _on_screenshot_taken(self, source: str = "clipboard") -> None:
        if self.anim.mood == "sleep" and source != "test":
            return
        now = time.perf_counter()
        self.flash_fx.trigger(now)
        self.anim.burst(now, 6, 0.7, 1.1)
        self.react_from_ai({
            "emotion": "startled",
            "speech": pick_screenshot_quip(),
            "duration": 3.8,
        })
        note = "Tested screenshot flash" if source == "test" else "Caught in a screenshot!"
        self.log_event(note)

    def _on_net_status_changed(self, online: bool) -> None:
        self.life.set_offline(not online)
        if self.anim.mood == "sleep":
            self.log_event("Internet reconnected" if online else "Internet dropped")
            return
        if online:
            now = time.perf_counter()
            self.anim.burst(now, 8, 0.9, 1.15)
            self.physics.trigger_hands("wave", now, 1.6)
            self.react_from_ai({
                "emotion": "proud",
                "speech": random.choice(ONLINE_QUIPS),
                "duration": 3.8,
            })
            self.log_event("Wi-Fi / hotspot reconnected")
        else:
            self.react_from_ai({
                "emotion": "curious",
                "speech": random.choice(OFFLINE_QUIPS),
                "duration": 4.2,
            })
            self.log_event("Wi-Fi / hotspot dropped")

    def _start_edge_peek(self, now: float) -> None:
        screen = QGuiApplication.primaryScreen().availableGeometry()
        self._peek_return_pos = QPointF(self.x(), self.y())
        on_left = self.x() + self.center.x() < screen.center().x()
        tx = (
            screen.left() - self.center.x() + 26
            if on_left
            else screen.right() - self.center.x() - 26
        )
        ty = clamp(self.y(), screen.top() + 30, screen.bottom() - self.height() + 20)
        self.glide_to(tx, ty, 0.85)
        self.anim.emote("curious", 3.6)
        self._peek_until = now + 3.4
        self.next_wander_at = now + self.cfg["roam_interval"]
        self.log_event("Peeked out from the screen edge")

    def toggle_pin(self) -> None:
        if self.cfg["roam_mode"] != "stay":
            self.prev_roam_mode = self.cfg["roam_mode"]
            self.cfg["roam_mode"] = "stay"
            self.glide_dur = 0.0
            self.physics.cancel_drop()
            self._peek_return_pos = None
            self.save_settings()
            self.anim.emote("smile", 1.1)
            self.say("Pinned right here!", 2.2)
            self.log_event("Pinned in place (right-click)")
        else:
            target = self.prev_roam_mode if self.prev_roam_mode in ("wander", "perch") else "wander"
            self.set_roam_mode(target)
            self.say("Unpinned—free to roam!", 2.2)
        if self.panel and self.panel.isVisible():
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
        self.log_event("Got shaken dizzy!")

    def start_mini_game(self, via_poke: bool = False) -> None:
        now = time.perf_counter()
        if self.anim.mood == "sleep":
            self.anim.mood = "idle"
            self.manual_mood_lock = False
            self.auto_slept = False
        self.glide_dur = 0.0
        self.physics.cancel_drop()
        self._peek_return_pos = None
        evt = self.game.start(now, self.x(), self.y(), via_poke=via_poke)
        self._handle_game_event(evt)

    def _handle_game_event(self, evt: Optional[dict]) -> None:
        if not evt:
            return
        now = time.perf_counter()
        etype = evt.get("type")
        hand = evt.get("hand")
        if hand:
            self.physics.trigger_hands(hand, now, 1.45)

        if etype == "start":
            self.anim.emote("giggle", 1.4)
            self.anim.burst(now, 7, 0.85, 1.15)
            self.say(evt["speech"], 4.2)
            self.log_event(f"Started game: {evt['label']}")
        elif etype == "hit":
            self.anim.emote("startled", 0.9)
            self.anim.burst(now, 8, 0.8, 1.25)
            self.say(evt["speech"], 3.0)
        elif etype == "blink":
            self.anim.emote("giggle", 1.1)
            self.anim.burst(now, 10, 0.85, 1.35)
            self.say(evt["speech"], 3.2)
        elif etype == "exhausted":
            self.anim.emote("yawn", 1.8)
            self.say(evt["speech"], 3.4)
        elif etype == "taunt":
            self.anim.emote("smile", 1.0)
            self.say(evt["speech"], 2.2)
        elif etype == "win":
            self.anim.emote("proud", 2.4)
            self.anim.burst(now, 12, 1.0, 1.4)
            self.say(evt["speech"], 4.8)
            self.log_event(f"Caught Aria ({evt['mode']} in {evt['elapsed']:.1f}s)")
        elif etype == "lose":
            self.anim.emote("proud", 2.2)
            self.anim.burst(now, 9, 0.95, 1.25)
            self.say(evt["speech"], 4.5)
            self.log_event(f"Aria won ({evt['mode']})")
        elif etype == "cancel":
            self.say(evt["speech"], 2.8)
            self.log_event(evt["reason"])

    def trigger_test_quirk(self) -> None:
        now = time.perf_counter()
        picked = self.life.trigger_quirk(now, can_peek=(self.cfg["roam_mode"] == "wander"))
        if picked == "peek":
            self._start_edge_peek(now)
        elif picked == "stretch":
            self.physics.trigger_hands("stretch", now, 1.65)
            self.log_event("Micro-quirk: stretch")
        elif picked:
            self.log_event(f"Micro-quirk: {picked}")

    def set_roam_mode(self, mode: str) -> None:
        if mode not in VALID_ROAM_MODES:
            return
        self.cfg["roam_mode"] = mode
        self.physics.cancel_drop()
        self.save_settings()
        if mode == "perch":
            self.log_event("Movement set to Perch on Active Window")
            self.say("Hopping onto your active window!", 3.0)
            self.try_perch_on_active_window()
        elif mode == "wander":
            self.log_event("Movement set to Free Roam")
            self.next_wander_at = time.perf_counter() + self.cfg["roam_interval"]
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
        self.physics.cancel_drop()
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
        self.next_wander_at = time.perf_counter() + self.cfg["roam_interval"]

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
        r = self.cfg["pet_height"] * 0.30
        flame_bottom_y = self.center.y() + r * (FLAME_CY + FLAME_HB)

        if rect.top < screen.top() + 90:
            tx = screen.right() - self.width() + 55
            ty = screen.bottom() - self.height() + 34
        else:
            tx = clamp(
                rect.right - self.center.x() - 165,
                screen.left() - 40,
                screen.right() - self.width() + 50,
            )
            ty = rect.top - flame_bottom_y + 10

        title = get_window_title(hwnd)
        if title and title != self.last_perched_title:
            self.last_perched_title = title
            short = title[:28] + ("…" if len(title) > 28 else "")
            self.log_event(f"Perching on {short}")

        if math.hypot(tx - self.x(), ty - self.y()) > 16:
            self.glide_to(tx, ty, 0.9)

    # -----------------------------------------------------------------------
    # Main Tick (30 FPS normal / 15 FPS Power Saver Eco)
    # -----------------------------------------------------------------------
    def tick(self) -> None:
        now = time.perf_counter()
        dt = clamp(now - self.last_frame, 0.001, 0.12)
        self.last_frame = now
        idle_sec = get_windows_idle_seconds()
        pet_h = self.cfg["pet_height"]
        roam_mode = self.cfg["roam_mode"]
        eco_on = self.is_power_saver_active()

        # Smooth Eco Ember blend
        tgt_eco = 1.0 if eco_on else 0.0
        self._eco_blend += (tgt_eco - self._eco_blend) * (1.0 - math.exp(-dt * 4.0))

        if self.cfg["auto_sleep_sec"] > 0:
            if idle_sec >= self.cfg["auto_sleep_sec"] and self.anim.mood != "sleep":
                self.anim.mood = "sleep"
                self.auto_slept = True
                self.glide_dur = 0.0
                self.physics.cancel_drop()
                self.log_event("Fell asleep while you were away")
            elif idle_sec < 2.0 and self.auto_slept and self.anim.mood == "sleep":
                self.wake_up("Woke up: you came back")

        # Cursor position & velocity (used for eye tracking, petting, and typing stealth)
        cur = QCursor.pos()
        mouse_move = math.hypot(cur.x() - self.last_cursor.x(), cur.y() - self.last_cursor.y())
        self.last_cursor = cur

        # Step Context-Awareness Engine (#2-#8)
        own_hwnds = {int(self.winId())}
        if self.panel is not None:
            own_hwnds.add(int(self.panel.winId()))
        self.context_pose, ctx_evt = self.context.step(
            now=now,
            dt=dt,
            own_hwnds=own_hwnds,
            idle_sec=idle_sec,
            mood=self.anim.mood,
            manual_mood_lock=self.manual_mood_lock,
            playing_media=self.latest_snap.playing_media,
        )
        rg_ev = self.reels_guard.step(
            dt,
            playing_media="",
            suppress=(self.anim.mood == "sleep" or self.game.active),
        )
        if rg_ev:
            if rg_ev.move_target:
                if not hasattr(self, "_rg_home_pos") or self._rg_home_pos is None:
                    self._rg_home_pos = (self.x(), self.y())
                tx, ty = rg_ev.move_target
                self.move(int(tx - self.width() * 0.5), int(ty - self.height() * 0.55))
                self.raise_()
            elif rg_ev.return_home and getattr(self, "_rg_home_pos", None) is not None:
                hx, hy = self._rg_home_pos
                self.move(hx, hy)
                self._rg_home_pos = None

            if rg_ev.speech:
                self.say(rg_ev.speech, duration=rg_ev.duration)
            if rg_ev.emotion and hasattr(self.anim, "trigger_emotion"):
                self.anim.trigger_emotion(rg_ev.emotion, 4.5)
            if rg_ev.hand and hasattr(self.physics, "trigger_hand"):
                self.physics.trigger_hand(rg_ev.hand, 3.8)
        
        if ctx_evt:
            ctype = ctx_evt.get("type")
            if ctype == "auto_focus_on":
                self.anim.mood = "focus"
                self.log_event("Auto-Focus engaged (study/code)")
            elif ctype == "auto_focus_off":
                if not self.manual_mood_lock:
                    self.anim.mood = self._compute_auto_mood(self.latest_snap)
                    self.log_event("Auto-Focus released")

        # Fullscreen video spark-vanish/bloom vs fullscreen app compact shrink
        want_hide_fs = self.context_pose.hide_for_fullscreen
        if want_hide_fs and not self._hidden_for_fs:
            self._hidden_for_fs = True
            self.log_event("Tucked away for fullscreen video")
        elif not want_hide_fs and self._hidden_for_fs:
            self._hidden_for_fs = False
            self.show()
            self.log_event("Returned from fullscreen video")

        want_compact_fs = self.context_pose.fs_app_compact
        if want_compact_fs != self._compact_for_fs:
            self._compact_for_fs = want_compact_fs
            if want_compact_fs and not want_hide_fs:
                self.log_event("Shrunk for fullscreen app")

        # Step Living Flame Physics & Expressive Ember Hands
        self.physics_pose, drop_y = self.physics.step(
            now=now,
            dt=dt,
            h=pet_h,
            is_dragging=self.dragging,
            mood=self.anim.mood,
            power_saver=eco_on,
            hide_target=want_hide_fs,
        )
        if drop_y is not None and not self.dragging:
            self.move(self.x(), drop_y)

        # Hide native window completely once spark-vanish finishes so clicks pass straight through
        if want_hide_fs and self.physics.vis_blend <= 0.02:
            if self.isVisible():
                self.hide()
            return
        elif not want_hide_fs and not self.isVisible():
            self.show()

        # Step Cursor-Dodge Mini-Game
        if self.game.active and (want_hide_fs or self.anim.mood == "sleep"):
            self._handle_game_event(self.game.cancel("Game paused"))
        screen_geom = QGuiApplication.primaryScreen().availableGeometry()
        self.game_pose, game_xy, game_evt = self.game.step(
            now=now,
            dt=dt,
            h=pet_h,
            win_pos=self.pos(),
            center=self.center,
            win_w=self.width(),
            win_h=self.height(),
            cursor_pos=cur,
            screen_rect=screen_geom,
            mouse_move_px=mouse_move,
        )
        if game_xy is not None:
            self.move(game_xy[0], game_xy[1])
        if game_evt:
            self._handle_game_event(game_evt)


        # Gliding movement
        vx_lean = 0.0
        if not self.dragging and not self.physics.dropping and self.glide_dur > 0:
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

        # Pause random wandering during Sleep, Lecture/Chill Mode, or Power Saver Eco
        calm_hold = self.context_pose.chill_active or eco_on or self.game.active
        if not self.dragging and not self.physics.dropping and self.anim.mood != "sleep" and not calm_hold:
            if roam_mode == "wander" and self.glide_dur == 0 and now >= self.next_wander_at:
                self.glide_to_random_spot()
                self.next_wander_at = now + self.cfg["roam_interval"] * random.uniform(0.8, 1.3)
            elif roam_mode == "perch" and now - self.last_perch_check > 1.0:
                self.last_perch_check = now
                self.try_perch_on_active_window()

        look_x, look_y = 0.0, 0.0
        if self.cfg["track_cursor"]:
            flame_global = self.mapToGlobal(self.center.toPoint())
            dx = cur.x() - flame_global.x()
            dy = cur.y() - flame_global.y()
            dist = math.hypot(dx, dy)

            if dist >= 1.0:
                share = min(1.0, dist / 190.0)
                look_x, look_y = (dx / dist) * share, (dy / dist) * share

            pet_radius = max(48.0, pet_h * 0.52)
            if not self.dragging and dist < pet_radius and 1.5 < mouse_move < 40.0 and self.anim.mood != "sleep":
                self.anim.pet(dt)
                if now - self.last_pet_log > 8.0 and self.anim.stroke > 0.55:
                    self.last_pet_log = now
                    self.log_event("You petted Aria")

        if self.speech_text and now > self.speech_until:
            self.speech_text = ""

        # Stretch & Water Guard (1 Hz)
        if now - self.last_guard_check >= 1.0:
            guard_dt = now - self.last_guard_check
            self.last_guard_check = now
            event = self.stretch_guard.update(
                dt=guard_dt,
                idle_sec=idle_sec,
                paused=(self.anim.mood == "sleep" or self.auto_slept),
            )
            if event == "remind":
                self.trigger_stretch_reminder(is_test=False)
            elif event == "break_reset":
                self.log_event("Break taken — stretch timer reset")

        low_bat = (
            self.latest_snap.battery_pct is not None
            and self.latest_snap.plugged is False
            and self.latest_snap.battery_pct <= 20
        )
        self.dance_pose = self.dance.step(
            now,
            dt,
            self.anim.mood == "music",
            pet_h,
            allow_audio=(self.cfg["reflex_beat_sync"] and not low_bat and not eco_on),
        )
        if self.dance.just_sparkled:
            self.anim.burst(now, 7, 0.9, 1.0)
            if self.dance.move == "joy":
                self.physics.trigger_hands("cheer", now, 1.5)

        # Return from Edge Peek after holding
        if self._peek_return_pos is not None and now >= self._peek_until:
            if not self.dragging:
                self.glide_to(self._peek_return_pos.x(), self._peek_return_pos.y(), 0.8)
            self._peek_return_pos = None

        # Step Life & Interact engines
        is_busy = (
            self.dragging
            or self.physics.dropping
            or self.glide_dur > 0
            or self.anim.emotion_active(now)
            or self.interact.drop_hover
            or self._peek_return_pos is not None
            or calm_hold
        )

        ctx_txt = self.context.status_text() if hasattr(self, "context") else ""
        suppress_wisdom = (
            any(k in ctx_txt for k in ("Focus", "Study", "Flow", "Lecture", "FS "))
            or (hasattr(self, "reels_guard") and self.reels_guard.overlay.isVisible())
        )

        self.life_pose, life_evt = self.life.step(
            now=now,
            dt=dt,
            h=pet_h,
            mood=self.anim.mood,
            roam_mode=roam_mode,
            is_busy=is_busy,
            idle_sec=idle_sec,
            suppress_wisdom=suppress_wisdom,
        )

        if life_evt:
            etype = life_evt.get("type")
            if etype == "late_yawn":
                self.react_from_ai({
                    "emotion": "yawn",
                    "speech": life_evt.get("speech", ""),
                    "duration": 4.5,
                })
                self.log_event("Late-night sleepy yawn")
            elif etype == "sneeze_burst":
                self.anim.burst(now, 5, 0.85, 1.25)
                if life_evt.get("speech"):
                    self.say(life_evt["speech"], 3.2)
                self.log_event("Spark sneeze!")
            elif etype == "peek":
                self._start_edge_peek(now)
            elif etype == "wisdom":
                self.react_from_ai({
                    "emotion": "curious",
                    "speech": life_evt.get("speech", ""),
                    "duration": life_evt.get("duration", 8.0),
                })
                if life_evt.get("log"):
                    self.log_event(life_evt["log"])

        # Trigger stretch ember hands when auto-stretch quirk starts
        if self.life._quirk == "stretch" and (now - self.life._quirk_at) < 0.08:
            self.physics.trigger_hands("stretch", now, 1.65)

        self.interact_pose = self.interact.step(now, dt, pet_h)

        self._sync_wake_pause()
        self.talk_pose = self.talk.step(now, dt, pet_h, self.talk_listener.mic_level)

        if self.talk.is_thinking:
            look_x = 0.46 + math.sin(now * 1.1) * 0.08
            look_y = -0.54 + math.cos(now * 0.9) * 0.06

        self.anim.step(now, dt, look_x, look_y, eco_mode=eco_on)
        self.update()

    # -----------------------------------------------------------------------
    # Tray Menu & Direct Gestures
    # -----------------------------------------------------------------------
    def _refresh_tray_menu(self) -> None:
        menu = self.tray_menu
        menu.clear()
        menu.setStyleSheet("""
            QMenu {
                background-color: #13161f;
                color: #f4f4f5;
                border: 1px solid #2a3145;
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
                background-color: #252c3e;
            }
        """)

        listen_act = QAction("Listen Now (Ctrl+Alt+A)", menu)
        listen_act.triggered.connect(self._on_hotkey_listen)
        menu.addAction(listen_act)

        chat_act = QAction("Open Chat Box (Ctrl+Alt+T)", menu)
        chat_act.triggered.connect(self.toggle_chat)
        menu.addAction(chat_act)

        wake_act = QAction("Wake Word (Hey Aria)", menu)
        wake_act.setCheckable(True)
        wake_act.setChecked(bool(self.cfg.get("wake_enabled", True)))
        wake_act.triggered.connect(lambda checked: self.set_setting("wake_enabled", checked))
        menu.addAction(wake_act)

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
            act.setChecked(self.cfg["roam_mode"] == mode)
            act.triggered.connect(lambda _=False, m=mode: self.set_roam_mode(m))
            move_menu.addAction(act)

        cuddle_act = QAction("Cuddle (Bliss)", menu)
        cuddle_act.triggered.connect(self.trigger_cuddle)
        wave_act = QAction("Wave Hello", menu)
        wave_act.triggered.connect(lambda: self.trigger_wave("Hey there!"))
        flee_act = QAction("Zip Across Desktop", menu)
        flee_act.triggered.connect(self.flee_cursor)

        quit_act = QAction("Quit Aria", menu)
        quit_act.triggered.connect(lambda: (self.reels_guard.close(), QApplication.quit()))
        quit_act.triggered.connect(QApplication.quit)

        menu.addSeparator()
        menu.addAction(cuddle_act)
        menu.addAction(wave_act)
        menu.addAction(flee_act)
        menu.addSeparator()
        menu.addAction(quit_act)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape and self.game.active:
            self._handle_game_event(self.game.cancel("Ended game (Esc)"))
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        btn = event.button()
        if btn == Qt.RightButton:
            if self.game.active:
                self._handle_game_event(self.game.cancel("Ended game (right-click)"))
            else:
                self.toggle_pin()
            event.accept()
            return
        if btn == Qt.MiddleButton:
            self.trigger_cuddle()
            event.accept()
            return
        if btn == Qt.LeftButton:
            if self.game.active:
                scr = QGuiApplication.primaryScreen().availableGeometry()
                evt = self.game.on_clicked(time.perf_counter(), scr, self.width(), self.height())
                self._handle_game_event(evt)
                event.accept()
                return
            if event.modifiers() & Qt.ControlModifier:
                self.start_mini_game(via_poke=False)
                event.accept()
                return
            if event.modifiers() & Qt.ShiftModifier:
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
            self.physics.start_drag(
                float(self.press_global.x()),
                float(self.press_global.y()),
                time.perf_counter(),
            )
            event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        # Forward rapid second clicks directly to mousePressEvent so fast poking never stalls
        if event.button() == Qt.LeftButton:
            self.mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.game.active:
            event.accept()
            return
        if event.buttons() & Qt.LeftButton:
            gpos = event.globalPosition().toPoint()
            if not self.dragging and (gpos - self.press_global).manhattanLength() > 6:
                self.dragging = True
                self.glide_dur = 0.0
                self.physics.cancel_drop()
                self._peek_return_pos = None
            if self.dragging:
                now = time.perf_counter()
                self.move(gpos - self.drag_offset)
                self.physics.update_drag(
                    float(gpos.x()), float(gpos.y()), now, self.cfg["pet_height"]
                )
                if self.interact.on_drag_move(float(gpos.x()), now):
                    self._on_shaken()
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self.game.active:
            self.dragging = False
            event.accept()
            return
        if event.button() == Qt.LeftButton:
            was_dragging = self.dragging
            if not was_dragging:
                self._on_tapped()
            else:
                screen = QGuiApplication.primaryScreen().availableGeometry()
                floor_y = float(screen.bottom() - self.height() + 34)
                allow_drop = self.cfg["roam_mode"] == "wander"
                self.physics.end_drag(float(self.y()), floor_y, allow_gravity=allow_drop)
            self.dragging = False
            self.interact.reset_drag()
            event.accept()

    def wheelEvent(self, event) -> None:
        dy = event.angleDelta().y()
        if dy == 0:
            return
        step = 6.0 if dy > 0 else -6.0
        new_h = clamp(self.cfg["pet_height"] + step, 64.0, 148.0)
        if new_h != self.cfg["pet_height"]:
            self.set_setting("pet_height", new_h, debounced=True)
        event.accept()

    # --- Fiery Trash Can (Drag & Drop local files to Recycle Bin) ---
    def dragEnterEvent(self, event) -> None:
        if not self.cfg["reflex_trash"]:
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
        if not self.cfg["reflex_trash"]:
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

        # 5th-poke escalation: chased Aria down right after its 4-poke flee
        if self.game.consume_fifth_poke(now):
            self.tap_times.clear()
            self.start_mini_game(via_poke=True)
            return

        if len(self.tap_times) >= 4:
            self.tap_times.clear()
            self.anim.emote("angry", 2.8)
            self.physics.trigger_hands("shield", now, 1.3)
            self.say("Hey! Four pokes is the limit—hands off!", 4.0)
            self.log_event("Got poked too many times and fled")
            self.flee_cursor()
        elif len(self.tap_times) == 3:
            self.anim.emote("frustrated", 1.8)
            self.physics.trigger_hands("shield", now, 1.1)
            self.say("Easy on the tapping, boss...", 2.8)
        else:
            self.anim.emote("giggle", 1.2)

    # -----------------------------------------------------------------------
    # Rendering (Unified Pose Composition + Eco Mode + Context + Physics)
    # -----------------------------------------------------------------------
    def paintEvent(self, _event) -> None:
        now = time.perf_counter()
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(Qt.NoPen)

            # Combined opacity (Lecture Chill + Spark Vanish/Bloom)
            total_alpha = self.context_pose.opacity_mult * self.physics_pose.vis_alpha
            if total_alpha < 0.02:
                return
            p.setOpacity(clamp(total_alpha, 0.0, 1.0))

            a = self.anim.look.copy()
            for mod in (self.life, self.interact, self.context, self.game, self.talk):
                mod.apply_to_look(a)

            # Fullscreen non-video app -> gently compact Aria
            a.size *= self.context_pose.scale_mult

            # Windows Power Saver -> Cozy Low-Heat Eco Ember look
            if self._eco_blend > 0.02:
                eb = self._eco_blend
                a.size *= 1.0 - 0.12 * eb
                a.glow *= 1.0 - 0.30 * eb
                a.warm = clamp(a.warm + 0.18 * eb, 0.0, 1.0)
                a.sat = clamp(a.sat + 0.16 * eb, 0.0, 0.90)
                a.lid = clamp(a.lid + 0.18 * eb, 0.0, 0.85)

            h = self.cfg["pet_height"]
            r = h * 0.30 * a.size

            composed = ComposedPose().combine((
                self.dance_pose,
                self.life_pose,
                self.interact_pose,
                self.context_pose,
                self.physics_pose,
                self.game_pose,
                self.talk_pose,
            ))
            x = composed.x
            y = a.y * h + composed.y
            sx = composed.sx * self.physics_pose.vis_sx
            sy = composed.sy * self.physics_pose.vis_sy
            rot = composed.rot
            glow = a.glow + composed.glow_delta
            a.wide = clamp(max(a.wide, composed.wide_boost), 0.0, 1.0)

            breath = math.sin(now * (1.15 if self._eco_blend > 0.5 else 1.6))
            y += breath * h * 0.014
            sx += breath * 0.015
            sy -= breath * 0.015
            glow *= 0.94 + 0.06 * breath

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
                elif emo == "hydrate":
                    if e < 0.70:
                        y -= math.sin((e / 0.70) * math.pi) * h * 0.16

            happy = max(a.happy, composed.happy_boost)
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
                + tilt * 0.4 + self.anim.move_lean + composed.flame_lean
            )
            lick = (0.55 + 0.45 * clamp(glow_c, 0.2, 1.3)) * min(1.15, tall)

            love = 0.0
            if now - self.anim.love_at < 1.6:
                love = 0.35 * math.sin(min(1.0, (now - self.anim.love_at) / 1.6) * math.pi)

            base_col = flame_tint(FLAME_HALO_COLOR, a, love, 0.5)

            # 0. Back Layers (Flow-State Halo + Dance Back Layer)
            self.talk.draw_back(p, cx, cy, r, h, base_col, now)
            self.context.draw_back(p, cx, cy, r, h, now)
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

            # 4. Core Particles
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

            # Subtle Eco leaf-dot badge when Windows Power Saver is active
            if self._eco_blend > 0.15 and self.anim.mood != "sleep":
                eb = self._eco_blend
                lx = -r * 0.92
                ly = r * 0.85
                lr = max(4.2, h * 0.048)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(34, 197, 94, int(195 * eb)))
                p.save()
                p.translate(lx, ly)
                p.rotate(-32.0)
                p.drawEllipse(QPointF(0.0, 0.0), lr * 1.25, lr * 0.78)
                p.restore()

            p.restore()

            # 4.5 Feature Overlays (Embers & Hands + Dance Front + Flash + Life + Interact)
            self.talk.draw_front(p, cx, cy, r, h, base_col, now)
            self.physics.draw_front(p, cx, cy, r, h, base_col, now)
            self.dance.draw_front(p, cx, cy, r, h, base_col, now)
            self.flash_fx.draw(p, cx, cy, r, now)
            self.life.draw_overlays(p, cx, cy, r, h, now)
            self.interact.draw_overlays(p, cx, cy, r, h, self.cfg["roam_mode"] == "stay", now)
            self.game.draw_overlays(p, cx, cy, r, h, base_col, now)

            # 5. Speech Bubble
            if self.cfg["show_bubbles"] and self.speech_text:
                self._draw_speech_bubble(p, cx, cy - r * 2.05, base_col, now)
        finally:
            p.end()

    def _draw_speech_bubble(
        self,
        p: QPainter,
        anchor_x: float,
        bottom_y: float,
        base_col: Tuple[float, float, float],
        now: float,
    ) -> None:
        age = max(0.0, now - self.speech_at)
        rem = self.speech_until - now
        if rem <= 0.0:
            return

        # Smooth spring pop-in (0.22s) + gentle upward fade-out (0.28s)
        pop_t = clamp(age / 0.22, 0.0, 1.0)
        if pop_t < 1.0:
            scale = 0.86 + 0.14 * ease_smooth(pop_t) + 0.035 * math.sin(pop_t * math.pi)
            alpha = ease_smooth(clamp(age / 0.14, 0.0, 1.0))
            drift_y = (1.0 - ease_smooth(pop_t)) * 6.0
        elif rem < 0.28:
            fade_t = clamp(rem / 0.28, 0.0, 1.0)
            scale = 0.95 + 0.05 * ease_smooth(fade_t)
            alpha = ease_smooth(fade_t)
            drift_y = -(1.0 - ease_smooth(fade_t)) * 5.0
        else:
            scale = 1.0
            alpha = 1.0
            drift_y = 0.0

        hover_y = math.sin(now * 2.2 + self.speech_at) * 1.4

        # Crisp modern Windows UI font stack (no external .ttf install needed)
        font = QFont()
        font.setFamilies(["Segoe UI Variable Text", "Inter", "Segoe UI"])
        font.setPointSizeF(9.5)
        font.setWeight(QFont.DemiBold)
        font.setStyleStrategy(QFont.PreferAntialias)

        fm = QFontMetrics(font)
        max_w = 242
        flags = int(Qt.TextWordWrap)
        full_rect = fm.boundingRect(QRect(0, 0, max_w, 120), flags, self.speech_text)
        single_line = full_rect.height() <= fm.lineSpacing() * 1.4
        text_flags = int(Qt.TextWordWrap | (Qt.AlignHCenter if single_line else Qt.AlignLeft))

        pad_x, pad_y = 16, 10
        bw = max(64.0, float(full_rect.width()) + pad_x * 2)
        bh = max(34.0, float(full_rect.height()) + pad_y * 2)

        bx = clamp(anchor_x - bw * 0.5, 8.0, self.width() - bw - 8.0)
        by = max(8.0, bottom_y - bh - 12.0) + drift_y + hover_y
        tip_x = clamp(anchor_x, bx + 22.0, bx + bw - 22.0)
        pivot = QPointF(tip_x, by + bh)

        # Fast natural typewriter reveal (~68 chars/sec)
        shown_n = min(len(self.speech_text), max(1, int(age * 68.0) + 2))
        shown_text = self.speech_text[:shown_n]

        flicker = 0.5 + 0.5 * math.sin(now * 6.2 + self.speech_at)
        hot_rim = rgb_mix(base_col, (1.0, 0.96, 0.84), 0.52)

        p.save()
        p.setOpacity(p.opacity() * alpha)
        p.translate(pivot)
        p.scale(scale, scale)
        p.translate(-pivot)

        rect = QRectF(bx, by, bw, bh)
        radius = 13.5
        bubble_path = QPainterPath()
        bubble_path.addRoundedRect(rect, radius, radius)

        # 1. Subtle soft dark elevation shadow (keeps bubble crisp over bright windows)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 58))
        p.drawRoundedRect(rect.adjusted(-1.5, 1.0, 1.5, 3.5), radius + 1.5, radius + 1.5)

        # 2. Soft mood-colored firelight bloom leaking below the bottom center
        bloom_r = min(bw * 0.55, 86.0)
        bloom_grad = QRadialGradient(tip_x, by + bh, bloom_r)
        bloom_grad.setColorAt(0.0, qcolor(base_col, 0.28 + 0.06 * flicker))
        bloom_grad.setColorAt(0.55, qcolor(base_col, 0.08))
        bloom_grad.setColorAt(1.0, qcolor(base_col, 0.0))
        p.setBrush(bloom_grad)
        p.drawEllipse(QPointF(tip_x, by + bh), bloom_r, 15.0)

        # 3. Matte Obsidian Glass body (#101218)
        p.setBrush(QColor(16, 18, 24, 242))
        p.drawPath(bubble_path)

        # 4. Warm firelight underglow illuminating the lower inside of the bubble
        p.save()
        p.setClipPath(bubble_path)
        under_r = max(bw * 0.56, bh * 1.45)
        under_grad = QRadialGradient(tip_x, by + bh + 3.0, under_r)
        under_grad.setColorAt(0.0, qcolor(base_col, 0.28 + 0.06 * flicker))
        under_grad.setColorAt(0.42, qcolor(base_col, 0.11))
        under_grad.setColorAt(1.0, qcolor(base_col, 0.0))
        p.setBrush(under_grad)
        p.drawRect(rect)
        p.restore()

        # 5. Directional firelight rim (bright ember along bottom center -> muted charcoal on top)
        rim_r = max(bw * 0.60, bh * 1.65)
        rim_grad = QRadialGradient(tip_x, by + bh, rim_r)
        rim_grad.setColorAt(0.0, qcolor(hot_rim, 0.90 + 0.08 * flicker))
        rim_grad.setColorAt(0.32, qcolor(base_col, 0.62))
        rim_grad.setColorAt(0.68, QColor(95, 102, 118, 82))
        rim_grad.setColorAt(1.0, QColor(255, 255, 255, 36))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QBrush(rim_grad), 1.25))
        p.drawPath(bubble_path)

        # 6. Crisp white text (centered on one-liners, left-aligned on multi-line guides)
        p.setFont(font)
        p.setPen(QColor(250, 250, 252))
        text_box = QRectF(bx + pad_x, by + pad_y, full_rect.width() + 4.0, full_rect.height() + 4.0)
        p.drawText(text_box, text_flags, shown_text)

        p.restore()

if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    aria = AriaCompanion()
    app.aboutToQuit.connect(aria.shutdown_modules)
    aria.show()
    sys.exit(app.exec())
