"""
Aria — Context-Awareness Engine
Lightweight Win32 foreground-window & media awareness (0 external pip packages):
  - Fullscreen Video Auto-Hide: hides Aria (spark vanish/bloom) ONLY when a video
    is fullscreen and actively playing; if a non-video app (or paused video) is
    fullscreen, Aria shrinks smoothly to stay out of the way.
  - Auto-Focus & Flow-State Halo: enters cyan Focus mode during coding/study streaks,
    exits briskly (~1.0–1.4s) when switching away, and grows a calm breathing cyan
    halo ring behind Aria while locked in.
  - Lecture / Chill Mode: recognizes lectures/tutorials/streams and keeps Aria calm.
"""

import ctypes
import ctypes.wintypes
import math
import os
import re
import sys
from dataclasses import dataclass
from typing import Optional, Set, Tuple

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen

import random
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

# Process names & window-title hints for Coding / Deep Study (Auto-Focus)
FOCUS_PROCESSES = (
    "code.exe",
    "notepad++.exe",
    "pycharm64.exe",
    "idea64.exe",
    "devenv.exe",
    "obsidian.exe",
    "anki.exe",
    "windowsterminal.exe",
    "wt.exe",
    "powershell.exe",
    "pwsh.exe",
    "sublime_text.exe",
    "winword.exe",
    "onenote.exe",
    "sumatrapdf.exe",
    "acrobat.exe",
)

FOCUS_TITLE_HINTS = (
    "visual studio code",
    "notepad++",
    "overleaf",
    "jupyter",
    "google colab",
    "leetcode",
    "hackerrank",
    "kaggle",
    "desmos",
    "wolfram",
    "github.com",
    "stackoverflow",
    "documentation",
    ".pdf",
    ".py",
    "python",
    "calculus",
    "algebra",
    "trigonometry",
    "math",
)

# Window-title hints for Lecture / Chill Mode (calm & quiet, no wandering/quirks)
LECTURE_TITLE_HINTS = (
    "professor leonard",
    "lecture",
    "tutorial",
    "course",
    "mit ocw",
    "khan academy",
    "coursera",
    "udemy",
    "nptel",
    "3blue1brown",
    "organic chemistry tutor",
    "freecodecamp",
    "cs50",
    "calculus",
    "trigonometry",
    "linear algebra",
    "algorithms",
    "documentary",
    "podcast",
    "explained",
    "netflix",
    "prime video",
    "hotstar",
    "crunchyroll",
    "aniwatch",
    "hianime",
    "vlc media player",
    "mpv",
)

# Dedicated video players (if fullscreen + SMTC playing -> hide Aria)
VIDEO_PLAYER_PROCESSES = {
    "vlc.exe": ("vlc",),
    "mpv.exe": ("mpv",),
    "mpc-hc64.exe": ("mpc-hc", "mpc"),
    "mpc-hc.exe": ("mpc-hc", "mpc"),
    "mpc-be64.exe": ("mpc-be", "mpc"),
    "potplayermini64.exe": ("potplayer",),
    "potplayermini.exe": ("potplayer",),
    "kmplayer.exe": ("kmplayer",),
    "smplayer.exe": ("smplayer",),
    "wmplayer.exe": ("wmplayer",),
    "video.ui.exe": ("video.ui", "zunevideo"),
    "microsoft.media.player.exe": ("media.player", "mediaplayer", "zunevideo"),
    "netflix.exe": ("netflix",),
}

# Browsers mapped to known SMTC AppUserModelID tokens
BROWSER_APP_TOKENS = {
    "zen.exe": ("zen", "cc3f795055660fc9"),
    "chrome.exe": ("chrome",),
    "msedge.exe": ("msedge", "edge"),
    "firefox.exe": ("firefox", "308046b0af4a39cb"),
    "brave.exe": ("brave",),
    "opera.exe": ("opera",),
    "vivaldi.exe": ("vivaldi",),
    "arc.exe": ("arc",),
}

# UWP streaming apps hosted inside ApplicationFrameHost.exe
UWP_VIDEO_TOKENS = (
    "netflix",
    "primevideo",
    "hotstar",
    "disney",
    "zunevideo",
    "video.ui",
    "media.player",
    "mediaplayer",
    "crunchyroll",
)

# Title keywords indicating a video-centric fullscreen browser tab
VIDEO_TITLE_HINTS = (
    "youtube",
    "netflix",
    "prime video",
    "hotstar",
    "crunchyroll",
    "aniwatch",
    "hianime",
    "twitch",
    "vimeo",
    "bilibili",
    "dailymotion",
    "jiocinema",
    "disney+",
)

# Common filler tokens ignored during browser tab vs SMTC title matching
_STOP_WORDS = {
    "the", "and", "for", "with", "from", "that", "this", "watch", "online",
    "free", "full", "video", "youtube", "zen", "browser", "chrome", "edge",
    "firefox", "brave", "opera", "vivaldi", "episode", "official", "audio",
}

# Windows shell classes that must NEVER count as fullscreen apps
SHELL_CLASSES = {
    "progman",
    "workerw",
    "shell_traywnd",
    "shell_secondarytraywnd",
    "notifyiconoverflowwindow",
    "windows.ui.core.corewindow",
    "multitaskingviewframe",
    "foregroundstaging",
}


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def _tokenize_title(text: str) -> Set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {w for w in words if len(w) >= 3 and w not in _STOP_WORDS}


