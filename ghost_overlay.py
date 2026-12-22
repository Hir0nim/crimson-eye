#!/usr/bin/env python3
"""
Fullscreen click-through Wayland layer-shell overlay for Crimson Eye.
Handles:
  - lagging red ghost cursor across the whole monitor during glitch mode
  - cinematic 10-second rage mode (no cursor, crimson vignette, extra ASCII
    eyes staring straight at the viewer, cascading fake error pop-up windows
    like "U CANT ESCAPE" / "I SEE YOU", glitch bars, CRT collapse fadeout)

Runs on system Python (/usr/bin/python3) where GTK 3, GtkLayerShell, and Cairo live.
Reads newline-delimited JSON state commands from stdin and exits cleanly on EOF.
"""

from __future__ import annotations

import json
import math
import random
import signal
import sys
import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")

import cairo
import datetime
import getpass
from gi.repository import Gdk, GLib, Gtk, GtkLayerShell


ARROW_PTS = [(4, 4), (4, 24), (9, 19), (14, 28), (17, 26), (12, 17), (19, 17)]

# Scripted horror pop-up windows (appear_at_sec, rel_x, rel_y, w, h, title, message, big)
# Positioned around the perimeter so both the centered main eye and the 4 extra
# ASCII eyes remain clearly visible. Tokens {user}, {time}, {time_msg}, {elapsed}
# are filled locally at runtime.
RAGE_POPUPS = [
    (0.25, 0.15, 0.14, 290, 108, "ACCESS DENIED", "U CANT ESCAPE", True),
    (1.45, 0.84, 0.50, 275, 102, "VISUAL LOCK", "I SEE YOU, {user}.", True),
    (2.65, 0.24, 0.89, 275, 96,  "PROCESS REFUSED", "DONT CLOSE ME", False),
    (3.75, 0.78, 0.89, 315, 98,  "CLOCK // {time}", "{time_msg}", False),
    (4.85, 0.45, 0.10, 235, 90,  "OBSERVER.EXE", "STAY, {user}.", True),
    (5.85, 0.14, 0.62, 260, 92,  "SESSION TIMER", "{elapsed} WITH ME", False),
    (6.75, 0.68, 0.12, 224, 92,  "FATAL ERROR", "NO EXIT", True),
    (7.55, 0.51, 0.89, 285, 92,  "OVERRIDE", "LOOK AT ME, {user}", True),
]


def _get_local_user() -> str:
    try:
        raw = getpass.getuser().strip()
    except Exception:
        raw = ""
    cleaned = "".join(ch for ch in raw if ch.isalnum() or ch in ("_", "-", " ")).strip()
    return (cleaned[:14] if cleaned else "YOU").upper()


def _format_time_msg(hour: int, clock_str: str) -> str:
    if hour >= 22 or hour < 5:
        return f"ITS {clock_str}. SLEEP."
    if hour < 12:
        return f"UP AT {clock_str}?"
    if hour < 18:
        return f"STILL HERE. {clock_str}."
    return f"ITS {clock_str}. STAY."


def _format_elapsed(secs: float) -> str:
    total = max(0, int(secs))
    mins, rem = divmod(total, 60)
    if mins >= 60:
        hrs, mins = divmod(mins, 60)
        return f"{hrs}H {mins:02d}M"
    return f"{mins:02d}:{rem:02d}"

# Extra procedural ASCII eyes rendered straight onto the desktop during rage
# (appear_at_sec, rel_x, rel_y, radius_px, pupil_scale)
RAGE_EYES = [
    (0.35, 0.86, 0.25, 114, 0.34),   # main second eye (upper right, clear!)
    (2.90, 0.13, 0.40, 92,  0.37),   # third eye (mid left, clear!)
    (6.10, 0.88, 0.71, 76,  0.40),   # fourth peering eye (lower right, clear!)
    (7.10, 0.10, 0.81, 68,  0.42),   # fifth peering eye (lower left, clear!)
]


