"""
aria — Smooth Bar-by-Bar Dance Choreography, Track-Change Flourish (#10)
& Phase-Locked Smooth Beat/Energy Sync (#11)

- Uses a monotonic phase clock (never snaps or teleports mid-move).
- Median BPM filter + gentle speed-nudge locks smoothly to the real song tempo.
- Opens Windows WASAPI loopback ONLY while dancing (0% CPU/battery when quiet).
"""

import math
import random
import statistics
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import List, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen

try:
    import numpy as np
    import pyaudiowpatch as pyaudio
    HAS_AUDIO_SYNC = True
except Exception:
    np = None
    pyaudio = None
    HAS_AUDIO_SYNC = False


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def _ease(t: float) -> float:
    t = _clamp(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _qcolor(rgb: Tuple[float, float, float], alpha: float) -> QColor:
    return QColor.fromRgbF(
        _clamp(rgb[0], 0.0, 1.0),
        _clamp(rgb[1], 0.0, 1.0),
        _clamp(rgb[2], 0.0, 1.0),
        _clamp(alpha, 0.0, 1.0),
    )


def _mix(a: Tuple[float, float, float], b: Tuple[float, float, float], t: float):
    t = _clamp(t, 0.0, 1.0)
    return (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    )


def _fold_beat_period(gap: float) -> float:
    """Fold double-time or half-time gaps into a natural dance tempo (76–152 BPM)."""
    while gap < 0.395:  # > 152 BPM -> halve speed
        gap *= 2.0
    while gap > 0.790:  # < 76 BPM -> double speed
        gap *= 0.5
    return _clamp(gap, 0.395, 0.790)


# ---------------------------------------------------------------------------
# Feature #11: Zero-Idle WASAPI Loopback Beat & Energy Analyzer
# ---------------------------------------------------------------------------

def _find_loopback_device(pa):
    if hasattr(pa, "get_default_wasapi_loopback"):
        return pa.get_default_wasapi_loopback()
    wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
    speakers = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
    if speakers.get("isLoopbackDevice"):
        return speakers
    for dev in pa.get_loopback_device_info_generator():
        if speakers["name"] in dev["name"]:
            return dev
    return None


class LiveAudioAnalyzer:
    """
    Lightweight Windows WASAPI loopback listener.
    - Closed when not dancing -> 0% CPU, 0% battery.
    - Detects clean bass-drum peaks (35-145 Hz) and smoothed song energy (0..1).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pa = None
        self._stream = None
        self._channels = 2
        self._window = None
        self._bass_mask = None
        self._retry_after = 0.0

        self._bass_hist: deque = deque(maxlen=44)
        self._peak_rms = 0.03
        self._last_beat_at = 0.0

        self.active = False
        self.energy = 0.5
        self.beat_seq = 0
        self.beat_time = 0.0
        self.beat_strength = 0.0

    def start(self) -> None:
        if not HAS_AUDIO_SYNC or self._stream is not None:
            return
        now = time.perf_counter()
        if now < self._retry_after:
            return
        try:
            pa = pyaudio.PyAudio()
            dev = _find_loopback_device(pa)
            if not dev:
                pa.terminate()
                self._retry_after = now + 8.0
                return

            rate = int(dev["defaultSampleRate"])
            channels = max(1, int(dev["maxInputChannels"]))
            chunk = 1024

            self._channels = channels
            self._window = np.hanning(chunk).astype(np.float32)
            freqs = np.fft.rfftfreq(chunk, d=1.0 / rate)
            self._bass_mask = (freqs >= 35.0) & (freqs <= 145.0)
            self._bass_hist.clear()
            self._peak_rms = 0.03

            stream = pa.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=rate,
                input=True,
                input_device_index=int(dev["index"]),
                frames_per_buffer=chunk,
                stream_callback=self._on_audio,
            )
            stream.start_stream()
            self._pa = pa
            self._stream = stream
            self.active = True
        except Exception:
            self.stop()
            self._retry_after = now + 8.0

    def stop(self) -> None:
        self.active = False
        stream = self._stream
        pa = self._pa
        self._stream = None
        self._pa = None
        if stream is not None:
            try:
                if stream.is_active():
                    stream.stop_stream()
                stream.close()
            except Exception:
                pass
        if pa is not None:
            try:
                pa.terminate()
            except Exception:
                pass

    def _on_audio(self, in_data, frame_count, _time_info, _status):
        try:
            samples = np.frombuffer(in_data, dtype=np.int16).astype(np.float32) * (1.0 / 32768.0)
            if self._channels > 1:
                samples = samples.reshape(-1, self._channels).mean(axis=1)

            if len(samples) != len(self._window):
                return (None, pyaudio.paContinue)

            # Adaptive song loudness (0.0 quiet verse -> 1.0 loud chorus)
            rms = float(np.sqrt(np.mean(samples * samples)))
            self._peak_rms = max(rms, self._peak_rms * 0.997, 0.015)
            norm_energy = _clamp(rms / self._peak_rms, 0.0, 1.0)

            # Kick-drum bass band (35-145 Hz) with stricter peak threshold
            spec = np.abs(np.fft.rfft(samples * self._window))
            bass_bins = spec[self._bass_mask]
            bass = float(np.sqrt(np.mean(bass_bins * bass_bins))) if len(bass_bins) else 0.0

            now = time.perf_counter()
            beat_hit = False
            strength = 0.0
            if len(self._bass_hist) >= 14:
                avg_bass = sum(self._bass_hist) / len(self._bass_hist)
                if (
                    bass > 0.45
                    and bass > avg_bass * 1.55
                    and (now - self._last_beat_at) >= 0.36
                ):
                    beat_hit = True
                    strength = _clamp((bass / max(avg_bass, 1e-4)) - 1.0, 0.3, 1.2)
                    self._last_beat_at = now
            self._bass_hist.append(bass)

            with self._lock:
                self.energy += (norm_energy - self.energy) * 0.06
                if beat_hit:
                    self.beat_seq += 1
                    self.beat_time = now
                    self.beat_strength = strength
        except Exception:
            pass
        return (None, pyaudio.paContinue)

    def read_state(self) -> Tuple[float, int, float, float]:
        with self._lock:
            return self.energy, self.beat_seq, self.beat_time, self.beat_strength


# ---------------------------------------------------------------------------
# Dance Pose, Particles & Energy-Aware Move Pools
# ---------------------------------------------------------------------------

@dataclass
class DancePose:
    x: float = 0.0
    y: float = 0.0
    sx: float = 1.0
    sy: float = 1.0
    rot: float = 0.0
    flame_lean: float = 0.0
    glow_boost: float = 0.0
    happy_boost: float = 0.0
    active_blend: float = 0.0


@dataclass
class BeatRing:
    at: float
    life: float
    width: float


@dataclass
class MusicNote:
    at: float
    life: float
    x: float
    drift: float


CALM_MOVES = ("sway", "wave", "figure8", "nod", "moonwalk")
MID_MOVES = ("bounce", "sway", "side_hop", "wiggle", "twirl", "figure8", "moonwalk", "double_hop")
HYPE_MOVES = ("headbang", "spin", "pop_lock", "double_hop", "bounce", "shimmy", "side_hop", "twirl")
ALL_MOVES = tuple(dict.fromkeys(CALM_MOVES + MID_MOVES + HYPE_MOVES))


class DanceEngine:
    def __init__(self, bpm: float = 114.0, beat_sync: bool = True) -> None:
        self.steady_period = 60.0 / bpm
        self.period = self.steady_period
        self._target_period = self.steady_period

        # Monotonic phase accumulator (NEVER jumps backwards!)
        self._beat_pos = 0.0
        self._phase_nudge = 0.0  # gentle +/- 8% speed correction toward real kicks

        self.move = "bounce"
        self.amp = 1.0
        self.turn = 1
        self.last_beat_index: int = -1
        self.was_active = False

        # Feature #11: Smooth Beat & Energy Sync
        self.beat_sync_enabled = beat_sync
        self._audio = LiveAudioAnalyzer()
        self._seen_beat_seq = 0
        self._last_heard_beat = 0.0
        self._beat_gaps: deque = deque(maxlen=10)
        self.live_energy = 0.5
        self._glow_pulse = 0.0
        self._glow_target = 0.0

        # Feature #10: Track-change 360° flourish state
        self._flourish_at = -10.0
        self._flourish_dur = 0.65
        self._flourish_dir = 1

        # Smooth transition state
        self.active_blend = 0.0
        self._blend_t = 1.0
        self._prev_pose = DancePose()
        self._cur_pose = DancePose()

        # Visual particles tied to dancing
        self.rings: List[BeatRing] = []
        self.notes: List[MusicNote] = []
        self.just_sparkled = False

    def idle_pose(self) -> DancePose:
        return DancePose()

    def set_beat_sync_enabled(self, enabled: bool) -> None:
        self.beat_sync_enabled = enabled
        if not enabled:
            self._audio.stop()

    def shutdown(self) -> None:
        self._audio.stop()

    def trigger_track_change(self, now: float) -> None:
        """Feature #10: Quick 360° celebratory spin + rising ♪ note + ring."""
        self._flourish_at = now
        self._flourish_dir = random.choice((-1, 1))
        self._beat_gaps.clear()  # fresh tempo lock for the new song
        self.rings.append(BeatRing(now, 0.95, 1.15))
        self.notes.append(
            MusicNote(now, 1.6, random.choice((-1.0, 1.0)) * 1.05, random.uniform(-0.2, 0.2))
        )
        self.just_sparkled = True

    def status_text(self) -> str:
        if not HAS_AUDIO_SYNC:
            return "Audio sync: install pyaudiowpatch + numpy"
        if not self.beat_sync_enabled:
            return "Audio sync: Off (steady 114 BPM)"
        if not self._audio.active:
            return "Audio sync: Standby (0% CPU)"
        bpm = int(round(60.0 / max(self.period, 0.25)))
        vibe = "Calm" if self.live_energy < 0.38 else "Hype" if self.live_energy >= 0.72 else "Groove"
        locked = "Live" if (time.perf_counter() - self._last_heard_beat) < 5.0 else "Steady"
        return f"Audio sync: {locked} · {bpm} BPM · {vibe}"

    def _on_real_beat(self, beat_time: float, strength: float) -> None:
        if self._last_heard_beat > 0.0:
            raw_gap = beat_time - self._last_heard_beat
            if 0.25 <= raw_gap <= 1.50:
                self._beat_gaps.append(_fold_beat_period(raw_gap))
                # Update target BPM only once we have at least 4 consistent beats
                if len(self._beat_gaps) >= 4:
                    self._target_period = float(statistics.median(self._beat_gaps))

        self._last_heard_beat = beat_time

        # Measure how far our current phase is from the nearest whole beat (-0.5 .. +0.5)
        # Instead of snapping, set a tiny speed nudge to glide smoothly onto the beat.
        frac = self._beat_pos - math.floor(self._beat_pos)
        err = (1.0 - frac) if frac >= 0.5 else -frac
        self._phase_nudge = _clamp(err * 0.22, -0.08, 0.08)

        # Soft glow boost target (eased smoothly—never snaps scale!)
        self._glow_target = max(self._glow_target, _clamp(0.14 + 0.14 * strength, 0.0, 0.28))

    def _pick_next_move(self) -> str:
        if random.random() < 0.09:
            return "joy"
        if self._audio.active:
            pool = (
                CALM_MOVES if self.live_energy < 0.38
                else HYPE_MOVES if self.live_energy >= 0.72
                else MID_MOVES
            )
        else:
            pool = ALL_MOVES
        choices = [m for m in pool if m != self.move]
        return random.choice(choices) if choices else "bounce"

    def _eval_move(self, now: float, h: float, beat_idx: int, ph: float) -> DancePose:
        pi = math.pi
        hop = 4.0 * ph * (1.0 - ph)
        energy_scale = (0.84 + 0.32 * self.live_energy) if self._audio.active else 1.0
        size = self.amp * energy_scale
        side = 1.0 if (beat_idx % 2) else -1.0
        b = float(beat_idx % 4) + ph
        bar = b * 0.25

        x = y = rot = flame_lean = glow_boost = happy_boost = 0.0
        sx = sy = 1.0

        def land(p: float, strength: float = 1.0) -> None:
            nonlocal sx, sy
            if p < 0.14:
                k = (1.0 - p / 0.14) * strength
                sx += 0.14 * k * size
                sy -= 0.16 * k * size

        m = self.move
        if m == "sway":
            x = math.sin(b * pi) * h * 0.14 * size
            rot = math.sin(b * pi) * 0.30 * size
            y = -abs(math.cos(b * pi)) * h * 0.045
            flame_lean = -math.cos(b * pi) * 0.18 * size

        elif m == "double_hop":
            p2 = (ph * 2.0) % 1.0
            y = -4.0 * p2 * (1.0 - p2) * h * 0.16 * size
            land(p2, 0.85)

        elif m == "spin":
            rot = _ease(bar) * 2.0 * pi * self.turn
            y = -hop * h * 0.12
            flame_lean = -0.16 * self.turn * math.sin(bar * pi)

        elif m == "side_hop":
            y = -hop * h * 0.24 * size
            x = (-side + 2.0 * side * _ease(ph)) * h * 0.12 * size
            rot = side * 0.16 * math.sin(ph * pi)
            flame_lean = -side * 0.22 * math.sin(ph * pi)
            land(ph)

        elif m == "wiggle":
            w = math.sin(b * pi * 2.0)
            sx = 1.0 + 0.15 * w * size
            sy = 1.0 - 0.15 * w * size
            y = -max(0.0, w) * h * 0.04

        elif m == "shimmy":
            x = math.sin(now * 38.0) * h * 0.032 * size
            sy = 1.0 + 0.05 * math.sin(b * pi * 2.0)
            rot = math.sin(now * 19.0) * 0.11

        elif m == "nod":
            p2 = (ph * 2.0) % 1.0
            k = (1.0 - p2) ** 3
            y = k * h * 0.08 * size
            sy = 1.0 - 0.07 * k
            sx = 1.0 + 0.05 * k

        elif m == "twirl":
            k = math.sin(bar * pi)
            rot = k * pi * self.turn
            y = -k * h * 0.24
            sx = 1.0 - 0.06 * k
            sy = 1.0 + 0.06 * k

        elif m == "wave":
            x = math.sin(b * pi * 0.5) * h * 0.16 * size
            y = -abs(math.sin(b * pi)) * h * 0.11
            rot = math.cos(b * pi * 0.5) * 0.24
            flame_lean = -math.cos(b * pi * 0.5) * 0.20

        elif m == "joy":
            y = -hop * h * 0.18
            rot = math.sin(b * pi) * 0.16
            happy_boost = 1.0
            glow_boost = 0.20
            land(ph)

        elif m == "figure8":
            x = math.sin(bar * 2.0 * pi) * h * 0.17 * size
            y = -math.sin(bar * 4.0 * pi) * h * 0.09 * size - h * 0.05
            rot = math.cos(bar * 2.0 * pi) * 0.22
            flame_lean = -math.cos(bar * 2.0 * pi) * 0.24

        elif m == "headbang":
            slam = (1.0 - ph) ** 2.4 if ph < 0.45 else 0.0
            whip = math.sin(_clamp((ph - 0.35) / 0.65, 0.0, 1.0) * pi)
            y = slam * h * 0.13 * size - whip * h * 0.08
            sy = 1.0 - 0.13 * slam + 0.08 * whip
            sx = 1.0 + 0.11 * slam
            rot = side * (0.24 * slam - 0.14 * whip)
            flame_lean = -rot * 1.1
            glow_boost = 0.22 * slam

        elif m == "moonwalk":
            slide = math.sin(bar * 2.0 * pi) * self.turn
            step_hop = abs(math.sin(b * pi * 2.0))
            x = slide * h * 0.18 * size
            y = -step_hop * h * 0.05
            rot = -math.cos(bar * 2.0 * pi) * self.turn * 0.20
            flame_lean = rot * 1.15

        elif m == "pop_lock":
            snap = _ease(_clamp(ph / 0.22, 0.0, 1.0))
            prev_s = -side
            cur_dir = prev_s + (side - prev_s) * snap
            x = cur_dir * h * 0.10 * size
            rot = cur_dir * 0.26
            pop = math.sin(_clamp(ph / 0.26, 0.0, 1.0) * pi)
            sx = 1.0 + 0.10 * pop
            sy = 1.0 - 0.08 * pop
            y = -pop * h * 0.06
            flame_lean = -cur_dir * 0.16

        else:  # "bounce"
            y = -hop * h * 0.30 * size
            land(ph)
            if ph >= 0.14:
                sx -= 0.04 * hop
                sy += 0.06 * hop

        # Soft glow pulse on real beats (light only — keeps geometry silky smooth)
        glow_boost += self._glow_pulse

        return DancePose(
            x=x,
            y=y,
            sx=sx,
            sy=sy,
            rot=rot,
            flame_lean=flame_lean,
            glow_boost=glow_boost,
            happy_boost=happy_boost,
            active_blend=self.active_blend,
        )

    def step(
        self,
        now: float,
        dt: float,
        active: bool,
        h: float,
        allow_audio: bool = True,
    ) -> DancePose:
        self.just_sparkled = False
        self.rings = [r for r in self.rings if now - r.at < r.life]
        self.notes = [n for n in self.notes if now - n.at < n.life]

        # Smooth glow pulse decay
        self._glow_pulse += (self._glow_target - self._glow_pulse) * (1.0 - math.exp(-dt * 12.0))
        self._glow_target *= math.exp(-dt * 5.0)
        self._phase_nudge *= math.exp(-dt * 2.5)

        # Open loopback ONLY while actively dancing and enabled
        want_audio = active and allow_audio and self.beat_sync_enabled and HAS_AUDIO_SYNC
        if want_audio:
            self._audio.start()
            raw_energy, seq, b_time, b_str = self._audio.read_state()
            # Slow vibe smoothing (~1.5s) so amplitude never jitters
            self.live_energy += (raw_energy - self.live_energy) * (1.0 - math.exp(-dt * 1.2))
            if seq != self._seen_beat_seq:
                self._seen_beat_seq = seq
                self._on_real_beat(b_time, b_str)
            if (now - self._last_heard_beat) > 5.0:
                self._target_period = self.steady_period
        else:
            if self._audio.active:
                self._audio.stop()
            self._target_period = self.steady_period
            self.live_energy += (0.5 - self.live_energy) * (1.0 - math.exp(-dt * 2.0))

        # Ease tempo smoothly toward median song BPM (takes ~1.8s, zero jerks)
        self.period += (self._target_period - self.period) * (1.0 - math.exp(-dt * 0.9))

        target_blend = 1.0 if active else 0.0
        self.active_blend += (target_blend - self.active_blend) * (1.0 - math.exp(-dt * 8.0))
        if not active and self.active_blend < 0.01:
            self.active_blend = 0.0
            self.was_active = False
            self._cur_pose = DancePose()
            return self._cur_pose

        if active and not self.was_active:
            self.was_active = True
            self._beat_pos = 0.0
            self.period = self.steady_period
            self._target_period = self.steady_period
            self._beat_gaps.clear()
            self.last_beat_index = -1
            self.move = random.choice(("bounce", "sway", "wave", "figure8"))
            self.amp = random.uniform(0.85, 1.20)
            self.turn = random.choice((-1, 1))
            self.rings.append(BeatRing(now, 1.15, 0.95))

        # Monotonic phase advance (smoothly nudged into sync with real beats)
        speed_mult = 1.0 + self._phase_nudge
        self._beat_pos += (dt / max(self.period, 0.25)) * speed_mult
        beat_idx = int(math.floor(self._beat_pos))
        ph = self._beat_pos - beat_idx

        if active and beat_idx != self.last_beat_index:
            self.last_beat_index = beat_idx
            if beat_idx > 0 and beat_idx % 4 == 0:
                self._prev_pose = DancePose(
                    x=self._cur_pose.x,
                    y=self._cur_pose.y,
                    sx=self._cur_pose.sx,
                    sy=self._cur_pose.sy,
                    rot=math.atan2(math.sin(self._cur_pose.rot), math.cos(self._cur_pose.rot)),
                    flame_lean=self._cur_pose.flame_lean,
                    glow_boost=self._cur_pose.glow_boost,
                    happy_boost=self._cur_pose.happy_boost,
                )
                self._blend_t = 0.0
                self.move = self._pick_next_move()
                self.amp = random.uniform(0.85, 1.20)
                self.turn = random.choice((-1, 1))

                if self.move == "joy":
                    self.just_sparkled = True
                if beat_idx % 8 == 0:
                    self.rings.append(BeatRing(now, 1.25, 0.95))
                if self.move in ("joy", "figure8", "wave", "moonwalk") or random.random() < 0.35:
                    self.notes.append(
                        MusicNote(
                            now,
                            1.55,
                            random.choice((-1.0, 1.0)) * random.uniform(0.85, 1.35),
                            random.uniform(-0.25, 0.25),
                        )
                    )

        raw = self._eval_move(now, h, max(0, beat_idx), ph)

        # Smooth cross-fade across bar boundaries
        if self._blend_t < 1.0:
            self._blend_t = min(1.0, self._blend_t + dt / 0.22)
            k = _ease(self._blend_t)
            p0 = self._prev_pose
            raw = DancePose(
                x=p0.x + (raw.x - p0.x) * k,
                y=p0.y + (raw.y - p0.y) * k,
                sx=p0.sx + (raw.sx - p0.sx) * k,
                sy=p0.sy + (raw.sy - p0.sy) * k,
                rot=p0.rot + (raw.rot - p0.rot) * k,
                flame_lean=p0.flame_lean + (raw.flame_lean - p0.flame_lean) * k,
                glow_boost=p0.glow_boost + (raw.glow_boost - p0.glow_boost) * k,
                happy_boost=p0.happy_boost + (raw.happy_boost - p0.happy_boost) * k,
            )

        ab = self.active_blend
        pose = DancePose(
            x=raw.x * ab,
            y=raw.y * ab,
            sx=1.0 + (raw.sx - 1.0) * ab,
            sy=1.0 + (raw.sy - 1.0) * ab,
            rot=raw.rot * ab,
            flame_lean=raw.flame_lean * ab,
            glow_boost=raw.glow_boost * ab,
            happy_boost=raw.happy_boost * ab,
            active_blend=ab,
        )

        # Feature #10: Layer the 360° Track-Change Flourish cleanly on top
        f_elapsed = now - self._flourish_at
        if 0.0 <= f_elapsed < self._flourish_dur:
            fk = f_elapsed / self._flourish_dur
            spin = _ease(fk) * 2.0 * math.pi * self._flourish_dir
            hop_arc = math.sin(fk * math.pi)
            pose.rot += spin
            pose.y -= hop_arc * h * 0.20
            pose.glow_boost += 0.28 * hop_arc
            pose.happy_boost = max(pose.happy_boost, hop_arc)
            pose.flame_lean += -0.22 * self._flourish_dir * hop_arc

        self._cur_pose = pose
        return pose

    # -----------------------------------------------------------------------
    # Visual Flourishes: Rhythm Rings, 3D Orbiting Motes, Floating Music Notes
    # -----------------------------------------------------------------------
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
        p.save()
        p.translate(cx, cy)

        for ring in self.rings:
            k = (now - ring.at) / ring.life
            if 0.0 <= k < 1.0:
                rad = r * (1.05 + k * 1.55 * ring.width)
                pen_w = max(1.0, h * 0.04 * ring.width * (1.0 - k * 0.6))
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(_qcolor(base_col, (1.0 - k) * 0.55), pen_w))
                p.drawEllipse(QPointF(0.0, 0.0), rad, rad)

        if self.active_blend > 0.02:
            self._draw_motes(p, r, h, base_col, now, front=False)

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
        p.save()
        p.translate(cx, cy)

        if self.active_blend > 0.02:
            self._draw_motes(p, r, h, base_col, now, front=True)

        note_col = _mix(base_col, (1.0, 1.0, 1.0), 0.55)
        for note in self.notes:
            k = (now - note.at) / note.life
            if 0.0 <= k < 1.0:
                alpha = math.sin(k * math.pi) * 0.90
                nx = note.x * r + math.sin(k * 5.0) * r * 0.14 + note.drift * k * r
                ny = -r * (0.95 + k * 1.65)
                s = h * 0.11 * (0.85 + 0.25 * math.sin(k * math.pi))
                self._draw_note(p, nx, ny, s, _qcolor(note_col, alpha))

        p.restore()

    def _draw_motes(
        self,
        p: QPainter,
        r: float,
        h: float,
        base_col: Tuple[float, float, float],
        now: float,
        front: bool,
    ) -> None:
        p.setPen(Qt.NoPen)
        mote_col = _mix(base_col, (1.0, 1.0, 1.0), 0.55)
        for i in range(3):
            angle = now * 1.65 + i * (2.0 * math.pi / 3.0)
            s_val = math.sin(angle)
            if front != (s_val >= 0.0):
                continue
            mx = math.cos(angle) * r * 1.62
            my = s_val * r * 0.52 + r * 0.18
            depth = 0.78 + 0.28 * ((s_val + 1.0) * 0.5)
            dot = max(1.6, h * 0.032) * depth
            alpha = (0.48 + 0.40 * ((s_val + 1.0) * 0.5)) * self.active_blend

            p.setBrush(_qcolor(base_col, alpha * 0.35))
            p.drawEllipse(QPointF(mx, my), dot * 2.0, dot * 2.0)
            p.setBrush(_qcolor(mote_col, alpha))
            p.drawEllipse(QPointF(mx, my), dot, dot)

    @staticmethod
    def _draw_note(p: QPainter, x: float, y: float, s: float, col: QColor) -> None:
        p.save()
        p.translate(x, y)
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        stem_w = max(1.4, s * 0.16)
        p.drawRoundedRect(QRectF(s * 0.16, -s * 0.85, stem_w, s * 0.85), stem_w * 0.5, stem_w * 0.5)
        flag = QPainterPath()
        flag.moveTo(s * 0.18, -s * 0.85)
        flag.quadTo(s * 0.68, -s * 0.65, s * 0.55, -s * 0.25)
        p.setBrush(Qt.NoBrush)
        pen = QPen(col, stem_w)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawPath(flag)
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.rotate(-22.0)
        p.drawEllipse(QPointF(0.0, 0.0), s * 0.28, s * 0.20)
        p.restore()