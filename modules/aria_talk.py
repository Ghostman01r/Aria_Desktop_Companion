"""
Aria — Global Hotkey Continuous Conversation, Voice Capture & Optional Wake Word (ONNX)
- Global Windows hotkeys via Win32 RegisterHotKey (zero extra packages).
- Captures 16 kHz PCM speech with 400 ms pre-roll, silence cutoff, and configurable wait timeout.
- Keeps microphone completely closed while idle so Bluetooth/Windows audio stays untouched.
"""

from __future__ import annotations

import collections
import ctypes
import ctypes.wintypes
import math
import random
import signal
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Deque, List, Optional, Tuple

import numpy as np
from PySide6.QtCore import QCoreApplication, QPointF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QRadialGradient

try:
    from livekit.wakeword import WakeWordModel
    HAS_WAKEWORD = True
except Exception:
    WakeWordModel = None
    HAS_WAKEWORD = False

SAMPLE_RATE = 16000
CHUNK_SAMPLES = 1280  # 80 ms at 16 kHz

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
DEFAULT_HOTKEY_MODS = MOD_CONTROL | MOD_ALT
DEFAULT_HOTKEY_VK = ord("A")
DEFAULT_HOTKEY_LABEL = "Ctrl+Alt+A"


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def _rgb_mix(
    a: Tuple[float, float, float], b: Tuple[float, float, float], t: float
) -> Tuple[float, float, float]:
    t = _clamp(t, 0.0, 1.0)
    return (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    )


def _qcol(rgb: Tuple[float, float, float], alpha: float = 1.0) -> QColor:
    return QColor.fromRgbF(
        _clamp(rgb[0], 0.0, 1.0),
        _clamp(rgb[1], 0.0, 1.0),
        _clamp(rgb[2], 0.0, 1.0),
        _clamp(alpha, 0.0, 1.0),
    )


def _resolve_model_path(model_path: str | Path) -> Path:
    path = Path(model_path)
    if path.is_file():
        return path
    project_root = Path(__file__).resolve().parent.parent
    candidate = project_root / path
    if candidate.is_file():
        return candidate
    raise FileNotFoundError(f"Wake-word model not found: {path} (also checked {candidate})")


WAKE_QUIPS = {
    "sleep": [
        "Whoa—I'm up! Listening...",
        "*Yawn*... awake and all ears!",
    ],
    "focus": [
        "Right here—go ahead.",
        "Focus flame listening...",
    ],
    "music": [
        "All ears over the beat—go ahead!",
        "Listening, boss!",
    ],
    "tired": [
        "Low on embers, but I'm listening!",
    ],
    "late_night": [
        "Still up with you—listening...",
    ],
    "idle": [
        "Yeah, boss? Listening...",
        "All ears—go ahead!",
        "Listening...",
    ],
}


def pick_wake_quip(mood: str = "idle", time_period: str = "") -> str:
    if mood in WAKE_QUIPS and mood != "idle":
        return random.choice(WAKE_QUIPS[mood])
    if time_period == "Late Night":
        return random.choice(WAKE_QUIPS["late_night"])
    return random.choice(WAKE_QUIPS["idle"])


# ---------------------------------------------------------------------------
# Global Windows Hotkey Thread (Zero Dependencies, 0% Idle CPU)
# ---------------------------------------------------------------------------

