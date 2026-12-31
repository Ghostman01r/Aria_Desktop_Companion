"""
Aria — Neural Voice Engine (Microsoft Edge TTS · en-US-AnaNeural)
- Streams MP3 audio directly from memory via PySide6 QMediaPlayer + QBuffer (no temp files).
- Synthesizes asynchronously on a background thread so Aria's 30 FPS flame never hitches.
- Emotion-aware rate & pitch offsets, stale-request cancellation, and a 40-line RAM cache.
- Run directly (`python modules/aria_voice.py`) to audition & tune voice before attaching.
"""

import asyncio
import re
import threading
from collections import OrderedDict
from typing import Dict, Optional, Tuple

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QUrl, Signal

try:
    import edge_tts
    HAS_EDGE_TTS = True
except Exception:
    edge_tts = None
    HAS_EDGE_TTS = False

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer
    HAS_QT_AUDIO = True
except Exception:
    QAudioOutput = None
    QMediaDevices = None
    QMediaPlayer = None
    HAS_QT_AUDIO = False

HAS_VOICE = HAS_EDGE_TTS and HAS_QT_AUDIO

DEFAULT_VOICE = "en-US-AnaNeural"

# Emotion offsets applied on top of base_rate (%) and base_pitch (Hz)
EMOTION_OFFSETS: Dict[str, Tuple[int, int]] = {
    "idle": (0, 0),
    "curious": (0, 1),
    "smile": (4, 2),
    "proud": (4, 2),
    "cheer": (6, 3),
    "happy": (5, 2),
    "startled": (8, 3),
    "frustrated": (6, 1),
    "angry": (8, 1),
    "yawn": (-14, -5),
    "sad": (-10, -4),
    "tired": (-12, -4),
}

_STAGE_DIR_RE = re.compile(r"\*([^*]+)\*")
_WHITESPACE_RE = re.compile(r"\s+")
_SPACE_COMMA_RE = re.compile(r"\s+,")
_SYMBOL_CLEAN_RE = re.compile(r"[♪♫⚡🍃●○•`~_<>|]+")


def sanitize_for_speech(text: str, max_len: int = 240) -> str:
    """Clean bubble text so AnaNeural reads it naturally without odd punctuation."""
    if not text or not isinstance(text, str):
        return ""
    s = _STAGE_DIR_RE.sub(r"\1", text)
    s = s.replace("—", ", ").replace("–", ", ").replace("·", ", ")
    s = _SYMBOL_CLEAN_RE.sub(" ", s)
    s = _WHITESPACE_RE.sub(" ", s)
    s = _SPACE_COMMA_RE.sub(",", s).strip()
    if len(s) > max_len:
        s = s[:max_len].rsplit(" ", 1)[0].rstrip(",;:") + "."
    return s


def _fmt_signed(val: int, suffix: str) -> str:
    return f"{val:+d}{suffix}"


def _synthesize_mp3_bytes(text: str, voice: str, rate: str, pitch: str) -> bytes:
    """Run edge-tts synthesis inside a fresh event loop on a worker thread."""
    async def _run() -> bytes:
        comm = edge_tts.Communicate(text=text, voice=voice, rate=rate, pitch=pitch)
        chunks = bytearray()
        async for chunk in comm.stream():
            if chunk.get("type") == "audio":
                chunks.extend(chunk["data"])
        return bytes(chunks)

    loop = asyncio.new_event_loop()
    try:
        asyncio.set_event_loop(loop)
        return loop.run_until_complete(_run())
    finally:
        loop.close()

