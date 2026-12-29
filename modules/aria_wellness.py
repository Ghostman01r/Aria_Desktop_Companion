"""
aria — Wellness & Study Rhythm Helpers
Currently contains StretchWaterGuard (active-time break reminder).
"""

import random
from typing import Optional

STRETCH_QUIPS = [
    "{mins} minutes locked in. Grab some water and stretch?",
    "{mins}m straight! Roll your shoulders and take a sip of water.",
    "Time check: {mins} minutes of focus. Eyes off the screen for 20s!",
    "You've been at it for {mins} minutes—quick stretch break?",
]


def pick_stretch_quip(interval_min: int) -> str:
    return random.choice(STRETCH_QUIPS).format(mins=interval_min)


class StretchWaterGuard:
    """
    Tracks continuous active screen time.
    - Idle < 2 min: keeps counting (covers reading PDFs or notes on paper).
    - Idle 2–5 min: pauses the timer without losing your streak.
    - Idle >= 5 min (or PC sleep / aria sleep): resets the streak to 0.
    """

    def __init__(
        self,
        interval_min: int = 50,
        enabled: bool = True,
        idle_pause_sec: float = 120.0,
        break_reset_sec: float = 300.0,
    ) -> None:
        self.enabled = enabled
        self.interval_min = int(interval_min)
        self.interval_sec = float(interval_min * 60)
        self.idle_pause_sec = idle_pause_sec
        self.break_reset_sec = break_reset_sec
        self.active_sec = 0.0
        self._reset_announced = False

    def set_interval_minutes(self, mins: int) -> None:
        self.interval_min = max(1, int(mins))
        self.interval_sec = float(self.interval_min * 60)

    def reset(self) -> None:
        self.active_sec = 0.0
        self._reset_announced = False

    def status_text(self) -> str:
        if not self.enabled:
            return "Active streak: Off"
        mins_done = int(self.active_sec // 60)
        return f"Active streak: {mins_done}m / {self.interval_min}m"

    def update(self, dt: float, idle_sec: float, paused: bool = False) -> Optional[str]:
        """
        Call roughly once per second.
        Returns: "remind", "break_reset", or None.
        """
        if not self.enabled or dt <= 0:
            return None

        # Laptop lid closed / hibernated -> treat gap > 30s as a real break
        if dt > 30.0:
            if self.active_sec >= 60.0:
                self.active_sec = 0.0
                self._reset_announced = True
                return "break_reset"
            self.active_sec = 0.0
            return None

        # Real break (5+ min away or aria sleeping) -> reset streak once
        if paused or idle_sec >= self.break_reset_sec:
            should_log = self.active_sec >= 60.0 and not self._reset_announced
            self.active_sec = 0.0
            if should_log:
                self._reset_announced = True
                return "break_reset"
            return None

        # Short pause (2–5 min) -> hold streak steady without adding time
        if idle_sec >= self.idle_pause_sec:
            return None

        # Actively working
        self._reset_announced = False
        self.active_sec += dt
        if self.active_sec >= self.interval_sec:
            self.active_sec = 0.0
            return "remind"
        return None