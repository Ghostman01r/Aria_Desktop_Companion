# Area — Technical Architecture & Developer Documentation

This document explains how **Area** is structured, what each module does, how background threads communicate safely with the 30 FPS renderer, and how to extend or integrate an AI brain later.

---

## 1. Module Overview

| File | Responsibility | Execution Context |
| :--- | :--- | :--- |
| **`aria_bodyv3.py`** | Main application: frameless transparent window, procedural flame & eye rendering, spring physics, mouse/drag gestures, roaming/perching, system tray, and dark Control Panel. | Main Qt UI Thread (30 FPS) |
| **`area_sensors.py`** | Hardware & media reflex engine: polls battery, charger state, CPU/RAM load (with hysteresis), and Windows SMTC media sessions (Zen, Spotify, etc.). | Background `QThread` + `asyncio` |
| **`area_dance.py`** | Choreography & audio engine: 15 bar-by-bar moves, 360° track-change flourish, monotonic beat clock, median BPM lock, and zero-idle WASAPI loopback analyzer. | Main UI Thread + PyAudio callback thread (only when dancing) |
| **`area_wellness.py`** | `StretchWaterGuard`: tracks continuous active time, pauses on short reads (2–5 min), and resets after a real break (≥ 5 min or sleep). | Main UI Thread (1 Hz) |
| **`area_screenshot.py`** | `ScreenshotWatcher` & `FlashEffect`: debounced clipboard check (150 ms) + `Pictures\Screenshots` folder watcher + expanding white flash & starburst renderer. | Main UI Thread (event-driven + 1 Hz folder check) |
| **`area_life.py`** | `NetWatcher` & `LifeEngine`: background internet reachability check (every 6s), time-of-day rhythm (morning/evening/past-10 PM sleepy lids & yawns), and idle micro-quirks (stretch, 5-spark sneeze, edge peek). | Background `QThread` (`NetWatcher`) + Main UI Thread (`LifeEngine`) |
| **`area_interact.py`** | `InteractEngine` & Win32 Recycle Bin helper (`SHFileOperationW` with `FOF_ALLOWUNDO`): Fiery Trash Can hover/chomp animations and safe file recycling. | Main UI Thread |
| **`area_settings.json`** | Auto-generated JSON file persisting all user preferences across restarts. | Disk (JSON) |

---

## 2. Threading & Data Flow

Area isolates all blocking OS, network, and audio I/O off the main Qt UI thread so the 30 FPS animation never stutters:

```text
┌─────────────────────────────────────────────────────────────────────────┐
│                         BACKGROUND THREADS                              │
│                                                                         │
│  area_sensors.py (QThread + asyncio)                                    │
│   ├── [0.35s] WinRT SMTC Media Poll -> Duration/Keyword Song Filter     │
│   └── [1.50s] psutil Hardware Poll  -> Battery, Charger, CPU/RAM        │
│                                                                         │
│  area_life.py :: NetWatcher (QThread)                                   │
│   └── [6.00s] TCP reachability check -> 2-miss offline hysteresis       │
│                                                                         │
│  area_dance.py :: LiveAudioAnalyzer (PyAudio WASAPI Callback)           │
│   └── [Active only during music] -> Bass-band FFT + RMS energy          │
└──────────────┬────────────────────────┬────────────────────┬────────────┘
               │ Qt Signals             │ Qt Signal          │ Lock-protected
               │ snapshot_updated       │ status_changed     │ read_state()
               │ reflex_triggered       │                    │
               ▼                        ▼                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                      MAIN UI THREAD (aria_bodyv3.py)                    │
│                                                                         │
│  [Every 33ms / 30 FPS] AreaCompanion.tick()                             │
│   ├── Auto-sleep check (Win32 GetLastInputInfo)                         │
│   ├── Glide interpolation, Free Roam, Active-Window Perching            │
│   ├── Global cursor tracking + hover petting detection                  │
│   ├── StretchWaterGuard.update() (1 Hz)       ──► area_wellness.py      │
│   ├── DanceEngine.step()                      ──► area_dance.py         │
│   ├── LifeEngine.step()                       ──► area_life.py          │
│   ├── InteractEngine.step()                   ──► area_interact.py      │
│   ├── AreaAnim.step() (springs, blinking, gusts, particles)             │
│   └── self.update()                           ──► paintEvent()          │
└─────────────────────────────────────────────────────────────────────────┘
```

### Clean Shutdown
`app.aboutToQuit` is connected to `area.sensors.stop`, `area.dance.shutdown`, and `area.net_watcher.stop`, ensuring every background thread and audio stream closes cleanly on exit. `signal.signal(signal.SIGINT, signal.SIG_DFL)` allows instant `Ctrl + C` termination from the terminal.

---

## 3. Rendering Pipeline (`paintEvent`)

