"""
Aria — Lightweight Windows Reflex & Sensor Engine
Watches battery, charger plug/unplug, Windows Power Saver (Energy Saver),
sustained CPU/RAM load, and duration-filtered song-only Windows media.
"""

import asyncio
import ctypes
import ctypes.wintypes
import random
import sys
import time
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import psutil
from PySide6.QtCore import QThread, Signal

try:
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as MediaManager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
    )
    HAS_WINRT_MEDIA = True
except Exception:
    HAS_WINRT_MEDIA = False


# Win32 SYSTEM_POWER_STATUS for Windows 10/11 Battery Saver / Energy Saver detection
class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.wintypes.BYTE),
        ("BatteryFlag", ctypes.wintypes.BYTE),
        ("BatteryLifePercent", ctypes.wintypes.BYTE),
        ("SystemStatusFlag", ctypes.wintypes.BYTE),  # 1 = Battery Saver / Energy Saver ON
        ("BatteryLifeTime", ctypes.wintypes.DWORD),
        ("BatteryFullLifeTime", ctypes.wintypes.DWORD),
    ]


def get_windows_power_saver() -> bool:
    """Returns True when Windows Battery Saver / Energy Saver mode is active."""
    if sys.platform != "win32":
        return False
    status = _SYSTEM_POWER_STATUS()
    try:
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return bool(status.SystemStatusFlag & 1)
    except Exception:
        pass
    return False


# Zen browser identifiers (includes Gecko AppUserModelID hash)
ZEN_APP_IDS = (
    "zen",
    "cc3f795055660fc9",
)

# Dedicated music apps always pass
MUSIC_APP_IDS = (
    "spotify",
    "applemusic",
    "apple music",
    "tidal",
    "foobar",
    "musicbee",
    "winamp",
    "aimp",
    "ytmusic",
    "youtube music",
    "deezer",
    "amazonmusic",
    "groove",
    "zune",
)

# Song duration window for browser tabs (1 to 8 minutes)
MIN_SONG_SECONDS = 60.0
MAX_SONG_SECONDS = 480.0

# Titles/artists containing these are never danced to
NON_MUSIC_KEYWORDS = (
    "lecture",
    "tutorial",
    "course",
    "podcast",
    "interview",
    "vlog",
    "review",
    "unboxing",
    "gameplay",
    "walkthrough",
    "playthrough",
    "explained",
    "how to",
    "professor",
    "calculus",
    "trigonometry",
    "python",
    "coding",
    "programming",
    "news",
    "trailer",
    "teaser",
    "episode",
    "ep.",
    "chapter ",
    "reaction",
    "commentary",
    "documentary",
    "webinar",
    "standup",
    "stand-up",
    "comedy",
    "roast",
    "shorts",
    "#shorts",
    "reel",
)

# Fallback hints when a browser player never reports duration (dur=0s)
MUSIC_HINTS = (
    " - topic",
    "vevo",
    "official video",
    "official audio",
    "lyrical",
    "lyrics",
    "full song",
    "music video",
    "soundtrack",
    " ost",
    "unplugged",
    "remix",
    "lofi",
    "lo-fi",
    "mashup",
    "jukebox",
)

# Allowed to exceed 8 minutes (e.g. lo-fi mixes or full jukeboxes)
LONG_MUSIC_HINTS = (
    "lofi",
    "lo-fi",
    "jukebox",
    "mashup",
    "playlist",
    "nonstop",
    "non-stop",
    "mix",
    "soundtrack",
    "ost",
    "album",
    "concert",
    "unplugged",
)


def _timespan_seconds(ts) -> float:
    if ts is None:
        return 0.0
    if hasattr(ts, "total_seconds"):
        return float(ts.total_seconds())
    if hasattr(ts, "duration"):
        return float(ts.duration) / 10_000_000.0
    return 0.0


def is_likely_song(
    app_id: str,
    title: str,
    artist: str,
    album: str,
    track_number: int,
    duration_s: float,
) -> bool:
    app_low = app_id.lower()
    combined = f"{title} {artist}".lower()

    if any(word in combined for word in NON_MUSIC_KEYWORDS):
        return False
    if any(m in app_low for m in MUSIC_APP_IDS):
        return True
    if duration_s > 0:
        if duration_s < MIN_SONG_SECONDS:
            return False
        if duration_s <= MAX_SONG_SECONDS:
            return True
        return any(word in combined for word in LONG_MUSIC_HINTS)
    if album or track_number > 0:
        return True
    return any(hint in combined for hint in MUSIC_HINTS)