def is_fullscreen_video_playing(
    proc_name: str,
    window_title: str,
    playing_media: Tuple[Tuple[str, str], ...],
) -> bool:
    """
    Returns True ONLY when the fullscreen foreground app matches an actively
    PLAYING video session in Windows SMTC (excluding audio-only apps like Spotify,
    and checking tab title overlap for browsers so F11 reading docs with background
    music shrinks Aria instead of hiding it).
    """
    if not playing_media:
        return False

    p = (proc_name or "").lower()
    win_low = (window_title or "").lower()

    # 1. Dedicated video player apps
    if p in VIDEO_PLAYER_PROCESSES:
        tokens = VIDEO_PLAYER_PROCESSES[p]
        return any(any(tok in app_id for tok in tokens) for app_id, _ in playing_media)

    # 2. UWP streaming / video apps hosted inside ApplicationFrameHost.exe
    if p == "applicationframehost.exe":
        return any(any(tok in app_id for tok in UWP_VIDEO_TOKENS) for app_id, _ in playing_media)

    # 3. Browsers: require SMTC playing from this browser AND matching video title/site
    if p in BROWSER_APP_TOKENS:
        app_tokens = BROWSER_APP_TOKENS[p]
        win_words = _tokenize_title(win_low)
        win_video_hint = any(h in win_low for h in VIDEO_TITLE_HINTS)

        for app_id, media_title in playing_media:
            if not any(tok in app_id for tok in app_tokens):
                continue
            if not media_title:
                return True
            if win_video_hint:
                return True
            # Match direct substring or meaningful shared words with active tab title
            if len(media_title) >= 4 and (media_title[:16] in win_low or media_title in win_low):
                return True
            media_words = _tokenize_title(media_title)
            if media_words and len(media_words & win_words) >= min(2, len(media_words)):
                return True
        return False

    return False


# ---------------------------------------------------------------------------
# Lightweight Win32 Window Inspection Helpers
# ---------------------------------------------------------------------------

class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.wintypes.DWORD),
        ("rcMonitor", ctypes.wintypes.RECT),
        ("rcWork", ctypes.wintypes.RECT),
        ("dwFlags", ctypes.wintypes.DWORD),
    ]


_MONITOR_DEFAULTTONEAREST = 2
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _get_window_class(hwnd: int) -> str:
    if sys.platform != "win32" or not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(128)
    n = ctypes.windll.user32.GetClassNameW(hwnd, buf, 128)
    return buf.value[:n].strip().lower() if n > 0 else ""


def _get_window_title(hwnd: int) -> str:
    if sys.platform != "win32" or not hwnd:
        return ""
    length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def _get_process_name(hwnd: int) -> str:
    if sys.platform != "win32" or not hwnd:
        return ""
    pid = ctypes.wintypes.DWORD(0)
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    handle = ctypes.windll.kernel32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value
    )
    if not handle:
        return ""
    try:
        size = ctypes.wintypes.DWORD(260)
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
    except Exception:
        pass
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)
    return ""


def _is_window_fullscreen(hwnd: int) -> bool:
    if sys.platform != "win32" or not hwnd:
        return False
    user32 = ctypes.windll.user32
    if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return False
    cls = _get_window_class(hwnd)
    if cls in SHELL_CLASSES:
        return False

    rect = ctypes.wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w < 400 or h < 300:
        return False

    hmon = user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return False
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(_MONITORINFO)
    if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return False

    m = mi.rcMonitor
    tol = 4
    return (
        rect.left <= m.left + tol
        and rect.top <= m.top + tol
        and rect.right >= m.right - tol
        and rect.bottom >= m.bottom - tol
    )


def classify_window(proc_name: str, title: str) -> str:
    """Classifies foreground window into 'lecture', 'focus', or 'normal'."""
    p = (proc_name or "").lower()
    t = (title or "").lower()
    if any(k in t for k in LECTURE_TITLE_HINTS):
        return "lecture"
    if p in FOCUS_PROCESSES or any(k in t for k in FOCUS_TITLE_HINTS):
        return "focus"
    return "normal"


# ---------------------------------------------------------------------------
# Context Pose & Engine
# ---------------------------------------------------------------------------

@dataclass
class ContextPose:
    glow_delta: float = 0.0
    scale_mult: float = 1.0
    opacity_mult: float = 1.0
    hide_for_fullscreen: bool = False
    fs_app_compact: bool = False
    chill_active: bool = False
    flow_intensity: float = 0.0