Every frame is drawn procedurally using `QPainter` inside a `try ... finally: p.end()` guard so a painter is never left active:

1. **Non-Destructive Look Copy:** Starts from `a = self.anim.look.copy()`, then applies `life.apply_to_look(a)` (time-of-day / offline grey) and `interact.apply_to_look(a)` (wide-eyed file-drop hover) without mutating the base animation state.
2. **Layer 0 — Dance Back:** Expanding beat rings and the back half (`sin < 0`) of the 3D orbiting motes.
3. **Layer 1 — Soft Halo:** Mood-tinted radial gradient ellipse behind the flame.
4. **Layer 2 — 3-Tongue Flame & Inner Core:** Three overlapping quadratic Bézier tongues (`WindingFill`) with a 4-stop radial gradient, topped by a bright golden-white inner core.
5. **Layer 3 — 19-Point Morphing Eyes:** Top/bottom polygon curves sculpted by `lid`, `slant`, `happy`, `squeeze`, and `wide`, with specular glints. During 3D dance spins (`rot`), `eye_shift`, `eye_scale_x`, and `eye_alpha` wrap the eyes around the flame while keeping the flame tip upright.
6. **Layer 4 — Particles & Overlays:** Sparks, hearts, angry steam/smoke puffs, sleep `Z`s, front orbiting motes (`sin >= 0`), floating `♪` notes, screenshot camera flash + 4-point starburst, offline `?` badge, and Fiery Trash Can dashed drop ring.
7. **Layer 5 — Speech Bubble:** Dark rounded bubble with dynamic word-wrap sizing and anchor pointer.

---

## 4. Key Subsystems Explained

### A. Mood Priority (`_on_sensor_snapshot`)
Ambient moods resolve in strict priority order:
1. **Manual Lock (`focus` or `sleep`) / Auto-Sleep** *(sensors will not override)*
2. **High CPU (≥ 85%) or RAM (≥ 88%)** for ≥ 5s → `cpu` (clears after 8s normal)
3. **Low Battery (≤ 20% & unplugged)** → `tired`
4. **Filtered Song Playing** → `music`
5. **Default** → `idle`

### B. Song-Only Media Filter (`area_sensors.py`)
Zen Browser reports all audible tabs under its Gecko AppUserModelID (`CC3F795055660FC9`) and briefly emits `dur=0s` on track switches. `is_likely_song()` handles this by:
* Blocking non-music keywords (`lecture`, `tutorial`, `podcast`, `shorts`, etc.).
* Always passing dedicated music players (`Spotify`, `Apple Music`, `Foobar2000`, etc.).
* Accepting browser media between **60s and 480s** (1–8 minutes), or longer if matching `LONG_MUSIC_HINTS` (`lofi`, `jukebox`, `playlist`, etc.).
* Caching non-zero durations per `(title, artist)` so `dur=0s` flickers never interrupt dancing.

### C. Smooth Beat Sync (`area_dance.py`)
To avoid jittery animations:
* **Zero-Idle Loopback:** `LiveAudioAnalyzer` only opens the WASAPI loopback stream while Area is actively dancing (and automatically pauses on low battery ≤ 20%).
* **Monotonic Phase Clock:** `_beat_pos` only advances forward (`dt / period * (1 + phase_nudge)`), so hops never teleport backward.
* **Median BPM Lock:** Collects the last 10 kick-drum intervals, folds them into **76–152 BPM**, and eases `period` toward the median while applying a gentle ±8% phase nudge.
* **Energy Pools:** Smooths RMS loudness over ~1.5s to pick between `CALM_MOVES`, `MID_MOVES`, and `HYPE_MOVES`.

### D. Safe Fiery Trash Can (`area_interact.py`)
Drops are handled via Qt's `dragEnterEvent` / `dropEvent` and sent to Windows `shell32.SHFileOperationW` with `FOF_ALLOWUNDO` (always recoverable from the Recycle Bin). Drive roots (`C:\`, `D:\`) and the user's home directory are explicitly protected from accidental drops.

---

## 5. Future AI Brain Integration Hook

`AreaCompanion.react_from_ai(payload: dict)` is already wired as a single entry point for any future local (Ollama) or cloud (Gemini) assistant:

* **Read Context:** Pass `area.latest_snap` (`SystemSnapshot`) and `area.activity_log` to the model.
* **Trigger Reactions:** Feed the model's JSON response into `area.react_from_ai(payload)`:

```json
{
  "mood": "idle | focus | music | cpu | tired | sleep | lonely | bored",
  "emotion": "smile | giggle | proud | angry | frustrated | startled | sad | yawn | curious | bliss | hydrate",
  "move": "none | wander | perch | flee_cursor | corner",
  "speech": "Short witty one-liner for the speech bubble",
  "duration": 5.0
}
```