class GlobalHotkeyThread(QThread):
    """Listens for a system-wide Windows shortcut (e.g., Ctrl+Alt+A or Ctrl+Alt+T)."""

    triggered = Signal()
    error_occurred = Signal(str)

    def __init__(
        self,
        modifiers: int = DEFAULT_HOTKEY_MODS,
        vk: int = DEFAULT_HOTKEY_VK,
        label: str = DEFAULT_HOTKEY_LABEL,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._modifiers = modifiers
        self._vk = vk
        self.label = label
        self._tid: Optional[int] = None
        self._stop_requested = threading.Event()

    def run(self) -> None:
        if sys.platform != "win32":
            return

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.RegisterHotKey.argtypes = [
            ctypes.wintypes.HWND, ctypes.c_int, ctypes.wintypes.UINT, ctypes.wintypes.UINT
        ]
        user32.UnregisterHotKey.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
        user32.PeekMessageW.argtypes = [
            ctypes.POINTER(ctypes.wintypes.MSG),
            ctypes.wintypes.HWND,
            ctypes.wintypes.UINT,
            ctypes.wintypes.UINT,
            ctypes.wintypes.UINT,
        ]
        user32.GetMessageW.argtypes = [
            ctypes.POINTER(ctypes.wintypes.MSG),
            ctypes.wintypes.HWND,
            ctypes.wintypes.UINT,
            ctypes.wintypes.UINT,
        ]
        kernel32.GetCurrentThreadId.restype = ctypes.wintypes.DWORD

        self._tid = int(kernel32.GetCurrentThreadId())
        msg = ctypes.wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

        hotkey_id = 1
        wm_hotkey = 0x0312
        if not user32.RegisterHotKey(None, hotkey_id, self._modifiers | MOD_NOREPEAT, self._vk):
            self.error_occurred.emit(f"Hotkey {self.label} is already used by another app.")
            return

        try:
            while not self._stop_requested.is_set():
                res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res <= 0:
                    break
                if msg.message == wm_hotkey and msg.wParam == hotkey_id:
                    self.triggered.emit()
        finally:
            user32.UnregisterHotKey(None, hotkey_id)

    def stop(self) -> None:
        self._stop_requested.set()
        if sys.platform == "win32" and self._tid is not None:
            user32 = ctypes.windll.user32
            user32.PostThreadMessageW.argtypes = [
                ctypes.wintypes.DWORD,
                ctypes.wintypes.UINT,
                ctypes.wintypes.WPARAM,
                ctypes.wintypes.LPARAM,
            ]
            user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT
        self.wait(1500)


# ---------------------------------------------------------------------------
# Audio Capture & Background Mic / Wake-Word Thread
# ---------------------------------------------------------------------------

class _MicStream:
    """Minimal 16 kHz mono int16 mic reader using pyaudiowpatch."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, chunk_samples: int = CHUNK_SAMPLES):
        self.sample_rate = sample_rate
        self.chunk_samples = chunk_samples
        self._stream = None
        self._pa = None

    @property
    def is_open(self) -> bool:
        return self._stream is not None

    def open(self) -> None:
        import pyaudiowpatch as pyaudio

        self._pa = pyaudio.PyAudio()
        self._stream = self._pa.open(
            format=pyaudio.paInt16,
            channels=1,
            rate=self.sample_rate,
            input=True,
            frames_per_buffer=self.chunk_samples,
        )

    def read_chunk(self) -> np.ndarray:
        raw = self._stream.read(self.chunk_samples, exception_on_overflow=False)
        return np.frombuffer(raw, dtype=np.int16)

    def close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._pa is not None:
            try:
                self._pa.terminate()
            except Exception:
                pass
            self._pa = None


class AriaWakeListener(QThread):
    """
    Background mic thread:
    - Stays closed when idle, or runs ONNX wake word when enabled.
    - Records voice turns on demand with pre-roll, silence cutoff, and long conversation wait.
    """

    wake_detected = Signal(str, float)   # (wakeword_name, confidence)
    audio_captured = Signal(bytes)       # 16 kHz mono int16 PCM sent to AriaBrain
    capture_finished = Signal(bool)      # True if speech was captured, False on silence timeout
    error_occurred = Signal(str)

    def __init__(
        self,
        model_paths: str | Path | list[str | Path] = "models/hey_aria.onnx",
        threshold: float = 0.5,
        cooldown_sec: float = 2.0,
        unmute_guard_sec: float = 0.35,
        speech_rms_threshold: float = 0.014,
        silence_cutoff_sec: float = 1.15,
        wait_for_speech_sec: float = 75.0,
        max_record_sec: float = 12.0,
        parent=None,
    ):
        super().__init__(parent)
        if isinstance(model_paths, (str, Path)):
            model_paths = [model_paths]
        self._raw_paths = list(model_paths)
        self.model_paths: list[str] = []
        self.threshold = threshold
        self.cooldown_sec = cooldown_sec
        self.unmute_guard_sec = unmute_guard_sec
        self.speech_rms_threshold = speech_rms_threshold
        self.silence_cutoff_sec = silence_cutoff_sec
        self.wait_for_speech_sec = wait_for_speech_sec
        self.max_record_sec = max_record_sec

        self._stop_event = threading.Event()
        self._muted = threading.Event()
        self._paused = threading.Event()
        self._wake_enabled = threading.Event()
        self._needs_reset = threading.Event()

        self._cap_start = threading.Event()
        self._cap_finish = threading.Event()
        self._cap_cancel = threading.Event()
        self._next_wait_sec = wait_for_speech_sec
        self._unmute_at = 0.0

        self.mic_level: float = 0.0
        self.last_error: str = ""
        self.model_ready: bool = False

    def start_capture(self, wait_sec: Optional[float] = None) -> None:
        """Begin waiting for speech (waits up to `wait_sec` seconds before timing out)."""
        self._next_wait_sec = float(wait_sec) if wait_sec is not None else self.wait_for_speech_sec
        self._cap_cancel.clear()
        self._cap_finish.clear()
        self._cap_start.set()

    def finish_capture(self) -> None:
        """Stop capturing early and transcribe whatever was spoken so far."""
        self._cap_start.clear()
        self._cap_finish.set()

    def cancel_capture(self) -> None:
        """Silently discard any in-progress capture without triggering a timeout event."""
        self._cap_start.clear()
        self._cap_finish.clear()
        self._cap_cancel.set()

    def set_wake_detection(self, enabled: bool) -> None:
        if enabled == self._wake_enabled.is_set():
            return
        if enabled:
            self._needs_reset.set()
            self._wake_enabled.set()
        else:
            self._wake_enabled.clear()

    def set_muted(self, muted: bool) -> None:
        if muted == self._muted.is_set():
            return
        if muted:
            self._muted.set()
            self.mic_level = 0.0
        else:
            self._unmute_at = time.monotonic() + self.unmute_guard_sec
            self._needs_reset.set()
            self._muted.clear()

    def set_paused(self, paused: bool) -> None:
        if paused == self._paused.is_set():
            return
        if paused:
            self._paused.set()
            self.mic_level = 0.0
        else:
            self._needs_reset.set()
            self._paused.clear()

    @property
    def is_paused(self) -> bool:
        return self._paused.is_set()

    def stop(self) -> None:
        self._stop_event.set()
        self.wait(3000)

    def _score_chunk(self, model, chunk: np.ndarray) -> dict[str, float]:
        if hasattr(model, "predict"):
            result = model.predict(chunk)
        elif hasattr(model, "process"):
            result = model.process(chunk)
        elif hasattr(model, "detect"):
            result = model.detect(chunk)
        else:
            methods = [m for m in dir(model) if not m.startswith("_")]
            raise AttributeError(f"Unsupported WakeWordModel API. Available: {methods}")

        if isinstance(result, dict):
            return {str(k): float(v) for k, v in result.items()}
        if isinstance(result, (int, float, np.floating)):
            return {"hey_aria": float(result)}
        return {}

    def _safe_reset(self, model) -> None:
        if model is not None and hasattr(model, "reset"):
            try:
                model.reset()
            except Exception:
                pass

    def _ensure_model(self, model):
        if model is not None or not self._wake_enabled.is_set():
            return model
        if not HAS_WAKEWORD or WakeWordModel is None:
            self.last_error = "livekit-wakeword not installed"
            self.error_occurred.emit(self.last_error)
            self._wake_enabled.clear()
            return None
        try:
            self.model_paths = [str(_resolve_model_path(p)) for p in self._raw_paths]
            model = WakeWordModel(models=self.model_paths)
            self.model_ready = True
            return model
        except Exception as exc:
            self.last_error = str(exc)
            self.error_occurred.emit(f"Failed to load wake-word model: {exc}")
            self._wake_enabled.clear()
            return None

    def run(self) -> None:
        model = None
        mic = _MicStream()
        last_trigger = 0.0

        pre_roll: Deque[bytes] = collections.deque(maxlen=5)  # ~400 ms pre-roll
        capturing = False
        speech_started = False
        capture_frames: List[bytes] = []
        wait_started_at = 0.0
        speech_started_at = 0.0
        last_voice_at = 0.0
        active_wait_sec = self.wait_for_speech_sec

        try:
            while not self._stop_event.is_set():
                if self._paused.is_set():
                    capturing = False
                    capture_frames.clear()
                    mic.close()
                    pre_roll.clear()
                    self.mic_level = 0.0
                    self._stop_event.wait(0.08)
                    continue

                model = self._ensure_model(model)

                if not mic.is_open:
                    mic.open()
                    self._safe_reset(model)

                if self._cap_cancel.is_set():
                    self._cap_cancel.clear()
                    capturing = False
                    capture_frames.clear()

                if self._cap_start.is_set():
                    self._cap_start.clear()
                    capturing = True
                    speech_started = False
                    capture_frames.clear()
                    wait_started_at = 0.0
                    speech_started_at = 0.0
                    last_voice_at = 0.0
                    active_wait_sec = self._next_wait_sec

                if self._cap_finish.is_set():
                    self._cap_finish.clear()
                    if capturing:
                        capturing = False
                        pcm = b"".join(capture_frames) if speech_started else b""
                        capture_frames.clear()
                        if pcm:
                            self.audio_captured.emit(pcm)
                            self.capture_finished.emit(True)
                        else:
                            self.capture_finished.emit(False)

                try:
                    if not mic.is_open:
                        mic.open()
                        self._safe_reset(model)
                    chunk = mic.read_chunk()
                except Exception:
                    mic.close()
                    self.mic_level = 0.0
                    self._stop_event.wait(1.5)
                    continue
                now = time.monotonic()

                if self._muted.is_set() or now < self._unmute_at:
                    self.mic_level = 0.0
                    continue

                raw_bytes = chunk.tobytes()
                rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2))) / 32768.0
                self.mic_level = _clamp((rms - 0.006) * 9.5, 0.0, 1.0)

                # --- Mode A: Active voice-command / conversation capture ---
                if capturing:
                    if wait_started_at == 0.0:
                        wait_started_at = now

                    is_speech = rms >= self.speech_rms_threshold
                    if not speech_started:
                        if is_speech:
                            speech_started = True
                            speech_started_at = now
                            last_voice_at = now
                            capture_frames.extend(pre_roll)
                            capture_frames.append(raw_bytes)
                        else:
                            pre_roll.append(raw_bytes)
                            if (now - wait_started_at) >= active_wait_sec:
                                capturing = False
                                capture_frames.clear()
                                self.capture_finished.emit(False)
                    else:
                        capture_frames.append(raw_bytes)
                        if is_speech:
                            last_voice_at = now
                        timed_out = (now - speech_started_at) >= self.max_record_sec
                        silence_done = (now - last_voice_at) >= self.silence_cutoff_sec
                        if silence_done or timed_out:
                            pcm = b"".join(capture_frames)
                            capturing = False
                            capture_frames.clear()
                            self._safe_reset(model)
                            if pcm:
                                self.audio_captured.emit(pcm)
                                self.capture_finished.emit(True)
                            else:
                                self.capture_finished.emit(False)
                    continue

                pre_roll.append(raw_bytes)

                # --- Mode B: Optional always-on wake-word scoring ---
                if not self._wake_enabled.is_set() or model is None:
                    continue

                if self._needs_reset.is_set():
                    self._safe_reset(model)
                    self._needs_reset.clear()

                scores = self._score_chunk(model, chunk)
                for name, score in scores.items():
                    if score >= self.threshold and (now - last_trigger) >= self.cooldown_sec:
                        last_trigger = now
                        self._safe_reset(model)
                        self.wake_detected.emit(name, score)
                        break
        except Exception as exc:
            self.last_error = str(exc)
            self.error_occurred.emit(f"Mic listener error: {exc}")
        finally:
            self.mic_level = 0.0
            mic.close()


# ---------------------------------------------------------------------------
# Visual Pose & Warm Pondering / Listening Overlays
# ---------------------------------------------------------------------------

@dataclass
class TalkPose:
    x: float = 0.0
    y: float = 0.0
    sx: float = 1.0
    sy: float = 1.0
    rot: float = 0.0
    flame_lean: float = 0.0
    glow_delta: float = 0.0
    happy_boost: float = 0.0
    wide_boost: float = 0.0


class TalkEngine:
    """Manages Aria's wake-up hop, sonar rings, listening aura, and warm pondering animation."""

    def __init__(
        self,
        enabled: bool = False,
        listen_duration: float = 80.0,
        hotkey_label: str = DEFAULT_HOTKEY_LABEL,
    ) -> None:
        self.enabled = enabled
        self.listen_duration = float(listen_duration)
        self.hotkey_label = hotkey_label

        self._wake_at = -100.0
        self._listen_until = -100.0
        self._listen_blend = 0.0
        self._smooth_level = 0.0

        self._think_at = -100.0
        self._think_blend = 0.0

        self.is_listening = False
        self.is_thinking = False
        self.in_conversation = False
        self.auto_paused = False
        self.last_error = ""

    def trigger_wake(self, now: float, listen_duration: Optional[float] = None) -> None:
        dur = float(listen_duration) if listen_duration is not None else self.listen_duration
        self._wake_at = now
        self._listen_until = now + dur
        self.is_listening = True

    def continue_listening(self, now: float, listen_duration: Optional[float] = None) -> None:
        """Gently re-engage listening glow on follow-up turns (no big hop/sonar repeat)."""
        dur = float(listen_duration) if listen_duration is not None else self.listen_duration
        self._listen_until = now + dur
        self.is_listening = True

    def end_listening(self) -> None:
        self._listen_until = -100.0
        self.is_listening = False

    def set_thinking(self, active: bool, now: Optional[float] = None) -> None:
        if active and not self.is_thinking:
            self._think_at = time.perf_counter() if now is None else now
        self.is_thinking = bool(active)

    def status_text(self) -> str:
        if self.last_error:
            return "Mic: Error"
        if self.is_thinking:
            return "Mic: Thinking"
        if self.is_listening:
            return "Mic: Chatting" if self.in_conversation else "Mic: Awake!"
        if self.in_conversation:
            return "Mic: In Convo"
        if not self.enabled:
            return f"Mic: {self.hotkey_label}"
        if not HAS_WAKEWORD:
            return "Mic: No runtime"
        if self.auto_paused:
            return "Mic: Paused"
        return "Mic: Wake Ready"

    def apply_to_look(self, look) -> None:
        if self._listen_blend > 0.02:
            b = self._listen_blend
            look.lid = max(0.0, look.lid * (1.0 - 0.85 * b))
            look.open = max(look.open, 1.0 + 0.10 * b)
            look.glow = max(look.glow, 0.96 + 0.16 * b)
            look.sat = look.sat * (1.0 - 0.65 * b)

        if self._think_blend > 0.02:
            tb = self._think_blend
            look.warm = min(1.0, look.warm + 0.18 * tb)
            look.glow = max(look.glow, 0.94 + 0.08 * tb)
            look.lid = max(look.lid, 0.16 * tb)
            look.slant = max(look.slant, 0.06 * tb)

    def step(self, now: float, dt: float, h: float, mic_level: float = 0.0) -> TalkPose:
        pose = TalkPose()
        since_wake = now - self._wake_at

        if self.is_listening and now >= self._listen_until:
            self.is_listening = False

        tgt_blend = 1.0 if self.is_listening else 0.0
        rate = 1.0 - math.exp(-dt * (12.0 if tgt_blend > self._listen_blend else 5.5))
        self._listen_blend += (tgt_blend - self._listen_blend) * rate

        tgt_think = 1.0 if self.is_thinking else 0.0
        t_rate = 1.0 - math.exp(-dt * (9.0 if tgt_think > self._think_blend else 6.0))
        self._think_blend += (tgt_think - self._think_blend) * t_rate

        lvl_rate = 1.0 - math.exp(-dt * (18.0 if mic_level > self._smooth_level else 9.0))
        self._smooth_level += (mic_level - self._smooth_level) * lvl_rate

        if 0.0 <= since_wake < 0.65:
            if since_wake < 0.09:
                k = since_wake / 0.09
                pose.sx *= 1.0 + 0.12 * k
                pose.sy *= 1.0 - 0.13 * k
                pose.y += h * 0.03 * k
            else:
                q = since_wake - 0.09
                hop = math.sin(min(1.0, q / 0.42) * math.pi)
                spring = math.exp(-q * 7.0) * math.cos(q * 19.0)
                pose.y -= h * 0.17 * max(0.0, hop)
                pose.sy *= 1.0 + 0.16 * spring
                pose.sx *= 1.0 - 0.10 * spring
                pose.wide_boost = max(pose.wide_boost, 0.75 * max(0.0, 1.0 - q / 0.55))

        if self._listen_blend > 0.02:
            b = self._listen_blend
            pulse = self._smooth_level
            pose.rot += 0.14 * b * math.cos(now * 1.8)
            pose.sy *= 1.0 + (0.04 + 0.07 * pulse) * b
            pose.sx *= 1.0 - 0.02 * pulse * b
            pose.glow_delta += (0.14 + 0.28 * pulse) * b
            pose.wide_boost = max(pose.wide_boost, 0.30 * b)

        if self._think_blend > 0.02:
            tb = self._think_blend
            t = max(0.0, now - self._think_at)
            pulse = math.sin(t * 2.6)
            pose.rot += (0.17 + 0.035 * math.sin(t * 1.5)) * tb
            pose.flame_lean += 0.10 * tb
            pose.y -= h * (0.022 + 0.012 * pulse) * tb
            pose.sy *= 1.0 + (0.025 + 0.018 * pulse) * tb
            pose.sx *= 1.0 - (0.012 * pulse) * tb
            pose.glow_delta += (0.08 + 0.07 * math.sin(t * 4.2)) * tb

        return pose

    def draw_back(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        r: float,
        h: float,
        base_col: Tuple[float, float, float],
        now: float,
    ) -> None:
        since_wake = now - self._wake_at
        ring_col = _rgb_mix(base_col, (0.35, 0.92, 1.0), 0.42)

        if 0.0 <= since_wake < 0.95:
            p.save()
            p.setBrush(Qt.NoBrush)
            for idx, delay in enumerate((0.0, 0.16)):
                k = (since_wake - delay) / 0.75
                if 0.0 < k < 1.0:
                    ease = 1.0 - (1.0 - k) ** 2
                    radius = r * (0.95 + 1.85 * ease)
                    alpha = (1.0 - k) * (0.72 if idx == 0 else 0.48)
                    pen = QPen(_qcol(ring_col, alpha), max(1.4, h * 0.024 * (1.0 - 0.4 * k)))
                    p.setPen(pen)
                    p.drawEllipse(QPointF(cx, cy - r * 0.10), radius, radius * 0.92)
            p.restore()

        if self._listen_blend > 0.03:
            b = self._listen_blend
            swell = 1.0 + 0.24 * self._smooth_level + 0.05 * math.sin(now * 5.0)
            aura_r = r * 1.62 * swell
            grad = QRadialGradient(cx, cy - r * 0.08, aura_r)
            grad.setColorAt(0.0, _qcol(ring_col, 0.0))
            grad.setColorAt(0.68, _qcol(ring_col, (0.14 + 0.18 * self._smooth_level) * b))
            grad.setColorAt(0.88, _qcol(ring_col, (0.34 + 0.22 * self._smooth_level) * b))
            grad.setColorAt(1.0, _qcol(ring_col, 0.0))
            p.save()
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            p.drawEllipse(QPointF(cx, cy - r * 0.08), aura_r, aura_r)
            p.restore()

    def draw_front(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        r: float,
        h: float,
        base_col: Tuple[float, float, float],
        now: float,
    ) -> None:
        if self._think_blend <= 0.03:
            return

        tb = self._think_blend
        t = max(0.0, now - self._think_at)
        warm_outer = _rgb_mix(base_col, (1.0, 0.78, 0.32), 0.55)
        warm_core = (1.0, 0.97, 0.82)

        p.save()
        p.setPen(Qt.NoPen)
        cycle = 1.85
        for i in range(3):
            phase = ((t + i * (cycle / 3.0)) % cycle) / cycle
            alpha = math.sin(phase * math.pi) * tb * 0.88
            if alpha <= 0.02:
                continue

            wx = cx + r * (0.68 + phase * 0.58) + math.sin(phase * 5.0 + i) * r * 0.07
            wy = cy - r * (0.95 + phase * 1.15)
            dot_r = max(1.8, h * (0.024 + 0.022 * phase))

            glow_r = dot_r * 2.4
            grad = QRadialGradient(wx, wy, glow_r)
            grad.setColorAt(0.0, _qcol(warm_core, alpha))
            grad.setColorAt(0.50, _qcol(warm_outer, alpha * 0.55))
            grad.setColorAt(1.0, _qcol(warm_outer, 0.0))
            p.setBrush(grad)
            p.drawEllipse(QPointF(wx, wy), glow_r, glow_r)
            p.setBrush(_qcol(warm_core, alpha * 0.95))
            p.drawEllipse(QPointF(wx, wy), dot_r * 0.65, dot_r * 0.65)
        p.restore()


if __name__ == "__main__":
    app = QCoreApplication(sys.argv)
    listener = AriaWakeListener(model_paths="models/hey_aria.onnx", threshold=0.5)
    listener.set_wake_detection(True)

    def on_wake(name: str, score: float) -> None:
        print(f"[WAKE] Heard '{name}' ({score:.2f}) — capturing...", flush=True)
        listener.start_capture(wait_sec=10.0)

    def on_audio(pcm: bytes) -> None:
        sec = len(pcm) / (SAMPLE_RATE * 2)
        print(f"[CAPTURED] {sec:.2f}s of 16 kHz audio", flush=True)

    listener.wake_detected.connect(on_wake)
    listener.audio_captured.connect(on_audio)
    listener.error_occurred.connect(lambda m: (print(f"[ERROR] {m}", file=sys.stderr), app.quit()))

    signal.signal(signal.SIGINT, lambda *_: app.quit())
    keepalive = QTimer()
    keepalive.start(200)
    keepalive.timeout.connect(lambda: None)

    print("Listening for 'Hey Aria'... Press Ctrl+C to stop.", flush=True)
    listener.start()
    try:
        sys.exit(app.exec())
    finally:
        listener.stop()