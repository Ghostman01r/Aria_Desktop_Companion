"""
Area — Passive Life & Environment Module
Combines:
  #12 Time-of-Day Rhythm (bright morning, warm amber evening, sleepy midnight yawns)
  #13 Wi-Fi / Hotspot Watcher (confused grey flicker + '?' offline, sparks on reconnect)
  #15 Micro-Life Quirks (idle stretch, 5-spark sneeze, screen-edge peek)
"""

import math
import random
import socket
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, QThread, Signal, Qt
from PySide6.QtGui import QColor, QFont, QPainter


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def _qcolor(rgb: Tuple[float, float, float], alpha: float) -> QColor:
    return QColor.fromRgbF(
        _clamp(rgb[0], 0.0, 1.0),
        _clamp(rgb[1], 0.0, 1.0),
        _clamp(rgb[2], 0.0, 1.0),
        _clamp(alpha, 0.0, 1.0),
    )


LATE_NIGHT_QUIPS = [
    "Past 10PM... don't forget to sleep, boss.",
    "*Yawn* Late night grind? My flame's getting sleepy.",
    "Still awake? Even fire needs a nap sometimes.",
]

OFFLINE_QUIPS = [
    "Signal dropped... waiting for the hotspot?",
    "No internet—did the Wi-Fi wander off?",
    "Connection lost. Flickering in offline mode...",
]

ONLINE_QUIPS = [
    "Back online! Flame restored.",
    "Internet's back—sparks flying again!",
    "Reconnected! Ready whenever you are.",
]

SNEEZE_QUIPS = [
    "Achoo! Whoa, almost set the taskbar on fire.",
    "*Pffft!* Spark sneeze!",
]


# ---------------------------------------------------------------------------
# Feature #13: Lightweight Background Wi-Fi / Hotspot Watcher
# ---------------------------------------------------------------------------

def _check_internet(timeout: float = 1.5) -> bool:
    for host in ("8.8.8.8", "1.1.1.1"):
        try:
            with socket.create_connection((host, 53), timeout=timeout):
                return True
        except OSError:
            continue
    return False


