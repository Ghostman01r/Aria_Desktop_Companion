"""
Aria — Screenshot Detection & Camera Flash Effect
Detects Windows screenshots (Win+Shift+S, PrtScn, Win+PrtScn, Snipping Tool)
and renders a crisp expanding white flash + 4-point starburst over Aria.
"""

import math
import os
import random
import time
from typing import List

from PySide6.QtCore import QObject, QPointF, QTimer, Signal, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QRadialGradient
from PySide6.QtWidgets import QApplication

SCREENSHOT_QUIPS = [
    "Wait—was I blinking?!",
    "Hey! Warn me before you take a photo!",
    "Did you get my good side?",
    "*Flash!* Caught in 4K!",
    "Cheese! ...wait, too late.",
    "Make sure you blur my messy desk!",
]


def pick_screenshot_quip() -> str:
    return random.choice(SCREENSHOT_QUIPS)


def _find_screenshot_dirs() -> List[str]:
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(home, "Pictures", "Screenshots"),
        os.path.join(home, "OneDrive", "Pictures", "Screenshots"),
    ]
    for env_key in ("OneDrive", "OneDriveConsumer"):
        od = os.environ.get(env_key)
        if od:
            candidates.append(os.path.join(od, "Pictures", "Screenshots"))

    seen = set()
    dirs: List[str] = []
    for path in candidates:
        norm = os.path.normcase(os.path.abspath(path))
        if norm not in seen and os.path.isdir(path):
            seen.add(norm)
            dirs.append(path)
    return dirs


class ScreenshotWatcher(QObject):
    """
    Watches two lightweight signals for Windows screenshots:
    1. Clipboard image with no HTML/URL/text (delayed 150ms to prevent Windows
       clipboard lock collisions with VS Code / Excel).
    2. New PNG/JPG saved in Pictures\\Screenshots (catches Win+PrtScn).
    """

    screenshot_taken = Signal(str)  # emits "clipboard" or "saved"

    def __init__(self, enabled: bool = True, cooldown_sec: float = 2.5, parent=None) -> None:
        super().__init__(parent)
        self.enabled = enabled
        self.cooldown_sec = cooldown_sec
        self._last_fired = 0.0

        # 1. Event-driven clipboard listener (0% CPU when idle, 150ms deferred peek)
        self._cb_delay = QTimer(self)
        self._cb_delay.setSingleShot(True)
        self._cb_delay.setInterval(150)
        self._cb_delay.timeout.connect(self._inspect_clipboard)

        cb = QApplication.clipboard()
        if cb is not None:
            cb.dataChanged.connect(self._on_clipboard_changed)

        # 2. Lightweight folder check once per second (for Win+PrtScn)
        self._dirs = _find_screenshot_dirs()
        self._last_file_mtime = self._scan_newest_mtime() or time.time()
        self._folder_timer = QTimer(self)
        self._folder_timer.timeout.connect(self._check_folder)
        self._folder_timer.start(1000)

    def _can_fire(self) -> bool:
        if not self.enabled:
            return False
        now = time.perf_counter()
        if now - self._last_fired < self.cooldown_sec:
            return False
        self._last_fired = now
        return True

    def _on_clipboard_changed(self) -> None:
        if not self.enabled:
            return
        self._cb_delay.start()

    def _inspect_clipboard(self) -> None:
        if not self.enabled:
            return
        try:
            cb = QApplication.clipboard()
            mime = cb.mimeData() if cb is not None else None
            # Screenshots put a raw image on the clipboard with no URL, HTML, or text
            if (
                mime is not None
                and mime.hasImage()
                and not mime.hasUrls()
                and not mime.hasHtml()
                and not mime.hasText()
            ):
                if self._can_fire():
                    self.screenshot_taken.emit("clipboard")
        except Exception:
            pass

    def _scan_newest_mtime(self) -> float:
        newest = 0.0
        for folder in self._dirs:
            try:
                with os.scandir(folder) as it:
                    for entry in it:
                        if entry.is_file() and entry.name.lower().endswith((".png", ".jpg", ".jpeg")):
                            mt = entry.stat().st_mtime
                            if mt > newest:
                                newest = mt
            except Exception:
                pass
        return newest

    def _check_folder(self) -> None:
        if not self.enabled or not self._dirs:
            return
        newest = self._scan_newest_mtime()
        if newest > self._last_file_mtime + 0.1:
            self._last_file_mtime = newest
            if self._can_fire():
                self.screenshot_taken.emit("saved")


class FlashEffect:
    """Expanding white camera flash + 4-point starburst glint."""

    def __init__(self, duration: float = 0.38) -> None:
        self.at = -10.0
        self.duration = duration

    def trigger(self, now: float) -> None:
        self.at = now

    def draw(self, p: QPainter, cx: float, cy: float, r: float, now: float) -> None:
        elapsed = now - self.at
        if elapsed < 0.0 or elapsed >= self.duration:
            return

        k = elapsed / self.duration
        fade = (1.0 - k) ** 1.4

        p.save()
        p.setPen(Qt.NoPen)

        # 1. Expanding soft white radial flash
        radius = r * (0.95 + k * 2.25)
        grad = QRadialGradient(cx, cy, radius)
        grad.setColorAt(0.0, QColor.fromRgbF(1.0, 1.0, 1.0, 0.92 * fade))
        grad.setColorAt(0.50, QColor.fromRgbF(1.0, 0.98, 0.92, 0.45 * fade))
        grad.setColorAt(1.0, QColor.fromRgbF(1.0, 1.0, 1.0, 0.0))
        p.setBrush(grad)
        p.drawEllipse(QPointF(cx, cy), radius, radius)

        # 2. Quick 4-point camera starburst glint
        if k < 0.78:
            sk = k / 0.78
            star_scale = math.sin(sk * math.pi)
            arm = r * (1.25 * star_scale + 0.25)
            waist = arm * 0.16
            sx = cx + r * 0.18
            sy = cy - r * 0.22

            star = QPainterPath()
            star.moveTo(sx, sy - arm)
            star.quadTo(sx + waist, sy - waist, sx + arm, sy)
            star.quadTo(sx + waist, sy + waist, sx, sy + arm)
            star.quadTo(sx - waist, sy + waist, sx - arm, sy)
            star.quadTo(sx - waist, sy - waist, sx, sy - arm)
            star.closeSubpath()

            p.setBrush(QColor.fromRgbF(1.0, 1.0, 1.0, 0.95 * (1.0 - sk)))
            p.drawPath(star)

        p.restore()