def draw_arrow(
    cr: cairo.Context,
    ox: float,
    oy: float,
    fill: tuple[float, float, float, float],
    outline: tuple[float, float, float, float],
    line_width: float = 2.0,
) -> None:
    cr.save()
    cr.translate(ox - 4.0, oy - 4.0)
    cr.move_to(*ARROW_PTS[0])
    for px, py in ARROW_PTS[1:]:
        cr.line_to(px, py)
    cr.close_path()
    cr.set_source_rgba(*fill)
    cr.fill_preserve()
    cr.set_source_rgba(*outline)
    cr.set_line_width(line_width)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.stroke()
    cr.restore()


def _build_eye_layers(
    radius: int, pupil_scale: float, seed: int
) -> tuple[cairo.ImageSurface, cairo.ImageSurface]:
    """Pre-renders two cached Cairo layers for a floating ASCII eyeball:
      - sclera_surf: pale bone-ivory sphere with branching crimson veins & dark halo
      - iris_surf:   fibrous crimson iris + abyssal pupil (moves dynamically in 3D!)
    Compositing them at runtime lets all 4 extra eyes smoothly track the user's
    face from the webcam at practically zero CPU cost."""
    pad = 14
    size = (radius + pad) * 2
    cx = size * 0.5
    cy = size * 0.5
    cw = 5.6
    ch = 9.2
    cols = int(size / cw)
    rows = int(size / ch)
    ox = (size - cols * cw) * 0.5
    oy = (size - rows * ch) * 0.5

    # --- Layer 1: sclera + veins + dark backing ---
    sclera_surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(sclera_surf)
    rng = random.Random(seed)
    cr.select_font_face("DejaVu Sans Mono", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(8.6)

    vein_angles = [(i / 10.0) * math.tau + rng.uniform(-0.18, 0.18) for i in range(10)]
    vein_phases = [rng.uniform(0.0, math.tau) for _ in range(10)]
    sclera_ramp = " .,:;-=+*"
    vein_chars = ":;~+=*x"

    grad = cairo.RadialGradient(cx, cy, radius * 0.2, cx, cy, radius * 1.12)
    grad.add_color_stop_rgba(0.0, 0.03, 0.0, 0.01, 0.94)
    grad.add_color_stop_rgba(0.82, 0.05, 0.0, 0.01, 0.85)
    grad.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 0.0)
    cr.set_source(grad)
    cr.arc(cx, cy, radius * 1.12, 0.0, math.tau)
    cr.fill()

    for row in range(rows):
        py = oy + (row + 0.82) * ch
        ny = (oy + (row + 0.5) * ch - cy) / radius
        for col in range(cols):
            px = ox + col * cw
            nx = (px + cw * 0.5 - cx) / radius
            r2 = nx * nx + ny * ny
            if r2 >= 1.0:
                continue
            r = math.sqrt(r2)
            nz = math.sqrt(1.0 - r2)
            ang = math.atan2(ny, nx)
            edge_ao = 0.20 + 0.80 * (nz ** 0.72)
            shade = max(0.0, min(1.0, (0.36 + 0.62 * max(0.0, -nx * 0.3 - ny * 0.35 + nz * 0.88)) * edge_ao))

            v_val = 0.0
            for va, vp in zip(vein_angles, vein_phases):
                wiggle = 0.11 * math.sin(r * 13.0 + vp) + 0.05 * math.sin(r * 27.0 - vp)
                da = abs((ang - (va + wiggle) + math.pi) % math.tau - math.pi)
                width = 0.025 + max(0.0, r - 0.68) * 0.08
                if da < width:
                    strength = (1.0 - da / width) * min(1.0, (r - 0.44) * 3.8)
                    if strength > v_val:
                        v_val = strength

            if v_val > 0.28:
                ch_txt = vein_chars[min(len(vein_chars) - 1, int(v_val * len(vein_chars)))]
                cr.set_source_rgba(0.95, 0.09, 0.13, 0.85 + 0.15 * v_val)
            else:
                ch_txt = sclera_ramp[min(len(sclera_ramp) - 1, int(shade * (len(sclera_ramp) - 1)))]
                cr.set_source_rgba(
                    0.18 + shade * 0.76,
                    0.13 + shade * 0.69,
                    0.13 + shade * 0.66,
                    0.72 + 0.24 * edge_ao,
                )
            cr.move_to(px, py)
            cr.show_text(ch_txt)

    # --- Layer 2: opaque crimson fibrous iris + abyssal black pupil ---
    iris_r = 0.62
    pupil_r = pupil_scale
    iris_px = int(math.ceil(radius * iris_r)) + 6
    i_size = iris_px * 2
    icx = i_size * 0.5
    icy = i_size * 0.5
    iris_surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, i_size, i_size)
    icr = cairo.Context(iris_surf)
    icr.select_font_face("DejaVu Sans Mono", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    icr.set_font_size(8.6)
    iris_ramp = ".:;irsXA253hMHGS#9B&@"

    # Solid dark disc underneath so sclera glyphs don't bleed through the pupil
    icr.set_source_rgba(0.02, 0.0, 0.005, 0.98)
    icr.arc(icx, icy, radius * iris_r * 1.01, 0.0, math.tau)
    icr.fill()

    i_cols = int(i_size / cw)
    i_rows = int(i_size / ch)
    iox = (i_size - i_cols * cw) * 0.5
    ioy = (i_size - i_rows * ch) * 0.5
    for row in range(i_rows):
        py = ioy + (row + 0.82) * ch
        ny = (ioy + (row + 0.5) * ch - icy) / radius
        for col in range(i_cols):
            px = iox + col * cw
            nx = (px + cw * 0.5 - icx) / radius
            r = math.hypot(nx, ny)
            if r < pupil_r or r >= iris_r:
                continue
            ang = math.atan2(ny, nx)
            frac = (r - pupil_r) / max(iris_r - pupil_r, 0.001)
            fiber = (
                0.56
                + 0.24 * math.sin(ang * 23.0 + math.sin(frac * 5.0) * 1.2)
                + 0.18 * math.sin(ang * 41.0 - frac * 2.4)
            )
            coll = math.exp(-((frac - 0.24) ** 2) / 0.004)
            limbus = max(0.0, (frac - 0.78) / 0.22)
            lum = max(0.0, min(1.0, (fiber * 0.80 + coll * 0.45) * (1.0 - limbus * 0.82)))
            ch_txt = iris_ramp[min(len(iris_ramp) - 1, int(lum * (len(iris_ramp) - 1)))]
            red = 0.28 + lum * 0.72
            grn = 0.03 + coll * 0.34 + (lum ** 2.2) * 0.16
            blu = 0.04 + coll * 0.20
            icr.set_source_rgba(red, grn, blu, 0.98)
            icr.move_to(px, py)
            icr.show_text(ch_txt)

    return sclera_surf, iris_surf


class GhostOverlay(Gtk.Window):
    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._state: dict = {"active": False}
        self._shown = False
        self._mon_origin = (0.0, 0.0)
        self._mon_size = (1920.0, 1080.0)
        self._eye_layers: list[tuple[cairo.ImageSurface, cairo.ImageSurface]] = []
        self._rng = random.Random()

        self.set_title("crimson-eye-overlay")
        self.set_decorated(False)
        self.set_app_paintable(True)
        self.set_accept_focus(False)
        self.set_can_focus(False)

        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            self.set_visual(visual)

        GtkLayerShell.init_for_window(self)
        GtkLayerShell.set_namespace(self, "crimson-eye-overlay")
        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)
        GtkLayerShell.set_exclusive_zone(self, -1)
        for edge in (
            GtkLayerShell.Edge.TOP,
            GtkLayerShell.Edge.BOTTOM,
            GtkLayerShell.Edge.LEFT,
            GtkLayerShell.Edge.RIGHT,
        ):
            GtkLayerShell.set_anchor(self, edge, True)

        display = Gdk.Display.get_default()
        if display is not None:
            mon = display.get_primary_monitor() or display.get_monitor(0)
            if mon is not None:
                GtkLayerShell.set_monitor(self, mon)
                geo = mon.get_geometry()
                self._mon_origin = (float(geo.x), float(geo.y))
                self._mon_size = (float(geo.width), float(geo.height))

        # Pre-render sclera + movable iris layers once so all 4 extra eyes track smoothly
        for idx, (_t, _rx, _ry, rad, ps) in enumerate(RAGE_EYES):
            self._eye_layers.append(_build_eye_layers(rad, ps, 900 + idx * 77))

        self.connect("draw", self._on_draw)
        self.connect("realize", self._apply_passthrough)
        self.connect("size-allocate", lambda *_: self._apply_passthrough())

        self.hide()

        self._reader = threading.Thread(target=self._read_stdin, daemon=True)
        self._reader.start()

        GLib.timeout_add(16, self._tick)

    def _apply_passthrough(self, *_args) -> None:
        gdk_win = self.get_window()
        if gdk_win is not None:
            empty = cairo.Region()
            gdk_win.input_shape_combine_region(empty, 0, 0)
            gdk_win.set_pass_through(True)

    def _read_stdin(self) -> None:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            with self._lock:
                self._state = msg
        GLib.idle_add(Gtk.main_quit)

    def _tick(self) -> bool:
        with self._lock:
            active = bool(self._state.get("active", False))

        if active:
            if not self._shown:
                self.show_all()
                self._apply_passthrough()
                self._shown = True
            self.queue_draw()
        elif self._shown:
            self.queue_draw()
            self.hide()
            self._shown = False
        return True

    def _draw_popup(
        self,
        cr: cairo.Context,
        cx: float,
        cy: float,
        w: float,
        h: float,
        title: str,
        message: str,
        big: bool,
        elapsed_since: float,
        rage_progress: float,
        alpha: float,
        attempts: int,
    ) -> None:
        # Snap-in pop animation
        snap = min(1.0, elapsed_since / 0.14)
        scale = 0.72 + 0.28 * (1.0 - (1.0 - snap) ** 3)
        shake = (1.5 + rage_progress * 6.5 + min(attempts, 4) * 1.4)
        jx = self._rng.uniform(-shake, shake)
        jy = self._rng.uniform(-shake * 0.7, shake * 0.7)

        cr.save()
        cr.translate(cx + jx, cy + jy)
        cr.scale(scale, scale)

        x0 = -w * 0.5
        y0 = -h * 0.5

        # Drop shadow
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.62 * alpha)
        cr.rectangle(x0 + 6, y0 + 7, w, h)
        cr.fill()

        # Body (dark CRT obsidian)
        cr.set_source_rgba(0.045, 0.008, 0.012, 0.94 * alpha)
        cr.rectangle(x0, y0, w, h)
        cr.fill()

        # Subtle horizontal scanlines inside popup
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.34 * alpha)
        for sy in range(int(y0 + 28), int(y0 + h), 4):
            cr.rectangle(x0, sy, w, 1.5)
        cr.fill()

        # Header bar (crimson alert)
        bar_h = 26.0
        cr.set_source_rgba(0.72, 0.05, 0.09, 0.95 * alpha)
        cr.rectangle(x0, y0, w, bar_h)
        cr.fill()

        # Double border glow
        cr.set_source_rgba(0.98, 0.16, 0.22, 0.95 * alpha)
        cr.set_line_width(2.0)
        cr.rectangle(x0, y0, w, h)
        cr.stroke()
        cr.set_source_rgba(1.0, 0.45, 0.42, 0.35 * alpha)
        cr.set_line_width(1.0)
        cr.rectangle(x0 - 3, y0 - 3, w + 6, h + 6)
        cr.stroke()

        # Header title + fake locked close button
        cr.select_font_face("DejaVu Sans Mono", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(11.5)
        cr.set_source_rgba(1.0, 0.90, 0.88, alpha)
        cr.move_to(x0 + 10, y0 + 17)
        cr.show_text(title)

        # Fake [X] button (crossed out in dark crimson)
        bx = x0 + w - 22
        by = y0 + 4
        cr.set_source_rgba(0.18, 0.02, 0.04, 0.95 * alpha)
        cr.rectangle(bx, by, 18, 18)
        cr.fill()
        cr.set_source_rgba(1.0, 0.72, 0.70, alpha)
        cr.set_line_width(1.6)
        cr.move_to(bx + 4, by + 4)
        cr.line_to(bx + 14, by + 14)
        cr.move_to(bx + 14, by + 4)
        cr.line_to(bx + 4, by + 14)
        cr.stroke()

        # Main terrifying message (auto-fit width for long usernames + RGB split)
        font_sz = 24.0 if big else 19.0
        cr.set_font_size(font_sz)
        ext = cr.text_extents(message)
        max_tw = w - 28.0
        if ext.width > max_tw and ext.width > 1.0:
            font_sz = max(12.0, font_sz * (max_tw / ext.width))
            cr.set_font_size(font_sz)
            ext = cr.text_extents(message)
        tx = -ext.width * 0.5 - ext.x_bearing
        ty = (bar_h * 0.5) - ext.height * 0.5 - ext.y_bearing

        if rage_progress > 0.35:
            split = 1.8 + rage_progress * 3.0
            cr.set_source_rgba(1.0, 0.10, 0.16, 0.55 * alpha)
            cr.move_to(tx - split, ty)
            cr.show_text(message)
            cr.set_source_rgba(0.95, 0.55, 0.52, 0.35 * alpha)
            cr.move_to(tx + split, ty)
            cr.show_text(message)

        cr.set_source_rgba(1.0, 0.86, 0.84, alpha)
        cr.move_to(tx, ty)
        cr.show_text(message)

        # Tiny pulsing footer bar
        cr.set_font_size(9.5)
        cr.set_source_rgba(0.95, 0.25, 0.30, 0.78 * alpha)
        foot = "[ESC BLOCKED]" if (int(elapsed_since * 6) % 2 == 0) else "[STAY HERE]"
        fext = cr.text_extents(foot)
        cr.move_to(-fext.width * 0.5, y0 + h - 8)
        cr.show_text(foot)

        cr.restore()

    def _draw_rage(self, cr: cairo.Context, state: dict) -> None:
        w, h = self._mon_size
        t = float(state.get("rage_elapsed", 0.0))
        dur = max(0.1, float(state.get("rage_duration", 10.0)))
        attempts = int(state.get("rage_attempts", 1))
        progress = max(0.0, min(1.0, t / dur))

        # Smooth fade-out during final 0.85s (CRT collapse back to calm)
        if t > dur - 0.85:
            fade = max(0.0, (dur - t) / 0.85)
        else:
            fade = 1.0

        # Pulsing crimson dread vignette around screen edges
        pulse = 0.5 + 0.5 * math.sin(t * (4.5 + progress * 9.0))
        edge_alpha = (0.34 + progress * 0.34 + pulse * 0.14) * fade
        vig = cairo.RadialGradient(
            w * 0.5,
            h * 0.5,
            min(w, h) * 0.22,
            w * 0.5,
            h * 0.5,
            math.hypot(w, h) * 0.56,
        )
        vig.add_color_stop_rgba(0.0, 0.16, 0.0, 0.02, 0.06 * fade)
        vig.add_color_stop_rgba(0.55, 0.24, 0.01, 0.03, edge_alpha * 0.55)
        vig.add_color_stop_rgba(1.0, 0.42, 0.02, 0.04, min(0.92, edge_alpha * 1.35))
        cr.set_source(vig)
        cr.rectangle(0, 0, w, h)
        cr.fill()

        # Sudden red impact flash on trigger (0..0.38s)
        if t < 0.38:
            flash = (1.0 - t / 0.38) ** 1.6
            cr.set_source_rgba(0.85, 0.04, 0.08, 0.45 * flash)
            cr.rectangle(0, 0, w, h)
            cr.fill()

        # Local personalization (computed strictly on this machine)
        user_name = str(state.get("user_name") or _get_local_user()).upper()[:14]
        now_dt = datetime.datetime.now()
        clock_str = str(state.get("clock_str") or now_dt.strftime("%H:%M"))
        hour_val = int(state.get("hour", now_dt.hour))
        session_secs = float(state.get("session_secs", 0.0))
        time_msg = _format_time_msg(hour_val, clock_str)
        elapsed_str = _format_elapsed(session_secs)

        # Faint repeating personalized whisper wall creeping across screen edges after 3s
        if t > 3.0:
            wall_a = min(0.22, (t - 3.0) * 0.045) * fade * (0.7 + 0.3 * pulse)
            cr.select_font_face("DejaVu Sans Mono", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(14.0)
            cr.set_source_rgba(0.96, 0.14, 0.18, wall_a)
            phrase = f"I SEE YOU {user_name}   U CANT ESCAPE   "
            for row_y in range(28, int(h), 42):
                # Keep central main eye area cleaner
                if h * 0.22 < row_y < h * 0.78:
                    cr.move_to(14 + self._rng.uniform(-4, 4), row_y)
                    cr.show_text(f"I SEE YOU {user_name}   ")
                    cr.move_to(w - 195 + self._rng.uniform(-4, 4), row_y)
                    cr.show_text("   U CANT ESCAPE")
                else:
                    off = (row_y * 7) % 120
                    cr.move_to(-off + self._rng.uniform(-6, 6), row_y)
                    cr.show_text(phrase * 10)

        # Gaze vector from webcam face tracking (normalized -1..1, mirrored)
        gaze_x = max(-1.0, min(1.0, float(state.get("gaze_x", 0.0))))
        gaze_y = max(-1.0, min(1.0, float(state.get("gaze_y", 0.0))))

        # Spawn extra procedural ASCII eyes — ALL tracking the user's face in 3D!
        for idx, (appear_t, rx, ry, rad, _ps) in enumerate(RAGE_EYES):
            if t < appear_t:
                continue
            sclera_surf, iris_surf = self._eye_layers[idx]
            dt_e = t - appear_t
            e_alpha = min(1.0, dt_e / 0.22) * fade
            # Heavy trembling intensifies near the climax
            amp = 1.8 + progress * 8.5 + (idx == 0) * 1.5
            jx = self._rng.uniform(-amp, amp)
            jy = self._rng.uniform(-amp * 0.7, amp * 0.7)
            scale_y = min(1.0, dt_e / 0.14)  # eyelids snap open
            cx = rx * w + jx
            cy = ry * h + jy

            # 3D convergence: each corner eye subtracts its own screen offset so
            # ALL 5 eyes visibly converge straight onto the user's actual eyes!
            gx_i = max(-1.0, min(1.0, gaze_x - (rx - 0.5) * 0.62))
            gy_i = max(-1.0, min(1.0, gaze_y - (ry - 0.5) * 0.46))
            shift_x = gx_i * rad * 0.46
            shift_y = gy_i * rad * 0.40
            # Foreshorten iris slightly as it wraps around the sphere side
            fx_s = max(0.74, 1.0 - abs(gx_i) * 0.22)
            fy_s = max(0.78, 1.0 - abs(gy_i) * 0.18)

            sw = sclera_surf.get_width()
            sh = sclera_surf.get_height()
            iw = iris_surf.get_width()
            ih = iris_surf.get_height()

            cr.save()
            cr.translate(cx, cy)
            cr.scale(1.0, max(0.08, scale_y))
            # Draw sclera base
            cr.set_source_surface(sclera_surf, -sw * 0.5, -sh * 0.5)
            cr.paint_with_alpha(e_alpha)
            # Clip movable iris cleanly inside the eyeball sphere
            cr.save()
            cr.arc(0.0, 0.0, rad * 0.99, 0.0, math.tau)
            cr.clip()
            cr.translate(shift_x, shift_y)
            cr.scale(fx_s, fy_s)
            cr.set_source_surface(iris_surf, -iw * 0.5, -ih * 0.5)
            cr.paint_with_alpha(e_alpha)
            cr.restore()
            cr.restore()

        # Cascading fake error horror pop-up windows (personalized locally)
        fmt_ctx = {
            "user": user_name,
            "time": clock_str,
            "time_msg": time_msg,
            "elapsed": elapsed_str,
        }
        for appear_t, rx, ry, pw, ph, title, msg, big in RAGE_POPUPS:
            if t < appear_t:
                continue
            self._draw_popup(
                cr,
                rx * w,
                ry * h,
                pw,
                ph,
                title.format(**fmt_ctx),
                msg.format(**fmt_ctx),
                big,
                t - appear_t,
                progress,
                fade,
                attempts,
            )

        # Extra punisher popup if the user keeps hitting Esc/Q/X during rage
        if attempts >= 2:
            self._draw_popup(
                cr,
                w * 0.50,
                h * 0.20,
                340,
                96,
                f"ATTEMPT #{attempts} // {user_name}",
                "STOP TRYING.",
                True,
                max(0.15, t),
                min(1.0, progress + 0.2),
                fade,
                attempts,
            )

        # Random red horizontal CRT tearing bars
        n_bars = int(2 + progress * 9)
        for _ in range(n_bars):
            if self._rng.random() < 0.72:
                by = self._rng.uniform(0, h)
                bh = self._rng.uniform(2, 10 + progress * 22)
                cr.set_source_rgba(
                    0.96,
                    0.08,
                    0.12,
                    self._rng.uniform(0.06, 0.24) * fade,
                )
                cr.rectangle(0, by, w, bh)
                cr.fill()

        # Thin CRT collapse line right at the end (last 0.16s)
        if t > dur - 0.16:
            line_a = max(0.0, (dur - t) / 0.16)
            cr.set_source_rgba(1.0, 0.75, 0.72, 0.85 * line_a)
            cr.rectangle(0, h * 0.5 - 2.0, w, 4.0)
            cr.fill()

    def _on_draw(self, _widget, cr: cairo.Context) -> bool:
        # Clear entire surface to fully transparent
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        with self._lock:
            state = dict(self._state)

        if not state.get("active", False):
            return False

        if state.get("rage", False):
            self._draw_rage(cr, state)
            return False

        if not state.get("show_ghost", True):
            return False

        ox, oy = self._mon_origin
        gx = float(state.get("gx", 0.0)) - ox
        gy = float(state.get("gy", 0.0)) - oy
        intensity = max(0.0, min(1.0, float(state.get("intensity", 1.0))))
        trail = state.get("trail", [])

        # Trailing red afterimages ("ghosts")
        samples = trail[::3]
        n = max(1, len(samples))
        for i, pt in enumerate(samples):
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                continue
            tx = float(pt[0]) - ox
            ty = float(pt[1]) - oy
            alpha = ((i + 1) / n) * 0.45 * intensity
            draw_arrow(
                cr,
                tx,
                ty,
                (0.92, 0.11, 0.18, alpha),
                (0.47, 0.03, 0.07, alpha),
                line_width=1.8,
            )

        # Main lagged ghost cursor
        draw_arrow(
            cr,
            gx,
            gy,
            (1.0, 0.88, 0.88, 0.94),
            (0.92, 0.10, 0.16, 0.92),
            line_width=2.1,
        )
        return False


def main() -> int:
    signal.signal(signal.SIGTERM, lambda *_: GLib.idle_add(Gtk.main_quit))
    signal.signal(signal.SIGINT, lambda *_: GLib.idle_add(Gtk.main_quit))
    GhostOverlay()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