class NetWatcher(QThread):
    """
    Checks real internet reachability every 6 seconds (catches mobile hotspot
    data drops even when Wi-Fi stays connected). Requires 2 misses before
    declaring offline so brief hiccups never false-trigger.
    """

    status_changed = Signal(bool)  # True = online, False = offline

    def __init__(self, enabled: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.enabled = enabled
        self._running = True
        self.online = True
        self._fail_streak = 0
        self._initialized = False

    def stop(self) -> None:
        self._running = False
        self.wait(1500)

    def run(self) -> None:
        while self._running:
            if self.enabled:
                ok = _check_internet(timeout=1.5)
                if not self._initialized:
                    self._initialized = True
                    self.online = ok
                    if not ok:
                        self.status_changed.emit(False)
                elif ok:
                    self._fail_streak = 0
                    if not self.online:
                        self.online = True
                        self.status_changed.emit(True)
                else:
                    self._fail_streak += 1
                    if self.online and self._fail_streak >= 2:
                        self.online = False
                        self.status_changed.emit(False)
            else:
                self._fail_streak = 0
                if not self.online:
                    self.online = True
                    self.status_changed.emit(True)

            # Sleep 6s in short chunks so quitting Area is instant
            for _ in range(24):
                if not self._running:
                    break
                time.sleep(0.25)


# ---------------------------------------------------------------------------
# Features #12 & #15: Time-of-Day Rhythm + Micro-Life Quirks Engine
# ---------------------------------------------------------------------------

@dataclass
class LifePose:
    x: float = 0.0
    y: float = 0.0
    sx: float = 1.0
    sy: float = 1.0
    rot: float = 0.0
    glow_delta: float = 0.0
    happy_boost: float = 0.0
    wide_boost: float = 0.0
    offline_blend: float = 0.0


class LifeEngine:
    def __init__(
        self,
        enable_time_rhythm: bool = True,
        enable_wifi: bool = True,
        enable_quirks: bool = True,
    ) -> None:
        self.enable_time_rhythm = enable_time_rhythm
        self.enable_wifi = enable_wifi
        self.enable_quirks = enable_quirks

        self.is_offline = False

        # Smoothed look deltas (applied non-destructively in paintEvent)
        self._glow = 0.0
        self._warm = 0.0
        self._lid = 0.0
        self._sat = 0.0
        self._offline_blend = 0.0

        # #12 Late-night yawn timer
        now = time.perf_counter()
        self._next_yawn_at = now + random.uniform(1200.0, 1800.0)  # 20-30 min

        # #15 Micro-life quirk state
        self._quirk: Optional[str] = None  # "stretch", "sneeze"
        self._quirk_at = -10.0
        self._quirk_dur = 0.0
        self._sneeze_burst_done = False
        self._next_quirk_at = now + random.uniform(45.0, 85.0)
        self._last_hour_check = 0.0
        self._hour = datetime.now().hour

    def set_offline(self, offline: bool) -> None:
        self.is_offline = offline

    def time_period_name(self) -> str:
        h = self._hour
        if 6 <= h < 12:
            return "Morning"
        if 12 <= h < 18:
            return "Afternoon"
        if 18 <= h < 22:
            return "Evening"
        return "Late Night"

    def trigger_quirk(self, now: float, kind: Optional[str] = None, can_peek: bool = False) -> Optional[str]:
        """Manually or automatically start a micro-life quirk. Returns 'peek' if Area should edge-peek."""
        choices = ["stretch", "sneeze"]
        if can_peek:
            choices.append("peek")
        chosen = kind if kind in ("stretch", "sneeze", "peek") else random.choice(choices)

        self._next_quirk_at = now + random.uniform(50.0, 95.0)
        if chosen == "peek":
            return "peek"
        if chosen == "stretch":
            self._quirk = "stretch"
            self._quirk_at = now
            self._quirk_dur = 1.65
            return "stretch"
        if chosen == "sneeze":
            self._quirk = "sneeze"
            self._quirk_at = now
            self._quirk_dur = 1.15
            self._sneeze_burst_done = False
            return "sneeze"
        return None

    def step(
        self,
        now: float,
        dt: float,
        h: float,
        mood: str,
        roam_mode: str,
        is_busy: bool,
        idle_sec: float,
    ) -> Tuple[LifePose, Optional[dict]]:
        """
        Advances time-of-day smoothing, offline flicker, and idle quirks.
        Returns (LifePose, optional_event_dict).
        """
        event: Optional[dict] = None

        # Refresh clock once every 30s
        if now - self._last_hour_check >= 30.0:
            self._last_hour_check = now
            self._hour = datetime.now().hour

        # --- #12 Time-of-Day target tint & eyelid weights ---
        tgt_glow = tgt_warm = tgt_lid = tgt_sat = 0.0
        if self.enable_time_rhythm and mood == "idle":
            hr = self._hour
            if 6 <= hr < 12:          # Morning: lively & bright
                tgt_glow = 0.09
            elif 18 <= hr < 24:       # Evening: warm cozy amber
                tgt_warm = 0.28
                tgt_glow = -0.04
            elif hr >= 22 or hr < 6:        # Late Night: sleepy heavy eyelids
                tgt_lid = 0.28
                tgt_glow = -0.14
                tgt_warm = 0.14
                if not is_busy and now >= self._next_yawn_at:
                    self._next_yawn_at = now + random.uniform(1500.0, 2100.0)
                    event = {
                        "type": "late_yawn",
                        "speech": random.choice(LATE_NIGHT_QUIPS),
                    }

        # --- #13 Offline grey flicker ---
        offline_active = self.enable_wifi and self.is_offline and mood != "sleep"
        if offline_active:
            tgt_sat = max(tgt_sat, 0.72)
            tgt_glow = min(tgt_glow, -0.22)

        rate = 1.0 - math.exp(-dt * 4.5)
        self._glow += (tgt_glow - self._glow) * rate
        self._warm += (tgt_warm - self._warm) * rate
        self._lid += (tgt_lid - self._lid) * rate
        self._sat += (tgt_sat - self._sat) * rate
        self._offline_blend += ((1.0 if offline_active else 0.0) - self._offline_blend) * rate

        # --- #15 Micro-Life Quirks (only when calm/idle & not busy) ---
        if (
            self.enable_quirks
            and self._quirk is None
            and mood == "idle"
            and not is_busy
            and not offline_active
            and idle_sec >= 10.0
            and now >= self._next_quirk_at
        ):
            picked = self.trigger_quirk(now, can_peek=(roam_mode == "wander"))
            if picked == "peek":
                event = {"type": "peek"}

        # Evaluate active quirk geometry
        x = y = rot = happy_boost = wide_boost = 0.0
        sx = sy = 1.0
        glow_delta = self._glow

        if offline_active:
            # Subtle nervous micro-flicker while searching for signal
            glow_delta += math.sin(now * 19.0) * 0.06
            x += math.sin(now * 11.0) * h * 0.008

        if self._quirk is not None:
            e = now - self._quirk_at
            if e >= self._quirk_dur:
                self._quirk = None
            elif self._quirk == "stretch":
                # Smooth tall upward stretch -> relaxed settle
                k = math.sin((e / self._quirk_dur) * math.pi)
                sy = 1.0 + 0.24 * k
                sx = 1.0 - 0.14 * k
                y -= h * 0.08 * k
                happy_boost = 0.85 * k
                glow_delta += 0.10 * k
            elif self._quirk == "sneeze":
                if e < 0.48:
                    # Wind-up inhale (slight lean back & widen eyes)
                    wk = e / 0.48
                    sy = 1.0 + 0.12 * wk
                    sx = 1.0 - 0.08 * wk
                    rot = -0.14 * wk
                    wide_boost = 0.7 * wk
                else:
                    # Sudden sneeze burst + 5 sparks
                    if not self._sneeze_burst_done:
                        self._sneeze_burst_done = True
                        event = {
                            "type": "sneeze_burst",
                            "speech": random.choice(SNEEZE_QUIPS) if random.random() < 0.40 else "",
                        }
                    sk = (e - 0.48) / (self._quirk_dur - 0.48)
                    decay = math.exp(-sk * 4.5)
                    x += math.sin(sk * 34.0) * h * 0.045 * decay
                    rot += 0.28 * decay
                    sx = 1.0 + 0.16 * decay
                    sy = 1.0 - 0.16 * decay
                    glow_delta += 0.25 * decay

        pose = LifePose(
            x=x,
            y=y,
            sx=sx,
            sy=sy,
            rot=rot,
            glow_delta=glow_delta,
            happy_boost=happy_boost,
            wide_boost=wide_boost,
            offline_blend=self._offline_blend,
        )
        return pose, event

    def apply_to_look(self, look) -> None:
        """Applies smoothed Time-of-Day and Offline look adjustments to a copy of LookParams."""
        look.warm = _clamp(look.warm + self._warm, 0.0, 1.0)
        look.lid = _clamp(look.lid + self._lid, 0.0, 0.92)
        look.sat = _clamp(look.sat + self._sat, 0.0, 0.95)

    def draw_overlays(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        r: float,
        h: float,
        now: float,
    ) -> None:
        """Draws floating '?' above Area when Wi-Fi / hotspot is offline."""
        if self._offline_blend < 0.05:
            return
        p.save()
        bob = math.sin(now * 3.2) * h * 0.04
        qx = cx + r * 0.78
        qy = cy - r * 1.45 + bob
        rad = max(10.0, h * 0.115)

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(24, 24, 30, int(215 * self._offline_blend)))
        p.drawEllipse(QPointF(qx, qy), rad, rad)

        font = QFont("Segoe UI", max(8, int(h * 0.11)), QFont.Bold)
        p.setFont(font)
        p.setPen(QColor(212, 212, 216, int(245 * self._offline_blend)))
        p.drawText(
            QRectF(qx - rad, qy - rad, rad * 2.0, rad * 2.0),
            int(Qt.AlignCenter),
            "?",
        )
        p.restore()