# 🔥 Aria — Interactive Windows Desktop Flame Companion

**Aria** is a lightweight, free-roaming desktop companion for Windows built with Python and PySide6. Rendered procedurally with spring physics, morphing eyes, and a 3-tongue dynamic flame, Aria reacts to your laptop's hardware, your music, your screenshots, and your daily rhythm—all with minimal CPU overhead and zero AI bloat required.

> **Inspiration & Credit:** Aria is heavily inspired by **Faísca**, the flame companion from [**Mac Island & Dock**](https://github.com/cesarkali) by **caliberda** (GPL-3.0). Its procedural flame geometry, 19-point morphing eyes, spring physics, and 11 base dance moves are ported from that project and reimagined here as a standalone, free-roaming Windows desktop companion with new reflexes, custom moves, and tactile desktop interactions.

## ✨ Features

### 🔥 Living Flame & Expressive Physics

* **Procedural 3-Tongue Flame:** Smooth quadratic Bézier geometry with organic wind gusts, breathing, and dynamic tip lean when gliding across your screen.
* **Spring-Physics Tracking:** Eyes dart toward your cursor first while the body follows gently behind, complete with natural blinking and double-blinks.
* **Tactile Interactions:**
  * **Hover Petting:** Gently stroke Aria with your cursor for squinting happy eyes, rosy cheeks, and rising hearts.
  * **Poking:** Tap once or twice for giggles and sparks; tap 3 times for a warning; tap 4 times and Aria flares red, scolds you, and flees across the desktop.
  * **Drag & Drop Anywhere:** Pick Aria up and place it wherever you like.

### 🎵 Music & Live Beat-Synced Dancing

* **Song-Only Browser Detection:** Reads Windows System Media Transport Controls (SMTC) to detect music in **Zen Browser**, Spotify, and other players while filtering out YouTube lectures, podcasts, and Shorts using a duration window and keyword blocklist.
* **15 Bar-by-Bar Dance Moves:** Smoothly cycles through 11 classic moves (`bounce`, `sway`, `double_hop`, `spin`, `side_hop`, `wiggle`, `shimmy`, `nod`, `twirl`, `wave`, `joy`) plus 4 custom moves (`figure8`, `headbang`, `moonwalk`, `pop_lock`), complete with 3D spin eye-wrapping, orbiting glowing motes, rhythm rings, and floating `♪` notes.
* **Real-Time Beat & Energy Sync:** Uses zero-idle Windows WASAPI audio loopback (`pyaudiowpatch` + `numpy`)—0% CPU when quiet—to lock onto the real song tempo via median BPM filtering and shift between calm and high-energy move pools.
* **Track-Change Flourish:** Performs a crisp 360° celebratory spin and floats a `♪` note whenever the track changes.

### ⚡ Hardware, OS & Life Reflexes

* **Battery & Charger Awareness:** Instant spark bursts when plugged in, playful quips when unplugged, and a dim tired ember below 20% battery.
* **CPU & RAM Load Hysteresis:** Switches to an overworked flicker after 5 seconds of sustained high load (≥ 85% CPU or ≥ 88% RAM) and clears smoothly once load drops.
* **Stretch & Water Guard:** Tracks continuous active screen time (pausing during short reads and resetting after a 5-minute break) and gently hops warm orange with a hydration reminder.
* **Screenshot Reaction:** Detects `Win + Shift + S`, `PrtScn`, and `Win + PrtScn` screenshots with a startled hop, expanding white camera flash, and 4-point starburst glint.
* **Time-of-Day Rhythm:** Bright morning flame, warm amber evening glow, and sleepy heavy eyelids with occasional yawns past 10 PM.
* **Wi-Fi / Hotspot Watcher:** Dims to a confused grey flicker with a floating `?` when internet drops, then bursts with sparks on reconnect.
* **Micro-Life Quirks:** Occasional idle stretches, 5-spark sneezes, and peeking from the edge of your monitor.
* **Fiery Trash Can:** Drag any junk file onto Aria—its eyes widen with a glowing drop ring, and dropping the file triggers a chomp animation before safely moving it to the **Windows Recycle Bin**.

## 🖱️ Controls & Gestures

Aria uses a **tray-only menu** so the desktop flame feels like a living creature rather than a UI widget.

| Input | Action |
| :--- | :--- |
| **Left-Click Tray Flame** | Open / hide the dark Control Panel (live vitals, activity log, settings) |
| **Right-Click Tray Flame** | Open the synced quick menu (Moods, Movement, Cuddle, Quit) |
| **Left-Drag on Aria** | Move Aria anywhere on your desktop |
| **Right-Click on Aria** | **Pin / Unpin** Aria in place (`Stay Put` ↔ previous roam mode) |
| **Double-Click on Aria** | Toggle **Focus Mode (Cyan Flame)** on/off |
| **Scroll Wheel over Aria** | Resize the flame live (`64 px` – `148 px`) |
| **Middle-Click on Aria** | Instant **Cuddle** (bliss + floating hearts) |
| **Drag File onto Aria** | **Fiery Trash Can** — safely moves the file to the Windows Recycle Bin |

## 🚀 Installation & Quick Start

### Requirements

* **OS:** Windows 10 or Windows 11
* **Python:** Python 3.10+

### 1. Clone the repository

```bash
git clone https://github.com/<your-username>/<your-repo-name>.git
cd <your-repo-name>
```

### 2. Install dependencies

```bash
pip install PySide6 psutil winrt-Windows.Media.Control pyaudiowpatch numpy
```

*(Note: `pyaudiowpatch` and `numpy` are optional—if omitted, Aria still runs cleanly and falls back to a steady 114 BPM dance clock.)*

### 3. Run Aria

```bash
python aria_body_v3.py
```

All preferences are automatically saved to `Aria_settings.json` in the project folder.

## 📁 Project Structure

```text
Aria_Desktop_companion/
├── aria_bodyv3.py          # Main UI loop, flame/eye renderer, physics, tray & Control Panel
├── Aria_sensors.py         # Background QThread for battery, CPU/RAM, and WinRT SMTC media
├── Aria_dance.py           # 15-move choreography, track-change flourish, WASAPI beat sync
├── Aria_wellness.py        # Stretch & Water Guard active-time break tracker
├── Aria_screenshot.py      # Debounced clipboard + Screenshots folder watcher & flash FX
├── Aria_life.py            # Time-of-day rhythm, Wi-Fi/hotspot watcher, micro-life quirks
├── Aria_interact.py        # Fiery Trash Can (Win32 Recycle Bin) & tactile gesture overlays
├── Aria_settings.json      # Auto-generated user settings (ignored by git)
├── Aria_ARCHITECTURE.md    # Detailed technical architecture & developer guide
├── .gitignore              # Ignores cache, virtual envs, and local settings
└── README.md               # This file
```

For a deep dive into how the threads, rendering layers, and physics work together, see [`Aria_ARCHITECTURE.md`](Aria_ARCHITECTURE.md).

## 🛠️ Easy Customization

* **Flame Colors & Moods:** Edit `FLAME_OUT_COLORS`, `FLAME_IN_COLORS`, or `MOOD_LOOKS` in `aria_bodyv3.py`.
* **Quips & Dialogue:** Edit the `QUIPS` dictionaries in `Aria_sensors.py`, `Aria_wellness.py`, `Aria_screenshot.py`, `Aria_life.py`, and `Aria_interact.py`.
* **Song Filter:** Adjust `MIN_SONG_SECONDS`, `MAX_SONG_SECONDS`, or `NON_MUSIC_KEYWORDS` in `Aria_sensors.py`.
* **Custom Dance Moves:** Add a move name to `CALM_MOVES` / `MID_MOVES` / `HYPE_MOVES` and its math in `DanceEngine._eval_move()` inside `Aria_dance.py`.

## 🗺️ Roadmap

* [x] Procedural flame, spring physics, roaming, window perching, dark Control Panel
* [x] Battery, charger, CPU/RAM, and song-only Zen/SMTC music reflexes
* [x] 15-move dance choreography + live WASAPI beat/energy sync + track-change flourish
* [x] Stretch & Water Guard
* [x] Screenshot flash reaction
* [x] Time-of-day rhythm, Wi-Fi watcher, micro-life quirks, Fiery Trash Can, mouse gestures
* [ ] Context awareness pack (Auto-Focus for editors, Typing Stealth, Fullscreen Auto-Hide, Lecture Mode, Smart Window Dodge)
* [ ] Optional on-demand local/cloud AI brain hook (`react_from_ai`)

## 📜 License & Attribution

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)**.

Special thanks to **caliberda** for [**Mac Island & Dock**](https://github.com/cesarkali) (GPL-3.0), which inspired this project and provided the original flame tongue geometry, 19-point morphing eye math, mood tinting, spring physics, and 11 base dance moves.