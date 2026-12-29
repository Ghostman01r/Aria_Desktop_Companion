"""
Aria — Cursor-Dodge Mini-Game Suite (3 Random Modes)
Drop-in module for AriaCompanion (zero external pip dependencies).

Three mini-games randomly chosen each round:
  1. "tag"     — Catch the Flame (Classic 20s Tag)
  2. "stamina" — Tire Out the Ember (Herding + Stamina Bar; glancing clicks drain stamina)
  3. "boss"    — 3-Round Flame Boss (3 catches, escalating speed + Spark Blink juke)

Activation:
  - Ctrl + Left-Click on Aria
  - 5th-Poke Escalation (chase & click Aria within 4.5s after the 4-poke flee)

Safety Exits:
  - Right-Click Aria, press Esc, stop moving the mouse for 5s, or enter Sleep/Fullscreen.
"""

import math
import random
from dataclasses import dataclass
from typing import List, Optional, Tuple

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QRadialGradient

GAME_MODES = ("tag", "stamina", "boss")

START_QUIPS = {
    "tag": [
        "Tag! Catch me in 20 seconds, boss!",
        "Catch the Flame—20s on the clock! Try me!",
        "Bet you can't click me before 20s runs out!",
    ],
    "stamina": [
        "Tire me out first! Herd me till I'm panting!",
        "Full energy! Chase me down to drain my stamina!",
        "Too fast right now—wear my flame down first!",
    ],
    "boss": [
        "Boss Mode! Catch me 3 times—watch out for Phase 3!",
        "3-Round Flame Boss! Let's see your aim, boss!",
        "Three hits to win—I'm turning up the heat!",
    ],
}

WIN_QUIPS = [
    "Okay, okay—you got me in {sec:.1f}s!",
    "Caught in {sec:.1f}s! Quick reflexes, boss.",
    "Phew! Victory is yours ({sec:.1f}s)!",
]

LOSE_QUIPS = [
    "Too slow, boss! Flame stays undefeated!",
    "Time's up! Can't catch fire that easily!",
    "Better luck next round—my sparks are too quick!",
]

TAUNT_QUIPS = [
    "Missed me!",
    "Too slow!",
    "Over here!",
    "Nice try, boss!",
]

BLINK_QUIPS = [
    "*Poof!* Spark Blink!",
    "Thought you had me cornered?",
    "Too close—blinked out!",
]


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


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
class _TrailSpark:
    x: float
    y: float
    vx: float
    vy: float
    at: float
    life: float
    size: float


@dataclass
class GamePose:
    x: float = 0.0
    y: float = 0.0
    sx: float = 1.0
    sy: float = 1.0
    rot: float = 0.0
    flame_lean: float = 0.0
    glow_delta: float = 0.0
    happy_boost: float = 0.0
    wide_boost: float = 0.0


