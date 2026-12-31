"""
Aria — Tier 1 (Keyboard, Scroll, Dictation, Window/App Close) + Tier 2 (Windows UI Automation)
- Lazy-loads uiautomation after Qt6 starts so Windows DPI awareness never conflicts.
- Uses WM_CLOSE (PostMessageW) to reliably close active windows and named apps.
- Prints timestamped [Aria ...] traces for every action to stdout.
"""

from __future__ import annotations

import collections
import ctypes
import ctypes.wintypes
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Deque, Dict, List, Optional, Tuple

_uia_mod = None
_uia_checked = False


def aria_log(tag: str, msg: str) -> None:
    """Print a clean timestamped trace line to the terminal."""
    stamp = datetime.now().strftime("%H:%M:%S")
    print(f"[{stamp}] [Aria {tag}] {msg}", flush=True)


def _get_uia():
    """Lazy-import uiautomation so it never overrides Qt6 DPI awareness at startup."""
    global _uia_mod, _uia_checked
    if not _uia_checked:
        _uia_checked = True
        try:
            import uiautomation as uia  # type: ignore[import-not-found]
            _uia_mod = uia
            aria_log("CONTROL", "Loaded uiautomation (Tier 2 ready)")
        except Exception as exc:
            aria_log("CONTROL", f"uiautomation unavailable: {exc}")
            _uia_mod = None
    return _uia_mod


# ---------------------------------------------------------------------------
# 64-bit Safe Win32 Definitions
# ---------------------------------------------------------------------------

ULONG_PTR = ctypes.c_size_t

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120

GW_HWNDNEXT = 2
CF_UNICODETEXT = 13
WM_CLOSE = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12       # Alt
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_PRIOR = 0x21      # Page Up
VK_NEXT = 0x22       # Page Down
VK_END = 0x23
VK_HOME = 0x24
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_DELETE = 0x2E
VK_LWIN = 0x5B
VK_F4 = 0x73
VK_F5 = 0x74
VK_F11 = 0x7A
VK_OEM_PLUS = 0xBB
VK_OEM_MINUS = 0xBD

EXTENDED_VKS = {
    VK_PRIOR, VK_NEXT, VK_END, VK_HOME,
    VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN, VK_DELETE, VK_LWIN,
}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.wintypes.LONG),
        ("dy", ctypes.wintypes.LONG),
        ("mouseData", ctypes.wintypes.DWORD),
        ("dwFlags", ctypes.wintypes.DWORD),
        ("time", ctypes.wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.wintypes.WORD),
        ("wScan", ctypes.wintypes.WORD),
        ("dwFlags", ctypes.wintypes.DWORD),
        ("time", ctypes.wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.wintypes.DWORD),
        ("wParamL", ctypes.wintypes.WORD),
        ("wParamH", ctypes.wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.wintypes.DWORD),
        ("u", _INPUT_UNION),
    ]


