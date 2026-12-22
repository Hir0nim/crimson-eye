# Crimson Eye (3D ASCII + CRT)

A 3D ASCII crimson eye rendered from scratch in Python (`pygame-ce`) in a retro CRT style. It organically tracks your mouse, spawns a lagging **ghost cursor** across your desktop during glitches (Hyprland), unleashes a **10-second `RAGE MODE`** with an **on-demand webcam** that locks all 5 eyes onto yours, and generates **procedural horror audio** with zero external audio files.

> **Platform compatibility:** The core eye, mouse tracking inside the window, glitch effects, webcam face tracking, and procedural audio are cross-platform (Linux, Windows, macOS). However, **global cursor tracking, the fullscreen click-through ghost cursor / rage pop-up overlay, and global system cursor hiding are currently Linux / Wayland / Hyprland only** (`hyprctl` + `GtkLayerShell`).

---

## Features

- **High-density 3D ASCII renderer (`148×62`) + CRT styling:**
  - fibrous crimson iris (`256×96` procedural texture with crypts, collarette ring, and serrated pupil edge),
  - dirty pale bone-ivory sclera with **branching, pulsing 3D blood vessels** (`220×110`) anchored on fixed spherical coordinates so they roll naturally with the eyeball,
  - blended Blinn-Phong cornea catchlight, scanlines, vignette, and ambient glow,
  - `SHOW_EYELIDS` toggle in `crimson_eye.py` (default `False` — exposed floating eyeball; `True` enables full eyelid anatomy, creases, tear duct caruncle, and curved blinking eyelashes).
- **Organic behavior:**
  - global cursor tracking via `hyprctl cursorpos` (automatic fallback to in-window coordinates),
  - slow, rare autonomous blinking when calm (`8–15 s`), microsaccades, and idle wandering after `~3 s` without movement,
  - clicking the eye triggers an immediate blink and subtle pupil jolt.
- **Glitch mode & global ghost cursor:**
  - frantic mouse shaking or rapid clicking builds hidden stress and triggers a **CRT glitch** (`4.2–6.0 s`, extending up to `7.5 s`),
  - a transparent `click-through` `GtkLayerShell` overlay (`ghost_overlay.py`) renders a heavy, lagging **ghost cursor** across the whole monitor and temporarily hides the real Hyprland cursor (`cursor:invisible`),
  - during glitches the eye locks onto the visible lagging ghost cursor rather than the hidden real cursor.
- **`RAGE MODE` (`10 s`, blocks exit during glitches):**
  - attempting to close (`Esc`, `Q`, or `X`) during a glitch refuses to exit and triggers a 10-second cinematic escalation (repeated attempts add `+2 s` each, capped at `10 s` remaining),
  - the cursor vanishes completely (both real and ghost),
  - **the webcam turns on strictly during `RAGE MODE`** (`OpenCV` + `FaceDetectorYN` YuNet ONNX, `228 KB`, with automatic low-light gamma boost) and **all 5 eyes** (the main eye plus 4 floating overlay eyes) converge on the midpoint between your actual eyes; as soon as `RAGE MODE` ends, the camera is immediately released,
  - locally personalized CRT pop-up windows (local username via `getpass.getuser()`, current clock time with time-of-day message, session timer, and attempt counter).
- **Procedural audio (`ProceduralAudio`, zero external files):**
  - subtle `60 Hz` CRT hum, atmospheric "being watched" ambience (stronger when locked onto your face), heartbeat synced with the vein pulse, radio-static glitch bursts, and a sub-bass hit + rising dread drone in `RAGE MODE`.
- **Calm exit farewell:**
  - closing while calm smoothly turns the eye toward you, fades audio and visuals to black, and shows a personalized CRT farewell message (`GOODNIGHT`, `LEAVING ALREADY?`, `SEE YOU SOON`, etc.). Pressing `Esc` / `Q` / `X` again exits immediately.

---

## Installation & Usage

```bash
git clone https://github.com/Hir0nim/crimson-eye.git
cd crimson-eye
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
./.venv/bin/python crimson_eye.py
```

### Optional dependencies (global overlay on Hyprland / Wayland)
`ghost_overlay.py` runs via system `/usr/bin/python3` and uses:
- `PyGObject` (`gi`) + `Gtk 3.0` + `GtkLayerShell 0.1` + `pycairo`,
- `hyprctl` (Hyprland `0.57+` Lua API for `cursor:invisible`, with fallback to `hyprctl keyword` on older versions).

Without these, the app still runs cleanly with an in-window ghost cursor and in-window mouse tracking.

---

## Known Limitations / Planned

- **Windows & macOS support for global effects (WIP):** the core app runs cross-platform, but the fullscreen click-through overlay (desktop-wide ghost cursor, 4 extra eyes, rage pop-up windows), global cursor tracking outside the window, and global cursor hiding currently only work on **Linux / Wayland / Hyprland** and are planned to be implemented for Windows.

---

## Emergency Cursor Restore

`Ctrl+C` / `SIGTERM` always exit immediately and restore the cursor. If the process is ever killed with `kill -9` mid-glitch or mid-rage:

```bash
hyprctl eval "hl.config({cursor = {invisible = false}})"
```

---

## Optional Hyprland Window Rule

To always open the window floating and centered (`900x700`), add to `~/.config/hypr/hyprland.conf`:

```ini
windowrulev2 = float, title:^(crimson-eye)$
windowrulev2 = size 900 700, title:^(crimson-eye)$
windowrulev2 = center, title:^(crimson-eye)$
```
