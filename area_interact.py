"""
Area — Direct Tactile Interactions Module
Combines:
  #14 Fiery Trash Can (drag-drop files onto Area -> safe Windows Recycle Bin + chomp)
  #16 Pin Indicator & Interaction Helpers (supports Right-Click Pin, Double-Click Focus,
      Scroll Resize, and Middle-Click Cuddle)
"""

import ctypes
import ctypes.wintypes
import math
import os
import random
import sys
from dataclasses import dataclass
from typing import List, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen

CHOMP_QUIPS = [
    "Chomp! Tossed {name} into the Recycle Bin.",
    "*Nom nom!* {name} is safely in the Recycle Bin.",
    "Incinerated {name}! (Just kidding—it's in your Recycle Bin.)",
    "Tasty junk! Sent {name} to the Recycle Bin.",
]


def pick_chomp_quip(paths: List[str]) -> str:
    if len(paths) == 1:
        base = os.path.basename(paths[0].rstrip("\\/")) or "that file"
        if len(base) > 26:
            base = base[:23] + "..."
        label = f"'{base}'"
    else:
        label = f"{len(paths)} items"
    return random.choice(CHOMP_QUIPS).format(name=label)


# ---------------------------------------------------------------------------
# Safe Windows Recycle Bin Helper (Zero external pip packages required)
# ---------------------------------------------------------------------------

FO_DELETE = 0x0003
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400


class _SHFILEOPSTRUCTW(ctypes.Structure):
    if ctypes.sizeof(ctypes.c_void_p) == 4:
        _pack_ = 1
    _fields_ = [
        ("hwnd", ctypes.wintypes.HWND),
        ("wFunc", ctypes.wintypes.UINT),
        ("pFrom", ctypes.wintypes.LPCWSTR),
        ("pTo", ctypes.wintypes.LPCWSTR),
        ("fFlags", ctypes.wintypes.WORD),
        ("fAnyOperationsAborted", ctypes.wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.wintypes.LPCWSTR),
    ]


def _is_protected_path(path: str) -> bool:
    """Blocks drive roots (C:\\, D:\\) and your Windows user folder from accidental drop."""
    abs_p = os.path.abspath(path)
    if os.path.dirname(abs_p) == abs_p:  # Drive root
        return True
    home = os.path.normcase(os.path.abspath(os.path.expanduser("~")))
    if os.path.normcase(abs_p) == home:
        return True
    return False


def send_files_to_recycle_bin(paths: List[str]) -> Tuple[List[str], List[str]]:
    """
    Moves local files/folders to the Windows Recycle Bin (always undoable).
    Returns (recycled_paths, skipped_paths).
    """
    valid: List[str] = []
    skipped: List[str] = []
    for p in paths:
        abs_p = os.path.abspath(p)
        if not os.path.exists(abs_p) or _is_protected_path(abs_p):
            skipped.append(p)
        else:
            valid.append(abs_p)

    if not valid or sys.platform != "win32":
        return [], paths

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.SHFileOperationW.argtypes = [ctypes.POINTER(_SHFILEOPSTRUCTW)]
    shell32.SHFileOperationW.restype = ctypes.c_int

    # Double-null-terminated UTF-16 buffer (kept alive during the Win32 call)
    buf = ctypes.create_unicode_buffer("\0".join(valid) + "\0\0")
    op = _SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(buf, ctypes.wintypes.LPCWSTR)
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    op.fAnyOperationsAborted = False
    op.hNameMappings = None
    op.lpszProgressTitle = None

    result = shell32.SHFileOperationW(ctypes.byref(op))
    if result == 0 and not op.fAnyOperationsAborted:
        return valid, skipped
    return [], paths


# ---------------------------------------------------------------------------
# Fiery Trash Can Animation & Pin Visual State
# ---------------------------------------------------------------------------