class ContextEngine:
    """
    Observes the active Windows foreground window (0.4s poll) and SMTC media
    state to drive:
      - Fullscreen Video Auto-Hide (playing video -> hide; other fullscreen app -> shrink)
      - Auto-Focus & Flow-State Halo (brisk ~1.0–1.4s release when switching away)
      - Lecture / Chill Mode (calm low-distraction state)
    """

    def __init__(
        self,
        enable_fullscreen_hide: bool = True,
        enable_auto_focus: bool = True,
        enable_lecture_mode: bool = True,
    ) -> None:
        self.enable_fullscreen_hide = enable_fullscreen_hide
        self.enable_auto_focus = enable_auto_focus
        self.enable_lecture_mode = enable_lecture_mode

        self._last_poll = 0.0
        self.active_kind = "normal"   # "normal", "focus", "lecture"
        self.active_app = ""
        self.active_title = ""
        self.fullscreen_active = False

        # Fullscreen video hide vs app shrink state
        self._fs_video_playing = False
        self._fs_video_grace_until = 0.0
        self._fs_shrink_blend = 0.0

        # Auto-Focus & Flow-State tracking
        self._focus_hold_sec = 0.0
        self._non_focus_sec = 0.0
        self.auto_focus_owned = False
        self.flow_streak_sec = 0.0
        self._flow_blend = 0.0

        # Lecture / Chill tracking
        self.chill_active = False
        self._chill_blend = 0.0

    def status_text(self) -> str:
        if self.enable_fullscreen_hide and self.fullscreen_active:
            if self._fs_video_playing:
                return "Context: FS Video (Hidden)"
            return "Context: FS App (Compact)"
        if self.chill_active:
            return "Context: Lecture / Chill"
        if self.flow_streak_sec >= 60.0:
            mins = int(self.flow_streak_sec // 60)
            return f"Context: Flow Focus ({mins}m)"
        if self.active_kind == "focus" and self.enable_auto_focus:
            return "Context: Study / Code"
        return "Context: Normal"

    def _poll_foreground(self, own_hwnds: Set[int]) -> None:
        if sys.platform != "win32":
            return
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd or int(hwnd) in own_hwnds:
            return
        self.fullscreen_active = _is_window_fullscreen(hwnd)
        self.active_app = _get_process_name(hwnd)
        self.active_title = _get_window_title(hwnd)
        self.active_kind = classify_window(self.active_app, self.active_title)

    def step(
        self,
        now: float,
        dt: float,
        own_hwnds: Set[int],
        idle_sec: float,
        mood: str,
        manual_mood_lock: bool,
        playing_media: Tuple[Tuple[str, str], ...] = (),
    ) -> Tuple[ContextPose, Optional[dict]]:
        event: Optional[dict] = None

        # 1. Poll foreground window every 0.4s (snappy response when switching windows)
        if now - self._last_poll >= 0.4:
            self._last_poll = now
            self._poll_foreground(own_hwnds)

        # 2. Fullscreen Video Auto-Hide vs Fullscreen App Shrink
        hide_fs = False
        fs_compact = False
        if self.enable_fullscreen_hide and self.fullscreen_active:
            raw_vid = is_fullscreen_video_playing(
                self.active_app, self.active_title, playing_media
            )
            if raw_vid:
                self._fs_video_playing = True
                self._fs_video_grace_until = now + 0.55
            elif now >= self._fs_video_grace_until:
                self._fs_video_playing = False

            if self._fs_video_playing:
                hide_fs = True
            else:
                fs_compact = True
        else:
            self._fs_video_playing = False
            self._fs_video_grace_until = 0.0

        tgt_shrink = 1.0 if fs_compact else 0.0
        self._fs_shrink_blend += (tgt_shrink - self._fs_shrink_blend) * (
            1.0 - math.exp(-dt * 7.5)
        )

        # 3. Lecture / Chill Mode
        self.chill_active = (
            self.enable_lecture_mode
            and self.active_kind == "lecture"
            and mood != "sleep"
        )
        tgt_chill = 1.0 if self.chill_active else 0.0
        self._chill_blend += (tgt_chill - self._chill_blend) * (1.0 - math.exp(-dt * 4.0))

        # 4. Auto-Focus & Flow-State Halo
        in_focus_app = self.enable_auto_focus and self.active_kind == "focus" and idle_sec < 45.0
        if in_focus_app:
            self._focus_hold_sec += dt
            self._non_focus_sec = 0.0
            if (
                not self.auto_focus_owned
                and not manual_mood_lock
                and mood == "idle"
                and self._focus_hold_sec >= 14.0
            ):
                self.auto_focus_owned = True
                event = {"type": "auto_focus_on", "app": self.active_app}
        else:
            self._focus_hold_sec = max(0.0, self._focus_hold_sec - dt * 2.5)
            self._non_focus_sec += dt
            # Fast ~1.0s exit (with 0.4s poll = ~1.0–1.4s total) instead of 7–10s lag
            if self.auto_focus_owned and self._non_focus_sec >= 1.0:
                self.auto_focus_owned = False
                if mood == "focus":
                    event = {"type": "auto_focus_off"}

        # Flow-State streak builds while in cyan Focus mode & actively working
        if mood == "focus" and idle_sec < 60.0 and not hide_fs:
            self.flow_streak_sec += dt
        else:
            self.flow_streak_sec = max(0.0, self.flow_streak_sec - dt * 6.0)

        tgt_flow = _clamp((self.flow_streak_sec - 90.0) / 510.0, 0.0, 1.0)
        if mood == "focus" and self.flow_streak_sec >= 20.0:
            tgt_flow = max(tgt_flow, 0.28)
        self._flow_blend += (tgt_flow - self._flow_blend) * (1.0 - math.exp(-dt * 3.0))

        # Non-video fullscreen apps shrink Aria gently to 74% size
        scale_mult = 1.0 - 0.26 * self._fs_shrink_blend
        opacity_mult = 1.0 - 0.10 * self._chill_blend
        glow_delta = (
            -0.06 * self._chill_blend
            - 0.06 * self._fs_shrink_blend
            + 0.06 * self._flow_blend
        )

        return (
            ContextPose(
                glow_delta=glow_delta,
                scale_mult=_clamp(scale_mult, 0.65, 1.0),
                opacity_mult=_clamp(opacity_mult, 0.70, 1.0),
                hide_for_fullscreen=hide_fs,
                fs_app_compact=fs_compact,
                chill_active=self.chill_active,
                flow_intensity=self._flow_blend,
            ),
            event,
        )

    def apply_to_look(self, look) -> None:
        if self._chill_blend > 0.02:
            look.lid = _clamp(look.lid + 0.16 * self._chill_blend, 0.0, 0.85)
            look.warm = _clamp(look.warm + 0.12 * self._chill_blend, 0.0, 1.0)

    def draw_back(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        r: float,
        h: float,
        now: float,
    ) -> None:
        """Draws a calm breathing cyan Flow-State Halo ring behind Aria during focus streaks."""
        if self._flow_blend < 0.04:
            return
        p.save()
        pulse = 0.5 + 0.5 * math.sin(now * 1.45)
        alpha = self._flow_blend * (0.28 + 0.22 * pulse)

        ring_r = r * (1.42 + 0.14 * pulse + 0.12 * self._flow_blend)
        pen = QPen(QColor(56, 189, 248, int(210 * alpha)), max(1.3, h * 0.022))
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(cx, cy - r * 0.12), ring_r, ring_r)

        if self._flow_blend > 0.45:
            inner_a = (self._flow_blend - 0.45) / 0.55
            p.translate(cx, cy - r * 0.12)
            p.rotate((now * 12.0) % 360.0)
            dash_pen = QPen(
                QColor(125, 211, 252, int(145 * inner_a * (0.65 + 0.35 * pulse))),
                max(1.0, h * 0.015),
                Qt.DashLine,
            )
            p.setPen(dash_pen)
            ir = r * 1.24
            p.drawEllipse(QPointF(0.0, 0.0), ir, ir)
        p.restore()

#Reels Distraction Overlay (Shield / Smoke / Spotlight) -----------------------------------

