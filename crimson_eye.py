#!/usr/bin/env python3
"""
Crimson Eye — 3D ASCII CRT eye with organic mouse tracking,
unpredictable personality, glitch states, and an in-window ghost cursor.
"""

from __future__ import annotations

import atexit
import datetime
import getpass
import json
import math
import os
import random
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field

import pygame


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

WINDOW_W = 900
WINDOW_H = 700
WINDOW_TITLE = "crimson-eye"
TARGET_FPS = 60

# ASCII grid resolution (high-density monospace characters)
COLS = 148
ROWS = 62

# Toggle surrounding eyelids/lashes vs pure exposed floating eyeball
SHOW_EYELIDS = False

# Character density ramps (dark -> bright)
RAMP_SKIN = " .'`:-~=+*#%@"
RAMP_SCLERA = " .,:;-=+*"
RAMP_IRIS_ORDERED = ".:;irsXA253hMHGS#9B&@"
RAMP_PUPIL = " ."
RAMP_GLITCH = "!@#$%^&*01<>/?\\|~`+=:;X#%@"

# Palette (Chiaroscuro Realistic Crimson Horror)
BG_COLOR = (3, 1, 2)

# Dirty bruised ivory sclera contrasting sharply against blood vessels
COLOR_SCLERA_SHADOW = (48, 36, 36)
COLOR_SCLERA_MID = (156, 144, 138)
COLOR_SCLERA_LIT = (238, 226, 216)
COLOR_VEIN_DARK = (142, 10, 18)
COLOR_VEIN_BRIGHT = (238, 24, 34)
COLOR_VEIN_GLOW = (255, 62, 58)

# Deep arterial crimson iris + abyssal pupil
COLOR_PUPIL = (3, 0, 1)
COLOR_IRIS_CRYPT = (34, 2, 6)
COLOR_IRIS_MID = (204, 18, 26)
COLOR_IRIS_BRIGHT = (255, 52, 48)
COLOR_IRIS_EMBER = (255, 142, 98)

# Warm-pale blended cornea catchlight
COLOR_HOT_PINK = (255, 178, 162)
COLOR_SPECULAR = (255, 236, 224)

# Skin, socket, inner tear duct (caruncle), and lashes
COLOR_SKIN_DARK = (34, 14, 16)
COLOR_SKIN_MID = (122, 82, 76)
COLOR_SKIN_LIT = (204, 158, 146)
COLOR_LID_RIM = (178, 78, 74)
COLOR_CARUNCLE_DARK = (82, 14, 20)
COLOR_CARUNCLE_LIT = (218, 76, 78)
COLOR_LASH = (6, 2, 3)
COLOR_BRIGHT_CRIMSON = (245, 38, 52)
COLOR_MID_CRIMSON = (155, 16, 28)
COLOR_DIM_CRIMSON = (58, 8, 14)


def clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else hi if value > hi else value


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp_color(
    c1: tuple[int, int, int], c2: tuple[int, int, int], t: float
) -> tuple[int, int, int]:
    t = clamp(t, 0.0, 1.0)
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


# ---------------------------------------------------------------------------
# Global Cursor Tracking (Hyprland with seamless Pygame fallback)
# ---------------------------------------------------------------------------

class HyprlandCursorTracker:
    """Polls global cursor position & window center on Hyprland in a thread."""

    def __init__(self, title: str) -> None:
        self._title = title
        self._has_hyprctl = shutil.which("hyprctl") is not None
        self._lock = threading.Lock()
        self._cursor: tuple[float, float] | None = None
        self._win_center: tuple[float, float] | None = None
        self._running = True
        self._thread: threading.Thread | None = None

        if self._has_hyprctl:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def _run(self, args: list[str]) -> str | None:
        try:
            res = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=0.25,
                check=False,
            )
            if res.returncode == 0:
                return res.stdout.strip()
        except Exception:
            pass
        return None

    def _loop(self) -> None:
        tick = 0
        while self._running:
            raw_pos = self._run(["hyprctl", "cursorpos"])
            cursor = None
            if raw_pos and "," in raw_pos:
                parts = raw_pos.split(",", 1)
                try:
                    cursor = (float(parts[0].strip()), float(parts[1].strip()))
                except ValueError:
                    cursor = None

            win_center = None
            if tick % 8 == 0:
                raw_clients = self._run(["hyprctl", "clients", "-j"])
                if raw_clients:
                    try:
                        clients = json.loads(raw_clients)
                        for c in clients:
                            if c.get("title") == self._title:
                                at = c.get("at", [0, 0])
                                size = c.get("size", [WINDOW_W, WINDOW_H])
                                win_center = (
                                    float(at[0]) + float(size[0]) * 0.5,
                                    float(at[1]) + float(size[1]) * 0.5,
                                )
                                break
                    except Exception:
                        pass

            with self._lock:
                if cursor is not None:
                    self._cursor = cursor
                if win_center is not None:
                    self._win_center = win_center

            tick += 1
            time.sleep(0.025)  # ~40 Hz

    def get_relative(self) -> tuple[float, float] | None:
        """Returns normalized target offset relative to window center, or None."""
        with self._lock:
            cur = self._cursor
            ctr = self._win_center
        if cur is None or ctr is None:
            return None
        dx = (cur[0] - ctr[0]) / (WINDOW_W * 0.65)
        dy = (cur[1] - ctr[1]) / (WINDOW_H * 0.65)
        return (clamp(dx, -1.6, 1.6), clamp(dy, -1.6, 1.6))

    def get_global_pos(self) -> tuple[float, float] | None:
        with self._lock:
            return self._cursor

    def get_window_center(self) -> tuple[float, float] | None:
        with self._lock:
            return self._win_center

    def stop(self) -> None:
        self._running = False


# ---------------------------------------------------------------------------
# On-Demand Webcam Face Tracker (Active ONLY During Rage Mode)
# ---------------------------------------------------------------------------

class WebcamFaceTracker:
    """Opens the RGB webcam strictly during the 10-second rage mode and runs
    OpenCV YuNet face detection in a background thread. Immediately releases
    the camera when rage ends so the webcam LED stays off at all other times."""

    MODEL_PATH = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "models",
        "face_detection_yunet_2023mar.onnx",
    )

    def __init__(self) -> None:
        self._cv2 = None
        self._np = None
        self._detector = None
        self._available = False
        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        # Smoothed face coordinates: mirrored (-1..1), size (~0.15..0.75)
        self._fx = 0.0
        self._fy = 0.0
        self._fsize = 0.30
        self._last_seen = 0.0

        try:
            import cv2  # type: ignore[import-not-found]
            import numpy as np  # type: ignore[import-not-found]

            if os.path.exists(self.MODEL_PATH) and hasattr(cv2, "FaceDetectorYN"):
                self._cv2 = cv2
                self._np = np
                self._detector = cv2.FaceDetectorYN.create(
                    self.MODEL_PATH,
                    "",
                    (320, 240),
                    0.50,
                    0.3,
                    5000,
                )
                self._available = True
        except Exception:
            self._available = False

    @property
    def available(self) -> bool:
        return self._available

    def start(self) -> None:
        if not self._available or self._running:
            return
        self._stop_event.clear()
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=0.6)
            self._thread = None
        with self._lock:
            self._fx = 0.0
            self._fy = 0.0
            self._last_seen = 0.0

    def get_face(self) -> tuple[float, float, float, bool]:
        """Returns (mirrored_x, y, face_size, is_recent)."""
        with self._lock:
            recent = (time.monotonic() - self._last_seen) < 1.2
            return (self._fx, self._fy, self._fsize, recent)

    def _open_camera(self):
        cv2 = self._cv2
        assert cv2 is not None
        for idx in (0, 2, 1):
            cap = cv2.VideoCapture(idx, cv2.CAP_V4L2)
            if not cap.isOpened():
                cap.release()
                continue
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 320)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 240)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            ok, frame = cap.read()
            if ok and frame is not None:
                return cap
            cap.release()
        return None

    def _loop(self) -> None:
        cv2 = self._cv2
        np = self._np
        det = self._detector
        if cv2 is None or np is None or det is None:
            return

        cap = self._open_camera()
        if cap is None:
            self._running = False
            return

        try:
            # Mild low-light LUT precomputed for dim rooms
            gamma_lut = np.array(
                [min(255, int(((i / 255.0) ** 0.62) * 255.0)) for i in range(256)],
                dtype=np.uint8,
            )

            while not self._stop_event.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    time.sleep(0.02)
                    continue

                if frame.shape[1] != 320 or frame.shape[0] != 240:
                    frame = cv2.resize(frame, (320, 240))

                # Automatically brighten very dark rooms lit only by the monitor
                if float(frame.mean()) < 58.0:
                    frame = cv2.LUT(frame, gamma_lut)

                det.setInputSize((320, 240))
                _, faces = det.detect(frame)

                if faces is not None and len(faces) > 0:
                    # Pick the largest/closest detected face
                    best = max(faces, key=lambda f: float(f[2]) * float(f[3]))
                    bx, by, bw, bh = float(best[0]), float(best[1]), float(best[2]), float(best[3])
                    # Lock strictly onto the midpoint BETWEEN the user's actual eyes
                    # (YuNet landmarks: right_eye=(4,5), left_eye=(6,7)) for dead-on eye contact.
                    if len(best) >= 8:
                        ex = (float(best[4]) + float(best[6])) * 0.5
                        ey = (float(best[5]) + float(best[7])) * 0.5
                    else:
                        ex = bx + bw * 0.5
                        ey = by + bh * 0.40

                    # Mirror horizontally so when the user moves RIGHT relative to the
                    # screen, u > 0 and every eye rotates RIGHT directly toward them.
                    u = -((ex / 320.0) * 2.0 - 1.0)
                    # Compensate for top-bezel laptop webcam sitting above screen center
                    v = ((ey / 240.0) * 2.0 - 1.0) - 0.14

                    # True physical ray angle (approx. 60° H / 46° V webcam FOV)
                    # so eyes lock onto the user's eyes instead of overshooting past them.
                    ray_yaw = math.atan2(u * 0.62, 1.0)
                    ray_pitch = math.atan2(v * 0.46, 1.0)
                    # Convert back to EyeBrain's normalized target space (yaw = tx * 0.56)
                    nx = clamp(ray_yaw / 0.56, -1.0, 1.0)
                    ny = clamp(ray_pitch / 0.42, -1.0, 1.0)
                    fsize = clamp(bh / 240.0, 0.12, 0.78)
                    now = time.monotonic()

                    with self._lock:
                        self._fx = lerp(self._fx, nx, 0.36)
                        self._fy = lerp(self._fy, ny, 0.36)
                        self._fsize = lerp(self._fsize, fsize, 0.22)
                        self._last_seen = now

                time.sleep(0.015)
        finally:
            cap.release()
            self._running = False


# ---------------------------------------------------------------------------
# Fullscreen Hyprland Ghost Cursor Overlay Client
# ---------------------------------------------------------------------------