@dataclass
class SystemSnapshot:
    battery_pct: Optional[int] = None
    plugged: Optional[bool] = None
    power_saver: bool = False
    cpu_pct: float = 0.0
    ram_pct: float = 0.0
    busy_reason: Optional[str] = None
    music_playing: bool = False
    media_title: str = ""
    media_app: str = ""
    playing_media: Tuple[Tuple[str, str], ...] = ()
    media_supported: bool = HAS_WINRT_MEDIA


QUIPS = {
    "charger_in": [
        "Plugged in! Back to full flame.",
        "Ah, sweet electricity. Crisis averted.",
        "Juice is flowing again—feeling warm!",
        "Power restored. I'm back on guard duty.",
    ],
    "charger_out": [
        "Unplugged! Running on battery ({pct}% left).",
        "Cutting the cord—{pct}% in the tank.",
        "Off the leash! Battery at {pct}%.",
    ],
    "battery_low": [
        "Battery at {pct}%. Plug me in before I turn into an ember!",
        "Down to {pct}%... getting a little dim here.",
        "{pct}% left, boss. Feed me a charger soon.",
    ],
    "battery_critical": [
        "Critical battery ({pct}%)! Plug in right now!",
        "{pct}%! I'm flickering out here!",
    ],
    "battery_full": [
        "100% charged! You can unplug me whenever.",
        "Full battery! Running hot and ready.",
    ],
    "power_saver_on": [
        "Power Saver on—dropping to low-heat Eco Ember mode (15 FPS)!",
        "Energy Saver detected! Dimming my flame to help your battery last.",
        "Switching to cozy Eco Ember mode until we're off Power Saver.",
    ],
    "power_saver_off": [
        "Power Saver off—back to full flame and 30 FPS!",
        "Full power restored! Turning the heat back up.",
    ],
    "cpu_high": [
        "CPU at {cpu}%! What are we compiling?",
        "Fans are working overtime—CPU hit {cpu}%.",
        "Whoa, {cpu}% CPU load. Holding on tight!",
    ],
    "ram_high": [
        "RAM is at {ram}%—too many browser tabs?",
        "Memory's getting tight ({ram}%). Feeling a bit squished.",
    ],
    "music_start": [
        "Ooh, music! Time to groove.",
        "Nice track—let's vibe.",
    ],
}


def pick_quip(key: str, **kwargs) -> str:
    return random.choice(QUIPS[key]).format(**kwargs)