class VoiceEngine(QObject):
    """Non-blocking, interruptible Edge TTS voice player with bubble sync signals."""

    speaking_changed = Signal(bool)
    speech_started = Signal(str, float)   # (original_text, fallback_duration) when audio starts
    speech_finished = Signal()            # fired when audio playback ends
    speech_fallback = Signal(str, float)  # (original_text, fallback_duration) if synth fails

    _audio_ready = Signal(int, bytes, str, float)
    _synth_failed = Signal(int, str, str, float)

    def __init__(
        self,
        enabled: bool = True,
        voice: str = DEFAULT_VOICE,
        volume: int = 80,
        base_rate: int = 10,
        base_pitch: int = 10,
        cache_size: int = 40,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.enabled = enabled
        self.voice = voice
        self.base_rate = int(base_rate)
        self.base_pitch = int(base_pitch)
        self._cache_size = max(1, int(cache_size))

        self._lock = threading.Lock()
        self._gen = 0
        self._cache: "OrderedDict[Tuple[str, str, str, str], bytes]" = OrderedDict()
        self.is_speaking = False

        # Active utterance metadata for tight playback sync
        self._active_text = ""
        self._active_dur = 5.0
        self._emitted_started = False
        self._restarting = False

        # Qt multimedia objects (kept alive on self so audio never gets GC'd mid-line)
        self._audio_out = None
        self._player = None
        self._buf = QBuffer(self)
        self._ba = QByteArray()

        self._volume = max(0, min(100, int(volume)))
        self._media_devices = None

        if HAS_QT_AUDIO:
            self._media_devices = QMediaDevices(self)
            self._media_devices.audioOutputsChanged.connect(self._rebind_audio_output)
            self._player = QMediaPlayer(self)
            self._player.playbackStateChanged.connect(self._on_playback_state)
            self._player.errorOccurred.connect(self._on_player_error)
            self._rebind_audio_output(force=True)

        self._audio_ready.connect(self._play_bytes)
        self._synth_failed.connect(self._on_synth_failed)

    def _rebind_audio_output(self, force: bool = False) -> None:
        """Recreate QAudioOutput on the current default device (fixes post-sleep WASAPI invalidation)."""
        if not HAS_QT_AUDIO or self._player is None or QMediaDevices is None:
            return
        default_dev = QMediaDevices.defaultAudioOutput()
        if default_dev.isNull():
            return
        if not force and self._audio_out is not None and self._audio_out.device() == default_dev:
            return

        was_playing = self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        if was_playing:
            self._restarting = True
            self._player.stop()
            self._restarting = False

        old_out = self._audio_out
        new_out = QAudioOutput(default_dev, self)
        new_out.setVolume(self._volume / 100.0)
        self._player.setAudioOutput(new_out)
        self._audio_out = new_out
        if old_out is not None:
            old_out.deleteLater()

    def set_volume(self, volume_0_to_100: int) -> None:
        self._volume = max(0, min(100, int(volume_0_to_100)))
        if self._audio_out is not None:
            self._audio_out.setVolume(self._volume / 100.0)

        self._audio_ready.connect(self._play_bytes)
        self._synth_failed.connect(self._on_synth_failed)

    def set_tuning(self, base_rate: Optional[int] = None, base_pitch: Optional[int] = None) -> None:
        if base_rate is not None:
            self.base_rate = max(-35, min(35, int(base_rate)))
        if base_pitch is not None:
            self.base_pitch = max(-15, min(15, int(base_pitch)))

    def status_text(self) -> str:
        if not HAS_EDGE_TTS:
            return "Voice: install edge-tts"
        if not HAS_QT_AUDIO:
            return "Voice: QtMultimedia unavailable"
        if not self.enabled:
            return "Voice: Off"
        short = self.voice.split("-")[-1]
        return f"Voice: {short} ({_fmt_signed(self.base_rate, '%')}, {_fmt_signed(self.base_pitch, 'Hz')})"

    def speak(
        self,
        text: str,
        emotion: str = "idle",
        suppress: bool = False,
        offline: bool = False,
        duration: float = 5.0,
    ) -> bool:
        """
        Speak text with emotion-aware rate & pitch.
        Returns True when voice takes ownership (bubble syncs via speech_started/speech_fallback),
        or False when skipped (caller should show the bubble immediately).
        """
        if not self.enabled or not HAS_VOICE or suppress:
            return False

        clean = sanitize_for_speech(text)
        if not clean:
            return False

        dr, dp = EMOTION_OFFSETS.get((emotion or "idle").lower(), (0, 0))
        rate_str = _fmt_signed(max(-40, min(40, self.base_rate + dr)), "%")
        pitch_str = _fmt_signed(max(-20, min(20, self.base_pitch + dp)), "Hz")
        cache_key = (self.voice, rate_str, pitch_str, clean)

        with self._lock:
            self._gen += 1
            gen = self._gen
            cached = self._cache.get(cache_key)
            if cached is not None:
                self._cache.move_to_end(cache_key)

        if cached is not None:
            self._play_bytes(gen, cached, text, float(duration))
            return True

        if offline:
            return False

        def _worker() -> None:
            try:
                audio = _synthesize_mp3_bytes(clean, self.voice, rate_str, pitch_str)
                if not audio:
                    self._synth_failed.emit(gen, "empty audio stream", text, float(duration))
                    return
                with self._lock:
                    self._cache[cache_key] = audio
                    self._cache.move_to_end(cache_key)
                    while len(self._cache) > self._cache_size:
                        self._cache.popitem(last=False)
                self._audio_ready.emit(gen, audio, text, float(duration))
            except Exception as exc:
                self._synth_failed.emit(gen, str(exc), text, float(duration))

        threading.Thread(target=_worker, daemon=True).start()
        return True

    def stop(self) -> None:
        with self._lock:
            self._gen += 1
        self._active_text = ""
        self._emitted_started = False
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl())
        if self._buf.isOpen():
            self._buf.close()
        self._set_speaking(False)

    def shutdown(self) -> None:
        self.stop()

    def _play_bytes(self, gen: int, mp3_bytes: bytes, orig_text: str, duration: float) -> None:
        with self._lock:
            if gen != self._gen:
                return  # A newer line superseded this one
        if self._player is None:
            self.speech_fallback.emit(orig_text, duration)
            return

        self._restarting = True
        self._player.stop()
        self._player.setSource(QUrl())
        if self._buf.isOpen():
            self._buf.close()
        self._restarting = False

        self._active_text = orig_text
        self._active_dur = duration
        self._emitted_started = False

        self._ba = QByteArray(mp3_bytes)
        self._buf.setBuffer(self._ba)
        self._buf.open(QIODevice.ReadOnly)
        self._player.setSourceDevice(self._buf, QUrl("aria.mp3"))
        self._rebind_audio_output()
        self._player.play()

    def _on_playback_state(self, state) -> None:
        playing = (
            HAS_QT_AUDIO
            and QMediaPlayer is not None
            and state == QMediaPlayer.PlaybackState.PlayingState
        )
        was_speaking = self.is_speaking
        self._set_speaking(playing)

        if playing and not self._emitted_started and self._active_text:
            self._emitted_started = True
            self.speech_started.emit(self._active_text, self._active_dur)
        elif not playing and was_speaking and not self._restarting:
            self.speech_finished.emit()
            
    def _on_player_error(self, _error, err_str: str = "") -> None:
        self._rebind_audio_output(force=True)
        if not self._emitted_started and self._active_text:
            self._emitted_started = True
            print(f"[Aria Voice] playback error: {err_str}", flush=True)
            self.speech_fallback.emit(self._active_text, self._active_dur)

    def _on_synth_failed(self, gen: int, err: str, orig_text: str, duration: float) -> None:
        with self._lock:
            if gen != self._gen:
                return
        print(f"[Aria Voice] skipped: {err}", flush=True)
        self.speech_fallback.emit(orig_text, duration)

    def _set_speaking(self, val: bool) -> None:
        if self.is_speaking != val:
            self.is_speaking = val
            self.speaking_changed.emit(val)
            