@dataclass
class InteractPose:
    sx: float = 1.0
    sy: float = 1.0
    y: float = 0.0
    glow_delta: float = 0.0
    wide_boost: float = 0.0
    happy_boost: float = 0.0


class InteractEngine:
    def __init__(self, trash_enabled: bool = True) -> None:
        self.trash_enabled = trash_enabled
        self.drop_hover = False
        self._hover_blend = 0.0
        self._chomp_at = -10.0
        self._chomp_dur = 0.55

    def start_chomp(self, now: float) -> None:
        self.drop_hover = False
        self._chomp_at = now

    def step(self, now: float, dt: float, h: float) -> InteractPose:
        target_hover = 1.0 if (self.trash_enabled and self.drop_hover) else 0.0
        self._hover_blend += (target_hover - self._hover_blend) * (1.0 - math.exp(-dt * 12.0))

        sx = sy = 1.0
        y = glow_delta = wide_boost = happy_boost = 0.0

        # Hungry wide-eyed hover glow while dragging a file over Area
        if self._hover_blend > 0.01:
            pulse = 1.0 + 0.06 * math.sin(now * 10.0)
            sx *= 1.0 + 0.08 * self._hover_blend * pulse
            sy *= 1.0 + 0.08 * self._hover_blend * pulse
            glow_delta += 0.30 * self._hover_blend
            wide_boost = self._hover_blend

        # Snappy chomp squish + happy hop right after dropping a file
        ce = now - self._chomp_at
        if 0.0 <= ce < self._chomp_dur:
            k = ce / self._chomp_dur
            if k < 0.35:
                # Big bite squish
                bk = math.sin((k / 0.35) * math.pi)
                sx *= 1.0 + 0.24 * bk
                sy *= 1.0 - 0.22 * bk
                y += h * 0.05 * bk
                glow_delta += 0.35 * bk
            else:
                # Satisfied bounce up
                rk = (k - 0.35) / 0.65
                hop = math.sin(rk * math.pi)
                y -= h * 0.14 * hop
                sy *= 1.0 + 0.10 * hop
                happy_boost = hop
                glow_delta += 0.20 * hop

        return InteractPose(
            sx=sx,
            sy=sy,
            y=y,
            glow_delta=glow_delta,
            wide_boost=wide_boost,
            happy_boost=happy_boost,
        )

    def apply_to_look(self, look) -> None:
        if self._hover_blend > 0.05:
            look.wide = min(1.0, max(look.wide, self._hover_blend))
            look.warm = min(1.0, look.warm + 0.40 * self._hover_blend)

    def draw_overlays(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        r: float,
        h: float,
        is_pinned: bool,
        now: float,
    ) -> None:
        # 1. Glowing dashed drop target ring + pill when dragging a file over Area
        if self._hover_blend > 0.03:
            p.save()
            ring_r = r * (1.75 + 0.08 * math.sin(now * 9.0))
            pen = QPen(QColor(251, 146, 60, int(230 * self._hover_blend)), 2.2, Qt.DashLine)
            p.setPen(pen)
            p.setBrush(QColor(249, 115, 22, int(35 * self._hover_blend)))
            p.drawEllipse(QPointF(cx, cy), ring_r, ring_r)

            pill_w, pill_h = 116.0, 22.0
            pill_rect = QRectF(cx - pill_w * 0.5, cy + r * 1.15, pill_w, pill_h)
            p.setPen(QPen(QColor(251, 146, 60, int(210 * self._hover_blend)), 1.0))
            p.setBrush(QColor(20, 20, 24, int(235 * self._hover_blend)))
            p.drawRoundedRect(pill_rect, 9.0, 9.0)

            p.setFont(QFont("Segoe UI", 8, QFont.DemiBold))
            p.setPen(QColor(254, 215, 170, int(245 * self._hover_blend)))
            p.drawText(pill_rect, int(Qt.AlignCenter), "Drop to Recycle")
            p.restore()