SHORTCUT_MAP: Dict[str, Tuple[Tuple[int, ...], str, bool]] = {
    "switch_window": ((VK_MENU, VK_TAB), "switch windows", False),
    "snap_left": ((VK_LWIN, VK_LEFT), "snap the window left", False),
    "snap_right": ((VK_LWIN, VK_RIGHT), "snap the window right", False),
    "maximize": ((VK_LWIN, VK_UP), "maximize the window", False),
    "minimize": ((VK_LWIN, VK_DOWN), "minimize the window", False),
    "show_desktop": ((VK_LWIN, ord("D")), "show the desktop", False),
    "new_tab": ((VK_CONTROL, ord("T")), "open a new tab", False),
    "reopen_tab": ((VK_CONTROL, VK_SHIFT, ord("T")), "reopen the last closed tab", False),
    "next_tab": ((VK_CONTROL, VK_TAB), "switch to the next tab", False),
    "prev_tab": ((VK_CONTROL, VK_SHIFT, VK_TAB), "switch to the previous tab", False),
    "refresh": ((VK_F5,), "refresh the page", False),
    "fullscreen": ((VK_F11,), "toggle fullscreen", False),
    "copy": ((VK_CONTROL, ord("C")), "copy selection", False),
    "paste": ((VK_CONTROL, ord("V")), "paste", False),
    "cut": ((VK_CONTROL, ord("X")), "cut selection", False),
    "select_all": ((VK_CONTROL, ord("A")), "select all", False),
    "undo": ((VK_CONTROL, ord("Z")), "undo", False),
    "redo": ((VK_CONTROL, ord("Y")), "redo", False),
    "save": ((VK_CONTROL, ord("S")), "save", False),
    "find": ((VK_CONTROL, ord("F")), "open find", False),
    "zoom_in": ((VK_CONTROL, VK_OEM_PLUS), "zoom in", False),
    "zoom_out": ((VK_CONTROL, VK_OEM_MINUS), "zoom out", False),
    "zoom_reset": ((VK_CONTROL, ord("0")), "reset zoom", False),
    "page_up": ((VK_PRIOR,), "page up", False),
    "page_down": ((VK_NEXT,), "page down", False),
    "go_top": ((VK_CONTROL, VK_HOME), "jump to the top", False),
    "go_bottom": ((VK_CONTROL, VK_END), "jump to the bottom", False),
    "press_enter": ((VK_RETURN,), "press Enter", False),
    "press_escape": ((VK_ESCAPE,), "press Escape", False),
    "press_space": ((VK_SPACE,), "press Space", False),
    "go_back": ((VK_MENU, VK_LEFT), "go back", False),
    "go_forward": ((VK_MENU, VK_RIGHT), "go forward", False),
    # Destructive actions (require Yes/No confirmation unless confirmed=True)
    "close_tab": ((VK_CONTROL, ord("W")), "close the current tab", True),
    "close_window": ((), "close the current window", True),
    "delete": ((VK_DELETE,), "press Delete", True),
    "lock_pc": ((), "lock your PC", True),
}

APP_CLOSE_MAP: Dict[str, Tuple[Tuple[str, ...], str]] = {
    "chrome": (("chrome.exe",), "Chrome"),
    "google chrome": (("chrome.exe",), "Chrome"),
    "edge": (("msedge.exe",), "Edge"),
    "microsoft edge": (("msedge.exe",), "Edge"),
    "browser": (("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe"), "your browser"),
    "vs code": (("code.exe",), "VS Code"),
    "vscode": (("code.exe",), "VS Code"),
    "code": (("code.exe",), "VS Code"),
    "notepad": (("notepad.exe",), "Notepad"),
    "notepad++": (("notepad++.exe",), "Notepad++"),
    "calculator": (("calculatorapp.exe", "calc.exe"), "Calculator"),
    "calc": (("calculatorapp.exe", "calc.exe"), "Calculator"),
    "explorer": (("explorer.exe",), "File Explorer"),
    "file explorer": (("explorer.exe",), "File Explorer"),
    "files": (("explorer.exe",), "File Explorer"),
    "paint": (("mspaint.exe",), "Paint"),
    "spotify": (("spotify.exe",), "Spotify"),
    "terminal": (("windowsterminal.exe",), "Terminal"),
    "cmd": (("cmd.exe",), "Command Prompt"),
    "command prompt": (("cmd.exe",), "Command Prompt"),
    "task manager": (("taskmgr.exe",), "Task Manager"),
    "settings": (("systemsettings.exe",), "Settings"),
    "discord": (("discord.exe",), "Discord"),
    "whatsapp": (("whatsapp.exe",), "WhatsApp"),
    "vlc": (("vlc.exe",), "VLC"),
    "firefox": (("firefox.exe",), "Firefox"),
    "brave": (("brave.exe",), "Brave"),
    "word": (("winword.exe",), "Word"),
    "excel": (("excel.exe",), "Excel"),
    "powerpoint": (("powerpnt.exe",), "PowerPoint"),
}