class GameEngine:
    """
    Self-contained cursor-dodging mini-game controller.
    Produces a GamePose compatible with ComposedPose, returns target window
    coordinates while active, and draws a compact Bento-style HUD pill under Aria.
    """

    def __init__(self) -> None:
        self.active = False
        self.mode: str = "tag"
        self._last_mode: Optional[str] = None

        # Round timing & safety auto-exit
        self._start_at = 0.0
        self._duration = 20.0
        self._last_mouse_active_at = 0.0
        self._idle_cancel_sec = 5.0

        # 5th-poke escalation window (opened after 4-poke flee)
        self._flee_window_until = 0.0

        # Continuous window position & velocity while dodging
        self._wx = 0.0
        self._wy = 0.0
        self._vx = 0.0
        self._vy = 0.0
        self._lean = 0.0
        self._tilt = 0.0
        self._juke_sign = 1.0
        self._next_juke_flip = 0.0
        self._last_taunt_at = 0.0
        self._cursor_near_blend = 0.0

        # Mode 2: Stamina Herding state
        self.stamina = 1.0
        self._exhausted_until = 0.0

        # Mode 3: 3-Round Boss state
        self.boss_hits = 0
        self.boss_target_hits = 3
        self._last_blink_at = -10.0
        self._blink_fx_at = -10.0
        self._hit_flash_at = -10.0

        # Sprint trail embers (local coordinates around cx, cy)
        self._trails: List[_TrailSpark] = []
        self._last_trail_at = 0.0

        # Session personal best (fastest catch in seconds, per mode)
        self.best_times: dict = {}

    # ------------------------------------------------------------------
    # Activation & 5th-Poke Escalation
    # ------------------------------------------------------------------
    def mark_four_poke_flee(self, now: float, window_sec: float = 4.5) -> None:
        """Call right after Aria's 4-poke flee to open the 5th-poke chase window."""
        self._flee_window_until = now + window_sec

    def consume_fifth_poke(self, now: float) -> bool:
        """Returns True if the user chased Aria down within the 5th-poke window."""
        if not self.active and now <= self._flee_window_until:
            self._flee_window_until = 0.0
            return True
        return False

    def start(
        self,
        now: float,
        win_x: int,
        win_y: int,
        mode: Optional[str] = None,
        via_poke: bool = False,
    ) -> dict:
        """Starts a random (or explicit) mini-game and returns an event payload."""
        if mode in GAME_MODES:
            chosen = mode
        else:
            pool = [m for m in GAME_MODES if m != self._last_mode]
            chosen = random.choice(pool) if pool else random.choice(GAME_MODES)

        self.active = True
        self.mode = chosen
        self._last_mode = chosen
        self._flee_window_until = 0.0

        self._start_at = now
        self._last_mouse_active_at = now
        self._duration = 20.0 if chosen == "tag" else 35.0

        self._wx = float(win_x)
        self._wy = float(win_y)
        self._vx = 0.0
        self._vy = 0.0
        self._lean = 0.0
        self._tilt = 0.0
        self._juke_sign = random.choice((-1.0, 1.0))
        self._next_juke_flip = now + random.uniform(1.4, 2.8)
        self._last_taunt_at = now + 2.5

        self.stamina = 1.0
        self._exhausted_until = 0.0
        self.boss_hits = 0
        self._last_blink_at = -10.0
        self._blink_fx_at = -10.0
        self._hit_flash_at = -10.0
        self._trails.clear()

        speech = random.choice(START_QUIPS[chosen])
        if via_poke:
            speech = f"Oh, you wanna race? {speech}"

        labels = {
            "tag": "Catch the Flame (20s)",
            "stamina": "Tire Out the Ember",
            "boss": "3-Round Flame Boss",
        }
        return {
            "type": "start",
            "mode": chosen,
            "label": labels[chosen],
            "speech": speech,
            "hand": "wave",
        }

    def cancel(self, reason: str = "Stopped game") -> Optional[dict]:
        if not self.active:
            return None
        self.active = False
        self._vx = self._vy = 0.0
        return {
            "type": "cancel",
            "reason": reason,
            "speech": "Catch you next time, boss!",
        }

    # ------------------------------------------------------------------
    # Catch / Click Handling
    # ------------------------------------------------------------------
    def on_clicked(self, now: float, screen_rect: QRect, win_w: int, win_h: int) -> Optional[dict]:
        """Call when the user left-clicks Aria during an active game."""
        if not self.active:
            return None

        self._last_mouse_active_at = now
        elapsed = now - self._start_at

        # --- Mode 1: Classic 20s Tag -> instant win! ---
        if self.mode == "tag":
            return self._finish_win(elapsed)

        # --- Mode 2: Stamina Herding ---
        if self.mode == "stamina":
            is_tired = now < self._exhausted_until or self.stamina <= 0.16
            if is_tired:
                return self._finish_win(elapsed)
            # Glancing ninja-click! Drain a big chunk of stamina & dash away
            self.stamina = max(0.0, self.stamina - 0.36)
            self._hit_flash_at = now
            if self.stamina <= 0.02:
                self._exhausted_until = now + 3.6
                return {
                    "type": "exhausted",
                    "speech": "*Huff... puff...* Okay, I'm out of breath!",
                    "hand": "shield",
                }
            # Kick Aria away with a cheeky burst
            ang = random.uniform(0.0, 2.0 * math.pi)
            self._vx += math.cos(ang) * 780.0
            self._vy += math.sin(ang) * 780.0
            return {
                "type": "hit",
                "speech": "Whoa—glancing hit! Wear my stamina down!",
                "hand": "shield",
            }

        # --- Mode 3: 3-Round Flame Boss ---
        if self.mode == "boss":
            self.boss_hits += 1
            self._hit_flash_at = now
            if self.boss_hits >= self.boss_target_hits:
                return self._finish_win(elapsed)

            # Dash/juke away for next phase
            if self.boss_hits == 1:
                ang = random.uniform(0.0, 2.0 * math.pi)
                self._vx = math.cos(ang) * 920.0
                self._vy = math.sin(ang) * 920.0
                return {
                    "type": "hit",
                    "hits": self.boss_hits,
                    "speech": "Hit 1/3! Warm-up's over—speeding up!",
                    "hand": "shield",
                }
            else:
                # Entering Phase 3 (2/3 hits): immediate Spark Blink!
                self._spark_blink(now, screen_rect, win_w, win_h, QPoint(int(self._wx), int(self._wy)))
                return {
                    "type": "blink",
                    "hits": self.boss_hits,
                    "speech": "Hit 2/3! Spark Blink unlocked—catch me now!",
                    "hand": "cheer",
                }

        return None

    def _finish_win(self, elapsed: float) -> dict:
        self.active = False
        self._vx = self._vy = 0.0
        prev_best = self.best_times.get(self.mode)
        is_pb = prev_best is None or elapsed < prev_best
        if is_pb:
            self.best_times[self.mode] = elapsed
        speech = random.choice(WIN_QUIPS).format(sec=elapsed)
        if is_pb and prev_best is not None:
            speech += " New best!"
        return {
            "type": "win",
            "mode": self.mode,
            "elapsed": elapsed,
            "is_pb": is_pb,
            "speech": speech,
            "hand": "cheer",
        }

    def _finish_lose(self) -> dict:
        self.active = False
        self._vx = self._vy = 0.0
        return {
            "type": "lose",
            "mode": self.mode,
            "speech": random.choice(LOSE_QUIPS),
            "hand": "cheer",
        }

    def _spark_blink(
        self,
        now: float,
        screen_rect: QRect,
        win_w: int,
        win_h: int,
        cursor_pos: QPoint,
    ) -> None:
        """Teleports Aria ~260-380 px away from the cursor to an open screen spot."""
        self._last_blink_at = now
        self._blink_fx_at = now
        self._vx *= 0.25
        self._vy *= 0.25

        # Pick the best candidate spot far from the cursor inside safe bounds
        min_x = screen_rect.left() - 30
        max_x = screen_rect.right() - win_w + 30
        min_y = screen_rect.top() - 40
        max_y = screen_rect.bottom() - win_h + 24

        best_pt = (self._wx, self._wy)
        best_dist = -1.0
        for _ in range(8):
            cx = random.uniform(min_x, max(min_x + 1, max_x))
            cy = random.uniform(min_y, max(min_y + 1, max_y))
            d = math.hypot((cx + win_w * 0.5) - cursor_pos.x(), (cy + win_h * 0.65) - cursor_pos.y())
            if d > best_dist:
                best_dist = d
                best_pt = (cx, cy)
        self._wx, self._wy = best_pt

    # ------------------------------------------------------------------
    # Per-Frame Update
    # ------------------------------------------------------------------
    def step(
        self,
        now: float,
        dt: float,
        h: float,
        win_pos: QPoint,
        center: QPointF,
        win_w: int,
        win_h: int,
        cursor_pos: QPoint,
        screen_rect: QRect,
        mouse_move_px: float,
    ) -> Tuple[GamePose, Optional[Tuple[int, int]], Optional[dict]]:
        """
        Advances dodge steering, stamina/boss rules, trail sparks, and safety exits.
        Returns (GamePose, optional_(new_x, new_y), optional_event_dict).
        """
        # Advance & prune trail sparks even briefly after round ends
        alive: List[_TrailSpark] = []
        for sp in self._trails:
            if now - sp.at < sp.life:
                sp.x += sp.vx * dt
                sp.y += sp.vy * dt
                sp.vx *= math.exp(-dt * 3.0)
                alive.append(sp)
        self._trails = alive[-22:]

        if not self.active:
            self._lean *= math.exp(-dt * 10.0)
            self._tilt *= math.exp(-dt * 10.0)
            self._cursor_near_blend *= math.exp(-dt * 8.0)
            return GamePose(flame_lean=self._lean, rot=self._tilt), None, None

        event: Optional[dict] = None
        elapsed = now - self._start_at

        # 1. Safety idle auto-exit (5s with no mouse movement)
        if mouse_move_px >= 2.0:
            self._last_mouse_active_at = now
        elif (now - self._last_mouse_active_at) >= self._idle_cancel_sec:
            return GamePose(), None, self.cancel("Ended game (mouse idle)")

        # 2. Time-up check
        if elapsed >= self._duration:
            return GamePose(), None, self._finish_lose()

        # Sync if window was nudged externally
        if math.hypot(self._wx - win_pos.x(), self._wy - win_pos.y()) > 45.0:
            self._wx = float(win_pos.x())
            self._wy = float(win_pos.y())

        # Flip playful weave direction every 1.4-2.8s
        if now >= self._next_juke_flip:
            self._juke_sign *= -1.0
            self._next_juke_flip = now + random.uniform(1.4, 2.8)

        # Current flame center in global screen space
        fx = self._wx + center.x()
        fy = self._wy + center.y()
        dx = fx - float(cursor_pos.x())
        dy = fy - float(cursor_pos.y())
        dist = math.hypot(dx, dy)

        # Determine speed profile based on active game mode
        is_exhausted = False
        if self.mode == "stamina":
            if now < self._exhausted_until:
                is_exhausted = True
                self.stamina = 0.0
            elif self._exhausted_until > 0.0 and now >= self._exhausted_until:
                # Caught second wind!
                self._exhausted_until = 0.0
                self.stamina = 0.48
                event = {"type": "taunt", "speech": "Caught my breath—round two!"}
            else:
                if dist < 230.0:
                    # Being actively chased drains stamina (faster when closer)
                    drain = 0.16 + 0.16 * _clamp(1.0 - dist / 230.0, 0.0, 1.0)
                    self.stamina = max(0.0, self.stamina - drain * dt)
                    if self.stamina <= 0.001:
                        self._exhausted_until = now + 3.6
                        is_exhausted = True
                        event = {
                            "type": "exhausted",
                            "speech": "*Huff... puff...* Okay, too fast—I'm tired!",
                            "hand": "shield",
                        }
                else:
                    # Slight recovery if player backs off
                    self.stamina = min(1.0, self.stamina + 0.055 * dt)

        if self.mode == "tag":
            flee_radius = 195.0
            max_speed = 640.0
            accel = 2850.0
        elif self.mode == "stamina":
            if is_exhausted:
                flee_radius = 120.0
                max_speed = 135.0
                accel = 700.0
            else:
                flee_radius = 225.0
                max_speed = 540.0 + 340.0 * self.stamina
                accel = 2400.0 + 1300.0 * self.stamina
        else:  # boss
            phase_mult = 1.0 + 0.19 * self.boss_hits
            flee_radius = 190.0 + 18.0 * self.boss_hits
            max_speed = 610.0 * phase_mult
            accel = 2750.0 * phase_mult

        # Safe screen bounds for the flame center (keeps Aria fully visible & clickable)
        pad_x = max(54.0, h * 0.55)
        pad_top = max(62.0, h * 0.72)
        pad_bot = max(46.0, h * 0.45)
        left_b = float(screen_rect.left()) + pad_x
        right_b = float(screen_rect.right()) - pad_x
        top_b = float(screen_rect.top()) + pad_top
        bot_b = float(screen_rect.bottom()) - pad_bot

        # Boss Phase 3 Spark Blink when cornered!
        near_wall = (
            (fx - left_b) < 75.0
            or (right_b - fx) < 75.0
            or (fy - top_b) < 75.0
            or (bot_b - fy) < 75.0
        )
        if (
            self.mode == "boss"
            and self.boss_hits >= 2
            and dist < 115.0
            and near_wall
            and (now - self._last_blink_at) >= 2.6
        ):
            self._spark_blink(now, screen_rect, win_w, win_h, cursor_pos)
            event = {
                "type": "blink",
                "speech": random.choice(BLINK_QUIPS),
                "hand": "wave",
            }
            fx = self._wx + center.x()
            fy = self._wy + center.y()
            dx = fx - float(cursor_pos.x())
            dy = fy - float(cursor_pos.y())
            dist = math.hypot(dx, dy)

        # 3. Steering Forces (Cursor Repulsion + Corner-Escape Wall Slide)
        ax = 0.0
        ay = 0.0
        near_factor = _clamp(1.0 - dist / max(flee_radius, 1.0), 0.0, 1.0)
        self._cursor_near_blend += (near_factor - self._cursor_near_blend) * (1.0 - math.exp(-dt * 10.0))

        if dist < flee_radius:
            if dist < 1.0:
                ux, uy = random.choice(((1.0, 0.0), (-1.0, 0.0), (0.0, -1.0)))
            else:
                ux, uy = dx / dist, dy / dist

            # Base radial flee + playful perpendicular weave so movement curves organically
            push = (0.45 + 0.55 * near_factor) * accel
            perp_x, perp_y = -uy * self._juke_sign, ux * self._juke_sign
            weave = 0.28 * push * math.sin(now * 4.2)
            ax += ux * push + perp_x * weave
            ay += uy * push + perp_y * weave

            # Corner-escape: if near any wall, steer strongly inward & slide tangentially past cursor
            wall_zone = 125.0
            wx_push = 0.0
            wy_push = 0.0
            if (fx - left_b) < wall_zone:
                wx_push += (1.0 - (fx - left_b) / wall_zone)
            if (right_b - fx) < wall_zone:
                wx_push -= (1.0 - (right_b - fx) / wall_zone)
            if (fy - top_b) < wall_zone:
                wy_push += (1.0 - (fy - top_b) / wall_zone)
            if (bot_b - fy) < wall_zone:
                wy_push -= (1.0 - (bot_b - fy) / wall_zone)

            if wx_push != 0.0 or wy_push != 0.0:
                ax += wx_push * accel * 1.15
                ay += wy_push * accel * 1.15
                # Add a decisive slide toward screen center when squeezed into a corner
                cx_scr = float(screen_rect.center().x())
                cy_scr = float(screen_rect.center().y())
                to_c_x, to_c_y = cx_scr - fx, cy_scr - fy
                tc_len = max(1.0, math.hypot(to_c_x, to_c_y))
                ax += (to_c_x / tc_len) * accel * 0.65
                ay += (to_c_y / tc_len) * accel * 0.65
        else:
            # Playful idle taunt hop when cursor is far away
            if not is_exhausted and (now - self._last_taunt_at) >= 4.2 and dist > flee_radius + 85.0:
                self._last_taunt_at = now
                if event is None and random.random() < 0.55:
                    event = {
                        "type": "taunt",
                        "speech": random.choice(TAUNT_QUIPS),
                        "hand": "wave",
                    }

        # Integrate velocity with smooth damping & speed cap
        self._vx += ax * dt
        self._vy += ay * dt
        drag = math.exp(-dt * (5.5 if dist >= flee_radius else 3.2))
        self._vx *= drag
        self._vy *= drag

        speed = math.hypot(self._vx, self._vy)
        if speed > max_speed:
            scale = max_speed / speed
            self._vx *= scale
            self._vy *= scale
            speed = max_speed

        # Advance window coordinates & bounce softly off screen edges
        self._wx += self._vx * dt
        self._wy += self._vy * dt

        min_wx = left_b - center.x()
        max_wx = right_b - center.x()
        min_wy = top_b - center.y()
        max_wy = bot_b - center.y()

        if self._wx < min_wx:
            self._wx = min_wx
            self._vx = abs(self._vx) * 0.55
        elif self._wx > max_wx:
            self._wx = max_wx
            self._vx = -abs(self._vx) * 0.55

        if self._wy < min_wy:
            self._wy = min_wy
            self._vy = abs(self._vy) * 0.55
        elif self._wy > max_wy:
            self._wy = max_wy
            self._vy = -abs(self._vy) * 0.55

        # Shed sprint ember trail when dashing fast
        if speed > 210.0 and (now - self._last_trail_at) >= 0.045:
            self._last_trail_at = now
            self._trails.append(
                _TrailSpark(
                    x=random.uniform(-h * 0.14, h * 0.14),
                    y=random.uniform(-h * 0.25, h * 0.12),
                    vx=-self._vx * 0.10 + random.uniform(-18.0, 18.0),
                    vy=-self._vy * 0.10 - random.uniform(15.0, 40.0),
                    at=now,
                    life=random.uniform(0.32, 0.55),
                    size=random.uniform(0.022, 0.036),
                )
            )

        # Build expressive GamePose
        tgt_lean = _clamp(-self._vx / 520.0, -0.78, 0.78)
        tgt_tilt = _clamp(-self._vx / 1300.0, -0.26, 0.26)
        rate = 1.0 - math.exp(-dt * 14.0)
        self._lean += (tgt_lean - self._lean) * rate
        self._tilt += (tgt_tilt - self._tilt) * rate

        sx = sy = 1.0
        y_off = 0.0
        glow_delta = 0.22 + 0.14 * self._cursor_near_blend
        happy_boost = 0.0
        wide_boost = 0.55 * self._cursor_near_blend

        if is_exhausted:
            pant = math.sin(now * 10.5) * 0.075
            sx += pant
            sy -= pant
            y_off += h * 0.03 * abs(math.sin(now * 5.2))
            glow_delta = -0.18
            wide_boost = 0.35
        else:
            # Energetic little sprint bounce
            hop = abs(math.sin(now * (7.5 + 0.008 * speed))) * _clamp(speed / 450.0, 0.15, 1.0)
            y_off -= h * 0.065 * hop
            happy_boost = 0.65 * (1.0 - self._cursor_near_blend)

        pose = GamePose(
            y=y_off,
            sx=sx,
            sy=sy,
            rot=self._tilt,
            flame_lean=self._lean,
            glow_delta=glow_delta,
            happy_boost=happy_boost,
            wide_boost=wide_boost,
        )
        return pose, (int(round(self._wx)), int(round(self._wy))), event

    # ------------------------------------------------------------------
    # Look & Overlay Rendering (Compact Bento HUD Pill + Blink Ring)
    # ------------------------------------------------------------------
    def apply_to_look(self, look) -> None:
        if not self.active:
            return
        if self.mode == "stamina" and self.stamina <= 0.02:
            look.lid = _clamp(look.lid + 0.36, 0.0, 0.85)
            look.sat = _clamp(look.sat + 0.22, 0.0, 0.90)
            return
        # Bright fired-up competitive orange-gold glow
        look.cool = 0.0
        look.warm = _clamp(look.warm + 0.38, 0.0, 1.0)
        if self.mode == "boss" and self.boss_hits >= 2:
            look.red = _clamp(look.red + 0.30, 0.0, 1.0)

    def draw_overlays(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        r: float,
        h: float,
        base_col: Tuple[float, float, float],
        now: float,
    ) -> None:
        # 1. Sprint ember trail
        if self._trails:
            p.save()
            p.translate(cx, cy)
            p.setPen(Qt.NoPen)
            bright = _mix(base_col, (1.0, 0.97, 0.84), 0.70)
            for sp in self._trails:
                k = (now - sp.at) / sp.life
                if 0.0 <= k < 1.0:
                    alpha = (1.0 - k) * 0.92
                    rad = max(1.2, h * sp.size * (1.0 - k * 0.45))
                    p.setBrush(_qcolor(base_col, alpha * 0.35))
                    p.drawEllipse(QPointF(sp.x, sp.y), rad * 2.0, rad * 2.0)
                    p.setBrush(_qcolor(bright, alpha))
                    p.drawEllipse(QPointF(sp.x, sp.y), rad, rad)
            p.restore()

        # 2. Spark Blink / Hit ring flash
        for fx_at, ring_col in (
            (self._blink_fx_at, QColor(56, 189, 248)),
            (self._hit_flash_at, QColor(253, 224, 71)),
        ):
            fe = now - fx_at
            if 0.0 <= fe < 0.36:
                fk = fe / 0.36
                rad = r * (0.9 + fk * 1.9)
                alpha = int(235 * (1.0 - fk))
                p.save()
                col = QColor(ring_col.red(), ring_col.green(), ring_col.blue(), alpha)
                p.setPen(QPen(col, max(1.8, h * 0.032 * (1.0 - fk * 0.5))))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(cx, cy - r * 0.1), rad, rad)
                p.restore()

        if not self.active:
            return

        # 3. Compact Dark Bento HUD Pill below Aria
        remaining = max(0.0, self._duration - (now - self._start_at))
        pill_w = 112.0
        pill_h = 26.0
        px = cx - pill_w * 0.5
        py = cy + r * 1.18
        rect = QRectF(px, py, pill_w, pill_h)

        p.save()
        if self.mode == "stamina" and now < self._exhausted_until:
            pulse = 0.5 + 0.5 * math.sin(now * 14.0)
            border_col = QColor(253, 224, 71, int(190 + 65 * pulse))
            bar_col = QColor(253, 224, 71)
            label = "TIRED! CATCH!"
            bar_frac = _clamp((self._exhausted_until - now) / 3.6, 0.0, 1.0)
        elif self.mode == "stamina":
            border_col = QColor(249, 115, 22, 200)
            bar_col = (
                QColor(34, 197, 94) if self.stamina > 0.55
                else QColor(249, 115, 22) if self.stamina > 0.25
                else QColor(239, 68, 68)
            )
            label = f"HERD · {int(round(self.stamina * 100))}%"
            bar_frac = self.stamina
        elif self.mode == "boss":
            border_col = QColor(34, 211, 238, 210) if self.boss_hits >= 2 else QColor(249, 115, 22, 210)
            bar_col = QColor(34, 211, 238) if self.boss_hits >= 2 else QColor(249, 115, 22)
            pips = "●" * self.boss_hits + "○" * (self.boss_target_hits - self.boss_hits)
            label = f"BOSS {pips} {int(math.ceil(remaining))}s"
            bar_frac = _clamp(remaining / self._duration, 0.0, 1.0)
        else:  # tag
            border_col = QColor(249, 115, 22, 210)
            bar_col = QColor(249, 115, 22) if remaining > 5.0 else QColor(239, 68, 68)
            label = f"TAG · {remaining:.1f}s"
            bar_frac = _clamp(remaining / self._duration, 0.0, 1.0)

        p.setPen(QPen(border_col, 1.1))
        p.setBrush(QColor(15, 18, 26, 232))
        p.drawRoundedRect(rect, 8.0, 8.0)

        p.setFont(QFont("Segoe UI", 8, QFont.DemiBold))
        p.setPen(QColor(244, 244, 245))
        p.drawText(QRectF(px + 6, py + 2, pill_w - 12, 14), int(Qt.AlignCenter), label)

        # Micro progress bar inside bottom of pill
        bar_bg = QRectF(px + 8, py + 18, pill_w - 16, 4.0)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(39, 45, 62))
        p.drawRoundedRect(bar_bg, 2.0, 2.0)
        if bar_frac > 0.01:
            bar_fg = QRectF(px + 8, py + 18, (pill_w - 16) * bar_frac, 4.0)
            p.setBrush(bar_col)
            p.drawRoundedRect(bar_fg, 2.0, 2.0)

        p.restore()
