"""
Aria — Living Flame Physics & Occasional Expressive Ember Hands
Combines:
  - Drag Inertia & Ember Trail: flame tip trails opposite mouse velocity + sheds embers
  - Gravity Drop & Taskbar Bounce: releasing Aria mid-screen drops it softly onto
    the taskbar with a squash-and-stretch landing bounce & sideways floor sparks
  - Ambient Rising Embers: gentle sparks drifting upward off the flame tip
  - Spark Vanish / Bloom: crisp spark-collapse & reveal transition (e.g. fullscreen hide)
  - Occasional Expressive Ember Hands: tiny glowing flame-mitten hands that appear
    ONLY during expressive moments (waving, stretching, cheering, startled shield)
"""

import math
import random
from dataclasses import dataclass
from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QRadialGradient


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


@dataclass
class Ember:
    x: float
    y: float
    vx: float
    vy: float
    at: float
    life: float
    size: float


@dataclass
class PhysicsPose:
    x: float = 0.0
    y: float = 0.0
    sx: float = 1.0
    sy: float = 1.0
    rot: float = 0.0
    flame_lean: float = 0.0
    glow_delta: float = 0.0
    vis_alpha: float = 1.0
    vis_sx: float = 1.0
    vis_sy: float = 1.0


class PhysicsEngine:
    def __init__(
        self,
        enable_physics: bool = True,
        enable_hands: bool = True,
    ) -> None:
        self.enable_physics = enable_physics
        self.enable_hands = enable_hands

        # Drag inertia state
        self._drag_last_pos: Optional[Tuple[float, float]] = None
        self._drag_last_t = 0.0
        self._drag_vx = 0.0
        self._drag_vy = 0.0
        self._drag_lean = 0.0
        self._drag_tilt = 0.0
        self._last_trail_at = 0.0

        # Gravity drop & taskbar bounce state
        self.dropping = False
        self._drop_y = 0.0
        self._drop_vy = 0.0
        self._drop_floor_y = 0.0
        self._bounce_at = -10.0
        self._bounce_dur = 0.48
        self._bounce_strength = 0.0

        # Ambient & floor/trail embers (in local flame coordinates around cx, cy)
        self.embers: List[Ember] = []
        self._next_ambient_at = 0.0

        # Spark vanish / bloom transition (1.0 = visible, 0.0 = hidden)
        self.vis_blend = 1.0
        self._vis_flash_at = -10.0
        self._last_hidden_target = False

        # Occasional Expressive Ember Hands
        # gestures: "wave", "stretch", "cheer", "shield"
        self._hand_gesture: Optional[str] = None
        self._hand_at = -10.0
        self._hand_dur = 0.0

    # ------------------------------------------------------------------
    # Drag Inertia & Drop Bounce Hooks
    # ------------------------------------------------------------------
    def start_drag(self, gx: float, gy: float, now: float) -> None:
        self.dropping = False
        self._drop_vy = 0.0
        self._drag_last_pos = (gx, gy)
        self._drag_last_t = now
        self._drag_vx = 0.0
        self._drag_vy = 0.0

    def update_drag(self, gx: float, gy: float, now: float, h: float) -> None:
        if not self.enable_physics:
            return
        if self._drag_last_pos is None:
            self.start_drag(gx, gy, now)
            return
        dt = max(0.008, now - self._drag_last_t)
        vx = (gx - self._drag_last_pos[0]) / dt
        vy = (gy - self._drag_last_pos[1]) / dt
        self._drag_last_pos = (gx, gy)
        self._drag_last_t = now

        # Smooth drag velocity so motion feels fluid, not jittery
        alpha = 1.0 - math.exp(-dt * 18.0)
        self._drag_vx += (_clamp(vx, -1600.0, 1600.0) - self._drag_vx) * alpha
        self._drag_vy += (_clamp(vy, -1600.0, 1600.0) - self._drag_vy) * alpha

        speed = math.hypot(self._drag_vx, self._drag_vy)
        if speed > 360.0 and (now - self._last_trail_at) >= 0.045:
            self._last_trail_at = now
            # Shed 1-2 fading embers trailing behind drag direction
            count = 2 if speed > 780.0 else 1
            for _ in range(count):
                self.embers.append(
                    Ember(
                        x=random.uniform(-h * 0.14, h * 0.14),
                        y=random.uniform(-h * 0.35, h * 0.05),
                        vx=-self._drag_vx * 0.08 + random.uniform(-22.0, 22.0),
                        vy=-self._drag_vy * 0.08 - random.uniform(18.0, 48.0),
                        at=now,
                        life=random.uniform(0.38, 0.65),
                        size=random.uniform(0.022, 0.036),
                    )
                )

    def end_drag(
        self,
        cur_y: float,
        floor_y: float,
        allow_gravity: bool,
    ) -> None:
        self._drag_last_pos = None
        if self.enable_physics and allow_gravity and (floor_y - cur_y) > 22.0:
            self.dropping = True
            self._drop_y = float(cur_y)
            self._drop_vy = _clamp(self._drag_vy * 0.15, -180.0, 240.0)
            self._drop_floor_y = float(floor_y)

    def cancel_drop(self) -> None:
        self.dropping = False
        self._drop_vy = 0.0

    # ------------------------------------------------------------------
    # Occasional Expressive Ember Hands
    # ------------------------------------------------------------------
    def trigger_hands(self, gesture: str, now: float, duration: float = 1.6) -> None:
        if not self.enable_hands:
            return
        if gesture not in ("wave", "stretch", "cheer", "shield"):
            return
        self._hand_gesture = gesture
        self._hand_at = now
        self._hand_dur = max(0.7, duration)

    # ------------------------------------------------------------------
    # Per-Frame Update
    # ------------------------------------------------------------------
    def step(
        self,
        now: float,
        dt: float,
        h: float,
        is_dragging: bool,
        mood: str,
        power_saver: bool,
        hide_target: bool,
    ) -> Tuple[PhysicsPose, Optional[int]]:
        """
        Advances inertia, gravity drop, ambient embers, spark vanish/bloom, and hands.
        Returns (PhysicsPose, optional_new_window_y_int).
        """
        new_win_y: Optional[int] = None
        x = y = rot = flame_lean = glow_delta = 0.0
        sx = sy = 1.0

        # 1. Spark Vanish / Bloom transition
        if hide_target != self._last_hidden_target:
            self._last_hidden_target = hide_target
            self._vis_flash_at = now
        tgt_vis = 0.0 if hide_target else 1.0
        vis_rate = 1.0 - math.exp(-dt * (12.0 if hide_target else 9.5))
        self.vis_blend += (tgt_vis - self.vis_blend) * vis_rate
        if abs(self.vis_blend - tgt_vis) < 0.01:
            self.vis_blend = tgt_vis

        vb = self.vis_blend
        # Vanish collapses horizontally into a tall bright spark; bloom pops back with tiny overshoot
        vis_sx = _clamp(0.15 + 0.85 * _ease(vb), 0.12, 1.0)
        vis_sy = _clamp(1.38 - 0.38 * _ease(vb) if vb > 0.15 else vb / 0.15 * 1.35, 0.02, 1.4)
        vis_alpha = _clamp(vb * 1.15, 0.0, 1.0)

        # 2. Drag inertia spring decay
        if self.enable_physics:
            if not is_dragging:
                decay = math.exp(-dt * 9.0)
                self._drag_vx *= decay
                self._drag_vy *= decay

            tgt_lean = _clamp(-self._drag_vx / 620.0, -0.75, 0.75)
            tgt_tilt = _clamp(-self._drag_vx / 1450.0, -0.26, 0.26)
            rate = 1.0 - math.exp(-dt * 12.0)
            self._drag_lean += (tgt_lean - self._drag_lean) * rate
            self._drag_tilt += (tgt_tilt - self._drag_tilt) * rate
            flame_lean += self._drag_lean
            rot += self._drag_tilt

            # Vertical drag stretch
            v_stretch = _clamp(-self._drag_vy / 2600.0, -0.10, 0.14)
            sy *= 1.0 + v_stretch
            sx *= 1.0 - v_stretch * 0.65

        # 3. Gravity Drop & Taskbar Bounce
        if self.enable_physics and self.dropping and not is_dragging:
            self._drop_vy += 2450.0 * dt
            self._drop_y += self._drop_vy * dt
            # Slight vertical stretch while falling
            fall_k = _clamp(self._drop_vy / 1500.0, 0.0, 0.18)
            sy *= 1.0 + fall_k
            sx *= 1.0 - fall_k * 0.65

            if self._drop_y >= self._drop_floor_y:
                self._drop_y = self._drop_floor_y
                impact = _clamp(self._drop_vy / 1100.0, 0.30, 1.0)
                self.dropping = False
                self._drop_vy = 0.0
                self._bounce_at = now
                self._bounce_strength = impact
                # 3-4 sideways floor sparks on landing
                for side in (-1.0, 1.0, -0.6, 0.6):
                    self.embers.append(
                        Ember(
                            x=side * h * 0.10,
                            y=h * 0.24,
                            vx=side * random.uniform(45.0, 95.0) * impact,
                            vy=-random.uniform(24.0, 58.0) * impact,
                            at=now,
                            life=random.uniform(0.32, 0.55),
                            size=random.uniform(0.022, 0.032),
                        )
                    )
            new_win_y = int(round(self._drop_y))

        # Landing squash-and-stretch rebound
        be = now - self._bounce_at
        if 0.0 <= be < self._bounce_dur:
            bk = be / self._bounce_dur
            osc = math.exp(-bk * 6.5) * math.cos(bk * math.pi * 2.4)
            amp = 0.24 * self._bounce_strength
            sx *= 1.0 + amp * osc
            sy *= 1.0 - amp * osc
            y += h * 0.06 * max(0.0, osc) * self._bounce_strength
            glow_delta += 0.14 * (1.0 - bk) * self._bounce_strength

        # 4. Gentle Ambient Rising Embers (skipped in sleep, hidden, or Power Saver mode)
        if (
            self.enable_physics
            and not power_saver
            and not hide_target
            and mood != "sleep"
            and now >= self._next_ambient_at
        ):
            interval = (
                random.uniform(0.35, 0.70) if mood in ("cpu", "music")
                else random.uniform(1.1, 2.3)
            )
            self._next_ambient_at = now + interval
            self.embers.append(
                Ember(
                    x=random.uniform(-h * 0.16, h * 0.16),
                    y=-h * random.uniform(0.28, 0.44),
                    vx=random.uniform(-14.0, 14.0),
                    vy=-random.uniform(26.0, 54.0),
                    at=now,
                    life=random.uniform(0.85, 1.45),
                    size=random.uniform(0.018, 0.030),
                )
            )

        # Advance active embers & prune expired
        alive: List[Ember] = []
        for em in self.embers:
            if now - em.at < em.life:
                em.x += em.vx * dt + math.sin(now * 5.0 + em.at * 7.0) * 6.0 * dt
                em.y += em.vy * dt
                em.vx *= math.exp(-dt * 2.2)
                alive.append(em)
        self.embers = alive[-24:]

        # Expire finished hand gesture
        if self._hand_gesture is not None and (now - self._hand_at) >= self._hand_dur:
            self._hand_gesture = None

        return (
            PhysicsPose(
                x=x,
                y=y,
                sx=sx,
                sy=sy,
                rot=rot,
                flame_lean=flame_lean,
                glow_delta=glow_delta,
                vis_alpha=vis_alpha,
                vis_sx=vis_sx,
                vis_sy=vis_sy,
            ),
            new_win_y,
        )

    # ------------------------------------------------------------------
    # Rendering: Embers, Spark Vanish Flash & Occasional Ember Hands
    # ------------------------------------------------------------------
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
        # 1. Ambient, trail, and floor-bounce embers
        if self.embers and self.vis_blend > 0.08:
            p.save()
            p.translate(cx, cy)
            p.setPen(Qt.NoPen)
            bright = _mix(base_col, (1.0, 0.96, 0.82), 0.65)
            for em in self.embers:
                k = (now - em.at) / em.life
                if 0.0 <= k < 1.0:
                    alpha = math.sin(min(k / 0.15, 1.0) * math.pi * 0.5) * (1.0 - k) * self.vis_blend
                    rad = max(1.1, h * em.size * (1.0 - k * 0.45))
                    p.setBrush(_qcolor(base_col, alpha * 0.35))
                    p.drawEllipse(QPointF(em.x, em.y), rad * 2.0, rad * 2.0)
                    p.setBrush(_qcolor(bright, alpha * 0.95))
                    p.drawEllipse(QPointF(em.x, em.y), rad, rad)
            p.restore()

        # 2. Occasional Expressive Ember Hands (floating soft flame-mitten orbs)
        if self.enable_hands and self._hand_gesture and self.vis_blend > 0.25:
            self._draw_hands(p, cx, cy, r, h, base_col, now)

        # 3. Crisp spark pop during Vanish / Bloom
        fe = now - self._vis_flash_at
        if 0.0 <= fe < 0.28:
            fk = fe / 0.28
            rad = r * (0.35 + math.sin(fk * math.pi) * 0.95)
            alpha = (1.0 - fk) * 0.85
            p.save()
            p.setPen(Qt.NoPen)
            grad = QRadialGradient(cx, cy - r * 0.15, rad)
            grad.setColorAt(0.0, QColor(255, 252, 235, int(240 * alpha)))
            grad.setColorAt(0.55, _qcolor(base_col, 0.55 * alpha))
            grad.setColorAt(1.0, _qcolor(base_col, 0.0))
            p.setBrush(grad)
            p.drawEllipse(QPointF(cx, cy - r * 0.15), rad, rad)
            p.restore()

    def _draw_hands(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        r: float,
        h: float,
        base_col: Tuple[float, float, float],
        now: float,
    ) -> None:
        e = now - self._hand_at
        if e < 0.0 or e >= self._hand_dur:
            return
        k = e / self._hand_dur
        # Smooth pop-in and fade-out envelope
        fade_in = _ease(min(1.0, k / 0.18))
        fade_out = _ease(min(1.0, (1.0 - k) / 0.22))
        env = fade_in * fade_out * self.vis_blend
        if env <= 0.02:
            return

        g = self._hand_gesture
        core_col = _mix(base_col, (1.0, 0.96, 0.84), 0.62)
        palm_r = r * 0.22 * (0.75 + 0.25 * fade_in)

        def draw_mitten(hx: float, hy: float, angle_deg: float, side: float) -> None:
            p.save()
            p.translate(cx + hx, cy + hy)
            p.rotate(angle_deg)
            p.setPen(Qt.NoPen)

            # Soft outer glow
            p.setBrush(_qcolor(base_col, 0.30 * env))
            p.drawEllipse(QPointF(0.0, 0.0), palm_r * 1.75, palm_r * 1.95)

            # Main soft rounded mitten palm
            p.setBrush(_qcolor(base_col, 0.92 * env))
            p.drawEllipse(QPointF(0.0, 0.0), palm_r * 0.95, palm_r * 1.15)
            # Little thumb nub on the inner side
            p.drawEllipse(QPointF(-side * palm_r * 0.72, palm_r * 0.12), palm_r * 0.44, palm_r * 0.56)

            # Bright warm ember core inside palm
            p.setBrush(_qcolor(core_col, 0.88 * env))
            p.drawEllipse(QPointF(0.0, palm_r * 0.06), palm_r * 0.56, palm_r * 0.68)
            p.restore()

        if g == "wave":
            # Right hand pops out and waves cheerfully
            wag = math.sin(e * 15.0)
            hx = r * (1.08 + 0.12 * wag)
            hy = r * (0.12 - 0.16 * abs(wag))
            draw_mitten(hx, hy, 22.0 + wag * 26.0, side=1.0)

        elif g == "stretch":
            # Both hands stretch high up overhead
            lift = math.sin(k * math.pi)
            for side in (-1.0, 1.0):
                hx = side * r * (0.68 + 0.12 * lift)
                hy = -r * (0.85 + 0.45 * lift)
                draw_mitten(hx, hy, side * (-16.0 - 10.0 * lift), side=side)

        elif g == "cheer":
            # Both hands pump happily on the sides
            bob = abs(math.sin(e * 10.5))
            for side in (-1.0, 1.0):
                hx = side * r * (1.05 + 0.10 * bob)
                hy = -r * (0.15 + 0.36 * bob)
                draw_mitten(hx, hy, side * (14.0 + 18.0 * bob), side=side)

        elif g == "shield":
            # Both hands pop up defensively near cheeks/eyes
            tremble = math.sin(e * 26.0) * r * 0.04
            for side in (-1.0, 1.0):
                hx = side * r * 0.78 + tremble
                hy = r * 0.18
                draw_mitten(hx, hy, side * -18.0, side=side)