class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def _rg_idle_seconds() -> float:
    """Seconds since last keyboard/mouse input (pauses timer if user walks away)."""
    try:
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            tick = ctypes.windll.kernel32.GetTickCount()
            return ((tick - lii.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        pass
    return 0.0


def _rg_foreground_info() -> Tuple[int, str, str, Optional[Tuple[int, int, int, int]]]:
    """Return (hwnd, title, exe_name, (x, y, w, h)) of the foreground window."""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return (0, "", "", None)

        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value

        exe_name = ""
        pid = ctypes.wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if hproc:
                try:
                    pbuf = ctypes.create_unicode_buffer(260)
                    size = ctypes.wintypes.DWORD(260)
                    if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(size)):
                        exe_name = os.path.basename(pbuf.value)
                finally:
                    kernel32.CloseHandle(hproc)

        win_rect = None
        rect = ctypes.wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w > 120 and h > 120:
                win_rect = (rect.left, rect.top, w, h)

        return (int(hwnd), title, exe_name, win_rect)
    except Exception:
        return (0, "", "", None)


def _rg_is_reels_active(title: str, exe: str, playing_media: str = "") -> bool:
    """Detect Instagram / Reels without false alarms on editors, AI chats, or DMs."""
    t = (title or "").lower()
    p = (exe or "").lower()
    m = (playing_media or "").lower()

    ignore_exes = (
        "code.exe", "pycharm", "windowsterminal.exe", "powershell.exe",
        "cmd.exe", "notepad", "python.exe", "pythonw.exe",
    )
    if any(k in p for k in ignore_exes):
        return False

    ignore_titles = ("visual studio code", "github", "gemini", "chatgpt", "claude")
    if any(k in t for k in ignore_titles):
        return False

    # Allow replying to Instagram DMs without throwing up a shield
    dm_exempt = ("inbox", "direct", "chats", "messages")
    if any(k in t for k in dm_exempt):
        return False

    # Match Instagram / Reels (add "shorts" here later if you want YouTube Shorts guarded too)
    if "instagram" in t or "reels" in t:
        return True

    browsers = ("zen", "chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc")
    if any(b in p for b in browsers) and ("instagram" in m or "reels" in m):
        return True

    return False


REELS_NUDGE_QUIPS = (
    "{mins} min on Reels already... just saying.",
    "Quick check—{mins} min in. Thumb autopilot or actual reason?",
    "{mins} min down. Wrap this one up before the algorithm eats your hour.",
)

REELS_SHIELD_QUIPS = (
    "{mins} min on Reels. Shield's up.",
    "{mins} min in. Ember wall deployed—switch tabs to drop it.",
    "{mins} min on Reels. Blocking the feed until you leave.",
)

REELS_CLOUDS_QUIPS = (
    "{mins} min on Reels. Good luck seeing through this.",
    "{mins} min in. Summoning storm clouds until you close Instagram.",
    "{mins} min on Reels. Total smokeout—might as well switch tabs.",
)

REELS_FLAME_QUIPS = (
    "{mins} min on Reels. Taking over the screen.",
    "{mins} min in. Meet my big twin—switch tabs to put it out.",
    "{mins} min on Reels. Burning the view until you move on.",
)

REELS_COOLDOWN_QUIPS = (
    "Alright, lowering it. Don't make me come back in 30 seconds.",
    "Okay, taking a breather... seriously though, close the tab.",
)

REELS_REPOP_QUIPS = (
    "{mins} min on Reels and still scrolling? Round two.",
    "{mins} min in. Told you I'd be right back.",
    "{mins} min on Reels. Switch tabs and I'll get out of your way.",
)


@dataclass
class ReelsEvent:
    speech: str = ""
    emotion: str = ""
    hand: Optional[str] = None
    duration: float = 5.5
    blocking: bool = False
    mode: str = ""
    # Aria positioning: (x, y) target for V-Shield, or return_home=True when done
    move_target: Optional[Tuple[int, int]] = None
    return_home: bool = False


class ReelsDistractionOverlay(QWidget):
    """
    Reusable frameless overlay (~1.5x larger, ~90% opaque, zero close button,
    zero text clutter) covering the center Reels area.
    Three rotating visual modes:
      1. 'shield' -> Large V-shaped Obsidian & Molten-Gold Ember Crest Shield
      2. 'clouds' -> Dense billowing dark storm clouds with glowing ember sparks
      3. 'flame'  -> Giant layered vector fire flame growing in the center
    """

    MAX_OPACITY = 0.90  # ~90% opaque (10% subtle translucency)

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

        self.mode = "shield"
        self._fade = 0.0
        self._grow = 0.0
        self._active = False
        self._last_anchor: Optional[Tuple[int, int, int, int]] = None

        rng = random.Random(42)
        self._sparks = [
            (rng.uniform(0.14, 0.86), rng.random(), rng.uniform(0.4, 1.1), rng.uniform(2.2, 4.6))
            for _ in range(22)
        ]
        # Dense overlapping cloud puffs covering the entire center Reels area
        self._clouds = [
            # (cx_frac, cy_frac, rx_frac, ry_frac, phase, shade)
            (0.50, 0.50, 0.34, 0.30, 0.0, 22),
            (0.32, 0.42, 0.28, 0.25, 1.1, 28),
            (0.68, 0.43, 0.28, 0.25, 2.2, 26),
            (0.34, 0.62, 0.27, 0.24, 3.0, 24),
            (0.66, 0.60, 0.27, 0.24, 4.1, 25),
            (0.50, 0.28, 0.26, 0.22, 0.7, 30),
            (0.50, 0.72, 0.26, 0.22, 1.9, 20),
            (0.22, 0.52, 0.22, 0.20, 2.8, 32),
            (0.78, 0.52, 0.22, 0.20, 3.6, 30),
            (0.42, 0.34, 0.22, 0.20, 4.7, 36),
            (0.58, 0.36, 0.22, 0.20, 5.2, 34),
            (0.44, 0.64, 0.23, 0.20, 0.4, 32),
            (0.58, 0.64, 0.23, 0.20, 1.5, 28),
            (0.50, 0.48, 0.24, 0.22, 2.5, 38),
        ]

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(36)  # ~28 FPS smooth & lightweight
        self._anim_timer.timeout.connect(self._on_tick)

        self.resize(620, 740)
        self.hide()

    def start_mode(
        self,
        mode: str,
        win_rect: Optional[Tuple[int, int, int, int]],
    ) -> None:
        self.mode = mode
        self._active = True
        self._position_over_window(win_rect)
        if not self.isVisible():
            self._fade = 0.0
            self._grow = 0.0
            self.show()
        else:
            self._grow = 0.15
        if not self._anim_timer.isActive():
            self._anim_timer.start()
        self.update()

    def update_live(self, win_rect: Optional[Tuple[int, int, int, int]]) -> None:
        if self._active and win_rect:
            self._position_over_window(win_rect)

    def stop_blocking(self) -> None:
        self._active = False
        if not self.isVisible():
            self._anim_timer.stop()

    def _position_over_window(self, win_rect: Optional[Tuple[int, int, int, int]]) -> None:
        if not win_rect:
            return
        wx, wy, ww, wh = win_rect
        # ~1.5x larger than the original card to firmly cover the Reels feed
        ow = int(max(520, min(700, ww * 0.50)))
        oh = int(max(580, min(820, wh * 0.84)))
        ox = int(wx + (ww - ow) * 0.50)
        oy = int(wy + (wh - oh) * 0.48)
        target = (ox, oy, ow, oh)
        if self._last_anchor != target:
            self._last_anchor = target
            self.setGeometry(ox, oy, ow, oh)

    def _on_tick(self) -> None:
        if self._active:
            self._fade = min(1.0, self._fade + 0.10)
            self._grow = min(1.0, self._grow + 0.075)
        else:
            self._fade = max(0.0, self._fade - 0.14)
            self._grow = max(0.0, self._grow - 0.10)
            if self._fade <= 0.01:
                self._anim_timer.stop()
                self.hide()
                return
        self.update()

    def paintEvent(self, _event) -> None:
        if self._fade <= 0.01:
            return
        now = time.perf_counter()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setOpacity(self._fade * self.MAX_OPACITY)

        # Smooth ease-out scale-up when summoning
        ease = 1.0 - (1.0 - self._grow) ** 3
        w, h = float(self.width()), float(self.height())
        scale = 0.35 + 0.65 * ease

        p.save()
        p.translate(w * 0.5, h * 0.54)
        p.scale(scale, scale)
        p.translate(-w * 0.5, -h * 0.54)

        if self.mode == "shield":
            self._paint_v_shield(p, w, h, now)
        elif self.mode == "clouds":
            self._paint_dark_clouds(p, w, h, now)
        else:
            self._paint_giant_flame(p, w, h, now)

        p.restore()

    def _paint_v_shield(self, p: QPainter, w: float, h: float, now: float) -> None:
        cx = w * 0.5
        top_y = h * 0.09
        shoulder_y = h * 0.18
        mid_y = h * 0.55
        tip_y = h * 0.89
        half_w = w * 0.42
        pulse = 0.5 + 0.5 * math.sin(now * 3.6)

        # Classic V-shaped crest shield path
        shield = QPainterPath()
        shield.moveTo(cx, top_y)
        shield.lineTo(cx + half_w, shoulder_y)
        shield.cubicTo(
            cx + half_w * 0.96, mid_y,
            cx + half_w * 0.54, tip_y - h * 0.09,
            cx, tip_y,
        )
        shield.cubicTo(
            cx - half_w * 0.54, tip_y - h * 0.09,
            cx - half_w * 0.96, mid_y,
            cx - half_w, shoulder_y,
        )
        shield.closeSubpath()

        # Soft molten outer halo
        p.setPen(Qt.NoPen)
        halo = QRadialGradient(cx, h * 0.48, max(w, h) * 0.50)
        halo.setColorAt(0.0, QColor(255, 132, 42, int(90 + 30 * pulse)))
        halo.setColorAt(0.68, QColor(255, 96, 28, 36))
        halo.setColorAt(1.0, QColor(255, 80, 20, 0))
        p.setBrush(halo)
        p.drawEllipse(QPointF(cx, h * 0.48), half_w * 1.18, (tip_y - top_y) * 0.58)

        # Solid obsidian-charcoal shield body
        body_grad = QLinearGradient(cx, top_y, cx, tip_y)
        body_grad.setColorAt(0.0, QColor(34, 38, 48, 255))
        body_grad.setColorAt(0.45, QColor(18, 20, 28, 255))
        body_grad.setColorAt(1.0, QColor(14, 15, 22, 255))
        p.setBrush(body_grad)
        p.drawPath(shield)

        # Inner V-energy sheen & rising sparks clipped inside the shield
        p.save()
        p.setClipPath(shield)

        facet = QPainterPath()
        facet.moveTo(cx, top_y)
        facet.lineTo(cx + half_w, shoulder_y)
        facet.lineTo(cx, tip_y)
        facet.closeSubpath()
        p.setBrush(QColor(255, 255, 255, 12))
        p.drawPath(facet)

        # Firelight underglow from Aria below
        under = QRadialGradient(cx, tip_y, half_w * 1.15)
        under.setColorAt(0.0, QColor(255, 138, 46, int(130 + 35 * pulse)))
        under.setColorAt(0.55, QColor(255, 96, 26, 35))
        under.setColorAt(1.0, QColor(255, 80, 20, 0))
        p.setBrush(under)
        p.drawRect(QRectF(0, 0, w, h))

        for sx_f, sy_f, spd, r in self._sparks:
            prog = (sy_f + now * 0.22 * spd) % 1.0
            sx = w * sx_f + math.sin(now * 2.4 + sx_f * 8.0) * 10.0
            sy = tip_y - prog * (tip_y - top_y)
            a = int(190 * math.sin(prog * math.pi))
            p.setBrush(QColor(255, 186, 98, a))
            p.drawEllipse(QPointF(sx, sy), r * 0.7, r * 0.7)
        p.restore()

        # Inner recessed molten trim
        p.save()
        p.translate(cx, h * 0.49)
        p.scale(0.89, 0.89)
        p.translate(-cx, -h * 0.49)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 148, 56, int(135 + 45 * pulse)), 2.2))
        p.drawPath(shield)
        p.restore()

        # Outer glowing molten-gold rim
        rim = QLinearGradient(cx, top_y, cx, tip_y)
        rim.setColorAt(0.0, QColor(255, 214, 132, 255))
        rim.setColorAt(0.5, QColor(255, 134, 44, int(225 + 30 * pulse)))
        rim.setColorAt(1.0, QColor(255, 198, 108, 255))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QBrush(rim), 5.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(shield)

        # Central glowing flame crest emblem
        ey = h * 0.44
        crest = QPainterPath()
        crest.moveTo(cx, ey - 72)
        crest.cubicTo(cx + 22, ey - 28, cx + 52, ey - 8, cx + 38, ey + 34)
        crest.cubicTo(cx + 28, ey + 56, cx + 10, ey + 64, cx, ey + 72)
        crest.cubicTo(cx - 10, ey + 64, cx - 28, ey + 56, cx - 38, ey + 34)
        crest.cubicTo(cx - 52, ey - 8, cx - 22, ey - 28, cx, ey - 72)
        crest.closeSubpath()

        cgrad = QLinearGradient(cx, ey - 72, cx, ey + 72)
        cgrad.setColorAt(0.0, QColor(255, 224, 140, 235))
        cgrad.setColorAt(0.55, QColor(255, 136, 42, 220))
        cgrad.setColorAt(1.0, QColor(210, 62, 18, 200))
        p.setPen(QPen(QColor(255, 232, 170, 210), 1.8))
        p.setBrush(cgrad)
        p.drawPath(crest)

    def _paint_dark_clouds(self, p: QPainter, w: float, h: float, now: float) -> None:
        p.setPen(Qt.NoPen)

        # Heavy opaque dark-cloud core
        core = QRadialGradient(w * 0.5, h * 0.5, min(w, h) * 0.46)
        core.setColorAt(0.0, QColor(18, 20, 26, 255))
        core.setColorAt(0.70, QColor(22, 24, 30, 248))
        core.setColorAt(1.0, QColor(22, 24, 30, 0))
        p.setBrush(core)
        p.drawEllipse(QPointF(w * 0.5, h * 0.5), w * 0.46, h * 0.44)

        # Billowing layered storm puffs
        for cx_f, cy_f, rx_f, ry_f, phase, shade in self._clouds:
            ox = math.sin(now * 0.85 + phase) * 14.0
            oy = math.cos(now * 0.70 + phase * 1.3) * 10.0
            cx = w * cx_f + ox
            cy = h * cy_f + oy
            rx = w * rx_f
            ry = h * ry_f
            g = QRadialGradient(cx - rx * 0.12, cy - ry * 0.15, max(rx, ry))
            g.setColorAt(0.0, QColor(shade + 26, shade + 28, shade + 34, 252))
            g.setColorAt(0.58, QColor(shade, shade + 2, shade + 7, 244))
            g.setColorAt(0.86, QColor(shade - 6, shade - 5, shade, 150))
            g.setColorAt(1.0, QColor(14, 16, 22, 0))
            p.setBrush(g)
            p.drawEllipse(QPointF(cx, cy), rx, ry)

        # Occasional glowing ember flash deep inside the clouds
        flash = max(0.0, math.sin(now * 2.7) * math.sin(now * 5.9 + 1.2))
        if flash > 0.35:
            intensity = int(130 * ((flash - 0.35) / 0.65))
            fg = QRadialGradient(w * 0.54, h * 0.54, w * 0.22)
            fg.setColorAt(0.0, QColor(255, 132, 42, intensity))
            fg.setColorAt(1.0, QColor(255, 90, 20, 0))
            p.setBrush(fg)
            p.drawEllipse(QPointF(w * 0.54, h * 0.54), w * 0.22, h * 0.20)

        # Glowing orange cinders drifting across the dark clouds
        for sx_f, sy_f, spd, r in self._sparks:
            prog = (sy_f + now * 0.16 * spd) % 1.0
            sx = w * sx_f + math.cos(now * 1.9 + sy_f * 7.0) * 16.0
            sy = h * 0.82 - prog * (h * 0.64)
            a = int(220 * math.sin(prog * math.pi))
            p.setBrush(QColor(255, 146, 56, a))
            p.drawEllipse(QPointF(sx, sy), r * 0.85, r * 0.85)

    def _paint_giant_flame(self, p: QPainter, w: float, h: float, now: float) -> None:
        cx = w * 0.5
        base_y = h * 0.88
        tip_y = h * 0.08
        fh = base_y - tip_y
        fw = w * 0.42
        sway = math.sin(now * 4.4) * 16.0
        sway2 = math.sin(now * 6.8 + 1.1) * 10.0
        pulse = 0.5 + 0.5 * math.sin(now * 5.2)

        # Warm glowing aura behind the giant flame
        p.setPen(Qt.NoPen)
        aura = QRadialGradient(cx, h * 0.54, max(w, h) * 0.50)
        aura.setColorAt(0.0, QColor(255, 128, 36, int(115 + 30 * pulse)))
        aura.setColorAt(0.65, QColor(255, 84, 20, 42))
        aura.setColorAt(1.0, QColor(255, 60, 10, 0))
        p.setBrush(aura)
        p.drawEllipse(QPointF(cx, h * 0.54), fw * 1.25, fh * 0.58)

        # 1. Outer roaring flame silhouette (matching Aria's layered teardrop style)
        outer = QPainterPath()
        outer.moveTo(cx, base_y)
        outer.cubicTo(
            cx + fw * 1.12, base_y,
            cx + fw * 1.18, base_y - fh * 0.44,
            cx + fw * 0.62 + sway2 * 0.5, base_y - fh * 0.68,
        )
        outer.cubicTo(
            cx + fw * 0.46, base_y - fh * 0.54,
            cx + fw * 0.34 + sway * 0.5, base_y - fh * 0.80,
            cx + sway, tip_y,
        )
        outer.cubicTo(
            cx - fw * 0.28 + sway * 0.4, base_y - fh * 0.78,
            cx - fw * 0.44, base_y - fh * 0.52,
            cx - fw * 0.66 - sway2 * 0.5, base_y - fh * 0.64,
        )
        outer.cubicTo(
            cx - fw * 1.16, base_y - fh * 0.40,
            cx - fw * 1.12, base_y,
            cx, base_y,
        )
        outer.closeSubpath()

        og = QLinearGradient(cx, tip_y, cx, base_y)
        og.setColorAt(0.0, QColor(255, 106, 26, 255))
        og.setColorAt(0.50, QColor(255, 138, 34, 255))
        og.setColorAt(1.0, QColor(255, 178, 52, 255))
        p.setBrush(og)
        p.drawPath(outer)

        # 2. Mid bright amber-gold layer
        mid = QPainterPath()
        mw, mh = fw * 0.74, fh * 0.76
        mid.moveTo(cx, base_y - 10)
        mid.cubicTo(
            cx + mw * 1.08, base_y - 10,
            cx + mw * 0.98, base_y - mh * 0.52,
            cx + sway2 * 0.8, base_y - mh,
        )
        mid.cubicTo(
            cx - mw * 0.98, base_y - mh * 0.52,
            cx - mw * 1.08, base_y - 10,
            cx, base_y - 10,
        )
        mid.closeSubpath()

        mg = QLinearGradient(cx, base_y - mh, cx, base_y)
        mg.setColorAt(0.0, QColor(255, 172, 48, 255))
        mg.setColorAt(0.55, QColor(255, 212, 86, 255))
        mg.setColorAt(1.0, QColor(255, 238, 140, 255))
        p.setBrush(mg)
        p.drawPath(mid)

        # 3. Hot glowing pale-yellow inner core
        cw, ch = fw * 0.44, fh * 0.46
        core = QPainterPath()
        core.moveTo(cx, base_y - 22)
        core.cubicTo(
            cx + cw * 1.1, base_y - 22,
            cx + cw * 0.85, base_y - ch * 0.58,
            cx - sway2 * 0.4, base_y - ch,
        )
        core.cubicTo(
            cx - cw * 0.85, base_y - ch * 0.58,
            cx - cw * 1.1, base_y - 22,
            cx, base_y - 22,
        )
        core.closeSubpath()

        cg = QRadialGradient(cx, base_y - ch * 0.35, ch * 0.65)
        cg.setColorAt(0.0, QColor(255, 252, 220, 255))
        cg.setColorAt(0.65, QColor(255, 234, 138, 245))
        cg.setColorAt(1.0, QColor(255, 198, 76, 180))
        p.setBrush(cg)
        p.drawPath(core)

        # 4. Rising sparks around the giant flame
        for sx_f, sy_f, spd, r in self._sparks[:12]:
            prog = (sy_f + now * 0.24 * spd) % 1.0
            sx = w * sx_f + math.sin(now * 3.0 + sx_f * 10.0) * 14.0
            sy = base_y - prog * (fh * 1.05)
            a = int(220 * math.sin(prog * math.pi))
            p.setBrush(QColor(255, 196, 84, a))
            p.drawEllipse(QPointF(sx, sy), r * 0.8, r * 1.15)