# ---------------------------------------------------------------------------
# Standalone Interactive Tester (run: python modules/aria_voice.py)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    from PySide6.QtCore import QCoreApplication, QTimer

    if not HAS_EDGE_TTS:
        print("Missing dependency: run `pip install edge-tts` first.")
        sys.exit(1)
    if not HAS_QT_AUDIO:
        print("PySide6.QtMultimedia is not available in this Python environment.")
        sys.exit(1)

    app = QCoreApplication(sys.argv)
    voice = VoiceEngine(enabled=True, voice=DEFAULT_VOICE, volume=85, base_rate=6, base_pitch=2)

    class _CliBridge(QObject):
        command = Signal(str)

    bridge = _CliBridge()
    state = {"emotion": "idle", "demo_queue": []}

    DEMO_LINES = [
        ("curious", "Five minutes into Reels already... just saying."),
        ("cheer", "Plugged in! Back to full flame!"),
        ("yawn", "*Yawn* Past 10 PM... don't forget to sleep, boss."),
    ]

    def _play_next_demo() -> None:
        if not state["demo_queue"]:
            return
        emo, line = state["demo_queue"].pop(0)
        print(f"  [Demo · {emo}] {line}", flush=True)
        voice.speak(line, emotion=emo)

    def _on_speaking(active: bool) -> None:
        if not active and state["demo_queue"]:
            QTimer.singleShot(450, _play_next_demo)

    voice.speaking_changed.connect(_on_speaking)

    def _handle_cmd(raw: str) -> None:
        cmd = raw.strip()
        if not cmd:
            return
        if cmd in ("/quit", "/exit", "q"):
            voice.shutdown()
            app.quit()
            return
        if cmd == "/stop":
            state["demo_queue"].clear()
            voice.stop()
            print("  Stopped.", flush=True)
            return
        if cmd == "/demo":
            state["demo_queue"] = list(DEMO_LINES)
            _play_next_demo()
            return
        if cmd.startswith("/rate "):
            try:
                val = int(cmd.split()[1].replace("%", ""))
                voice.set_tuning(base_rate=val)
                print(f"  Updated -> {voice.status_text()}", flush=True)
            except ValueError:
                print("  Usage: /rate +8  (or /rate -5)", flush=True)
            return
        if cmd.startswith("/pitch "):
            try:
                val = int(cmd.split()[1].lower().replace("hz", ""))
                voice.set_tuning(base_pitch=val)
                print(f"  Updated -> {voice.status_text()}", flush=True)
            except ValueError:
                print("  Usage: /pitch +3  (or /pitch -2)", flush=True)
            return
        if cmd.startswith("/vol "):
            try:
                val = int(cmd.split()[1])
                voice.set_volume(val)
                print(f"  Volume -> {max(0, min(100, val))}%", flush=True)
            except ValueError:
                print("  Usage: /vol 80", flush=True)
            return
        if cmd.startswith("/emo "):
            emo = cmd.split()[1].lower()
            if emo in EMOTION_OFFSETS:
                state["emotion"] = emo
                print(f"  Emotion -> {emo}", flush=True)
            else:
                print(f"  Emotions: {', '.join(EMOTION_OFFSETS.keys())}", flush=True)
            return

        state["demo_queue"].clear()
        voice.speak(cmd, emotion=state["emotion"])

    bridge.command.connect(_handle_cmd)

    print("=" * 60)
    print(f"Aria Voice Tester · {voice.status_text()}")
    print("Type any sentence to hear Aria speak it.")
    print("Commands: /demo | /emo <name> | /rate <num> | /pitch <num> | /vol <0-100> | /stop | /quit")
    print("=" * 60, flush=True)

    # Play one quick greeting on startup
    QTimer.singleShot(
        150,
        lambda: voice.speak("Hey boss! Ana Neural voice test online.", emotion="smile"),
    )

    def _stdin_loop() -> None:
        while True:
            try:
                line = input("> ")
            except (EOFError, KeyboardInterrupt):
                bridge.command.emit("/quit")
                break
            bridge.command.emit(line)
            if line.strip() in ("/quit", "/exit", "q"):
                break

    threading.Thread(target=_stdin_loop, daemon=True).start()
    sys.exit(app.exec())