RISKY_UI_KEYWORDS = (
    "delete", "remove", "erase", "clear all", "discard",
    "send", "submit", "post", "publish",
    "buy", "purchase", "pay", "checkout", "place order",
    "shut down", "shutdown", "restart", "sign out", "log out",
    "uninstall", "format", "reset",
)

CLICKABLE_CONTROL_TYPES = {
    "ButtonControl",
    "TabItemControl",
    "MenuItemControl",
    "HyperlinkControl",
    "ListItemControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "SplitButtonControl",
    "TreeItemControl",
}

EDITABLE_CONTROL_TYPES = {
    "EditControl",
    "ComboBoxControl",
    "DocumentControl",
}


@dataclass
class ControlResult:
    ok: bool
    message: str
    needs_confirm: bool = False
    confirm_label: str = ""
    target_window: str = ""
    log: str = ""


# ---------------------------------------------------------------------------
# Low-Level Win32 Helpers
# ---------------------------------------------------------------------------

def _is_aborted() -> bool:
    if sys.platform != "win32":
        return False
    user32 = ctypes.windll.user32
    if user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
        return True
    pt = ctypes.wintypes.POINT()
    if user32.GetCursorPos(ctypes.byref(pt)):
        if pt.x <= 4 and pt.y <= 4:
            return True
    return False


def _send_inputs(inputs: List[INPUT]) -> None:
    if sys.platform != "win32" or not inputs:
        return
    arr = (INPUT * len(inputs))(*inputs)
    ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _vk_input(vk: int, key_up: bool = False) -> INPUT:
    flags = KEYEVENTF_KEYUP if key_up else 0
    if vk in EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def _unicode_inputs(ch: str) -> List[INPUT]:
    if ch == "\n":
        return [_vk_input(VK_RETURN, False), _vk_input(VK_RETURN, True)]
    if ch == "\t":
        return [_vk_input(VK_TAB, False), _vk_input(VK_TAB, True)]
    raw = ch.encode("utf-16-le")
    out: List[INPUT] = []
    for i in range(0, len(raw), 2):
        code_unit = int.from_bytes(raw[i:i + 2], "little")
        down = INPUT()
        down.type = INPUT_KEYBOARD
        down.u.ki = KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)
        up = INPUT()
        up.type = INPUT_KEYBOARD
        up.u.ki = KEYBDINPUT(
            wVk=0, wScan=code_unit, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=0
        )
        out.append(down)
        out.append(up)
    return out


def _window_pid(hwnd: int) -> int:
    pid = ctypes.wintypes.DWORD(0)
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _window_title(hwnd: int) -> str:
    user32 = ctypes.windll.user32
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def _window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetClassNameW(hwnd, buf, 256)
    return buf.value.strip()