class ReelsGuard:
    """
    Instagram Reels guard with independent, non-combined stage timers:
      - 5 min active Reels  -> First nudge (timer RESETS to 0)
      - 15 min fresh timer  -> Rotating distraction overlay (4-5 min, no close button)
      - Auto-drop after 4-5 min -> If still on Reels, re-pops in 30-60s with a NEW mode
      - Leaving Instagram hides overlay immediately; 2 min off Instagram resets all timers
      - Automatically pauses if user is AFK (>90s idle)
    """

    NUDGE_AFTER_SEC = 5 * 60.0        # 5 min -> nudge
    INTERVENE_AFTER_SEC = 15 * 60.0   # fresh 15 min AFTER nudge -> intervention
    BLOCK_MIN_SEC = 4 * 60.0          # 4 min min distraction
    BLOCK_MAX_SEC = 5 * 60.0          # 5 min max distraction
    REPOP_MIN_SEC = 30.0              # 30s min re-pop if still scrolling
    REPOP_MAX_SEC = 60.0              # 60s max re-pop if still scrolling
    CLEAN_RESET_OFF_SEC = 120.0       # 2 min off Instagram -> full reset
    HIDE_GRACE_SEC = 1.2              # brief focus-flicker tolerance
    AFK_PAUSE_SEC = 90.0              # pause timers if user walks away

    MODES = ("shield", "clouds", "flame")

    def __init__(self, debug_fast: bool = False) -> None:
        self.enabled = True
        self.state = "WATCHING"
        self.stage_elapsed = 0.0
        self.session_total = 0.0
        self.off_elapsed = 0.0
        self.block_duration = 240.0
        self.repop_delay = 45.0
        self.last_mode = ""
        self.current_mode = ""
        self._aria_moved_for_shield = False

        self._poll_accum = 0.5
        self._cached_hwnd = 0
        self._cached_title = ""
        self._cached_exe = ""
        self._cached_rect: Optional[Tuple[int, int, int, int]] = None
        self._cached_afk = False

        self.overlay = ReelsDistractionOverlay()

        if debug_fast:
            # Quick test profile: 5s nudge -> 10s intervene -> 8s block -> 4s re-pop
            self.NUDGE_AFTER_SEC = 5.0
            self.INTERVENE_AFTER_SEC = 10.0
            self.BLOCK_MIN_SEC = 8.0
            self.BLOCK_MAX_SEC = 10.0
            self.REPOP_MIN_SEC = 4.0
            self.REPOP_MAX_SEC = 6.0
            self.CLEAN_RESET_OFF_SEC = 15.0

    def _pick_next_mode(self) -> str:
        # Start with V-Shield first on a fresh session, then rotate without repeating
        if not self.last_mode:
            mode = "shield"
        else:
            choices = [m for m in self.MODES if m != self.last_mode]
            mode = random.choice(choices)
        self.last_mode = mode
        return mode

    def _mins_label(self) -> int:
        return max(1, int(round(self.session_total / 60.0)))

    def _quip_for_mode(self, mode: str, is_repop: bool = False) -> str:
        mins = self._mins_label()
        if is_repop:
            return random.choice(REELS_REPOP_QUIPS).format(mins=mins)
        if mode == "shield":
            return random.choice(REELS_SHIELD_QUIPS).format(mins=mins)
        if mode == "clouds":
            return random.choice(REELS_CLOUDS_QUIPS).format(mins=mins)
        return random.choice(REELS_FLAME_QUIPS).format(mins=mins)

    def _shield_aria_pos(self, win_rect: Optional[Tuple[int, int, int, int]]) -> Optional[Tuple[int, int]]:
        """Position Aria slightly below the center of the browser window for V-Shield."""
        if not win_rect:
            return None
        wx, wy, ww, wh = win_rect
        return (int(wx + ww * 0.50), int(wy + wh * 0.78))

    def _reset_session(self) -> None:
        self.state = "WATCHING"
        self.stage_elapsed = 0.0
        self.session_total = 0.0
        self.off_elapsed = 0.0
        self.last_mode = ""
        self._aria_moved_for_shield = False
        self.overlay.stop_blocking()

    def close(self) -> None:
        self.overlay.stop_blocking()
        self.overlay.close()

    def step(
        self,
        dt: float,
        playing_media: str = "",
        suppress: bool = False,
    ) -> Optional[ReelsEvent]:
        if not self.enabled or suppress:
            if self.overlay.isVisible():
                self.overlay.stop_blocking()
            return None

        self._poll_accum += dt
        if self._poll_accum >= 0.5:
            self._poll_accum = 0.0
            self._cached_hwnd, self._cached_title, self._cached_exe, self._cached_rect = (
                _rg_foreground_info()
            )
            self._cached_afk = _rg_idle_seconds() > self.AFK_PAUSE_SEC

        clicking_overlay = (
            self.overlay.isVisible()
            and self._cached_hwnd != 0
            and self._cached_hwnd == int(self.overlay.winId())
        )
        on_reels = clicking_overlay or _rg_is_reels_active(
            self._cached_title, self._cached_exe, playing_media
        )

        if not on_reels:
            self.off_elapsed += dt
            returned = False
            if self.off_elapsed >= self.HIDE_GRACE_SEC and self.overlay.isVisible():
                self.overlay.stop_blocking()
                if self._aria_moved_for_shield:
                    self._aria_moved_for_shield = False
                    returned = True
            if (self.state != "WATCHING" or self.stage_elapsed > 0.0) and (
                self.off_elapsed >= self.CLEAN_RESET_OFF_SEC
            ):
                self._reset_session()
            return ReelsEvent(return_home=True) if returned else None

        self.off_elapsed = 0.0
        if self._cached_afk:
            return None

        self.stage_elapsed += dt
        self.session_total += dt
        win_rect = None if clicking_overlay else self._cached_rect

        # Stage 1: WATCHING -> 5 min nudge, then RESET stage_elapsed to 0
        if self.state == "WATCHING":
            if self.stage_elapsed >= self.NUDGE_AFTER_SEC:
                self.state = "POST_NUDGE"
                self.stage_elapsed = 0.0
                return ReelsEvent(
                    speech=random.choice(REELS_NUDGE_QUIPS).format(mins=self._mins_label()),
                    emotion="curious",
                    hand=None,
                    duration=5.5,
                    blocking=False,
                )
            return None

        # Stage 2: POST_NUDGE -> fresh 15 min countdown -> intervention
        if self.state == "POST_NUDGE":
            if self.stage_elapsed >= self.INTERVENE_AFTER_SEC:
                return self._trigger_intervention(win_rect, is_repop=False)
            return None

        # Stage 3: INTERVENING -> stay up 4-5 min, then drop into COOLDOWN
        if self.state == "INTERVENING":
            if not self.overlay.isVisible():
                self.overlay.start_mode(self.current_mode, win_rect)
            else:
                self.overlay.update_live(win_rect)

            if self.stage_elapsed >= self.block_duration:
                self.overlay.stop_blocking()
                self.state = "COOLDOWN"
                self.stage_elapsed = 0.0
                self.repop_delay = random.uniform(self.REPOP_MIN_SEC, self.REPOP_MAX_SEC)
                go_home = self._aria_moved_for_shield
                self._aria_moved_for_shield = False
                return ReelsEvent(
                    speech=random.choice(REELS_COOLDOWN_QUIPS),
                    emotion="frustrated",
                    hand=None,
                    duration=4.5,
                    blocking=False,
                    return_home=go_home,
                )
            return None

        # Stage 4: COOLDOWN -> still on Reels after 30-60s -> re-pop with NEW mode
        if self.state == "COOLDOWN":
            if self.stage_elapsed >= self.repop_delay:
                return self._trigger_intervention(win_rect, is_repop=True)
            return None

        return None

    def _trigger_intervention(
        self,
        win_rect: Optional[Tuple[int, int, int, int]],
        is_repop: bool,
    ) -> ReelsEvent:
        mode = self._pick_next_mode()
        self.current_mode = mode
        speech = self._quip_for_mode(mode, is_repop=is_repop)
        self.block_duration = random.uniform(self.BLOCK_MIN_SEC, self.BLOCK_MAX_SEC)
        self.state = "INTERVENING"
        self.stage_elapsed = 0.0

        self.overlay.start_mode(mode, win_rect)

        move_target = None
        return_home = False
        if mode == "shield":
            move_target = self._shield_aria_pos(win_rect)
            self._aria_moved_for_shield = move_target is not None
        elif self._aria_moved_for_shield:
            self._aria_moved_for_shield = False
            return_home = True

        hand = "shield" if mode == "shield" else ("wave" if mode == "flame" else None)
        emotion = "angry" if is_repop else ("frustrated" if mode == "shield" else "curious")
        return ReelsEvent(
            speech=speech,
            emotion=emotion,
            hand=hand,
            duration=6.0,
            blocking=True,
            mode=mode,
            move_target=move_target,
            return_home=return_home,
        )