class GhostOverlayClient:
    """Spawns the click-through GTK layer-shell overlay and manages
    temporary global cursor hiding in Hyprland with guaranteed restore."""

    def __init__(self) -> None:
        self._has_hyprctl = shutil.which("hyprctl") is not None
        self._sys_python = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else (shutil.which("python3") or "python3")
        self._script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ghost_overlay.py")
        self._proc: subprocess.Popen[str] | None = None
        self._cursor_invisible = False
        self._last_active = False

        # Ensure cursor starts visible even if a previous session died abruptly
        self._set_hypr_cursor_invisible(False)
        atexit.register(self.close)

        if self._has_hyprctl and os.path.exists(self._script):
            try:
                self._proc = subprocess.Popen(
                    [self._sys_python, self._script],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                )
            except Exception:
                self._proc = None

    @property
    def available(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _set_hypr_cursor_invisible(self, invisible: bool) -> None:
        if not self._has_hyprctl:
            return
        if self._cursor_invisible == invisible and invisible:
            return
        val = "true" if invisible else "false"
        try:
            # Hyprland 0.57+ uses Lua config via `hyprctl eval`
            res = subprocess.run(
                ["hyprctl", "eval", f"hl.config({{cursor = {{invisible = {val}}}}})"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=0.35,
                check=False,
            )
            if res.returncode != 0:
                subprocess.run(
                    ["hyprctl", "keyword", "cursor:invisible", val],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=0.35,
                    check=False,
                )
            self._cursor_invisible = invisible
        except Exception:
            pass

    def send(
        self,
        active: bool,
        gx: float = 0.0,
        gy: float = 0.0,
        rx: float = 0.0,
        ry: float = 0.0,
        intensity: float = 0.0,
        trail: list[tuple[float, float]] | None = None,
        show_ghost: bool = True,
        rage: bool = False,
        rage_elapsed: float = 0.0,
        rage_duration: float = 10.0,
        rage_attempts: int = 0,
        gaze_x: float = 0.0,
        gaze_y: float = 0.0,
        session_secs: float = 0.0,
    ) -> None:
        if active != self._last_active:
            self._set_hypr_cursor_invisible(active)
            self._last_active = active

        if not self.available or self._proc is None or self._proc.stdin is None:
            return

        payload = {
            "active": active,
            "show_ghost": show_ghost,
            "gx": round(gx, 1),
            "gy": round(gy, 1),
            "rx": round(rx, 1),
            "ry": round(ry, 1),
            "intensity": round(intensity, 3),
            "trail": [[round(p[0], 1), round(p[1], 1)] for p in (trail or [])],
            "rage": rage,
            "rage_elapsed": round(rage_elapsed, 3),
            "rage_duration": round(rage_duration, 2),
            "rage_attempts": rage_attempts,
            "gaze_x": round(gaze_x, 3),
            "gaze_y": round(gaze_y, 3),
            "session_secs": round(session_secs, 1),
        }
        try:
            self._proc.stdin.write(json.dumps(payload) + "\n")
            self._proc.stdin.flush()
        except Exception:
            self._proc = None
            if self._cursor_invisible:
                self._set_hypr_cursor_invisible(False)

    def fade_out(self, ms: int = 1200) -> None:
        if self._enabled:
            try:
                pygame.mixer.fadeout(ms)
            except Exception:
                pass

    def close(self) -> None:
        if self._cursor_invisible:
            self._set_hypr_cursor_invisible(False)
        else:
            # Extra safety reset on shutdown
            self._set_hypr_cursor_invisible(False)
        self._last_active = False

        if self._proc is not None:
            try:
                if self._proc.stdin is not None:
                    self._proc.stdin.close()
            except Exception:
                pass
            try:
                self._proc.wait(timeout=0.4)
            except Exception:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
            self._proc = None


# ---------------------------------------------------------------------------
# Organic Eye Personality & State Machine
# ---------------------------------------------------------------------------

@dataclass
class EyeBrain:
    # Current smoothed gaze (yaw, pitch in radians)
    yaw: float = 0.0
    pitch: float = 0.0
    yaw_vel: float = 0.0
    pitch_vel: float = 0.0

    # Microsaccade offset
    saccade_x: float = 0.0
    saccade_y: float = 0.0
    next_saccade_at: float = 0.0

    # Eyelids: 0.0 = fully open, 1.0 = fully closed
    blink: float = 0.0
    blink_phase: str = "open"  # open | closing | opening
    blink_speed: float = 9.0
    double_blink_queued: bool = False
    next_blink_at: float = 0.0

    # Pupil radius (angular radians on unit sphere)
    pupil_radius: float = 0.23
    target_pupil: float = 0.23

    # Idle wandering
    last_motion_time: float = 0.0
    idle_target: tuple[float, float] = (0.0, 0.0)
    next_idle_shift_at: float = 0.0
    last_input_pos: tuple[float, float] = (0.0, 0.0)
    last_input_vel: tuple[float, float] = (0.0, 0.0)
    last_input_sample_time: float = 0.0
    has_input_sample: bool = False
    last_probe_is_window: bool = False
    smoothed_speed: float = 0.0
    smoothed_jerk: float = 0.0
    last_stress_time: float = 0.0

    # Organic stress & unpredictability
    stress: float = 0.0
    click_times: deque[float] = field(default_factory=deque)
    glitch_timer: float = 0.0
    glitch_duration: float = 0.0
    glitch_intensity: float = 0.0
    next_spontaneous_glitch_at: float = 0.0
    startle_timer: float = 0.0
    glitch_cooldown: float = 0.0

    # Rage mode (triggered when user tries to exit during glitch mode)
    rage_timer: float = 0.0
    rage_duration: float = 10.0
    rage_elapsed: float = 0.0
    rage_attempts: int = 0
    rage_flash: float = 0.0

    # Ghost cursor state (global monitor coords when available, else in-window)
    ghost_pos: list[float] = field(
        default_factory=lambda: [WINDOW_W * 0.5, WINDOW_H * 0.5]
    )
    ghost_vel: list[float] = field(default_factory=lambda: [0.0, 0.0])
    ghost_trail: deque[tuple[float, float]] = field(
        default_factory=lambda: deque(maxlen=16)
    )
    ghost_use_global: bool = False

    def __post_init__(self) -> None:
        now = time.monotonic()
        self.last_motion_time = now
        self.next_blink_at = now + random.uniform(6.0, 11.0)
        self.next_saccade_at = now + random.uniform(0.3, 1.1)
        self.next_idle_shift_at = now + random.uniform(2.8, 5.5)
        self.next_spontaneous_glitch_at = now + random.uniform(16.0, 32.0)

    def trigger_blink(self, double_chance: float = 0.0, fast: bool = False, slow: bool = False) -> None:
        if self.blink_phase == "open":
            self.blink_phase = "closing"
            if fast:
                self.blink_speed = random.uniform(12.5, 16.0)
            elif slow:
                self.blink_speed = random.uniform(4.2, 5.8)
            else:
                self.blink_speed = random.uniform(7.5, 10.0)
            self.double_blink_queued = random.random() < double_chance

    def trigger_glitch(self, duration: float | None = None) -> None:
        if duration is None:
            duration = random.uniform(4.2, 6.0)
        self.glitch_timer = duration
        self.glitch_duration = duration
        self.glitch_cooldown = duration + random.uniform(1.4, 2.4)
        self.startle_timer = 0.45
        self.trigger_blink(fast=True)

    def trigger_rage(self, duration: float = 10.0) -> None:
        self.rage_timer = duration
        self.rage_duration = duration
        self.rage_elapsed = 0.0
        self.rage_attempts = 1
        self.rage_flash = 1.0
        self.stress = 1.0
        self.glitch_timer = duration
        self.glitch_duration = duration
        self.glitch_cooldown = duration + 3.0
        self.startle_timer = 0.65
        # Refuse to blink — wide unblinking stare at the user
        self.blink = 0.0
        self.blink_phase = "open"
        self.double_blink_queued = False

    def try_escape(self) -> bool:
        """Returns True if exiting is allowed now; otherwise triggers or
        extends the rage mode by +2.0 seconds per extra escape attempt,
        capped at 10.0 seconds remaining."""
        if self.rage_timer > 0.0:
            self.rage_attempts += 1
            self.rage_timer = min(10.0, self.rage_timer + 2.0)
            self.rage_duration = max(10.0, self.rage_elapsed + self.rage_timer)
            self.glitch_timer = self.rage_timer
            self.glitch_duration = self.rage_duration
            self.glitch_cooldown = self.rage_timer + 3.0
            self.rage_flash = 1.0
            self.startle_timer = 0.45
            return False
        if self.glitch_intensity > 0.05 or self.glitch_timer > 0.0:
            self.trigger_rage(10.0)
            return False
        return True

    def register_click(self, on_eye: bool) -> None:
        now = time.monotonic()
        self.click_times.append(now)
        while self.click_times and now - self.click_times[0] > 1.8:
            self.click_times.popleft()

        if on_eye:
            self.trigger_blink(double_chance=0.22, fast=True)
            self.startle_timer = 0.32
            self.stress = clamp(self.stress + 0.14, 0.0, 1.0)
            self.last_stress_time = now
        else:
            self.stress = clamp(self.stress + 0.08, 0.0, 1.0)
            self.last_stress_time = now

        # Rapid frantic clicking accelerates stress sharply
        if len(self.click_times) >= 4:
            self.stress = clamp(self.stress + 0.22, 0.0, 1.0)
            if self.glitch_timer > 0.0:
                self.glitch_timer = min(7.5, self.glitch_timer + 0.6)
                self.glitch_duration = max(self.glitch_duration, self.glitch_timer)
            elif self.glitch_cooldown <= 0.0 and self.stress >= 0.72:
                self.trigger_glitch(random.uniform(4.5, 6.2))

    def update(
        self,
        dt: float,
        target_norm: tuple[float, float],
        global_pos: tuple[float, float] | None,
        win_cursor: tuple[float, float],
        cursor_in_window: bool,
        win_center: tuple[float, float] | None = None,
        face_target: tuple[float, float, float, bool] | None = None,
    ) -> None:
        now = time.monotonic()
        dt = clamp(dt, 0.001, 0.05)

        # Measure input velocity & jerkiness properly across async Hyprland polling
        probe_is_window = cursor_in_window or global_pos is None
        probe = win_cursor if probe_is_window else global_pos  # type: ignore[assignment]
        if not self.has_input_sample or probe_is_window != self.last_probe_is_window:
            self.last_input_pos = probe
            self.last_input_sample_time = now
            self.last_input_vel = (0.0, 0.0)
            self.last_probe_is_window = probe_is_window
            self.has_input_sample = True
        else:
            dx = probe[0] - self.last_input_pos[0]
            dy = probe[1] - self.last_input_pos[1]
            moved = math.hypot(dx, dy)
            sample_dt = now - self.last_input_sample_time

            if moved > 2.0 and sample_dt >= 0.014:
                eff_dt = max(sample_dt, 0.016)
                vx = dx / eff_dt
                vy = dy / eff_dt
                inst_speed = math.hypot(vx, vy)
                dvx = vx - self.last_input_vel[0]
                dvy = vy - self.last_input_vel[1]
                inst_jerk = math.hypot(dvx, dvy)
                self.last_input_pos = probe
                self.last_input_vel = (vx, vy)
                self.last_input_sample_time = now

                self.smoothed_speed = lerp(self.smoothed_speed, inst_speed, 0.28)
                self.smoothed_jerk = lerp(self.smoothed_jerk, inst_jerk, 0.24)
                if inst_speed > 35.0:
                    self.last_motion_time = now
            elif sample_dt > 0.06:
                # No new motion for a moment: decay velocity smoothly
                self.last_input_vel = (0.0, 0.0)
                self.smoothed_speed = lerp(self.smoothed_speed, 0.0, clamp(dt * 10.0, 0.0, 1.0))
                self.smoothed_jerk = lerp(self.smoothed_jerk, 0.0, clamp(dt * 10.0, 0.0, 1.0))

        # Prune old clicks
        while self.click_times and now - self.click_times[0] > 1.8:
            self.click_times.popleft()

        # Stress accumulation: calm/normal sweeping stays at 0;
        # only sustained frantic shaking or rapid clicking builds stress.
        speed_factor = clamp((self.smoothed_speed - 1450.0) / 1450.0, 0.0, 1.0)
        jerk_factor = clamp((self.smoothed_jerk - 22000.0) / 30000.0, 0.0, 1.0)
        click_factor = clamp((len(self.click_times) - 2) / 5.0, 0.0, 1.0)

        stress_gain = (speed_factor * 0.72 + jerk_factor * 0.55 + click_factor * 0.42) * dt
        if stress_gain > 0.0:
            self.stress = clamp(self.stress + stress_gain, 0.0, 1.0)
            self.last_stress_time = now
        elif now - self.last_stress_time > 0.22:
            decay = 0.28 if self.glitch_timer <= 0.0 else 0.06
            self.stress = clamp(self.stress - decay * dt, 0.0, 1.0)

        # Rage mode countdown (10s escalation, stares straight at user, hides cursor)
        in_rage = False
        if self.rage_timer > 0.0:
            self.rage_timer = max(0.0, self.rage_timer - dt)
            self.rage_elapsed = self.rage_duration - self.rage_timer
            self.rage_flash = max(0.0, self.rage_flash - dt * 2.8)
            if self.rage_timer <= 0.0:
                # Calmed down cleanly after 10 seconds -> exit allowed again
                self.rage_elapsed = 0.0
                self.rage_attempts = 0
                self.glitch_timer = 0.0
                self.glitch_intensity = 0.0
                self.stress = 0.15
                self.glitch_cooldown = 3.0
                self.next_blink_at = now + random.uniform(2.5, 5.0)
                self.next_spontaneous_glitch_at = now + random.uniform(22.0, 40.0)
            else:
                in_rage = True
                self.stress = 1.0
                self.blink = 0.0
                self.blink_phase = "open"
                progress = self.rage_elapsed / max(self.rage_duration, 0.01)
                fade = clamp(self.rage_timer / 0.85, 0.0, 1.0)
                self.glitch_intensity = clamp((0.55 + progress * 0.45) * fade, 0.0, 1.0)

        if not in_rage:
            # Cooldown & glitch timer
            if self.glitch_cooldown > 0.0:
                self.glitch_cooldown = max(0.0, self.glitch_cooldown - dt)

            if self.glitch_timer > 0.0:
                # Keep it agitated longer if the user keeps shaking frantically
                if speed_factor > 0.50 and self.glitch_timer < 6.5:
                    self.glitch_timer = min(7.5, self.glitch_timer + dt * 0.60)
                    self.glitch_duration = max(self.glitch_duration, self.glitch_timer)
                self.glitch_timer = max(0.0, self.glitch_timer - dt)
                progress = self.glitch_timer / max(self.glitch_duration, 0.01)
                # Hold high intensity for the first ~60%, then taper smoothly
                envelope = 1.0 if progress > 0.40 else (progress / 0.40)
                burst = 1.0 if random.random() < 0.78 else 0.52
                self.glitch_intensity = clamp(envelope * burst, 0.0, 1.0)
            else:
                self.glitch_intensity = 0.0
                # Trigger glitch organically when stress crosses threshold
                if self.stress >= 0.88 and self.glitch_cooldown <= 0.0:
                    self.trigger_glitch()
                elif now >= self.next_spontaneous_glitch_at:
                    # Subtle unpredictable micro-glitch even when calm
                    self.trigger_glitch(random.uniform(0.5, 1.1))
                    self.next_spontaneous_glitch_at = now + random.uniform(18.0, 38.0)

        if self.startle_timer > 0.0:
            self.startle_timer = max(0.0, self.startle_timer - dt)

        # Update ghost cursor physics BEFORE gaze selection so during normal glitch
        # the eye locks onto the lagging ghost cursor. During RAGE MODE the cursor
        # disappears completely and the eye stares dead straight at the viewer.
        use_global = global_pos is not None
        target_pt = global_pos if use_global else win_cursor
        ghost_active = (not in_rage) and self.glitch_intensity > 0.05 and (use_global or cursor_in_window)

        if ghost_active:
            # Reset anchor only when switching coordinate spaces (window <-> global)
            if use_global != self.ghost_use_global:
                self.ghost_pos[0] = target_pt[0]
                self.ghost_pos[1] = target_pt[1]
                self.ghost_vel[0] = 0.0
                self.ghost_vel[1] = 0.0
                self.ghost_trail.clear()
                self.ghost_use_global = use_global

            # Very sluggish spring + high drag = feels like dragging through syrup
            g_stiff = lerp(18.0, 5.5, self.glitch_intensity)
            g_drag = 7.2
            gx, gy = self.ghost_pos
            tx_g, ty_g = target_pt
            self.ghost_vel[0] += ((tx_g - gx) * g_stiff - self.ghost_vel[0] * g_drag) * dt
            self.ghost_vel[1] += ((ty_g - gy) * g_stiff - self.ghost_vel[1] * g_drag) * dt
            gx += self.ghost_vel[0] * dt
            gy += self.ghost_vel[1] * dt
            # Subtle twitch during peak glitch
            if random.random() < 0.25 * self.glitch_intensity:
                gx += random.uniform(-6.0, 6.0) * self.glitch_intensity
                gy += random.uniform(-4.0, 4.0) * self.glitch_intensity
            if use_global:
                self.ghost_pos[0] = gx
                self.ghost_pos[1] = gy
            else:
                self.ghost_pos[0] = clamp(gx, 0.0, float(WINDOW_W))
                self.ghost_pos[1] = clamp(gy, 0.0, float(WINDOW_H))
            self.ghost_trail.append((self.ghost_pos[0], self.ghost_pos[1]))
        else:
            self.ghost_pos[0] = target_pt[0]
            self.ghost_pos[1] = target_pt[1]
            self.ghost_vel[0] = 0.0
            self.ghost_vel[1] = 0.0
            self.ghost_use_global = use_global
            if self.ghost_trail:
                self.ghost_trail.clear()

        # Choose gaze target: webcam face lock in RAGE MODE (else dead straight),
        # locked onto ghost cursor during glitch, else real cursor / idle wander.
        idle_for = now - self.last_motion_time
        face_proximity = 0.0
        if in_rage:
            if face_target is not None and face_target[3]:
                tx = clamp(face_target[0], -1.15, 1.15)
                ty = clamp(face_target[1], -1.05, 1.05)
                face_proximity = clamp((face_target[2] - 0.25) * 0.25, 0.0, 0.08)
            else:
                tx = 0.0
                ty = 0.0
        elif ghost_active:
            if use_global and win_center is not None:
                gx_n = (self.ghost_pos[0] - win_center[0]) / (WINDOW_W * 0.65)
                gy_n = (self.ghost_pos[1] - win_center[1]) / (WINDOW_H * 0.65)
            else:
                gx_n = (self.ghost_pos[0] - WINDOW_W * 0.5) / (WINDOW_W * 0.5)
                gy_n = (self.ghost_pos[1] - WINDOW_H * 0.5) / (WINDOW_H * 0.5)
            tx = clamp(gx_n, -1.6, 1.6)
            ty = clamp(gy_n, -1.6, 1.6)
        elif idle_for > 3.2 and self.glitch_timer <= 0.0:
            if now >= self.next_idle_shift_at:
                self.idle_target = (
                    random.uniform(-0.85, 0.85),
                    random.uniform(-0.55, 0.55),
                )
                self.next_idle_shift_at = now + random.uniform(1.4, 3.8)
            tx, ty = self.idle_target
        else:
            tx, ty = target_norm

        max_yaw = 0.62
        max_pitch = 0.46
        desired_yaw = clamp(tx * 0.56, -max_yaw, max_yaw)
        desired_pitch = clamp(ty * 0.42, -max_pitch, max_pitch)

        # Microsaccades (pinned relentlessly onto user's eyes during rage face lock)
        if now >= self.next_saccade_at:
            if in_rage:
                rp = self.rage_elapsed / max(self.rage_duration, 0.01)
                amp = 0.005 + rp * 0.010
            elif ghost_active:
                amp = 0.015 + self.glitch_intensity * 0.032
            else:
                amp = 0.012 + self.stress * 0.032
            self.saccade_x = random.uniform(-amp, amp)
            self.saccade_y = random.uniform(-amp * 0.7, amp * 0.7)
            interval = 0.06 if in_rage else lerp(0.75, 0.14, clamp(self.stress + self.glitch_intensity, 0.0, 1.0))
            self.next_saccade_at = now + random.uniform(interval * 0.45, interval * 1.35)

        desired_yaw += self.saccade_x
        desired_pitch += self.saccade_y

        # Dead-straight unblinking lock in rage; tight lock on ghost in glitch
        if in_rage:
            stiffness = 185.0
            damping = 18.0
        elif ghost_active:
            stiffness = 145.0
            damping = 17.5
        else:
            stiffness = 120.0
            damping = 16.0
        self.yaw_vel += (desired_yaw - self.yaw) * stiffness * dt - self.yaw_vel * damping * dt
        self.pitch_vel += (desired_pitch - self.pitch) * stiffness * dt - self.pitch_vel * damping * dt
        self.yaw = clamp(self.yaw + self.yaw_vel * dt, -0.78, 0.78)
        self.pitch = clamp(self.pitch + self.pitch_vel * dt, -0.58, 0.58)

        # Pupil dilation (expands to maximum abyss during rage + closer face!)
        breathing = math.sin(now * 1.9) * 0.012 + math.sin(now * 0.63) * 0.008
        self.target_pupil = (
            0.215
            + breathing
            + self.stress * 0.095
            + self.glitch_intensity * 0.135
            + (0.075 + face_proximity if in_rage else 0.0)
            + (0.045 if self.startle_timer > 0.0 else 0.0)
        )
        self.target_pupil = clamp(self.target_pupil, 0.16, 0.48 if in_rage else 0.44)
        pupil_rate = 10.0 if self.target_pupil > self.pupil_radius else 4.2
        self.pupil_radius = lerp(self.pupil_radius, self.target_pupil, clamp(pupil_rate * dt, 0.0, 1.0))

        # Autonomous irregular blinking (completely suppressed during rage mode!)
        if not in_rage and self.blink_phase == "open" and now >= self.next_blink_at:
            is_calm = self.stress < 0.25 and self.glitch_timer <= 0.0
            self.trigger_blink(double_chance=0.08 if is_calm else 0.22, slow=is_calm)
            base_wait = lerp(11.0, 3.2, self.stress * 0.8)
            self.next_blink_at = now + random.uniform(base_wait * 0.72, base_wait * 1.38)

        if self.blink_phase == "closing":
            self.blink += self.blink_speed * dt
            if self.blink >= 1.0:
                self.blink = 1.0
                self.blink_phase = "opening"
        elif self.blink_phase == "opening":
            self.blink -= self.blink_speed * 0.68 * dt
            if self.blink <= 0.0:
                self.blink = 0.0
                self.blink_phase = "open"
                if self.double_blink_queued:
                    self.double_blink_queued = False
                    self.next_blink_at = now + random.uniform(0.08, 0.16)


# ---------------------------------------------------------------------------
# High-Detail 3D ASCII Anatomical Eye + Chiaroscuro CRT Renderer
# ---------------------------------------------------------------------------

def _lid_curves(ux: float, lid_open: float) -> tuple[float, float, float, bool]:
    """Asymmetric human palpebral fissure with inner tear duct (left) and
    outer almond taper (right). Returns (upper_y, lower_y, t, inside_x)."""
    x_left = -0.82
    x_right = 0.78
    if ux < x_left or ux > x_right:
        t = 0.0 if ux < x_left else 1.0
        seam = 0.052 * (1.0 - t) - 0.018 * t
        return (seam, seam, t, False)

    t = (ux - x_left) / (x_right - x_left)
    # Slight anatomical tilt: inner corner lower, outer corner higher
    base_y = 0.052 * (1.0 - t) - 0.018 * t

    # Upper arch peaks slightly nasal (t ~ 0.43), drops steeper into inner duct
    u_arch = (math.sin(math.pi * (t ** 0.80))) ** 0.82
    # Lower arch dips slightly temporal (t ~ 0.56)
    l_arch = (math.sin(math.pi * (t ** 1.08))) ** 0.86

    open_top = 0.37 * u_arch
    open_bot = 0.30 * l_arch

    # Real blink: upper lid drops ~82% of the travel, lower rises ~18%
    seam_y = base_y + 0.05 * math.sin(math.pi * t)
    upper_open = base_y - open_top
    lower_open = base_y + open_bot

    upper_y = lerp(seam_y, upper_open, lid_open)
    lower_y = lerp(seam_y, lower_open, lid_open)
    return (upper_y, lower_y, t, True)


class CrimsonEyeRenderer:
    VEIN_W = 220
    VEIN_H = 110
    VEIN_ANG_MIN = 0.44
    VEIN_ANG_MAX = 2.18
    IRIS_W = 256
    IRIS_H = 96

    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height

        # Crisp narrow monospace font to achieve dense ~148x62 ASCII detail
        font_path = pygame.font.match_font("dejavusansmono", bold=True)
        if font_path:
            self.font = pygame.font.Font(font_path, 10)
        else:
            self.font = pygame.font.SysFont("monospace", 10, bold=True)

        self.cell_w = 6
        self.cell_h = 10

        self.grid_w = COLS * self.cell_w
        self.grid_h = ROWS * self.cell_h
        self.origin_x = (width - self.grid_w) // 2
        self.origin_y = (height - self.grid_h) // 2

        # World coordinate scale (1.0 horizontal == 1.0 vertical in pixels)
        self.scale = 2.08 / ROWS
        # Ball radius: wider when tucked behind eyelids, clean full sphere when exposed
        self.r_ball = 0.86 if SHOW_EYELIDS else 0.78
        self.inv_r_ball = 1.0 / self.r_ball
        self.aspect = self.cell_w / self.cell_h

        # Glyph cache: (char, quantized_rgb) -> Surface
        self._glyph_cache: dict[tuple[str, tuple[int, int, int]], pygame.Surface] = {}
        # Static skin/eyelid blit cache indexed by quantized lid_open (0..32)
        self._skin_cache: dict[int, list[tuple[pygame.Surface, tuple[int, int]]]] = {}

        # Precompute upper-left chiaroscuro key light vector
        lx, ly, lz = -0.34, -0.38, 0.86
        l_len = math.sqrt(lx * lx + ly * ly + lz * lz)
        self.light = (lx / l_len, ly / l_len, lz / l_len)

        # Build procedural anatomy textures once at startup
        self.vein_str, self.vein_reach = self._build_vein_map()
        self.iris_lum, self.iris_ember, self.pupil_wobble = self._build_iris_map()
        self.upper_lashes, self.lower_lashes = self._build_lashes()

        # Precompute grid cell geometry & surrounding orbital socket shading
        self._precompute_grid()

        # Pre-render CRT scanlines, vignette & ambient glow
        self.crt_overlay = self._build_crt_overlay()
        self.glow_base = self._build_glow_surface()

        # Offscreen frame buffer for glitch tearing
        self.frame_surf = pygame.Surface((width, height))

    def _build_vein_map(self) -> tuple[bytearray, bytearray]:
        """Generates crisp, distinct, evenly spaced branching blood vessels
        anchored around the full 3D circumference of the eyeball (starting
        behind the visible horizon so turning the eye rolls them in 3D)."""
        w, h = self.VEIN_W, self.VEIN_H
        strength = bytearray(w * h)
        reach = bytearray(w * h)
        rng = random.Random(2026)

        def paint_dot(u_f: float, v_f: float, rad: float, val: float) -> None:
            if v_f < 0.0 or v_f >= 1.0:
                return
            r_px = max(1, int(math.ceil(rad)))
            cu = u_f % w
            cv = v_f * (h - 1)
            # Compensate horizontal u-width for spherical circumference so veins
            # keep uniform crisp thickness from equator toward the iris!
            ang_here = self.VEIN_ANG_MIN + v_f * (self.VEIN_ANG_MAX - self.VEIN_ANG_MIN)
            u_scale = 1.0 / max(math.sin(ang_here), 0.38)
            ru = max(1, int(math.ceil(rad * u_scale)))
            for dv in range(-r_px, r_px + 1):
                iy = int(cv) + dv
                if iy < 0 or iy >= h:
                    continue
                dy = iy - cv
                for du in range(-ru, ru + 1):
                    ix = (int(cu) + du) % w
                    dx = du / u_scale
                    d2 = dx * dx + dy * dy
                    if d2 > rad * rad:
                        continue
                    fall = 1.0 - math.sqrt(d2) / max(rad, 0.001)
                    bval = int(clamp(val * (0.40 + 0.60 * fall), 0.0, 1.0) * 255)
                    idx = iy * w + ix
                    if bval > strength[idx]:
                        strength[idx] = bval
                    # reach: 0 at back equator (v=1) -> 255 touching iris (v=0)
                    r_val = int(clamp(1.0 - iy / (h - 1), 0.0, 1.0) * 255)
                    if r_val > reach[idx]:
                        reach[idx] = r_val

        def grow_branch(
            u: float,
            v: float,
            angle_drift: float,
            thickness: float,
            intensity: float,
            depth: int,
            min_v: float,
        ) -> None:
            cur_u = u
            cur_v = v
            drift = angle_drift
            splits = 0
            max_splits = 2 if depth == 0 else 1
            step = 0
            while cur_v > min_v and step < 190:
                t = clamp((v - cur_v) / max(v - min_v, 0.01), 0.0, 1.0)
                rad = max(0.85, thickness * (1.0 - t * 0.46))
                inten = intensity * (1.0 - t * 0.14)
                paint_dot(cur_u, cur_v, rad, inten)

                # Smooth serpentine meander
                drift = drift * 0.88 + rng.uniform(-0.22, 0.22)
                cur_u = (cur_u + drift * 1.15) % w
                cur_v -= 0.0085 + rng.uniform(0.0, 0.0022)
                step += 1

                # Controlled clean Y-branch forks (no tangled clumps!)
                if depth < 2 and splits < max_splits and step > 14 and cur_v > min_v + 0.08:
                    chance = 0.036 if depth == 0 else 0.028
                    if rng.random() < chance:
                        splits += 1
                        side = -1.0 if rng.random() < 0.5 else 1.0
                        grow_branch(
                            cur_u,
                            cur_v,
                            drift + side * rng.uniform(0.55, 1.05),
                            max(0.85, rad * 0.78),
                            inten * rng.uniform(0.84, 0.96),
                            depth + 1,
                            max(0.02, min_v + rng.uniform(0.0, 0.15)),
                        )

        # 12 distinct primary vessels evenly spaced around the ENTIRE 360° eyeball
        n_trunks = 12
        for i in range(n_trunks):
            base_u = ((i + rng.uniform(-0.18, 0.18)) / n_trunks) * w
            if i % 3 == 0:
                min_v = rng.uniform(0.03, 0.10)
                thick = rng.uniform(1.85, 2.25)
            elif i % 3 == 1:
                min_v = rng.uniform(0.12, 0.22)
                thick = rng.uniform(1.55, 1.95)
            else:
                min_v = rng.uniform(0.24, 0.36)
                thick = rng.uniform(1.35, 1.75)

            grow_branch(
                base_u,
                rng.uniform(0.92, 0.99),
                rng.uniform(-0.18, 0.18),
                thick,
                rng.uniform(0.92, 1.0),
                0,
                min_v,
            )

        # Secondary peripheral twigs winding into view from the dark rolling rim
        for i in range(8):
            base_u = ((i + 0.5 + rng.uniform(-0.18, 0.18)) / 8.0) * w
            grow_branch(
                base_u,
                rng.uniform(0.86, 0.98),
                rng.uniform(-0.28, 0.28),
                rng.uniform(1.15, 1.48),
                rng.uniform(0.75, 0.95),
                1,
                rng.uniform(0.32, 0.52),
            )

        return strength, reach

    def _build_iris_map(self) -> tuple[bytearray, bytearray, list[float]]:
        """Generates intricate fibrous iris texture with ragged pupil edge,
        bright collarette ring, radial stroma strands, dark crypts, and
        concentric contraction furrows."""
        w, h = self.IRIS_W, self.IRIS_H
        lum_buf = bytearray(w * h)
        ember_buf = bytearray(w * h)
        rng = random.Random(4242)

        # Ragged organic pupil border wobble (radians)
        pupil_wobble: list[float] = []
        for i in range(w):
            a = (i / w) * math.tau
            wob = (
                0.006 * math.sin(a * 7.0 + 0.4)
                + 0.004 * math.sin(a * 17.0 - 1.2)
                + 0.0025 * math.sin(a * 31.0 + 2.1)
            )
            pupil_wobble.append(wob)

        # Random strand amplitudes & phases for crisp fibrous variation
        strand_phase = [rng.uniform(0.0, math.tau) for _ in range(48)]
        strand_amp = [rng.uniform(0.4, 1.0) for _ in range(48)]

        # Deep recessed radial crypts (sharp dark cavities inside luminous iris)
        crypts: list[tuple[float, float, float, float, float]] = []
        for _ in range(18):
            crypts.append((
                rng.uniform(0.0, math.tau),  # angle
                rng.uniform(0.30, 0.72),     # radial center
                rng.uniform(0.042, 0.095),   # angular width (sharper!)
                rng.uniform(0.08, 0.20),     # radial length
                rng.uniform(0.45, 0.78),     # depth
            ))

        for iy in range(h):
            frac = iy / (h - 1)
            for ix in range(w):
                a = (ix / w) * math.tau

                # Jagged collarette border separating pupillary zone from ciliary zone
                coll_r = (
                    0.26
                    + 0.045 * math.sin(a * 9.0 + 0.8)
                    + 0.025 * math.sin(a * 19.0 - 0.5)
                    + 0.015 * math.cos(a * 33.0)
                )
                d_coll = abs(frac - coll_r)
                coll_ridge = math.exp(-(d_coll * d_coll) / (2.0 * 0.062 * 0.062))

                # Multi-frequency radial stroma fibers with organic twist
                twist = 0.09 * math.sin(frac * 5.2 + a * 3.0)
                a_tw = a + twist
                fibers = (
                    0.62
                    + 0.22 * math.sin(a_tw * 29.0 + strand_phase[ix % 48] * 0.45)
                    + 0.17 * math.sin(a_tw * 53.0 - frac * 2.8)
                    + 0.12 * math.sin(a_tw * 83.0 + math.sin(a * 7.0) * 1.6)
                )
                # Fine spoke emphasis
                spoke_idx = int(((a_tw % math.tau) / math.tau) * 48.0) % 48
                fibers *= 0.80 + 0.30 * strand_amp[spoke_idx]

                # Concentric contraction furrows in outer iris
                furrow = 0.0
                if frac > 0.52:
                    f_wave = math.sin(frac * 28.0 + math.sin(a * 5.0) * 1.3)
                    if f_wave < -0.58:
                        furrow = (-0.58 - f_wave) * 0.62

                # Darken deep crypt cavities
                crypt_dark = 0.0
                for ca, cf, cw, ch_l, depth in crypts:
                    da = abs((a - ca + math.pi) % math.tau - math.pi)
                    if da < cw * 1.65:
                        df = abs(frac - cf)
                        if df < ch_l * 1.65:
                            q = (da / cw) ** 2 + (df / ch_l) ** 2
                            if q < 1.65:
                                crypt_dark = max(crypt_dark, math.exp(-q * 1.8) * depth)

                # Pupillary ruff (dark jagged rim) & heavy dark limbal frame
                ruff = clamp((0.055 - frac) / 0.055, 0.0, 1.0) * 0.58
                limbus = clamp((frac - 0.82) / 0.18, 0.0, 1.0) ** 1.25

                lum = (
                    fibers * 0.84
                    + coll_ridge * 0.48
                    - furrow
                    - crypt_dark * 0.72
                )
                lum *= 1.0 - ruff
                lum *= 1.0 - limbus * 0.90
                lum = clamp(lum, 0.0, 1.0)

                ember = clamp(
                    coll_ridge * 0.92 + max(0.0, fibers - 0.72) * 0.82 - crypt_dark * 0.6 - limbus * 0.95,
                    0.0,
                    1.0,
                )

                idx = iy * w + ix
                lum_buf[idx] = int(lum * 255)
                ember_buf[idx] = int(ember * 255)

        return lum_buf, ember_buf, pupil_wobble

    def _build_lashes(
        self,
    ) -> tuple[
        list[tuple[float, float, float, float, float]],
        list[tuple[float, float, float, float, float]],
    ]:
        """Generates natural curved upper and lower eyelash splines.
        Each lash: (anchor_ux, length, base_dx, curl_dx, thickness)."""
        rng = random.Random(909)
        upper = []
        n_up = 20
        for i in range(n_up):
            t = 0.09 + (i / (n_up - 1)) * 0.84
            ux = lerp(-0.84, 0.80, t)
            # Longer and sweeping outward toward the outer (right) corner
            outer_bias = clamp((t - 0.15) / 0.85, 0.0, 1.0)
            length = (0.14 + outer_bias * 0.21) * rng.uniform(0.82, 1.18)
            base_dx = lerp(-0.22, 0.48, t) + rng.uniform(-0.08, 0.08)
            curl_dx = lerp(-0.18, 0.36, t)
            upper.append((ux, length, base_dx, curl_dx, rng.uniform(0.015, 0.028)))

        lower = []
        n_lo = 13
        for i in range(n_lo):
            t = 0.14 + (i / (n_lo - 1)) * 0.76
            ux = lerp(-0.84, 0.80, t)
            outer_bias = clamp((t - 0.10) / 0.90, 0.0, 1.0)
            length = (0.075 + outer_bias * 0.095) * rng.uniform(0.75, 1.15)
            base_dx = lerp(-0.14, 0.30, t) + rng.uniform(-0.08, 0.08)
            curl_dx = lerp(-0.10, 0.22, t)
            lower.append((ux, length, base_dx, curl_dx, rng.uniform(0.012, 0.020)))

        return upper, lower

    def _precompute_grid(self) -> None:
        """Precomputes per-cell coordinates, sphere normals, and chiaroscuro
        lighting for blazing-fast rendering without NumPy."""
        self.grid_cells: list[
            tuple[int, int, int, int, float, float, float, float, float, float, float, float, float, float]
        ] = []
        lx, ly, lz = self.light
        hx, hy, hz = lx, ly, lz + 1.0
        h_len = math.sqrt(hx * hx + hy * hy + hz * hz)
        hx, hy, hz = hx / h_len, hy / h_len, hz / h_len

        r2_max = self.r_ball * self.r_ball
        scale = self.scale
        cw = self.cell_w
        ch_h = self.cell_h
        ox = self.origin_x
        oy = self.origin_y

        for row in range(ROWS):
            uy = (row + 0.5 - ROWS * 0.5) * scale
            py = oy + row * ch_h
            for col in range(COLS):
                ux = (col + 0.5 - COLS * 0.5) * scale * self.aspect
                px = ox + col * cw

                # Quick socket bounding ellipse (skip pure-black corners forever)
                sock_d = math.sqrt((ux / 1.32) ** 2 + (uy / 0.96) ** 2)
                if sock_d > 1.05:
                    continue

                # Eyeball sphere normal if inside projected ball disk
                r2 = ux * ux + uy * uy
                if r2 < r2_max:
                    nx = ux * self.inv_r_ball
                    ny = uy * self.inv_r_ball
                    nz = math.sqrt(max(0.0, 1.0 - nx * nx - ny * ny))
                    diff = clamp(nx * lx + ny * ly + nz * lz, 0.0, 1.0)
                    spec = clamp(nx * hx + ny * hy + nz * hz, 0.0, 1.0)
                    spec_halo = (spec ** 38) * 0.36
                    spec_core = (spec ** 210) * 0.88
                    glint = clamp(spec_halo + spec_core, 0.0, 1.0)
                    spec2 = (clamp(nx * 0.28 + ny * 0.26 + nz * 0.92, 0.0, 1.0) ** 155) * 0.26
                else:
                    nx = ny = nz = diff = glint = spec2 = 0.0

                # Static skin fold directional illumination (upper-left key light)
                skin_light = clamp(0.68 - ux * 0.30 - uy * 0.34, 0.18, 1.0)
                # Strong chiaroscuro falloff into pitch-black room darkness
                socket_fall = clamp((1.03 - sock_d) / 0.58, 0.0, 1.0) ** 1.45

                self.grid_cells.append((
                    col, row, px, py, ux, uy,
                    nx, ny, nz, diff, glint, spec2,
                    skin_light, socket_fall,
                ))

        # Index map for fast eyelash overlay lookup
        self.cell_pos_px = [
            (ox + col * cw, oy + row * ch_h) for col in range(COLS) for row in range(ROWS)
        ]

    def _build_crt_overlay(self) -> pygame.Surface:
        surf = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
        for y in range(0, self.height, 3):
            pygame.draw.line(surf, (0, 0, 0, 32), (0, y), (self.width, y), 1)
        cx, cy = self.width * 0.5, self.height * 0.5
        max_r = math.hypot(cx, cy)
        for step in range(28):
            frac = step / 27.0
            if frac < 0.58:
                continue
            alpha = int(((frac - 0.58) / 0.42) ** 1.85 * 145)
            pygame.draw.circle(
                surf,
                (0, 0, 0, alpha),
                (int(cx), int(cy)),
                int(max_r * frac),
                width=max(2, int(max_r / 20)),
            )
        pygame.draw.rect(surf, (0, 0, 0, 110), (0, 0, self.width, self.height), 5)
        return surf

    def _build_glow_surface(self) -> pygame.Surface:
        surf = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
        cx, cy = self.width // 2, self.height // 2
        for r in range(310, 20, -14):
            t = 1.0 - r / 310.0
            alpha = int((t ** 2.1) * 11)
            pygame.draw.circle(surf, (195, 16, 26, alpha), (cx, cy), r)
        return surf

    def _get_glyph(self, ch: str, color: tuple[int, int, int]) -> pygame.Surface:
        # Quantize to steps of 8 for very high cache hit rate
        qcolor = (color[0] & 0xF8, color[1] & 0xF8, color[2] & 0xF8)
        key = (ch, qcolor)
        surf = self._glyph_cache.get(key)
        if surf is None:
            surf = self.font.render(ch, True, qcolor)
            self._glyph_cache[key] = surf
        return surf

    def _rasterize_lashes(
        self,
        blits: list[tuple[pygame.Surface, tuple[int, int]]],
        lid_open: float,
        g_int: float,
    ) -> None:
        """Draws curved dark eyelashes attached to the live blinking lid curves."""
        ox = self.origin_x
        oy = self.origin_y
        cw = self.cell_w
        ch_h = self.cell_h
        scale = self.scale
        inv_scale = 1.0 / scale
        inv_scale_x = 1.0 / (scale * self.aspect)
        half_c = COLS * 0.5
        half_r = ROWS * 0.5
        lash_col = lerp_color(COLOR_LASH, COLOR_BRIGHT_CRIMSON, g_int * 0.25)

        def draw_set(lashes, is_upper: bool) -> None:
            direction = -1.0 if is_upper else 1.0
            # When fully blinked shut, upper lashes sweep downward
            blink_flip = lerp(1.0, -0.58, 1.0 - lid_open) if is_upper else 1.0
            for anchor_ux, length, base_dx, curl_dx, _thick in lashes:
                u_y, l_y, _t, _inside = _lid_curves(anchor_ux, lid_open)
                root_y = u_y if is_upper else l_y
                steps = 11 if is_upper else 7
                prev_col = -1
                prev_row = -1
                for s in range(steps):
                    f = s / max(1, steps - 1)
                    # Quadratic-like curl upward & outward (or downward when blinking)
                    lx_u = anchor_ux + (base_dx * f + curl_dx * f * f * 0.55) * length
                    ly_u = root_y + direction * blink_flip * length * (f * 0.88 - f * f * 0.22)
                    col = int(lx_u * inv_scale_x + half_c)
                    row = int(ly_u * inv_scale + half_r)
                    if 0 <= col < COLS and 0 <= row < ROWS and (col != prev_col or row != prev_row):
                        prev_col = col
                        prev_row = row
                        dx_step = base_dx + curl_dx * f
                        if f > 0.78:
                            ch = "." if is_upper else ","
                        elif abs(dx_step) < 0.16:
                            ch = "|"
                        elif (dx_step > 0) == (direction * blink_flip < 0):
                            ch = "/"
                        else:
                            ch = "\\"
                        # Keep lash hair crisp dark against pale sclera / lit lid fold
                        surf = self._get_glyph(ch, lash_col)
                        blits.append((surf, (ox + col * cw, oy + row * ch_h)))

        draw_set(self.upper_lashes, is_upper=True)
        draw_set(self.lower_lashes, is_upper=False)

    def _build_skin_layer(self, lid_key: int) -> list[tuple[pygame.Surface, tuple[int, int]]]:
        """Pre-renders all eyelids, folds, creases, brow ridge, crow's feet,
        and curved dark lashes for a given quantized lid opening (0..32)."""
        cached = self._skin_cache.get(lid_key)
        if cached is not None:
            return cached

        lid_open = lid_key / 32.0
        blits: list[tuple[pygame.Surface, tuple[int, int]]] = []
        pi = math.pi
        ramp_skin = RAMP_SKIN
        len_skin = len(ramp_skin) - 1
        get_glyph = self._get_glyph
        scale = self.scale
        aspect = self.aspect
        half_c = COLS * 0.5
        x_left = -0.82
        x_right = 0.78

        # Precompute continuous extended lid curves across full width (zero vertical seams!)
        lid_x: list[tuple[float, float, float, bool]] = [
            _lid_curves((col + 0.5 - half_c) * scale * aspect, lid_open)
            for col in range(COLS)
        ]

        for (
            col, _row, px, py, ux, uy,
            _nx, _ny, nz, _diff, _glint, _spec2,
            skin_light, socket_fall,
        ) in self.grid_cells:
            upper_y, lower_y, t_x, inside_x = lid_x[col]
            d_top = uy - upper_y
            d_bot = lower_y - uy
            if inside_x and d_top >= 0.0 and d_bot >= 0.0 and nz > 0.0:
                continue
            if socket_fall < 0.05:
                continue

            # Horizontal taper smoothly fades rim & creases past inner/outer corners
            if ux < x_left:
                dx_out = x_left - ux
                corner_fade = math.exp(-(dx_out * dx_out) / 0.055)
            elif ux > x_right:
                dx_out = ux - x_right
                corner_fade = math.exp(-(dx_out * dx_out) / 0.065)
            else:
                corner_fade = 1.0

            base_y_c = 0.052 * (1.0 - t_x) - 0.018 * t_x
            is_upper_side = (uy < upper_y) if inside_x else (uy < base_y_c)

            if is_upper_side:
                dist = (upper_y - uy) if inside_x else (base_y_c - uy)
                if inside_x and dist < 0.034:
                    rim_l = (0.48 + skin_light * 0.48) * (0.65 + 0.35 * socket_fall)
                    char = "=" if dist < 0.018 else "-"
                    color = lerp_color(COLOR_SKIN_DARK, COLOR_LID_RIM, rim_l * 0.88)
                    blits.append((get_glyph(char, color), (px, py)))
                    continue

                crease_pos = 0.165 + 0.052 * math.sin(pi * t_x)
                crease = math.exp(-((dist - crease_pos) ** 2) / 0.0014) * corner_fade
                bulge = math.exp(-((dist - 0.095) ** 2) / 0.0085) * corner_fade
                brow_ridge = math.exp(-((dist - (crease_pos + 0.17)) ** 2) / 0.020) * 0.65
                wrinkle = 0.06 * math.sin(dist * 68.0 + ux * 4.0) * corner_fade
                lum = (0.30 + bulge * 0.56 + brow_ridge * 0.48 + wrinkle) * skin_light * socket_fall
                lum -= crease * 0.46 * socket_fall
            else:
                dist = (uy - lower_y) if inside_x else (uy - base_y_c)
                if inside_x and dist < 0.032:
                    wm_l = (0.52 + skin_light * 0.48) * (0.48 + 0.52 * math.sin(pi * t_x))
                    char = "-" if dist < 0.016 else "="
                    color = lerp_color(COLOR_LID_RIM, COLOR_SPECULAR, clamp(wm_l * 0.58, 0.0, 1.0))
                    blits.append((get_glyph(char, color), (px, py)))
                    continue

                bag1 = math.exp(-((dist - 0.105) ** 2) / 0.0028) * corner_fade
                bag2 = math.exp(-((dist - 0.245) ** 2) / 0.0046) * (0.4 + 0.6 * corner_fade)
                bulge_l = math.exp(-((dist - 0.068) ** 2) / 0.0060) * 0.54 * corner_fade
                wrinkle_l = 0.05 * math.sin(dist * 62.0 - ux * 3.5) * corner_fade
                lum = (0.26 + bulge_l + wrinkle_l) * skin_light * socket_fall
                lum -= (bag1 * 0.28 + bag2 * 0.34) * socket_fall
                crease = max(bag1, bag2)

            # Subtle radiating crow's feet creases beyond outer (right) corner
            if ux > x_right:
                dx_c = ux - x_right
                if dx_c < 0.42:
                    ang_c = math.atan2(uy - base_y_c, dx_c)
                    if abs(ang_c) < 0.85:
                        w_c = math.sin(ang_c * 9.0)
                        if w_c > 0.65:
                            lum -= ((w_c - 0.65) / 0.35) * (1.0 - dx_c / 0.42) * 0.32 * socket_fall

            if ux < x_left:
                lum *= 0.86

            lum = clamp(lum, 0.0, 1.0)
            if lum < 0.045:
                continue

            char = ramp_skin[min(len_skin, int(lum * len_skin))]
            if crease > 0.56 and lum > 0.08:
                char = "_" if is_upper_side else "-"
            color = lerp_color(COLOR_SKIN_DARK, COLOR_SKIN_MID, clamp(lum * 1.48, 0.0, 1.0))
            if lum > 0.38:
                color = lerp_color(color, COLOR_SKIN_LIT, clamp((lum - 0.38) * 1.65, 0.0, 1.0))
            blits.append((get_glyph(char, color), (px, py)))

        # Overlay curved dark eyelashes attached to the live lid curve
        self._rasterize_lashes(blits, lid_open, 0.0)
        self._skin_cache[lid_key] = blits
        return blits

    def render(
        self,
        screen: pygame.Surface,
        brain: EyeBrain,
        now: float,
        cursor_in_window: bool,
        win_cursor: tuple[float, float],
        draw_local_ghost: bool = True,
    ) -> None:
        buf = self.frame_surf
        buf.fill(BG_COLOR)

        g_int = brain.glitch_intensity
        stress = brain.stress

        # Ambient pulsing crimson glow behind the eye (stronger during stress/glitch)
        glow_alpha = int(125 + math.sin(now * 1.8) * 20 + stress * 75 + g_int * 105)
        self.glow_base.set_alpha(int(60 if glow_alpha < 60 else 255 if glow_alpha > 255 else glow_alpha))
        buf.blit(self.glow_base, (0, 0))

        # Double-beat organic heartbeat pulse driving blood-vessel engorgement
        hb_phase = (now * (1.05 + stress * 1.15 + g_int * 1.65)) % 1.0
        heartbeat = (
            math.exp(-((hb_phase - 0.12) ** 2) / 0.0028)
            + 0.55 * math.exp(-((hb_phase - 0.30) ** 2) / 0.0038)
        )
        # How far blood vessels creep toward the iris (calm = outer halo, stress = creeping in!)
        vein_creep = 0.64 + stress * 0.38 + g_int * 0.24 + heartbeat * 0.05
        if vein_creep > 1.08:
            vein_creep = 1.08
        vein_intensity = 0.96 + stress * 0.55 + g_int * 0.45 + heartbeat * (0.14 + stress * 0.24)
        if vein_intensity > 1.70:
            vein_intensity = 1.70

        # Precompute eye rotation trig
        cy = math.cos(brain.yaw)
        sy = math.sin(brain.yaw)
        cp = math.cos(brain.pitch)
        sp = math.sin(brain.pitch)

        # Scaled angular radii for r_ball
        rad_scale = 0.78 if SHOW_EYELIDS else 0.88
        pupil_r = brain.pupil_radius * rad_scale
        iris_r = pupil_r + (0.255 if SHOW_EYELIDS else 0.285)
        inv_iris_span = 1.0 / max(iris_r - pupil_r, 0.001)

        # Eyelid opening (1.0 = open, 0.0 = shut)
        lid_open = max(0.0, 1.0 - brain.blink)
        lid_key = int(round(lid_open * 32.0))
        lid_open_q = lid_key / 32.0
        blinking_bare = (not SHOW_EYELIDS) and (brain.blink > 0.02)

        # Pre-cache locals for blazing-fast eyeball loop
        vein_str = self.vein_str
        vein_reach = self.vein_reach
        vw = self.VEIN_W
        vh_m1 = self.VEIN_H - 1
        v_ang_min = self.VEIN_ANG_MIN
        inv_v_ang_span = 1.0 / (self.VEIN_ANG_MAX - self.VEIN_ANG_MIN)
        iris_lum = self.iris_lum
        iris_ember = self.iris_ember
        iw = self.IRIS_W
        ih_m1 = self.IRIS_H - 1
        p_wobble = self.pupil_wobble
        pi = math.pi
        inv_tau = 1.0 / math.tau
        ramp_sclera = RAMP_SCLERA
        len_sclera = len(ramp_sclera) - 1
        ramp_iris = RAMP_IRIS_ORDERED
        len_iris = len(ramp_iris) - 1
        ramp_glitch = RAMP_GLITCH
        get_glyph = self._get_glyph
        scale = self.scale
        aspect = self.aspect
        half_c = COLS * 0.5
        acos = math.acos
        atan2 = math.atan2
        sin = math.sin
        rand = random.random
        choice = random.choice

        # Color tuple locals for fast inline lerp
        s_sh = COLOR_SCLERA_SHADOW
        s_md = COLOR_SCLERA_MID
        s_lt = COLOR_SCLERA_LIT
        v_dk = COLOR_VEIN_DARK
        v_br = COLOR_VEIN_BRIGHT
        v_gl = COLOR_VEIN_GLOW
        i_cr = COLOR_IRIS_CRYPT
        i_md = COLOR_IRIS_MID
        i_br = COLOR_IRIS_BRIGHT
        i_em = COLOR_IRIS_EMBER
        c_pu = COLOR_PUPIL
        c_sp = COLOR_SPECULAR
        c_hp = COLOR_HOT_PINK
        c_cd = COLOR_CARUNCLE_DARK
        c_cl = COLOR_CARUNCLE_LIT

        # Plain list lookup (much faster than dict) for live lid curve per column
        if SHOW_EYELIDS:
            lid_x = [
                _lid_curves((col + 0.5 - half_c) * scale * aspect, lid_open_q)
                for col in range(COLS)
            ]
            # Start with cached eyelids, folds, brow highlight, crow's feet & lashes
            blits = list(self._build_skin_layer(lid_key))
        else:
            lid_x = []
            blits = []

        r_ball_f = self.r_ball
        inv_r_ball_f = self.inv_r_ball
        bare_lid_half = r_ball_f * lid_open

        # Dynamic eyeball + branching pulsing blood vessels + iris
        v_pulse_t = 0.50 + stress * 0.45 + heartbeat * 0.30
        if v_pulse_t > 1.0:
            v_pulse_t = 1.0
        v_col_r = int(v_dk[0] + (v_br[0] - v_dk[0]) * v_pulse_t)
        v_col_g = int(v_dk[1] + (v_br[1] - v_dk[1]) * v_pulse_t)
        v_col_b = int(v_dk[2] + (v_br[2] - v_dk[2]) * v_pulse_t)
        if g_int > 0.12 or heartbeat > 0.65:
            gt = (g_int * 0.50 + heartbeat * 0.28) * stress
            if gt > 1.0:
                gt = 1.0
            v_col_r = int(v_col_r + (v_gl[0] - v_col_r) * gt)
            v_col_g = int(v_col_g + (v_gl[1] - v_col_g) * gt)
            v_col_b = int(v_col_b + (v_gl[2] - v_col_b) * gt)

        v_chars = ":;~+=*x"
        len_vchars = len(v_chars) - 1
        g_ramp = " .:-=+*"

        for (
            col, _row, px, py, ux, uy,
            nx, ny, nz, diff, glint, spec2,
            _skin_light, _socket_fall,
        ) in self.grid_cells:
            if nz <= 0.0:
                continue

            if SHOW_EYELIDS:
                upper_y, lower_y, t_x, inside_x = lid_x[col]
                if not inside_x:
                    continue
                d_top = uy - upper_y
                if d_top < 0.0:
                    continue
                d_bot = lower_y - uy
                if d_bot < 0.0:
                    continue

                # Cast shadow from overhanging upper lid & corners
                ao_top = d_top * 9.09 if d_top < 0.11 else 1.0
                ao_top = 0.38 + 0.62 * (ao_top ** 0.65)
                ao_bot = 0.76 + 0.24 * (d_bot * 16.67 if d_bot < 0.06 else 1.0)
                corner_t = t_x if t_x < 1.0 - t_x else 1.0 - t_x
                ao_corner = 0.50 + 0.50 * (corner_t * 9.09 if corner_t < 0.11 else 1.0)
                eye_ao = ao_top * ao_bot * ao_corner

                # Subtle wet lower tear meniscus ribbon glint
                meniscus = 0.0
                if d_bot < 0.030 and lid_open_q > 0.25:
                    meniscus = (1.0 - d_bot * 33.33) * 0.36 * (0.4 + 0.6 * sin(pi * t_x))

                in_caruncle = t_x < 0.095 and abs(uy - (upper_y + lower_y) * 0.5) < 0.095
            else:
                # Full exposed 3D eyeball: strong chiaroscuro rim darkening around the sphere
                edge_ao = nz ** 0.68
                if blinking_bare:
                    # Simple clean shutter blink on the bare sphere (no surrounding eyelid skin)
                    x_n = ux * inv_r_ball_f
                    arc = (1.0 - x_n * x_n * 0.85)
                    if arc < 0.0:
                        arc = 0.0
                    clip_h = (arc ** 0.5) * bare_lid_half + 0.012
                    if uy < -clip_h or uy > clip_h:
                        continue
                    edge_dist = clip_h - abs(uy)
                    if edge_dist < 0.035:
                        blits.append((get_glyph("-" if edge_dist > 0.018 else "=", COLOR_LID_RIM), (px, py)))
                        continue
                    ao_top = 0.35 + 0.65 * (edge_dist / 0.12 if edge_dist < 0.12 else 1.0)
                else:
                    ao_top = 1.0
                eye_ao = (0.14 + 0.86 * edge_ao) * ao_top
                meniscus = 0.0
                t_x = 0.5
                in_caruncle = False

            # Inner corner (medial canthus / tear duct caruncle)
            if in_caruncle:
                ct = 1.0 - t_x * 10.52
                c_wet = 0.42 + diff * 0.50 + glint * 0.52 + ct * 0.16
                if c_wet > 1.0:
                    c_wet = 1.0
                char = ramp_sclera[int(c_wet * len_sclera)]
                cr = int(c_cd[0] + (c_cl[0] - c_cd[0]) * c_wet)
                cg = int(c_cd[1] + (c_cl[1] - c_cd[1]) * c_wet)
                cb = int(c_cd[2] + (c_cl[2] - c_cd[2]) * c_wet)
                if c_wet > 0.72:
                    ht = (c_wet - 0.72) * 1.35
                    cr = int(cr + (c_hp[0] - cr) * ht)
                    cg = int(cg + (c_hp[1] - cg) * ht)
                    cb = int(cb + (c_hp[2] - cb) * ht)
                color = (cr, cg, cb)
            else:
                # Inverse-rotate normal by gaze
                ry1 = ny * cp - nz * sp
                rz1 = ny * sp + nz * cp
                tx = nx * cy - rz1 * sy
                tz = nx * sy + rz1 * cy
                if tz > 1.0:
                    tz = 1.0
                elif tz < -1.0:
                    tz = -1.0

                ang = acos(tz)
                iris_ang_norm = (atan2(ry1, tx) + pi) * inv_tau
                u_iris = int(iris_ang_norm * iw) % iw
                local_pupil_r = pupil_r + p_wobble[u_iris] * 0.78

                if ang < local_pupil_r:
                    # Abyssal black pupil with soft blended wet glint
                    total_glint = (glint * 0.90 + spec2 + meniscus) * ao_top
                    if total_glint > 1.0:
                        total_glint = 1.0
                    if total_glint > 0.14:
                        char = g_ramp[int(total_glint * 6)]
                        tt = total_glint ** 1.15
                        tr = 155 + (c_sp[0] - 155) * tt
                        tg = 16 + (c_sp[1] - 16) * tt
                        tb = 28 + (c_sp[2] - 28) * tt
                        wt = total_glint * 0.88
                        color = (
                            int(c_pu[0] + (tr - c_pu[0]) * wt),
                            int(c_pu[1] + (tg - c_pu[1]) * wt),
                            int(c_pu[2] + (tb - c_pu[2]) * wt),
                        )
                    elif g_int > 0.12 and ang > local_pupil_r * 0.82:
                        char = "."
                        color = i_cr
                    else:
                        continue
                elif ang < iris_r:
                    # High-detail luminous crimson fibrous iris with crypts & collarette
                    frac = (ang - local_pupil_r) * inv_iris_span
                    if frac < 0.0:
                        frac = 0.0
                    elif frac > 1.0:
                        frac = 1.0
                    tex_idx = int(frac * ih_m1) * iw + u_iris
                    i_lum = iris_lum[tex_idx] * 0.00392157
                    i_emb = iris_ember[tex_idx] * 0.00392157

                    caustic = (ry1 * 0.78 + 0.38) * (1.0 - frac * 0.45)
                    if caustic < 0.0:
                        caustic = 0.0
                    elif caustic > 1.0:
                        caustic = 1.0
                    lit = (0.72 + diff * 0.46 + caustic * 0.32 + g_int * 0.22) * (0.52 + 0.48 * eye_ao)
                    total_lum = i_lum * lit + glint * 0.40 + spec2 * 0.16 + meniscus * 0.26
                    if total_lum > 1.0:
                        total_lum = 1.0

                    char = ramp_iris[int((total_lum ** 0.82) * len_iris)]
                    mt = i_lum * 1.48
                    if mt > 1.0:
                        mt = 1.0
                    br = i_cr[0] + (i_md[0] - i_cr[0]) * mt
                    bg = i_cr[1] + (i_md[1] - i_cr[1]) * mt
                    bb = i_cr[2] + (i_md[2] - i_cr[2]) * mt
                    bt = (total_lum - 0.24) * 1.52
                    if bt > 0.0:
                        if bt > 1.0:
                            bt = 1.0
                        br += (i_br[0] - br) * bt
                        bg += (i_br[1] - bg) * bt
                        bb += (i_br[2] - bb) * bt
                    if i_emb > 0.20:
                        et = i_emb * 0.62 * eye_ao
                        br += (i_em[0] - br) * et
                        bg += (i_em[1] - bg) * et
                        bb += (i_em[2] - bb) * et
                    sheen = (glint * 0.72 + spec2 * 0.30 + meniscus * 0.40) * ao_top
                    if sheen > 0.04:
                        if sheen > 1.0:
                            sheen = 1.0
                        st = sheen ** 1.38
                        br += (c_sp[0] - br) * st
                        bg += (c_sp[1] - bg) * st
                        bb += (c_sp[2] - bb) * st
                    ao_m = eye_ao * 1.15
                    if ao_m < 0.30:
                        ao_m = 0.30
                    elif ao_m > 1.0:
                        ao_m = 1.0
                    color = (
                        int(i_cr[0] + (br - i_cr[0]) * ao_m),
                        int(i_cr[1] + (bg - i_cr[1]) * ao_m),
                        int(i_cr[2] + (bb - i_cr[2]) * ao_m),
                    )
                else:
                    # Smooth pale bone-ivory sclera + crisp 3D-anchored branching veins
                    # Fixed spherical angle mapping (independent of pupil dilation,
                    # zero clamping/smearing across the entire eye rotation range!)
                    v_frac = (ang - v_ang_min) * inv_v_ang_span
                    if v_frac < 0.0:
                        v_frac = 0.0
                    elif v_frac > 1.0:
                        v_frac = 1.0
                    # 2-tap anti-aliased max sample so thin winding veins NEVER break into dots!
                    u_vein = int(iris_ang_norm * vw) % vw
                    row_v = int(v_frac * vh_m1)
                    v_idx = row_v * vw + u_vein
                    v_s_raw = vein_str[v_idx]
                    u_next = (u_vein + 1) % vw
                    if vein_str[row_v * vw + u_next] > v_s_raw:
                        v_s_raw = vein_str[row_v * vw + u_next]
                    if row_v < vh_m1 and vein_str[(row_v + 1) * vw + u_vein] > v_s_raw:
                        v_s_raw = vein_str[(row_v + 1) * vw + u_vein]
                    v_s = v_s_raw * 0.00392157
                    v_r = vein_reach[v_idx] * 0.00392157

                    creep_mask = (vein_creep - v_r) * 7.5
                    if creep_mask < 0.0:
                        creep_mask = 0.0
                    elif creep_mask > 1.0:
                        creep_mask = 1.0
                    vein_val = v_s * creep_mask * vein_intensity
                    if vein_val > 1.0:
                        vein_val = 1.0

                    # Chiaroscuro lighting on bruised bone-ivory eyeball
                    shade = (0.34 + diff * 0.72) * eye_ao
                    if ang - iris_r < 0.045:
                        shade *= 0.48 + 0.52 * ((ang - iris_r) * 22.22)
                    if shade > 1.0:
                        shade = 1.0

                    s_lum = shade + glint * 0.24 + meniscus * 0.32
                    if s_lum > 1.0:
                        s_lum = 1.0
                    char = ramp_sclera[int(s_lum * len_sclera)]

                    st1 = shade * 1.45
                    if st1 > 1.0:
                        st1 = 1.0
                    br = s_sh[0] + (s_md[0] - s_sh[0]) * st1
                    bg = s_sh[1] + (s_md[1] - s_sh[1]) * st1
                    bb = s_sh[2] + (s_md[2] - s_sh[2]) * st1
                    st2 = (shade - 0.34) * 1.65
                    if st2 > 0.0:
                        if st2 > 1.0:
                            st2 = 1.0
                        br += (s_lt[0] - br) * st2
                        bg += (s_lt[1] - bg) * st2
                        bb += (s_lt[2] - bb) * st2

                    # Subtle red tint only very far back near the rolling horizon
                    if v_frac > 0.62:
                        cf = (((v_frac - 0.62) * 2.6316) ** 1.4) * (0.20 + stress * 0.28 + g_int * 0.18) * eye_ao
                        if cf > 1.0:
                            cf = 1.0
                        br += (v_dk[0] - br) * cf
                        bg += (v_dk[1] - bg) * cf
                        bb += (v_dk[2] - bb) * cf

                    # Crisp continuous branching blood vessels anchored rigidly to the 3D sphere
                    if vein_val > 0.24:
                        char = v_chars[int(vein_val * len_vchars)]
                        vt = clamp(vein_val * 1.12, 0.0, 1.0) * (0.86 + 0.14 * eye_ao)
                        if vt > 1.0:
                            vt = 1.0
                        br += (v_col_r - br) * vt
                        bg += (v_col_g - bg) * vt
                        bb += (v_col_b - bb) * vt

                    # Subtle glossy wet reflection blended smoothly over sclera
                    sheen = (glint * 0.65 + spec2 * 0.26 + meniscus * 0.46) * ao_top
                    if sheen > 0.08:
                        if sheen > 1.0:
                            sheen = 1.0
                        sh_t = sheen ** 1.38
                        br += (c_sp[0] - br) * sh_t
                        bg += (c_sp[1] - bg) * sh_t
                        bb += (c_sp[2] - bb) * sh_t

                    color = (int(br), int(bg), int(bb))

            # Glitch corruption on eyeball characters
            if g_int > 0.08 and rand() < g_int * 0.13:
                char = choice(ramp_glitch)
                color = c_hp if rand() < 0.30 else COLOR_BRIGHT_CRIMSON

            if color[0] + color[1] + color[2] > 16:
                blits.append((get_glyph(char, color), (px, py)))

        # Re-overlay sharp curved dark eyelashes only when eyelids are enabled
        if SHOW_EYELIDS:
            self._rasterize_lashes(blits, lid_open_q, g_int)

        # Single C-level batch blit for rock-solid 60 FPS
        buf.fblits(blits)

        # Apply horizontal slice tearing during glitch / violent rage shake
        in_rage = brain.rage_timer > 0.0
        if g_int > 0.05 or in_rage:
            screen.fill(BG_COLOR)
            shake_x = 0
            shake_y = 0
            if in_rage:
                rp = brain.rage_elapsed / max(brain.rage_duration, 0.01)
                amp = 3.0 + rp * 10.0 + brain.rage_flash * 12.0
                shake_x = int(random.uniform(-amp, amp))
                shake_y = int(random.uniform(-amp * 0.7, amp * 0.7))
            screen.blit(buf, (shake_x, shake_y))
            slices = int(4 + g_int * 10 + (6 if in_rage else 0))
            for _ in range(slices):
                sy_slice = random.randint(self.origin_y, self.origin_y + self.grid_h - 14)
                sh_slice = random.randint(6, int(14 + g_int * 30))
                shift = shake_x + int(random.uniform(-1, 1) * (16 + g_int * 56))
                rect = pygame.Rect(0, sy_slice, self.width, min(sh_slice, self.height - sy_slice))
                screen.blit(buf, (shift, sy_slice + shake_y), rect)
            if rand() < g_int * 0.65 + (0.25 if in_rage else 0.0):
                tint = buf.copy()
                tint.set_alpha(int(40 + g_int * 65))
                screen.blit(
                    tint,
                    (shake_x + int(random.uniform(-11, 11) * max(g_int, 0.4)), shake_y + int(random.uniform(-4, 4) * max(g_int, 0.4))),
                )
            if in_rage and brain.rage_flash > 0.02:
                flash_s = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
                flash_s.fill((225, 16, 26, int(brain.rage_flash * 95)))
                screen.blit(flash_s, (0, 0))
        else:
            screen.blit(buf, (0, 0))

        # Draw soft CRT scanlines + vignette overlay
        screen.blit(self.crt_overlay, (0, 0))

        # Subtle CRT flicker bar
        if rand() < 0.04 + g_int * 0.25:
            bar_y = random.randint(0, self.height - 6)
            bar_h = random.randint(2, 6 + int(g_int * 14))
            bar = pygame.Surface((self.width, bar_h), pygame.SRCALPHA)
            bar.fill((255, 40, 55, int(14 + g_int * 32)))
            screen.blit(bar, (0, bar_y))

        # Draw ghost cursor inside the window only as fallback during normal glitch
        # (never during rage mode — cursor completely vanishes!)
        if draw_local_ghost and (not in_rage) and g_int > 0.05 and cursor_in_window:
            self._draw_ghost_cursor(screen, brain, win_cursor)

    def _draw_ghost_cursor(
        self,
        screen: pygame.Surface,
        brain: EyeBrain,
        real_cursor: tuple[float, float],
    ) -> None:
        g_int = brain.glitch_intensity
        gx, gy = brain.ghost_pos

        # Trailing afterimages ("ghosts")
        trail = list(brain.ghost_trail)
        total = max(1, len(trail))
        cursor_surf = pygame.Surface((48, 48), pygame.SRCALPHA)
        for i, (tx, ty) in enumerate(trail[::3]):
            alpha = int(((i + 1) / max(1, len(trail[::3]))) * 110 * g_int)
            cursor_surf.fill((0, 0, 0, 0))
            self._paint_arrow(cursor_surf, (235, 28, 45, alpha), (120, 8, 18, alpha))
            screen.blit(cursor_surf, (int(tx) - 4, int(ty) - 4))

        # Main lagged ghost cursor
        cursor_surf.fill((0, 0, 0, 0))
        self._paint_arrow(
            cursor_surf,
            (255, 225, 225, 240),
            (235, 26, 42, 235),
        )
        screen.blit(cursor_surf, (int(gx) - 4, int(gy) - 4))

    @staticmethod
    def _paint_arrow(
        surf: pygame.Surface,
        fill: tuple[int, int, int, int],
        outline: tuple[int, int, int, int],
    ) -> None:
        pts = [(4, 4), (4, 24), (9, 19), (14, 28), (17, 26), (12, 17), (19, 17)]
        pygame.draw.polygon(surf, fill, pts)
        pygame.draw.polygon(surf, outline, pts, 2)


# ---------------------------------------------------------------------------
# Procedural Horror Audio Engine (Zero External Files)
# ---------------------------------------------------------------------------

class ProceduralAudio:
    """Synthesizes subtle CRT hum, atmospheric observation/stare presence,
    stress-synced heartbeat, glitch crackles, and the 10-second rage mode
    bass impact / dread riser in memory using NumPy + pygame.sndarray.
    Fails silently if no audio device."""

    SAMPLE_RATE = 44100

    def __init__(self) -> None:
        self._enabled = False
        self._ch_hum = None
        self._ch_hb = None
        self._ch_glitch = None
        self._ch_rage = None
        self._ch_fx = None
        self._ch_watch = None

        self._hum_snd = None
        self._hb_snd = None
        self._glitch_snds: list = []
        self._rage_hit_snd = None
        self._rage_riser_snd = None
        self._watch_snd = None
        self._click_snd = None

        self._last_hb_phase = 0.0
        self._next_glitch_at = 0.0
        self._was_in_rage = False
        self._last_rage_attempts = 0

        try:
            import numpy as np  # type: ignore[import-not-found]

            if not pygame.mixer.get_init():
                pygame.mixer.init(self.SAMPLE_RATE, -16, 2, 512)
            pygame.mixer.set_num_channels(8)

            self._ch_hum = pygame.mixer.Channel(0)
            self._ch_hb = pygame.mixer.Channel(1)
            self._ch_glitch = pygame.mixer.Channel(2)
            self._ch_rage = pygame.mixer.Channel(3)
            self._ch_fx = pygame.mixer.Channel(4)
            self._ch_watch = pygame.mixer.Channel(5)

            self._hum_snd = self._make_crt_hum(np)
            self._hb_snd = self._make_heartbeat(np)
            self._glitch_snds = [self._make_glitch_burst(np, s) for s in (11, 23, 37, 53)]
            self._rage_hit_snd = self._make_rage_hit(np)
            self._rage_riser_snd = self._make_rage_riser(np)
            self._watch_snd = self._make_watch_ambience(np)
            self._click_snd = self._make_eye_click(np)

            self._ch_hum.play(self._hum_snd, loops=-1)
            self._ch_hum.set_volume(0.09)
            self._ch_watch.play(self._watch_snd, loops=-1)
            self._ch_watch.set_volume(0.06)
            self._enabled = True
        except Exception:
            self._enabled = False

    @classmethod
    def _to_sound(cls, np, mono) -> pygame.mixer.Sound:
        clipped = np.clip(mono, -0.98, 0.98)
        pcm = (clipped * 32767.0).astype(np.int16)
        stereo = np.ascontiguousarray(np.column_stack((pcm, pcm)))
        return pygame.sndarray.make_sound(stereo)

    def _make_crt_hum(self, np):
        sr = self.SAMPLE_RATE
        dur = 2.0  # exact integer cycles of 60 Hz for seamless looping
        t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
        rng = np.random.default_rng(7)
        hum = (
            0.52 * np.sin(2.0 * np.pi * 60.0 * t)
            + 0.24 * np.sin(2.0 * np.pi * 120.0 * t)
            + 0.11 * np.sin(2.0 * np.pi * 180.0 * t)
            + 0.04 * np.sin(2.0 * np.pi * 300.0 * t)
        )
        # Subtle slow amplitude breath + warm filtered tape hiss
        breath = 0.85 + 0.15 * np.sin(2.0 * np.pi * 0.5 * t)
        hiss = rng.standard_normal(t.size).astype(np.float32) * 0.045
        # Simple moving average to keep hiss warm rather than piercing
        hiss = np.convolve(hiss, np.ones(6, dtype=np.float32) / 6.0, mode="same")
        return self._to_sound(np, (hum * breath + hiss) * 0.26)

    def _make_heartbeat(self, np):
        sr = self.SAMPLE_RATE
        dur = 0.44
        t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)

        def thump(t_rel, f0: float, f1: float, decay: float, amp: float):
            active = np.maximum(0.0, t_rel)
            mask = (t_rel >= 0.0).astype(np.float32)
            freq = f1 + (f0 - f1) * np.exp(-active * 28.0)
            phase = 2.0 * np.pi * np.cumsum(freq) / sr
            env = (1.0 - np.exp(-active * 190.0)) * np.exp(-active * decay) * mask
            return np.sin(phase) * env * amp

        sig = thump(t, 84.0, 36.0, 14.0, 0.90) + thump(t - 0.165, 68.0, 32.0, 17.5, 0.58)
        return self._to_sound(np, np.tanh(sig * 1.35) * 0.88)

    def _make_glitch_burst(self, np, seed: int):
        sr = self.SAMPLE_RATE
        rng = np.random.default_rng(seed)
        dur = float(rng.uniform(0.065, 0.155))
        n = int(sr * dur)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)

        # Bit-crushed radio static + harsh ring-mod sweep
        noise = rng.standard_normal(n).astype(np.float32)
        crush = int(rng.integers(4, 14))
        idx = (np.arange(n) // crush) * crush
        crushed = noise[np.minimum(idx, n - 1)]

        f_start = float(rng.uniform(220.0, 1400.0))
        f_end = float(rng.uniform(90.0, 2600.0))
        freq = np.linspace(f_start, f_end, n, dtype=np.float32)
        carrier = np.sign(np.sin(2.0 * np.pi * np.cumsum(freq) / sr))

        # Stutter gate
        gate = (rng.random(n) > 0.18).astype(np.float32)
        gate_idx = (np.arange(n) // 320) * 320
        gate = gate[np.minimum(gate_idx, n - 1)]

        env = np.maximum(0.0, np.sin(np.pi * np.linspace(0.0, 1.0, n, dtype=np.float32))) ** 0.35
        sig = (crushed * 0.55 + carrier * crushed * 0.45) * gate * env
        return self._to_sound(np, np.tanh(sig * 1.6) * 0.52)

    def _make_rage_hit(self, np):
        sr = self.SAMPLE_RATE
        dur = 0.95
        n = int(sr * dur)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        rng = np.random.default_rng(101)

        # Brutal sub-bass drop + distorted transient crunch
        freq = 28.0 + 115.0 * np.exp(-t * 9.5)
        phase = 2.0 * np.pi * np.cumsum(freq) / sr
        sub = np.sin(phase) * np.exp(-t * 3.1)
        crunch = rng.standard_normal(n).astype(np.float32) * np.exp(-t * 14.0) * 0.65
        clang = np.sin(2.0 * np.pi * 92.0 * t + 3.2 * np.sin(2.0 * np.pi * 138.0 * t)) * np.exp(-t * 5.2) * 0.35
        sig = np.tanh((sub * 1.1 + crunch + clang) * 1.9) * 0.85
        return self._to_sound(np, sig)

    def _make_rage_riser(self, np):
        sr = self.SAMPLE_RATE
        dur = 2.0
        n = int(sr * dur)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        rng = np.random.default_rng(303)

        # Dissonant dread drone + crackling analog interference
        d1 = np.sin(2.0 * np.pi * 46.0 * t)
        d2 = np.sin(2.0 * np.pi * 49.0 * t)  # slow menacing beating
        d3 = np.sin(2.0 * np.pi * 93.5 * t) * 0.45
        noise = rng.standard_normal(n).astype(np.float32) * 0.28
        noise = np.convolve(noise, np.ones(10, dtype=np.float32) / 10.0, mode="same")
        wobble = 0.72 + 0.28 * np.sin(2.0 * np.pi * 3.0 * t)
        sig = np.tanh((d1 * 0.5 + d2 * 0.5 + d3 + noise) * wobble * 1.35) * 0.58
        return self._to_sound(np, sig)

    def _make_watch_ambience(self, np):
        """Eerie 'being watched' presence: slow detuned hollow fifth drone
        with soft breathing air resonance (seamless 4-second loop)."""
        sr = self.SAMPLE_RATE
        dur = 4.0
        n = int(sr * dur)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        rng = np.random.default_rng(707)

        # Unsettling slow binaural-like beating around A2 / E3
        pad = (
            0.42 * np.sin(2.0 * np.pi * 110.0 * t)
            + 0.34 * np.sin(2.0 * np.pi * 111.25 * t)
            + 0.16 * np.sin(2.0 * np.pi * 165.0 * t)
            + 0.12 * np.sin(2.0 * np.pi * 163.75 * t)
            + 0.08 * np.sin(2.0 * np.pi * 55.0 * t)
        )
        # Soft breathy dark-room air movement
        air = rng.standard_normal(n).astype(np.float32)
        air = np.convolve(air, np.ones(48, dtype=np.float32) / 48.0, mode="same")
        air = air * (0.35 + 0.25 * np.sin(2.0 * np.pi * 0.25 * t))

        swell = 0.65 + 0.35 * np.sin(2.0 * np.pi * 0.25 * t + 0.4)
        sig = (pad * 0.45 + air * 0.90) * swell
        return self._to_sound(np, np.tanh(sig * 1.15) * 0.52)

    def _make_eye_click(self, np):
        sr = self.SAMPLE_RATE
        dur = 0.055
        t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
        sig = np.sin(2.0 * np.pi * np.cumsum(190.0 * np.exp(-t * 40.0) + 60.0) / sr) * np.exp(-t * 55.0)
        return self._to_sound(np, sig * 0.42)

    def play_eye_click(self) -> None:
        if self._enabled and self._ch_fx is not None and self._click_snd is not None:
            self._ch_fx.play(self._click_snd)

    def update(self, brain: "EyeBrain", now: float, face_locked: bool = False) -> None:
        if not self._enabled:
            return

        stress = brain.stress
        g_int = brain.glitch_intensity
        in_rage = brain.rage_timer > 0.0

        # 1. Ambient 60 Hz CRT hum swells quietly with stress
        if self._ch_hum is not None:
            hum_vol = 0.09 + stress * 0.14 + g_int * 0.08
            if in_rage:
                hum_vol *= clamp(brain.rage_timer / 0.85, 0.0, 1.0) * 0.6
            self._ch_hum.set_volume(clamp(hum_vol, 0.0, 0.35))

        # 1b. Observation / "being watched" ambience (grows deeper while staring
        # or actively locked onto the user's face via webcam)
        if self._ch_watch is not None:
            motion_amt = clamp(brain.smoothed_speed / 1200.0, 0.0, 1.0)
            watch_vol = 0.055 + motion_amt * 0.09 + stress * 0.16 + g_int * 0.14
            if in_rage:
                watch_vol = 0.28 + (0.14 if face_locked else 0.04)
                if brain.rage_timer < 0.85:
                    watch_vol *= clamp(brain.rage_timer / 0.85, 0.0, 1.0)
            self._ch_watch.set_volume(clamp(watch_vol, 0.03, 0.48))

        # 2. Heartbeat synced with exact vein pulse frequency
        hb_rate = 1.05 + stress * 1.15 + g_int * 1.65
        hb_phase = (now * hb_rate) % 1.0
        if hb_phase < self._last_hb_phase and self._ch_hb is not None and self._hb_snd is not None:
            hb_vol = 0.07 + stress * 0.42 + g_int * 0.25 + (0.18 if in_rage else 0.0)
            if in_rage and brain.rage_timer < 0.85:
                hb_vol *= clamp(brain.rage_timer / 0.85, 0.0, 1.0)
            self._ch_hb.set_volume(clamp(hb_vol, 0.05, 0.82))
            self._ch_hb.play(self._hb_snd)
        self._last_hb_phase = hb_phase

        # 3. Glitch crackle / radio static bursts
        if (g_int > 0.08 or in_rage) and now >= self._next_glitch_at:
            if self._ch_glitch is not None and self._glitch_snds:
                snd = random.choice(self._glitch_snds)
                vol = clamp(0.14 + g_int * 0.36 + (0.12 if in_rage else 0.0), 0.1, 0.58)
                self._ch_glitch.set_volume(vol)
                self._ch_glitch.play(snd)
            wait = lerp(0.62, 0.14, clamp(g_int, 0.0, 1.0))
            self._next_glitch_at = now + random.uniform(wait * 0.55, wait * 1.45)

        # 4. Rage mode sequence (sub-bass impact + rising dread drone, smooth fade-out)
        if in_rage and not self._was_in_rage:
            self._was_in_rage = True
            self._last_rage_attempts = brain.rage_attempts
            if self._ch_fx is not None and self._rage_hit_snd is not None:
                self._ch_fx.set_volume(0.86)
                self._ch_fx.play(self._rage_hit_snd)
            if self._ch_rage is not None and self._rage_riser_snd is not None:
                self._ch_rage.set_volume(0.18)
                self._ch_rage.play(self._rage_riser_snd, loops=-1)
        elif in_rage:
            if brain.rage_attempts > self._last_rage_attempts:
                self._last_rage_attempts = brain.rage_attempts
                if self._ch_fx is not None and self._rage_hit_snd is not None:
                    self._ch_fx.set_volume(0.92)
                    self._ch_fx.play(self._rage_hit_snd)

            progress = brain.rage_elapsed / max(brain.rage_duration, 0.01)
            if self._ch_rage is not None:
                riser_vol = 0.18 + progress * 0.44
                if brain.rage_timer < 0.85:
                    riser_vol *= clamp(brain.rage_timer / 0.85, 0.0, 1.0)
                self._ch_rage.set_volume(clamp(riser_vol, 0.0, 0.65))
        elif self._was_in_rage:
            self._was_in_rage = False
            self._last_rage_attempts = 0
            if self._ch_rage is not None:
                self._ch_rage.fadeout(320)

    def fade_out(self, ms: int = 1200) -> None:
        if self._enabled:
            try:
                pygame.mixer.fadeout(ms)
            except Exception:
                pass

    def close(self) -> None:
        if self._enabled:
            try:
                pygame.mixer.stop()
            except Exception:
                pass
            self._enabled = False


def _pick_farewell_message(session_secs: float) -> str:
    try:
        raw = getpass.getuser().strip()
    except Exception:
        raw = ""
    user = "".join(ch for ch in raw if ch.isalnum() or ch in ("_", "-", " ")).strip()
    user = (user[:14] if user else "YOU").upper()
    hour = datetime.datetime.now().hour

    if hour >= 22 or hour < 5:
        return random.choice([
            f"GOODNIGHT, {user}.",
            f"SLEEP WELL, {user}.",
        ])
    if session_secs < 20.0:
        return random.choice([
            "LEAVING ALREADY?",
            f"SO SOON, {user}?",
        ])
    pool = [
        f"SEE YOU SOON, {user}.",
        f"I'LL BE WAITING, {user}.",
        "UNTIL NEXT TIME.",
        "DON'T FORGET ME.",
    ]
    if hour >= 19:
        pool.append(f"REST WELL, {user}.")
    return random.choice(pool)


# ---------------------------------------------------------------------------
# Main Loop
# ---------------------------------------------------------------------------

def main() -> int:
    try:
        pygame.mixer.pre_init(ProceduralAudio.SAMPLE_RATE, -16, 2, 512)
    except Exception:
        pass
    pygame.init()
    screen = pygame.display.set_mode((WINDOW_W, WINDOW_H))
    pygame.display.set_caption(WINDOW_TITLE)

    clock = pygame.time.Clock()
    tracker = HyprlandCursorTracker(WINDOW_TITLE)
    overlay = GhostOverlayClient()
    face_tracker = WebcamFaceTracker()
    audio = ProceduralAudio()
    brain = EyeBrain()
    renderer = CrimsonEyeRenderer(WINDOW_W, WINDOW_H)

    running = True
    cursor_hidden = False
    was_in_rage = False
    session_start = time.monotonic()

    # Calm exit farewell sequence (Option 3)
    farewell_active = False
    farewell_elapsed = 0.0
    farewell_duration = 1.85
    farewell_msg = ""
    farewell_font_path = pygame.font.match_font("dejavusansmono", bold=True)
    farewell_font = (
        pygame.font.Font(farewell_font_path, 34)
        if farewell_font_path
        else pygame.font.SysFont("monospace", 34, bold=True)
    )
    farewell_sub_font = (
        pygame.font.Font(farewell_font_path, 13)
        if farewell_font_path
        else pygame.font.SysFont("monospace", 13, bold=True)
    )
    farewell_veil = pygame.Surface((WINDOW_W, WINDOW_H), pygame.SRCALPHA)

    def _begin_farewell(now_ts: float) -> None:
        nonlocal farewell_active, farewell_elapsed, farewell_msg
        farewell_active = True
        farewell_elapsed = 0.0
        farewell_msg = _pick_farewell_message(now_ts - session_start)
        audio.fade_out(int(farewell_duration * 850))

    def _handle_signal(_sig, _frame) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    try:
        while running:
            dt = clock.tick(TARGET_FPS) / 1000.0
            now = time.monotonic()

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    if farewell_active:
                        running = False
                    elif brain.try_escape():
                        _begin_farewell(now)
                elif event.type == pygame.KEYDOWN:
                    if event.key in (pygame.K_ESCAPE, pygame.K_q):
                        if farewell_active:
                            running = False
                        elif brain.try_escape():
                            _begin_farewell(now)
                elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    if not farewell_active:
                        mx, my = event.pos
                        dx_e = (mx - WINDOW_W * 0.5) / 285.0
                        dy_e = (my - WINDOW_H * 0.5) / 145.0
                        on_eye = (dx_e * dx_e + dy_e * dy_e <= 1.0)
                        brain.register_click(on_eye=on_eye)
                        if on_eye:
                            audio.play_eye_click()

            if farewell_active:
                farewell_elapsed += dt
                # Gently turn back toward the viewer while dimming out
                brain.yaw = lerp(brain.yaw, 0.0, clamp(dt * 4.5, 0.0, 1.0))
                brain.pitch = lerp(brain.pitch, 0.0, clamp(dt * 4.5, 0.0, 1.0))
                brain.stress = lerp(brain.stress, 0.0, clamp(dt * 3.0, 0.0, 1.0))

                renderer.render(
                    screen,
                    brain,
                    now,
                    False,
                    (WINDOW_W * 0.5, WINDOW_H * 0.5),
                    draw_local_ghost=False,
                )

                # Smoothly darken the eye behind the CRT farewell message
                t_f = farewell_elapsed / farewell_duration
                veil_alpha = int(clamp(t_f / 0.38, 0.0, 1.0) * 238)
                farewell_veil.fill((3, 1, 2, veil_alpha))
                screen.blit(farewell_veil, (0, 0))

                # Fade text in quickly, hold, then fade cleanly to black
                if t_f < 0.22:
                    txt_alpha = t_f / 0.22
                elif t_f > 0.72:
                    txt_alpha = max(0.0, (1.0 - t_f) / 0.28)
                else:
                    txt_alpha = 1.0

                if txt_alpha > 0.02:
                    # Subtle crimson bloom copy behind main farewell text
                    glow_surf = farewell_font.render(farewell_msg, True, (220, 24, 38))
                    glow_surf.set_alpha(int(txt_alpha * 105))
                    gx = (WINDOW_W - glow_surf.get_width()) // 2
                    gy = (WINDOW_H - glow_surf.get_height()) // 2
                    screen.blit(glow_surf, (gx - 2, gy))
                    screen.blit(glow_surf, (gx + 2, gy))

                    txt_surf = farewell_font.render(farewell_msg, True, (255, 224, 218))
                    txt_surf.set_alpha(int(txt_alpha * 255))
                    screen.blit(txt_surf, (gx, gy))

                    sub_surf = farewell_sub_font.render("SESSION CLOSED", True, (195, 42, 52))
                    sub_surf.set_alpha(int(txt_alpha * 180))
                    sx = (WINDOW_W - sub_surf.get_width()) // 2
                    screen.blit(sub_surf, (sx, gy + glow_surf.get_height() + 14))

                # Re-apply soft CRT scanlines on top of the farewell screen
                screen.blit(renderer.crt_overlay, (0, 0))
                pygame.display.flip()

                if farewell_elapsed >= farewell_duration:
                    running = False
                continue

            # Determine cursor position & whether it is hovering inside our window
            cursor_in_window = bool(pygame.mouse.get_focused())
            win_cursor = tuple(map(float, pygame.mouse.get_pos()))
            global_rel = tracker.get_relative()
            global_pos = tracker.get_global_pos()
            win_center = tracker.get_window_center()

            if global_rel is not None:
                target_norm = global_rel
            else:
                target_norm = (
                    (win_cursor[0] - WINDOW_W * 0.5) / (WINDOW_W * 0.5),
                    (win_cursor[1] - WINDOW_H * 0.5) / (WINDOW_H * 0.5),
                )

            # Start webcam strictly when rage mode begins
            now_in_rage = brain.rage_timer > 0.0
            if now_in_rage and not was_in_rage:
                face_tracker.start()
                was_in_rage = True

            face_target = face_tracker.get_face() if now_in_rage else None
            brain.update(dt, target_norm, global_pos, win_cursor, cursor_in_window, win_center, face_target)

            # Stop webcam immediately on the exact frame rage mode ends
            in_rage = brain.rage_timer > 0.0
            if not in_rage and was_in_rage:
                face_tracker.stop()
                was_in_rage = False

            face_locked = bool(in_rage and face_target is not None and face_target[3])
            audio.update(brain, now, face_locked=face_locked)

            use_global_overlay = overlay.available and (global_pos is not None or in_rage)
            if use_global_overlay:
                active = in_rage or brain.glitch_intensity > 0.05
                rx_v, ry_v = global_pos if global_pos is not None else (WINDOW_W * 0.5, WINDOW_H * 0.5)
                # Normalize main eye's smoothed gaze so all 4 extra eyes follow the user in unison
                norm_gx = clamp(brain.yaw / 0.58, -1.0, 1.0)
                norm_gy = clamp(brain.pitch / 0.44, -1.0, 1.0)
                overlay.send(
                    active=active,
                    show_ghost=not in_rage,
                    gx=brain.ghost_pos[0],
                    gy=brain.ghost_pos[1],
                    rx=rx_v,
                    ry=ry_v,
                    intensity=brain.glitch_intensity,
                    trail=list(brain.ghost_trail),
                    rage=in_rage,
                    rage_elapsed=brain.rage_elapsed,
                    rage_duration=brain.rage_duration,
                    rage_attempts=brain.rage_attempts,
                    gaze_x=norm_gx,
                    gaze_y=norm_gy,
                    session_secs=now - session_start,
                )
                # Ensure Pygame window cursor stays clean if overlay handles global hiding
                if cursor_hidden:
                    pygame.mouse.set_visible(True)
                    cursor_hidden = False
            else:
                # Fallback: hide real cursor during rage or glitch inside window
                should_hide = (in_rage or brain.glitch_intensity > 0.05) and cursor_in_window
                if should_hide != cursor_hidden:
                    pygame.mouse.set_visible(not should_hide)
                    cursor_hidden = should_hide

            renderer.render(
                screen,
                brain,
                now,
                cursor_in_window,
                win_cursor,
                draw_local_ghost=not use_global_overlay,
            )
            pygame.display.flip()
    finally:
        if cursor_hidden:
            pygame.mouse.set_visible(True)
        audio.close()
        face_tracker.stop()
        overlay.close()
        tracker.stop()
        pygame.quit()

    return 0


if __name__ == "__main__":
    sys.exit(main())