def _process_exe_name(pid: int) -> str:
    if sys.platform != "win32" or not pid:
        return ""
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
    kernel32.OpenProcess.restype = ctypes.wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.wintypes.DWORD,
        ctypes.wintypes.LPWSTR,
        ctypes.POINTER(ctypes.wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = ctypes.wintypes.BOOL
    kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
    kernel32.CloseHandle.restype = ctypes.wintypes.BOOL

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        size = ctypes.wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _post_wm_close(hwnd: int) -> bool:
    if sys.platform != "win32" or not hwnd:
        return False
    user32 = ctypes.windll.user32
    user32.PostMessageW.argtypes = [
        ctypes.wintypes.HWND,
        ctypes.wintypes.UINT,
        ctypes.wintypes.WPARAM,
        ctypes.wintypes.LPARAM,
    ]
    user32.PostMessageW.restype = ctypes.wintypes.BOOL
    return bool(user32.PostMessageW(hwnd, WM_CLOSE, 0, 0))


def find_target_window() -> Tuple[int, str]:
    """Return (hwnd, title) of the active non-Aria window."""
    if sys.platform != "win32":
        return 0, ""

    user32 = ctypes.windll.user32
    own_pid = os.getpid()

    fg = user32.GetForegroundWindow()
    if fg and _window_pid(fg) != own_pid and user32.IsWindowVisible(fg):
        title = _window_title(fg)
        if title:
            return int(fg), title

    hwnd = user32.GetTopWindow(None)
    while hwnd:
        if (
            _window_pid(hwnd) != own_pid
            and user32.IsWindowVisible(hwnd)
            and not user32.IsIconic(hwnd)
        ):
            title = _window_title(hwnd)
            if title and title not in ("Program Manager", "Windows Input Experience"):
                rect = ctypes.wintypes.RECT()
                if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    if (rect.right - rect.left) >= 160 and (rect.bottom - rect.top) >= 100:
                        return int(hwnd), title
        hwnd = user32.GetWindow(hwnd, GW_HWNDNEXT)

    return 0, ""


def find_windows_for_app(app_name: str) -> Tuple[List[Tuple[int, str, str]], str]:
    """Find all visible top-level windows matching a named app. Returns (matches, friendly_label)."""
    if sys.platform != "win32":
        return [], app_name

    key = app_name.strip().lower()
    mapped_exes, label = APP_CLOSE_MAP.get(key, ((), app_name.strip()))
    own_pid = os.getpid()
    matches: List[Tuple[int, str, str]] = []

    user32 = ctypes.windll.user32
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = _window_pid(hwnd)
        if pid == own_pid:
            return True
        title = _window_title(hwnd)
        if not title or title in ("Program Manager", "Windows Input Experience"):
            return True

        cls = _window_class(hwnd)
        exe = _process_exe_name(pid)
        exe_stem = os.path.splitext(exe)[0]

        # Never close the Windows taskbar or desktop shell
        if exe == "explorer.exe" and cls != "CabinetWClass":
            return True

        matched = False
        if mapped_exes:
            matched = exe in mapped_exes
        elif key and (key == exe_stem or key in title.lower()):
            matched = True

        if matched:
            matches.append((int(hwnd), title, exe or "uwp"))
        return True

    cb = WNDENUMPROC(_cb)
    user32.EnumWindows(cb, 0)
    return matches, label


def focus_target_window(hwnd: int) -> bool:
    """Reliably bring the target non-Aria window to foreground from a worker thread."""
    if sys.platform != "win32" or not hwnd:
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        return True

    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    cur_tid = kernel32.GetCurrentThreadId()
    attached = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        user32.BringWindowToTop(hwnd)
        ok = bool(user32.SetForegroundWindow(hwnd))
        time.sleep(0.09)
        return ok
    except Exception:
        return False
    finally:
        if attached:
            user32.AttachThreadInput(cur_tid, fg_tid, False)


def _click_screen_point(x: int, y: int) -> None:
    if sys.platform != "win32":
        return
    ctypes.windll.user32.SetCursorPos(int(x), int(y))
    time.sleep(0.03)
    down = INPUT()
    down.type = INPUT_MOUSE
    down.u.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_LEFTDOWN, time=0, dwExtraInfo=0)
    up = INPUT()
    up.type = INPUT_MOUSE
    up.u.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_LEFTUP, time=0, dwExtraInfo=0)
    _send_inputs([down, up])


# ---------------------------------------------------------------------------
# Combined Tier 1 + Tier 2 Input Controller
# ---------------------------------------------------------------------------