class ariaSensorWorker(QThread):
    snapshot_updated = Signal(object)
    reflex_triggered = Signal(dict)

    def __init__(
        self,
        cpu_limit: int = 85,
        ram_limit: int = 88,
        low_battery: int = 20,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.cpu_limit = cpu_limit
        self.ram_limit = ram_limit
        self.low_battery = low_battery
        self._running = True

        self.enable_battery = True
        self.enable_power_saver = True
        self.enable_load = True
        self.enable_music = True
        self.enable_video_watch = True

        self._last_hw_poll = 0.0
        self._bat_pct: Optional[int] = None
        self._plugged: Optional[bool] = None
        self._power_saver = False
        self._last_power_saver: Optional[bool] = None
        self._cpu_pct = 0.0
        self._ram_pct = 0.0

        self._last_plugged: Optional[bool] = None
        self._warned_low = False
        self._warned_critical = False
        self._notified_full = False

        self._high_since: Optional[float] = None
        self._low_since: Optional[float] = None
        self._busy_reason: Optional[str] = None
        self._last_load_quip = 0.0

        # Fast media state (polled every 0.35s, stops after 0.45s pause)
        self._music_active = False
        self._music_stopped_at: Optional[float] = None
        self._last_music_quip = 0.0
        self._last_debug_sig = ""
        self._last_emitted_title = ""
        self._last_playing_media: Tuple[Tuple[str, str], ...] = ()
        self._track_durations: Dict[Tuple[str, str], float] = {}
        self._media_manager = None

    def stop(self) -> None:
        self._running = False
        self.wait(1500)

    def run(self) -> None:
        psutil.cpu_percent(interval=None)
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._poll_loop())
        finally:
            loop.close()

    async def _poll_media(self) -> Tuple[bool, str, str, Tuple[Tuple[str, str], ...]]:
        if not HAS_WINRT_MEDIA:
            return False, "", "", ()
        try:
            if self._media_manager is None:
                self._media_manager = await MediaManager.request_async()
            sessions = self._media_manager.get_sessions()
            fallback = None
            all_playing = set()

            for session in sessions:
                info = session.get_playback_info()
                if not info or info.playback_status != PlaybackStatus.PLAYING:
                    continue

                app_id = (session.source_app_user_model_id or "").strip()
                title = artist = album = ""
                track_num = 0
                try:
                    props = await session.try_get_media_properties_async()
                    if props:
                        title = (props.title or "").strip()
                        artist = (props.artist or "").strip()
                        album = (getattr(props, "album_title", "") or "").strip()
                        track_num = int(getattr(props, "track_number", 0) or 0)
                except Exception:
                    pass

                duration_s = 0.0
                try:
                    tl = session.get_timeline_properties()
                    if tl:
                        duration_s = max(
                            0.0,
                            _timespan_seconds(tl.end_time) - _timespan_seconds(tl.start_time),
                        )
                except Exception:
                    pass

                # Record every actively playing session (including non-song videos/lectures)
                all_playing.add((app_id.lower(), title.lower()))

                if not self.enable_music:
                    continue

                track_key = (title, artist)
                if duration_s > 0:
                    self._track_durations[track_key] = duration_s
                    if len(self._track_durations) > 60:
                        self._track_durations.pop(next(iter(self._track_durations)))
                elif track_key in self._track_durations:
                    duration_s = self._track_durations[track_key]

                song_ok = is_likely_song(app_id, title, artist, album, track_num, duration_s)

                sig = f"{app_id}|{title}|{artist}|{int(duration_s)}|{song_ok}"
                if sig != self._last_debug_sig:
                    self._last_debug_sig = sig
                    verdict = "SONG" if song_ok else "SKIP"
                    print(
                        f"[Aria Media -> {verdict}] app={app_id!r} title={title!r} "
                        f"artist={artist!r} dur={int(duration_s)}s",
                        flush=True,
                    )

                if not song_ok:
                    continue

                display = f"{title} · {artist}" if (title and artist) else title
                if any(z in app_id.lower() for z in ZEN_APP_IDS):
                    if fallback is None or fallback[2] != "Zen":
                        fallback = (True, display, "Zen")
                elif fallback is None:
                    short_app = app_id.split("!")[-1].replace(".exe", "")
                    fallback = (True, display, short_app or "Media")

            playing_tuple = tuple(sorted(all_playing))
            if fallback:
                return fallback[0], fallback[1], fallback[2], playing_tuple
            return False, "", "", playing_tuple
        except Exception:
            self._media_manager = None
        return False, "", "", ()

    def _poll_hardware(self, now: float) -> None:
        bat = psutil.sensors_battery()
        self._bat_pct = int(round(bat.percent)) if bat else None
        self._plugged = bool(bat.power_plugged) if bat else None
        self._power_saver = get_windows_power_saver()
        self._cpu_pct = float(psutil.cpu_percent(interval=None))
        self._ram_pct = float(psutil.virtual_memory().percent)

        # Windows Power Saver / Energy Saver Reflex
        if self.enable_power_saver:
            if self._last_power_saver is not None and self._power_saver != self._last_power_saver:
                if self._power_saver:
                    self.reflex_triggered.emit({
                        "emotion": "yawn",
                        "speech": pick_quip("power_saver_on"),
                        "duration": 4.5,
                        "log": "Power Saver ON (Eco Ember · 15 FPS)",
                    })
                else:
                    self.reflex_triggered.emit({
                        "emotion": "proud",
                        "speech": pick_quip("power_saver_off"),
                        "duration": 3.8,
                        "log": "Power Saver OFF (Full flame · 30 FPS)",
                    })
            self._last_power_saver = self._power_saver
        else:
            self._last_power_saver = self._power_saver

        # Battery & Charger Reflexes
        if self.enable_battery and self._bat_pct is not None and self._plugged is not None:
            if self._last_plugged is not None and self._plugged != self._last_plugged:
                if self._plugged:
                    self._warned_low = False
                    self._warned_critical = False
                    self.reflex_triggered.emit({
                        "emotion": "proud",
                        "speech": pick_quip("charger_in"),
                        "duration": 4.0,
                        "log": f"Charger plugged in ({self._bat_pct}%)",
                    })
                else:
                    self._notified_full = False
                    self.reflex_triggered.emit({
                        "emotion": "curious",
                        "speech": pick_quip("charger_out", pct=self._bat_pct),
                        "duration": 3.8,
                        "log": f"Charger unplugged ({self._bat_pct}%)",
                    })
            self._last_plugged = self._plugged

            if not self._plugged:
                if self._bat_pct <= 10 and not self._warned_critical:
                    self._warned_critical = True
                    self._warned_low = True
                    self.reflex_triggered.emit({
                        "emotion": "startled",
                        "speech": pick_quip("battery_critical", pct=self._bat_pct),
                        "duration": 5.5,
                        "log": f"Critical battery ({self._bat_pct}%)",
                    })
                elif self._bat_pct <= self.low_battery and not self._warned_low:
                    self._warned_low = True
                    self.reflex_triggered.emit({
                        "emotion": "sad",
                        "speech": pick_quip("battery_low", pct=self._bat_pct),
                        "duration": 5.0,
                        "log": f"Low battery ({self._bat_pct}%)",
                    })
                elif self._bat_pct >= self.low_battery + 5:
                    self._warned_low = False
                    self._warned_critical = False
            else:
                if self._bat_pct >= 100 and not self._notified_full:
                    self._notified_full = True
                    self.reflex_triggered.emit({
                        "emotion": "proud",
                        "speech": pick_quip("battery_full"),
                        "duration": 4.5,
                        "log": "Battery reached 100%",
                    })
                elif self._bat_pct <= 95:
                    self._notified_full = False

        # CPU / RAM Sustained Load Reflex
        if self.enable_load:
            over_cpu = self._cpu_pct >= self.cpu_limit
            over_ram = self._ram_pct >= self.ram_limit
            if over_cpu or over_ram:
                self._low_since = None
                if self._high_since is None:
                    self._high_since = now
                elif now - self._high_since >= 5.0:
                    reason = "cpu" if over_cpu else "ram"
                    if self._busy_reason is None:
                        self._busy_reason = reason
                        if now - self._last_load_quip > 90.0:
                            self._last_load_quip = now
                            msg = (
                                pick_quip("cpu_high", cpu=int(self._cpu_pct))
                                if reason == "cpu"
                                else pick_quip("ram_high", ram=int(self._ram_pct))
                            )
                            self.reflex_triggered.emit({
                                "emotion": "frustrated",
                                "speech": msg,
                                "duration": 4.5,
                                "log": f"High {reason.upper()} load ({int(self._cpu_pct)}% CPU / {int(self._ram_pct)}% RAM)",
                            })
            else:
                self._high_since = None
                if self._busy_reason is not None:
                    if self._low_since is None:
                        self._low_since = now
                    elif now - self._low_since >= 8.0:
                        self._busy_reason = None
                        self._low_since = None
        else:
            self._busy_reason = None
            self._high_since = None
            self._low_since = None

    async def _poll_loop(self) -> None:
        while self._running:
            now = time.perf_counter()
            should_emit = False

            if self.enable_music or self.enable_video_watch:
                raw_playing, media_title, media_app, playing_media = await self._poll_media()
            else:
                raw_playing, media_title, media_app, playing_media = False, "", "", ()

            prev_music = self._music_active
            if self.enable_music:
                if raw_playing:
                    self._music_stopped_at = None
                    if not self._music_active:
                        self._music_active = True
                        short_title = (media_title[:32] + "…") if len(media_title) > 32 else media_title
                        if now - self._last_music_quip > 45.0:
                            self._last_music_quip = now
                            speech = (
                                f"Vibing to {short_title}"
                                if short_title
                                else pick_quip("music_start")
                            )
                            self.reflex_triggered.emit({
                                "emotion": "smile",
                                "speech": speech,
                                "duration": 4.0,
                                "log": f"Music started ({media_app}{': ' + short_title if short_title else ''})",
                            })
                        else:
                            self.reflex_triggered.emit({
                                "log": f"Dancing to {media_app}" + (f" · {short_title}" if short_title else "")
                            })
                else:
                    if self._music_active:
                        if self._music_stopped_at is None:
                            self._music_stopped_at = now
                        elif now - self._music_stopped_at >= 0.45:
                            self._music_active = False
                            self._music_stopped_at = None
                            self.reflex_triggered.emit({"log": "Music ended"})
            else:
                self._music_active = False
                self._music_stopped_at = None

            if self._music_active != prev_music:
                should_emit = True

            if self._music_active and media_title and media_title != self._last_emitted_title:
                self._last_emitted_title = media_title
                should_emit = True
            elif not self._music_active:
                self._last_emitted_title = ""

            if playing_media != self._last_playing_media:
                self._last_playing_media = playing_media
                should_emit = True

            if now - self._last_hw_poll >= 1.5:
                self._last_hw_poll = now
                self._poll_hardware(now)
                should_emit = True

            if should_emit:
                self.snapshot_updated.emit(
                    SystemSnapshot(
                        battery_pct=self._bat_pct,
                        plugged=self._plugged,
                        power_saver=self._power_saver,
                        cpu_pct=self._cpu_pct,
                        ram_pct=self._ram_pct,
                        busy_reason=self._busy_reason,
                        music_playing=self._music_active,
                        media_title=media_title,
                        media_app=media_app,
                        playing_media=playing_media,
                        media_supported=HAS_WINRT_MEDIA,
                    )
                )

            # Relax media poll slightly when Windows Power Saver is active
            await asyncio.sleep(0.65 if self._power_saver else 0.35)