class InputController:
    """Safe Tier 1 (keyboard/scroll/dictation/close apps) + Tier 2 (UI Automation) controller."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = bool(enabled)

    def _check_enabled(self) -> Optional[ControlResult]:
        if not self.enabled:
            aria_log("CONTROL", "Blocked: Keyboard & UI control is OFF in Control Panel")
            return ControlResult(
                ok=False,
                message="Keyboard and UI control is locked in my Control Panel, boss.",
                log="Blocked input (locked in panel)",
            )
        if sys.platform != "win32":
            return ControlResult(ok=False, message="PC input control is Windows-only.")
        return None

    # --- Tier 1: Close a Named Application ---
    def close_app(self, app_name: str, confirmed: bool = False) -> ControlResult:
        blocked = self._check_enabled()
        if blocked:
            return blocked

        clean = (app_name or "").strip(" \"'?.!")
        if not clean:
            return ControlResult(ok=False, message="Which app do you want me to close?")

        matches, label = find_windows_for_app(clean)
        aria_log("CONTROL", f"close_app('{clean}', confirmed={confirmed}) -> matched {len(matches)} window(s)")

        if not matches:
            return ControlResult(
                ok=False,
                message=f"I couldn't find any open {label} window to close.",
                log=f"Close failed: {label} not open",
            )

        if not confirmed:
            count_note = f" ({len(matches)} windows)" if len(matches) > 1 else ""
            aria_log("CONTROL", f"Waiting for Yes/No confirmation to close {label}{count_note}")
            return ControlResult(
                ok=True,
                message=f"Want me to close {label}{count_note}?",
                needs_confirm=True,
                confirm_label=f"close {label}",
            )

        closed = 0
        for hwnd, title, exe in matches:
            ok = _post_wm_close(hwnd)
            aria_log("CONTROL", f"Sent WM_CLOSE -> '{title}' ({exe}) ok={ok}")
            if ok:
                closed += 1

        if closed == 0:
            return ControlResult(
                ok=False,
                message=f"Windows blocked me from closing {label} (it may be running as Administrator).",
                log=f"Blocked closing {label}",
            )

        return ControlResult(
            ok=True,
            message=f"Closed {label}!",
            log=f"Closed {label}",
        )

    # --- Tier 1: Keyboard Shortcuts & Active Window Close ---
    def run_shortcut(self, action_id: str, confirmed: bool = False) -> ControlResult:
        blocked = self._check_enabled()
        if blocked:
            return blocked

        key = action_id.strip().lower()
        if key not in SHORTCUT_MAP:
            aria_log("CONTROL", f"Unknown shortcut '{key}'")
            return ControlResult(ok=False, message=f"I don't have a shortcut mapped for '{key}'.")

        vks, label, destructive = SHORTCUT_MAP[key]
        hwnd, title = find_target_window()
        short_win = (title[:28] + "...") if len(title) > 28 else (title or "your screen")
        aria_log("CONTROL", f"Shortcut '{key}' (confirmed={confirmed}) -> target='{short_win}' hwnd={hwnd}")

        if destructive and not confirmed:
            prompt = (
                "Want me to lock your PC now?"
                if key == "lock_pc"
                else f"Want me to {label} in {short_win}?"
            )
            aria_log("CONTROL", f"Waiting for Yes/No confirmation: {prompt}")
            return ControlResult(
                ok=True,
                message=prompt,
                needs_confirm=True,
                confirm_label=label,
                target_window=short_win,
            )

        if key == "lock_pc":
            aria_log("CONTROL", "Calling LockWorkStation()")
            ctypes.windll.user32.LockWorkStation()
            return ControlResult(ok=True, message="Locking your PC!", log="Locked PC")

        if key == "close_window":
            if not hwnd:
                aria_log("CONTROL", "No target window found for close_window")
                return ControlResult(ok=False, message="I couldn't find an active window to close.")
            ok = _post_wm_close(hwnd)
            aria_log("CONTROL", f"Sent WM_CLOSE to active window '{short_win}' -> ok={ok}")
            if not ok:
                return ControlResult(
                    ok=False,
                    message=f"Windows blocked closing {short_win} (it may be running as Administrator).",
                    target_window=short_win,
                )
            return ControlResult(
                ok=True,
                message=f"Closed {short_win}!",
                target_window=short_win,
                log=f"Closed window: {short_win}",
            )

        if hwnd:
            focused = focus_target_window(hwnd)
            aria_log("CONTROL", f"Focused '{short_win}' -> {focused}")

        events = [_vk_input(vk, False) for vk in vks] + [_vk_input(vk, True) for vk in reversed(vks)]
        _send_inputs(events)
        aria_log("CONTROL", f"Sent keystrokes for '{key}'")
        return ControlResult(
            ok=True,
            message=f"Done—{label}!",
            target_window=short_win,
            log=f"Shortcut: {key}",
        )

    # --- Tier 1: Smooth Scrolling ---
    def scroll(self, direction: str = "down", amount: str = "normal") -> ControlResult:
        blocked = self._check_enabled()
        if blocked:
            return blocked

        dir_low = direction.strip().lower()
        if dir_low in ("top", "start"):
            return self.run_shortcut("go_top", confirmed=True)
        if dir_low in ("bottom", "end"):
            return self.run_shortcut("go_bottom", confirmed=True)

        hwnd, title = find_target_window()
        aria_log("CONTROL", f"Scroll {dir_low} ({amount}) in '{title}'")
        if hwnd:
            focus_target_window(hwnd)
            rect = ctypes.wintypes.RECT()
            if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                pt = ctypes.wintypes.POINT()
                ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
                inside = rect.left <= pt.x <= rect.right and rect.top <= pt.y <= rect.bottom
                if not inside:
                    cx = (rect.left + rect.right) // 2
                    cy = (rect.top + rect.bottom) // 2
                    ctypes.windll.user32.SetCursorPos(cx, cy)

        sign = 1 if dir_low == "up" else -1
        steps = {"small": 3, "little": 3, "normal": 6, "big": 12, "more": 10, "lot": 14}.get(
            amount.strip().lower(), 6
        )

        for _ in range(steps):
            if _is_aborted():
                aria_log("CONTROL", "Scroll aborted by failsafe")
                return ControlResult(ok=False, message="Stopped scrolling.", log="Scroll aborted")
            inp = INPUT()
            inp.type = INPUT_MOUSE
            delta = (sign * WHEEL_DELTA) & 0xFFFFFFFF
            inp.u.mi = MOUSEINPUT(dx=0, dy=0, mouseData=delta, dwFlags=MOUSEEVENTF_WHEEL, time=0, dwExtraInfo=0)
            _send_inputs([inp])
            time.sleep(0.022)

        return ControlResult(
            ok=True,
            message=f"Scrolled {'up' if sign > 0 else 'down'}.",
            target_window=title,
            log=f"Scrolled {dir_low}",
        )

    # --- Tier 1: Voice Dictation / Unicode Typing ---
    def type_text(self, text: str, press_enter: bool = False) -> ControlResult:
        blocked = self._check_enabled()
        if blocked:
            return blocked

        clean = (text or "").strip()
        if not clean:
            return ControlResult(ok=False, message="Tell me what you want me to type!")

        hwnd, title = find_target_window()
        aria_log("CONTROL", f"Typing into '{title}' (enter={press_enter}): {clean[:40]!r}")
        if hwnd:
            focus_target_window(hwnd)

        for idx, ch in enumerate(clean):
            if idx % 6 == 0 and _is_aborted():
                aria_log("CONTROL", "Typing aborted by failsafe")
                return ControlResult(ok=False, message="Stopped typing!", log="Typing aborted")
            _send_inputs(_unicode_inputs(ch))
            time.sleep(0.004)

        if press_enter:
            time.sleep(0.03)
            _send_inputs([_vk_input(VK_RETURN, False), _vk_input(VK_RETURN, True)])

        preview = (clean[:24] + "...") if len(clean) > 24 else clean
        return ControlResult(
            ok=True,
            message="Typed that in for you!",
            target_window=title,
            log=f"Typed: {preview}",
        )

    # --- Tier 1: Read Windows Clipboard ---
    def read_clipboard(self, max_chars: int = 2500) -> str:
        if sys.platform != "win32":
            return ""
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetClipboardData.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]

        if not user32.OpenClipboard(None):
            return ""
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                text = ctypes.wstring_at(ptr)
                return text[:max_chars].strip()
            finally:
                kernel32.GlobalUnlock(handle)
        except Exception:
            return ""
        finally:
            user32.CloseClipboard()

    # --- Tier 2: UI-Aware Control Search (Bounded BFS) ---
    def _find_ui_control(
        self,
        uia,
        hwnd: int,
        target_name: str,
        allowed_types: set[str],
        max_depth: int = 8,
        max_nodes: int = 420,
        timeout_sec: float = 1.6,
    ):
        root = uia.ControlFromHandle(hwnd)
        if root is None:
            return None

        q = target_name.strip().lower()
        q_words = [w for w in q.split() if w]
        deadline = time.monotonic() + timeout_sec

        queue: Deque[Tuple[object, int]] = collections.deque([(root, 0)])
        visited = 0
        best_ctrl = None
        best_score = -1

        while queue and visited < max_nodes and time.monotonic() < deadline:
            ctrl, depth = queue.popleft()
            visited += 1

            try:
                ctype = getattr(ctrl, "ControlTypeName", "")
                name = (getattr(ctrl, "Name", "") or "").strip()
                enabled = getattr(ctrl, "IsEnabled", True)
                offscreen = getattr(ctrl, "IsOffscreen", False)
            except Exception:
                continue

            if name and enabled and not offscreen and ctype in allowed_types:
                n_low = name.lower()
                score = -1
                if n_low == q:
                    score = 100
                elif n_low.startswith(q):
                    score = 82
                elif q in n_low:
                    score = 68
                elif q_words and all(w in n_low for w in q_words):
                    score = 54

                if score > best_score:
                    best_score = score
                    best_ctrl = ctrl
                    if score == 100:
                        break

            if depth < max_depth:
                try:
                    for child in ctrl.GetChildren():
                        queue.append((child, depth + 1))
                except Exception:
                    pass

        return best_ctrl

    @staticmethod
    def _is_risky_label(label: str) -> bool:
        low = label.lower()
        return any(word in low for word in RISKY_UI_KEYWORDS)

    # --- Tier 2: Click a Named Button / Tab / Menu Item ---
    def click_ui(self, target_name: str, confirmed: bool = False) -> ControlResult:
        blocked = self._check_enabled()
        if blocked:
            return blocked
        uia = _get_uia()
        if uia is None:
            return ControlResult(
                ok=False,
                message="Install uiautomation first so I can click buttons by name!",
                log="Missing uiautomation package",
            )

        clean = (target_name or "").strip(" \"'?.!")
        if not clean:
            return ControlResult(ok=False, message="Which button or tab should I click?")

        hwnd, title = find_target_window()
        if not hwnd:
            return ControlResult(ok=False, message="I couldn't find an active window to click in.")
        short_win = (title[:26] + "...") if len(title) > 26 else title
        aria_log("CONTROL", f"Searching UI for '{clean}' in '{short_win}'")

        with uia.UIAutomationInitializerInThread():
            ctrl = self._find_ui_control(uia, hwnd, clean, CLICKABLE_CONTROL_TYPES)
            if ctrl is None:
                aria_log("CONTROL", f"UI element '{clean}' not found in '{short_win}'")
                return ControlResult(
                    ok=False,
                    message=f"I couldn't find '{clean}' in {short_win}.",
                    target_window=short_win,
                    log=f"UI not found: {clean[:20]}",
                )

            found_name = (ctrl.Name or clean).strip()
            aria_log("CONTROL", f"Matched UI element '{found_name}' ({ctrl.ControlTypeName})")
            if self._is_risky_label(found_name) and not confirmed:
                aria_log("CONTROL", f"Waiting for Yes/No confirmation to click '{found_name}'")
                return ControlResult(
                    ok=True,
                    message=f"I found '{found_name}' in {short_win}. Want me to click it?",
                    needs_confirm=True,
                    confirm_label=f"click '{found_name}'",
                    target_window=short_win,
                )

            focus_target_window(hwnd)

            clicked = False
            try:
                inv = ctrl.GetInvokePattern()
                if inv is not None:
                    inv.Invoke()
                    clicked = True
                    aria_log("CONTROL", f"Invoked '{found_name}' via InvokePattern")
            except Exception:
                pass

            if not clicked:
                try:
                    sel = ctrl.GetSelectionItemPattern()
                    if sel is not None:
                        sel.Select()
                        clicked = True
                        aria_log("CONTROL", f"Selected '{found_name}' via SelectionItemPattern")
                except Exception:
                    pass

            if not clicked:
                try:
                    rect = ctrl.BoundingRectangle
                    if rect and rect.width() > 0 and rect.height() > 0:
                        cx = (rect.left + rect.right) // 2
                        cy = (rect.top + rect.bottom) // 2
                        _click_screen_point(cx, cy)
                        clicked = True
                        aria_log("CONTROL", f"Clicked '{found_name}' at ({cx}, {cy})")
                except Exception:
                    pass

        if not clicked:
            return ControlResult(
                ok=False,
                message=f"I found '{found_name}', but couldn't click it.",
                target_window=short_win,
            )

        return ControlResult(
            ok=True,
            message=f"Clicked '{found_name}'!",
            target_window=short_win,
            log=f"Clicked UI: {found_name[:22]}",
        )

    # --- Tier 2: Focus a Named Input / Search Box and Type Into It ---
    def focus_and_type_ui(
        self, field_name: str, text: str, press_enter: bool = True
    ) -> ControlResult:
        blocked = self._check_enabled()
        if blocked:
            return blocked
        uia = _get_uia()
        if uia is None:
            return ControlResult(
                ok=False,
                message="Install uiautomation first so I can find input boxes by name!",
            )

        hwnd, title = find_target_window()
        if not hwnd:
            return ControlResult(ok=False, message="I couldn't find an active window.")
        short_win = (title[:26] + "...") if len(title) > 26 else title
        aria_log("CONTROL", f"Searching UI input '{field_name}' in '{short_win}'")

        with uia.UIAutomationInitializerInThread():
            ctrl = self._find_ui_control(uia, hwnd, field_name, EDITABLE_CONTROL_TYPES)
            if ctrl is None:
                aria_log("CONTROL", f"UI input '{field_name}' not found in '{short_win}'")
                return ControlResult(
                    ok=False,
                    message=f"I couldn't find a '{field_name}' field in {short_win}.",
                    target_window=short_win,
                )

            focus_target_window(hwnd)
            try:
                rect = ctrl.BoundingRectangle
                if rect and rect.width() > 0 and rect.height() > 0:
                    _click_screen_point((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
                else:
                    ctrl.SetFocus()
            except Exception:
                try:
                    ctrl.SetFocus()
                except Exception:
                    pass

        time.sleep(0.08)
        return self.type_text(text, press_enter=press_enter)

    def list_visible_controls(self, limit: int = 12) -> Tuple[str, List[str]]:
        uia = _get_uia()
        if uia is None:
            return "", []
        hwnd, title = find_target_window()
        if not hwnd:
            return "", []
        names: List[str] = []
        seen: set[str] = set()
        with uia.UIAutomationInitializerInThread():
            root = uia.ControlFromHandle(hwnd)
            if root is None:
                return title, []
            queue: Deque[Tuple[object, int]] = collections.deque([(root, 0)])
            visited = 0
            while queue and visited < 300 and len(names) < limit:
                ctrl, depth = queue.popleft()
                visited += 1
                try:
                    ctype = getattr(ctrl, "ControlTypeName", "")
                    name = (getattr(ctrl, "Name", "") or "").strip()
                    if (
                        name
                        and len(name) <= 40
                        and ctype in CLICKABLE_CONTROL_TYPES
                        and not getattr(ctrl, "IsOffscreen", False)
                        and name.lower() not in seen
                    ):
                        seen.add(name.lower())
                        names.append(name)
                    if depth < 7:
                        for ch in ctrl.GetChildren():
                            queue.append((ch, depth + 1))
                except Exception:
                    continue
        return title, names


if __name__ == "__main__":
    ctl = InputController(enabled=True)
    print("Waiting 2 seconds — focus any app (like Chrome or Notepad)...")
    time.sleep(2.0)
    win, items = ctl.list_visible_controls(limit=10)
    print(f"Target window: {win}")
    print("Visible clickable UI controls:", items)