"""
Aria — Central Brain & Hybrid Command Router (with Everything PC Search & Confirmations)
- Unified entry point for both voice (modules/aria_talk.py) and typed chat (modules/aria_chat.py).
- Layer 0: Conversational follow-up confirmations (e.g., Yes/No to open found file location).
- Layer 1: Instant 0 ms local regex router (PC search, Aria controls, media, apps, timers).
- Layer 2: Online-first Google Gemini JSON actions + optional local Ollama fallback.
"""

from __future__ import annotations

import ctypes
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import wave
import webbrowser
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple
from modules.aria_control import InputController, aria_log
from PySide6.QtCore import QObject, QTimer, Signal
from modules.aria_control import InputController

from modules.aria_search import EverythingSearcher, open_file, open_file_location

VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY_PAUSE = 0xB3
KEYEVENTF_KEYUP = 0x0002

APP_TARGETS: Dict[str, Tuple[str, str]] = {
    "chrome": ("chrome", "Chrome"),
    "google chrome": ("chrome", "Chrome"),
    "edge": ("msedge", "Edge"),
    "browser": ("https://www.google.com", "your browser"),
    "vs code": ("code", "VS Code"),
    "vscode": ("code", "VS Code"),
    "code": ("code", "VS Code"),
    "notepad": ("notepad", "Notepad"),
    "calculator": ("calc", "Calculator"),
    "calc": ("calc", "Calculator"),
    "explorer": ("explorer", "File Explorer"),
    "files": ("explorer", "File Explorer"),
    "file explorer": ("explorer", "File Explorer"),
    "settings": ("ms-settings:", "Windows Settings"),
    "terminal": ("wt", "Terminal"),
    "cmd": ("cmd", "Command Prompt"),
    "command prompt": ("cmd", "Command Prompt"),
    "paint": ("mspaint", "Paint"),
    "task manager": ("taskmgr", "Task Manager"),
    "spotify": ("spotify:", "Spotify"),
    "youtube": ("https://www.youtube.com", "YouTube"),
    "github": ("https://github.com", "GitHub"),
}

ALLOWED_EMOTIONS = {
    "smile", "giggle", "proud", "angry", "frustrated",
    "startled", "sad", "yawn", "curious", "bliss", "hydrate",
}

ARIA_JSON_SYSTEM_PROMPT = """You are Aria, a witty, warm desktop flame companion living on the user's Windows screen.
Always respond with ONLY a single JSON object using these exact keys:
{"reply": "short spoken reply under 25 words", "emotion": "smile", "action": "none", "arg": ""}

Allowed emotions: smile, curious, proud, giggle, startled, yawn, sad, bliss, frustrated.
Allowed actions and arg format:
- "none": normal conversation (arg: "")
- "search_pc": search for files or folders on the user's PC using Everything (arg: "<query>" or "<query>|<folder>" where folder can be desktop, downloads, documents, pictures, videos, music; e.g. "resume|desktop" or "math notes")
- "hotkey": trigger a PC keyboard shortcut (arg: one of switch_window, snap_left, snap_right, maximize, minimize, show_desktop, new_tab, close_tab, reopen_tab, next_tab, prev_tab, refresh, fullscreen, copy, paste, cut, select_all, undo, redo, save, find, zoom_in, zoom_out, zoom_reset, go_top, go_bottom, go_back, go_forward, close_window, delete, lock_pc)
- "scroll": scroll the active window (arg: "<up|down|top|bottom>|<small|normal|big>", e.g. "down|normal")
- "type_text": type/dictate text into the active input cursor (arg: "<text>" or "<text>|enter")
- "click_ui": click a named button, tab, or menu item in the active app via UI Automation (arg: exact button/tab label, e.g. "Skip", "New Tab", "Settings")
- "focus_type_ui": focus a named search/input box in the active app and type into it (arg: "<field name>|<text>", e.g. "search|lofi beats")
- "youtube_search": search or play videos/music on YouTube (arg: search query)
- "google_search": search the web on Google (arg: search query)
- "open_app": open an app (arg: one of chrome, edge, vs code, notepad, calculator, explorer, settings, terminal, task manager, spotify, youtube, github, panel)
- "media": control playback/volume (arg: one of play_pause, next, prev, stop, vol_up, vol_down, mute)
- "close_app": close a running Windows app by name (arg: app name like chrome, edge, vs code, notepad, calculator, explorer, spotify, terminal, settings, paint, discord, vlc)
- "set_timer": set a timer or reminder (arg: "<seconds>|<label>", e.g. "300|stretch")
- "set_mood": change Aria mood (arg: one of idle, focus, sleep, music)
- "set_roam": change Aria movement (arg: one of wander, perch, stay)
- "wake_up": wake Aria up (arg: "")
- "cuddle": cuddle Aria (arg: "")
- "wave": make Aria wave (arg: "")
- "start_game": start the chase mini-game (arg: "")
- "flee": zip across screen (arg: "")
- "set_voice": toggle Aria speech (arg: "on" or "off")
- "resize": change Aria size (arg: "bigger" or "smaller")
- "report_vitals": check battery, CPU, or RAM (arg: "")
- "report_media": check what song is playing (arg: "")
- "report_time": tell current time (arg: "")
- "report_date": tell today's date (arg: "")
- "end_conversation": user is saying goodbye or wants you to stop listening (arg: "")

Keep "reply" concise, natural, and plain text (no markdown or lists). Choose a real action whenever the user asks to do something on their PC or with Aria."""


def _tap_vk(vk_code: int, repeat: int = 1) -> None:
    if sys.platform != "win32":
        return
    user32 = ctypes.windll.user32
    for _ in range(max(1, repeat)):
        user32.keybd_event(vk_code, 0, 0, 0)
        user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)


def _launch_windows_target(target: str) -> bool:
    try:
        if target.startswith(("http://", "https://")):
            webbrowser.open(target)
            return True
        if sys.platform == "win32":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(["cmd", "/c", "start", "", target], creationflags=flags)
            return True
        return False
    except Exception:
        return False


def _pcm_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _parse_ai_json(raw_text: str) -> Dict[str, str]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()

    data = None
    try:
        data = json.loads(text)
    except Exception:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if match:
            try:
                data = json.loads(match.group(0))
            except Exception:
                data = None

    if not isinstance(data, dict):
        return {"reply": text, "emotion": "smile", "action": "none", "arg": ""}

    reply = str(data.get("reply") or "").strip()
    emotion = str(data.get("emotion") or "smile").strip().lower()
    if emotion not in ALLOWED_EMOTIONS:
        emotion = "smile"
    action = str(data.get("action") or "none").strip().lower()
    arg = str(data.get("arg") or "").strip()
    return {"reply": reply, "emotion": emotion, "action": action, "arg": arg}


# ---------------------------------------------------------------------------
# Hybrid Speech-to-Text (Online Google STT <-> Offline faster-whisper)
# ---------------------------------------------------------------------------

class HybridSpeechRecognizer:
    def __init__(self, whisper_model_size: str = "tiny.en", language: str = "en-IN") -> None:
        self.whisper_model_size = whisper_model_size
        self.language = language
        self._whisper = None
        self._whisper_lock = threading.Lock()

    def transcribe(
        self, pcm_bytes: bytes, is_online: bool = True, sample_rate: int = 16000
    ) -> Tuple[str, str]:
        if not pcm_bytes:
            return "", "empty"

        if is_online:
            text = self._transcribe_online(pcm_bytes, sample_rate)
            if text:
                return text, "online-stt"

        text = self._transcribe_offline(pcm_bytes, sample_rate)
        if text:
            return text, "offline-whisper"

        return "", "unavailable"

    def _transcribe_online(self, pcm_bytes: bytes, sample_rate: int) -> str:
        try:
            import speech_recognition as sr  # type: ignore[import-not-found]
        except ImportError:
            return ""
        try:
            recognizer = sr.Recognizer()
            audio = sr.AudioData(pcm_bytes, sample_rate, 2)
            return str(recognizer.recognize_google(audio, language=self.language)).strip()
        except Exception:
            return ""

    def _transcribe_offline(self, pcm_bytes: bytes, sample_rate: int) -> str:
        try:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]
        except ImportError:
            return ""
        try:
            with self._whisper_lock:
                if self._whisper is None:
                    self._whisper = WhisperModel(
                        self.whisper_model_size,
                        device="cpu",
                        compute_type="int8",
                    )
            wav_io = io.BytesIO(_pcm_to_wav_bytes(pcm_bytes, sample_rate))
            segments, _ = self._whisper.transcribe(wav_io, beam_size=1, vad_filter=True)
            return " ".join(seg.text.strip() for seg in segments).strip()
        except Exception:
            return ""


# ---------------------------------------------------------------------------
# Hybrid Conversational & Action AI (Google Gemini <-> Optional Ollama)
# ---------------------------------------------------------------------------

SECRETS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "aria_secrets.json"
)


def load_gemini_config() -> Tuple[str, str]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
    if os.path.isfile(SECRETS_PATH):
        try:
            with open(SECRETS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                api_key = str(data.get("gemini_api_key") or api_key).strip()
                model = str(data.get("gemini_model") or model).strip()
        except Exception as exc:
            print(f"[Aria Brain] Could not read aria_secrets.json: {exc}", flush=True)
    return api_key, model


def make_gemini_provider(
    api_key: str, model: str = "gemini-3.5-flash-lite"
) -> Callable[[List[Dict[str, str]]], str]:
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def _call(messages: List[Dict[str, str]]) -> str:
        system_parts: List[Dict[str, str]] = []
        contents: List[Dict[str, Any]] = []
        for msg in messages:
            role = msg.get("role", "user")
            text = str(msg.get("content", ""))
            if role == "system":
                system_parts.append({"text": text})
            else:
                g_role = "model" if role == "assistant" else "user"
                contents.append({"role": g_role, "parts": [{"text": text}]})

        body: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.25,
                "maxOutputTokens": 1024,
            },
        }
        if system_parts:
            body["system_instruction"] = {"parts": system_parts}

        req = urllib.request.Request(
            endpoint,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        candidates = data.get("candidates") or []
        if not candidates:
            return ""
        parts = (candidates[0].get("content") or {}).get("parts") or []
        return "".join(str(p.get("text", "")) for p in parts).strip()

    return _call


class HybridChatBackend:
    def __init__(
        self,
        ollama_url: str = "http://localhost:11434",
        ollama_model: str = "",
        enable_ollama: bool = False,
        max_history: int = 5,
    ) -> None:
        self.ollama_url = ollama_url.rstrip("/")
        self.ollama_model = ollama_model
        self.enable_ollama = enable_ollama
        self.max_history = max_history
        self._online_provider: Optional[Callable[[List[Dict[str, str]]], str]] = None
        self._history: List[Dict[str, str]] = []
        self._lock = threading.Lock()
        self.last_error: str = ""

    def set_online_provider(
        self, provider: Optional[Callable[[List[Dict[str, str]]], str]]
    ) -> None:
        self._online_provider = provider

    def clear_history(self) -> None:
        with self._lock:
            self._history.clear()

    def _build_messages(self, user_text: str) -> List[Dict[str, str]]:
        with self._lock:
            msgs = [{"role": "system", "content": ARIA_JSON_SYSTEM_PROMPT}]
            msgs.extend(self._history[-(self.max_history * 2):])
            msgs.append({"role": "user", "content": user_text})
            return msgs

    def _remember(self, user_text: str, assistant_json: Dict[str, str]) -> None:
        with self._lock:
            self._history.append({"role": "user", "content": user_text})
            self._history.append({
                "role": "assistant",
                "content": json.dumps(assistant_json, ensure_ascii=False),
            })
            if len(self._history) > self.max_history * 2:
                self._history = self._history[-(self.max_history * 2):]

    def ask(self, user_text: str, is_online: bool = True) -> Tuple[Dict[str, str], str]:
        messages = self._build_messages(user_text)
        self.last_error = ""

        if is_online and self._online_provider is not None:
            try:
                raw = (self._online_provider(messages) or "").strip()
                if raw:
                    parsed = _parse_ai_json(raw)
                    self._remember(user_text, parsed)
                    return parsed, "online-ai"
            except Exception as exc:
                self.last_error = str(exc)
                print(f"[Aria Brain] Online AI failed: {exc}", flush=True)

        if self.enable_ollama:
            raw = self._ask_ollama(messages)
            if raw:
                parsed = _parse_ai_json(raw)
                self._remember(user_text, parsed)
                return parsed, f"ollama:{self.ollama_model}"

        if not is_online:
            hint = "We're offline, boss—local PC search and Aria commands still work!"
        elif self._online_provider is None:
            hint = "Add your Gemini API key in aria_secrets.json to unlock online AI!"
        else:
            hint = f"Online AI hiccup ({self.last_error[:60]}). Try again in a moment."
        return {
            "reply": hint,
            "emotion": "curious",
            "action": "none",
            "arg": "",
        }, "offline-none"

    def _pick_ollama_model(self) -> str:
        if self.ollama_model:
            return self.ollama_model
        try:
            req = urllib.request.Request(f"{self.ollama_url}/api/ps", method="GET")
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                running = json.loads(resp.read().decode("utf-8")).get("models") or []
            if running:
                self.ollama_model = str(running[0].get("name", ""))
                return self.ollama_model
        except Exception:
            pass
        req = urllib.request.Request(f"{self.ollama_url}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            models = json.loads(resp.read().decode("utf-8")).get("models") or []
        for m in models:
            name = str(m.get("name", ""))
            if name and "embed" not in name.lower():
                self.ollama_model = name
                return self.ollama_model
        return ""

    def _ask_ollama(self, messages: List[Dict[str, str]]) -> str:
        from urllib.error import HTTPError

        def _post(body: dict) -> dict:
            req = urllib.request.Request(
                f"{self.ollama_url}/api/chat",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=60.0) as resp:
                return json.loads(resp.read().decode("utf-8"))

        try:
            model = self._pick_ollama_model()
            if not model:
                self.last_error = "Ollama API returned 0 models on localhost:11434"
                return ""
            body = {
                "model": model,
                "messages": messages,
                "format": "json",
                "think": False,
                "stream": False,
                "keep_alive": "2m",
                "options": {
                    "num_ctx": 1536,
                    "num_predict": 220,
                    "temperature": 0.2,
                },
            }
            try:
                data = _post(body)
            except HTTPError:
                body.pop("think", None)
                data = _post(body)
            return str((data.get("message") or {}).get("content", "")).strip()
        except Exception as exc:
            self.last_error = str(exc)
            print(f"[Aria Brain] Ollama request error: {exc}", flush=True)
            return ""


# ---------------------------------------------------------------------------
# Central Aria Brain (Command Center)
# ---------------------------------------------------------------------------

class AriaBrain(QObject):
    input_received = Signal(str, str)        # (source, user_text)
    reply_ready = Signal(str, str, str)      # (reply_text, backend, source)
    turn_finished = Signal(str)              # (source) emitted after every completed turn
    thinking_changed = Signal(bool)          # True while waiting on STT or LLM

    _action_ready = Signal(dict)
    _timer_requested = Signal(float, str)

    def __init__(
        self,
        aria=None,
        ollama_model: str = "",
        enable_ollama: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.aria = aria
        self.stt = HybridSpeechRecognizer()
        self.chat = HybridChatBackend(
            ollama_model=ollama_model,
            enable_ollama=enable_ollama,
        )
        self.searcher = EverythingSearcher()
        self._active_timers: List[QTimer] = []
        self._pending_lock = threading.Lock()
        self._pending_action: Optional[Dict[str, Any]] = None

        allow_ctl = True if aria is None else bool(aria.cfg.get("allow_input_control", True))
        self.controller = InputController(enabled=allow_ctl)

        api_key, gemini_model = load_gemini_config()
        if api_key and not api_key.startswith("PASTE_"):
            self.attach_online_ai(make_gemini_provider(api_key, gemini_model))
            print(f"[Aria Brain] Connected Google Gemini ({gemini_model})", flush=True)

        self._action_ready.connect(self._execute_action)
        self._timer_requested.connect(self._schedule_timer)

    def is_online(self) -> bool:
        if self.aria is not None and hasattr(self.aria, "life"):
            return not bool(self.aria.life.is_offline)
        return True

    def attach_online_ai(self, provider: Callable[[List[Dict[str, str]]], str]) -> None:
        self.chat.set_online_provider(provider)

    # -----------------------------------------------------------------------
    # Public Entry Points
    # -----------------------------------------------------------------------
    def process_audio(self, pcm_bytes: bytes, sample_rate: int = 16000) -> None:
        def _worker() -> None:
            self.thinking_changed.emit(True)
            try:
                text, stt_engine = self.stt.transcribe(
                    pcm_bytes, is_online=self.is_online(), sample_rate=sample_rate
                )
                if not text:
                    self._action_ready.emit({
                        "emotion": "curious",
                        "speech": "Didn't catch that—say it again!",
                        "duration": 3.2,
                        "source": "voice",
                        "backend": stt_engine,
                    })
                    return
                self._route_and_dispatch(text, source="voice")
            finally:
                self.thinking_changed.emit(False)

        threading.Thread(target=_worker, daemon=True).start()

    def process_text(self, text: str, source: str = "chat") -> None:
        clean = (text or "").strip()
        if not clean:
            return
        threading.Thread(
            target=self._route_and_dispatch, args=(clean, source), daemon=True
        ).start()
    def _route_and_dispatch(self, text: str, source: str) -> None:
        aria_log("INPUT", f"({source}) {text!r}")
        self.input_received.emit(source, text)

        pending_reply = self._check_pending_confirmation(text)
        if pending_reply is not None:
            aria_log("ROUTE", f"Matched Layer 0 confirmation -> {pending_reply.get('speech', '')!r}")
            pending_reply["source"] = source
            pending_reply.setdefault("backend", "confirm")
            self._action_ready.emit(pending_reply)
            return

        force_ai = False
        query_text = text
        if query_text.lower().startswith("/ai "):
            force_ai = True
            query_text = query_text[4:].strip()

        if not force_ai:
            action = self._match_local_command(query_text)
            if action is not None:
                aria_log(
                    "ROUTE",
                    f"Matched Layer 1 local -> cmd={action.get('cmd')} backend={action.get('backend', 'local-cmd')} log={action.get('log')}",
                )
                action["source"] = source
                action.setdefault("backend", "local-cmd")
                self._action_ready.emit(action)
                return

        if re.search(r"\b(clipboard|what\s+i\s+(?:just\s+)?copied)\b", query_text.lower()):
            clip = self.controller.read_clipboard(max_chars=2000)
            if clip:
                aria_log("ROUTE", f"Attached clipboard ({len(clip)} chars) to AI prompt")
                query_text = f"{query_text}\n\n[User's clipboard content]:\n{clip}"

        aria_log("ROUTE", "Sending to Layer 2 AI...")
        self.thinking_changed.emit(True)
        try:
            parsed, backend = self.chat.ask(query_text, is_online=self.is_online())
            aria_log(
                "AI",
                f"backend={backend} action={parsed.get('action')} arg={parsed.get('arg')!r} reply={parsed.get('reply')!r}",
            )
            action = self._ai_json_to_action(parsed, source=source, backend=backend)
            self._action_ready.emit(action)
        finally:
            self.thinking_changed.emit(False)


    # -----------------------------------------------------------------------
    # Layer 0: Conversational Confirmations & Everything PC Search
    # -----------------------------------------------------------------------
    def _set_pending(self, payload: Dict[str, Any], ttl_sec: float = 90.0) -> None:
        payload["expires_at"] = time.monotonic() + ttl_sec
        with self._pending_lock:
            self._pending_action = payload

    def _check_pending_confirmation(self, raw_text: str) -> Optional[Dict[str, Any]]:
        with self._pending_lock:
            pending = self._pending_action
            if pending is None:
                return None
            if time.monotonic() > pending.get("expires_at", 0.0):
                aria_log("CONFIRM", f"Expired pending action: {pending.get('type')}")
                self._pending_action = None
                return None

        ptype = pending.get("type")
        low = re.sub(r"^(?:hey\s+aria|aria)[,\s]+", "", raw_text.strip().lower()).strip(" ?!.")
        words = re.findall(r"[a-z']+", low)

        yes_core = {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "haan", "ha", "confirm", "please"}
        no_core = {"no", "nope", "nah", "nahi", "na", "cancel", "nevermind", "don't", "dont", "not"}
        confirm_verbs = {"close", "open", "click", "lock", "delete", "show", "do", "go"}
        filler = {
            "it", "them", "both", "all", "that", "the", "a", "folder", "location",
            "app", "window", "tab", "ahead", "me", "just", "now", "thanks", "thank",
            "you", "leave", "never", "mind", "boss", "aria", "bro",
        }
        target_words = set(re.findall(r"[a-z]+", str(pending.get("arg") or pending.get("name") or "").lower()))

        has_no = bool(set(words) & no_core) or low in ("never mind", "leave it")
        has_yes = (
            bool(set(words) & yes_core)
            or any(
                p in low
                for p in (
                    "go ahead", "do it", "close it", "open it", "click it",
                    "lock it", "show me", "open location", "open the folder",
                )
            )
        )

        allowed_no = no_core | confirm_verbs | filler | target_words
        allowed_yes = yes_core | confirm_verbs | filler | target_words

        is_no = bool(words) and has_no and set(words).issubset(allowed_no)
        is_yes = bool(words) and not has_no and has_yes and set(words).issubset(allowed_yes)
        aria_log("CONFIRM", f"pending={ptype} arg={pending.get('arg')!r} low={low!r} is_yes={is_yes} is_no={is_no}")

        if ptype == "open_location":
            if re.fullmatch(r"(?:open|launch|run)\s+(?:the\s+)?file(?:\s+please)?", low):
                with self._pending_lock:
                    self._pending_action = None
                ok = open_file(pending["path"])
                name = pending["name"]
                return {
                    "emotion": "proud" if ok else "frustrated",
                    "hand": "cheer" if ok else "",
                    "speech": f"Opening {name}!" if ok else f"Couldn't open {name}.",
                    "log": f"Opened file: {name[:24]}",
                }
            if is_yes:
                with self._pending_lock:
                    self._pending_action = None
                ok = open_file_location(pending["path"])
                name = pending["name"]
                return {
                    "emotion": "proud" if ok else "frustrated",
                    "hand": "cheer" if ok else "",
                    "speech": f"Opening the location for {name}!" if ok else f"Couldn't open the folder for {name}.",
                    "log": f"Opened location: {name[:22]}",
                }
            if is_no:
                with self._pending_lock:
                    self._pending_action = None
                return {
                    "emotion": "smile",
                    "speech": "Alright, leaving it closed!",
                    "log": "Cancelled opening file location",
                }

        elif ptype == "confirm_control":
            if is_yes:
                with self._pending_lock:
                    self._pending_action = None
                return self._run_control(pending["op"], pending["arg"], confirmed=True)
            if is_no:
                with self._pending_lock:
                    self._pending_action = None
                return {
                    "emotion": "smile",
                    "speech": "Cancelled—didn't touch anything!",
                    "log": "Cancelled PC control",
                }

        with self._pending_lock:
            self._pending_action = None
        return None

    def _run_pc_search(self, query: str, scope: str = "") -> Dict[str, Any]:
        clean_q = query.strip(" \"'?.!")
        clean_scope = scope.strip().lower()
        hits, err = self.searcher.search(clean_q, scope=clean_scope)
        if err:
            return {
                "emotion": "curious",
                "speech": err,
                "duration": 5.5,
                "backend": "everything-err",
                "log": "Everything search unavailable",
            }

        if not hits:
            where = f" in {clean_scope}" if clean_scope else " on your PC"
            return {
                "emotion": "curious",
                "speech": f"I couldn't find anything matching {clean_q}{where}.",
                "duration": 4.2,
                "backend": "everything",
                "log": f"PC search (0 hits): {clean_q[:20]}",
            }

        top = hits[0]
        folder_label = top.friendly_folder()
        self._set_pending({
            "type": "open_location",
            "path": top.path,
            "name": top.name,
        })

        extra = f" (plus {len(hits) - 1} more)" if len(hits) > 1 else ""
        return {
            "emotion": "proud",
            "speech": f"I found {top.name} in {folder_label}{extra}. Want me to open its location?",
            "duration": 6.0,
            "backend": "everything",
            "log": f"Found: {top.name[:24]}",
        }
    
    def _run_control(self, op: str, arg: str = "", confirmed: bool = False) -> Dict[str, Any]:
     aria_log("CONTROL", f"Running op={op!r} arg={arg!r} confirmed={confirmed}")
     if op == "close_app":
         res = self.controller.close_app(arg, confirmed=confirmed)
     elif op == "hotkey":
         res = self.controller.run_shortcut(arg, confirmed=confirmed)
     elif op == "scroll":
         parts = arg.split("|", 1)
         res = self.controller.scroll(parts[0], parts[1] if len(parts) > 1 else "normal")
     elif op == "type_text":
         press_enter = arg.lower().endswith("|enter")
         txt = arg[:-6] if press_enter else arg
         res = self.controller.type_text(txt, press_enter=press_enter)
     elif op == "click_ui":
         res = self.controller.click_ui(arg, confirmed=confirmed)
     elif op == "focus_type_ui":
         parts = arg.split("|", 1)
         if len(parts) < 2:
             return {"emotion": "curious", "speech": "Tell me both the box name and what to type.", "backend": "pc-ctl"}
         res = self.controller.focus_and_type_ui(parts[0], parts[1], press_enter=True)
     else:
         return {"emotion": "curious", "speech": "Unknown control action.", "backend": "pc-ctl"}

     if res.needs_confirm:
         self._set_pending({"type": "confirm_control", "op": op, "arg": arg})
         return {
             "emotion": "curious",
             "speech": res.message,
             "duration": 5.5,
             "backend": "pc-ctl-confirm",
             "log": f"Confirm: {res.confirm_label}",
         }

     return {
         "emotion": "smile" if res.ok else "curious",
         "speech": res.message,
         "duration": 3.2,
         "backend": "pc-ctl",
         "log": res.log or f"Control: {op}",
     }

    # -----------------------------------------------------------------------
    # Layer 1: Instant Offline Command Router
    # -----------------------------------------------------------------------
    def _match_local_command(self, raw_text: str) -> Optional[Dict[str, Any]]:
        t = raw_text.strip()
        low = re.sub(r"^(?:hey\s+aria|aria)[,\s]+", "", t.lower()).strip()
        low = low.rstrip("?!.")

        # --- 0. End Continuous Conversation ---
        if re.fullmatch(
            r"(?:bye|goodbye|bye\s+aria|see\s+ya|stop\s+listening|end\s+conversation|"
            r"that'?s\s+all|we'?re\s+done|nothing\s+else|thanks?\s+bye)",
            low,
        ):
            return {
                "cmd": "end_conversation",
                "emotion": "smile",
                "hand": "wave",
                "speech": "Alright, catch you later, boss!",
                "duration": 3.0,
                "log": "Ended conversation by voice",
            }

        # --- A. Quick Web & YouTube Search ---
        yt_patterns = (
            r"^(?:search|find|look\s+up|play)\s+(?:for\s+)?(.+?)\s+(?:on|in)\s+youtube$",
            r"^(?:search\s+youtube(?:\s+for)?|youtube\s+search(?:\s+for)?|youtube)\s+(.+)$",
        )
        for pat in yt_patterns:
            m = re.match(pat, low)
            if m:
                query = m.group(1).strip()
                if query:
                    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
                    _launch_windows_target(url)
                    return {
                        "emotion": "smile",
                        "speech": f"Searching YouTube for {query}!",
                        "duration": 3.5,
                        "log": f"YouTube search: {query[:24]}",
                    }

        g_patterns = (
            r"^(?:search|find|look\s+up)\s+(?:for\s+)?(.+?)\s+(?:on|in)\s+google$",
            r"^(?:search\s+google(?:\s+for)?|google\s+search(?:\s+for)?|google|search\s+(?:the\s+web\s+)?for)\s+(.+)$",
        )
        for pat in g_patterns:
            m = re.match(pat, low)
            if m:
                query = m.group(1).strip()
                if query:
                    url = "https://www.google.com/search?q=" + urllib.parse.quote_plus(query)
                    _launch_windows_target(url)
                    return {
                        "emotion": "curious",
                        "speech": f"Googling {query} for you!",
                        "duration": 3.5,
                        "log": f"Google search: {query[:24]}",
                    }

        # --- A2. Whole-PC File Search via Everything ---
        pc_scoped = re.match(
            r"^(?:search|find|locate|look\s+for)\s+(?:for\s+)?(?:a\s+|the\s+)?(?:file\s+|folder\s+)?(.+?)\s+"
            r"(?:on|in)\s+(?:my\s+)?(pc|computer|laptop|desktop|downloads|documents|pictures|photos|videos|music)$",
            low,
        )
        if pc_scoped:
            return self._run_pc_search(pc_scoped.group(1), pc_scoped.group(2))

        pc_prefix = re.match(
            r"^(?:search\s+(?:my\s+)?(pc|computer|laptop|desktop|downloads|documents)\s+for|"
            r"find\s+(?:the\s+)?(?:file|folder)|locate\s+(?:the\s+)?(?:file|folder)?)\s+(.+)$",
            low,
        )
        if pc_prefix:
            scope = pc_prefix.group(1) or ""
            query = pc_prefix.group(2)
            return self._run_pc_search(query, scope)

        # --- B. Countdown Timers & Reminders ---
        timer_match = re.search(
            r"\b(?:timer|remind(?:er)?(?:\s+me)?)\b.*?\b(\d+(?:\.\d+)?)\s*"
            r"(sec(?:ond)?s?|min(?:ute)?s?|h(?:ou)?rs?)\b(?:\s+(?:to|for)\s+(.+))?",
            low,
        )
        if timer_match:
            amount = float(timer_match.group(1))
            unit = timer_match.group(2)
            label = (timer_match.group(3) or "Timer").strip()
            mult = 3600.0 if unit.startswith("h") else 60.0 if unit.startswith("m") else 1.0
            total_sec = max(1.0, amount * mult)
            self._timer_requested.emit(total_sec, label)
            pretty_amt = int(amount) if amount.is_integer() else amount
            msg = (
                f"Timer set for {pretty_amt} {unit}—I'll remind you to {label}!"
                if label != "Timer"
                else f"Timer set for {pretty_amt} {unit}, boss!"
            )
            return {
                "emotion": "proud",
                "hand": "cheer",
                "speech": msg,
                "duration": 4.0,
                "log": f"Timer: {pretty_amt} {unit} ({label[:18]})",
            }

        # --- C. PC & Media Controls ---
        # --- C2. Tier 1 & Tier 2: Keyboard, Scroll, Dictation, Clipboard & UI Click ---
        scroll_m = re.match(
            r"^scroll\s+(up|down|to\s+the\s+top|to\s+top|top|to\s+the\s+bottom|to\s+bottom|bottom)"
            r"(?:\s+(a\s+little|a\s+bit|more|a\s+lot|further))?$",
            low,
        )
        if scroll_m:
            raw_dir = scroll_m.group(1)
            direction = "top" if "top" in raw_dir else "bottom" if "bottom" in raw_dir else raw_dir
            mod = (scroll_m.group(2) or "").strip()
            amt = "small" if ("little" in mod or "bit" in mod) else "big" if ("lot" in mod or "further" in mod) else "more" if "more" in mod else "normal"
            return self._run_control("scroll", f"{direction}|{amt}")

        type_m = re.match(r"^(?:type|dictate|write)\s+(.+)$", t.strip(), flags=re.IGNORECASE)
        if type_m:
            payload = type_m.group(1).strip()
            enter_flag = False
            if re.search(r"\s+(?:and\s+)?(?:press\s+enter|hit\s+enter|send\s+it)$", payload, flags=re.IGNORECASE):
                payload = re.sub(r"\s+(?:and\s+)?(?:press\s+enter|hit\s+enter|send\s+it)$", "", payload, flags=re.IGNORECASE).strip()
                enter_flag = True
            return self._run_control("type_text", f"{payload}|enter" if enter_flag else payload)

        click_m = re.match(r"^(?:click|press|tap)\s+(?:on\s+)?(?:the\s+)?(.+?)(?:\s+button|\s+tab)?$", low)
        if click_m and click_m.group(1) not in ("enter", "escape", "space"):
            return self._run_control("click_ui", click_m.group(1).strip())

        if re.search(r"\b(what(?:'s|\s+is)\s+(?:on|in)\s+my\s+clipboard|read\s+(?:my\s+)?clipboard)\b", low):
            clip = self.controller.read_clipboard(max_chars=160)
            msg = f"Clipboard says: {clip}" if clip else "Your clipboard is empty right now."
            return {"emotion": "curious", "speech": msg, "duration": 5.5, "log": "Read clipboard"}

        quick_shortcuts = {
            "switch window": "switch_window", "alt tab": "switch_window", "next window": "switch_window",
            "snap left": "snap_left", "snap window left": "snap_left", "snap this left": "snap_left",
            "snap right": "snap_right", "snap window right": "snap_right", "snap this right": "snap_right",
            "maximize": "maximize", "maximize window": "maximize",
            "minimize": "minimize", "minimize window": "minimize",
            "show desktop": "show_desktop", "minimize everything": "show_desktop", "minimize all": "show_desktop",
            "new tab": "new_tab", "open new tab": "new_tab",
            "close tab": "close_tab", "close this tab": "close_tab",
            "reopen tab": "reopen_tab", "reopen closed tab": "reopen_tab",
            "next tab": "next_tab", "previous tab": "prev_tab",
            "refresh": "refresh", "reload page": "refresh", "refresh page": "refresh",
            "zoom in": "zoom_in", "zoom out": "zoom_out", "reset zoom": "zoom_reset",
            "copy": "copy", "copy that": "copy", "paste": "paste", "paste here": "paste",
            "undo": "undo", "redo": "redo", "select all": "select_all", "save file": "save",
            "go back": "go_back", "go forward": "go_forward",
            "close window": "close_window", "close this window": "close_window",
            "lock pc": "lock_pc", "lock my pc": "lock_pc", "lock screen": "lock_pc",
            "press enter": "press_enter", "press escape": "press_escape",
        }
        if low in quick_shortcuts:
            return self._run_control("hotkey", quick_shortcuts[low])
        if re.search(r"\b(next\s+(track|song)|skip\s+(track|song))\b", low):
            _tap_vk(VK_MEDIA_NEXT_TRACK)
            return {"emotion": "smile", "speech": "Skipping to the next track!", "log": "Media: Next track"}

        close_app_m = re.match(
         r"^(?:close|quit|exit)\s+(?:the\s+)?(.+?)(?:\s+app|\s+application)?$",
         low,
        )
        if close_app_m:
            target_app = close_app_m.group(1).strip()
            skip_words = {
                "tab", "this tab", "current tab",
                "window", "this window", "current window",
                "focus", "focus mode", "aria", "yourself",
            }
            if target_app and target_app not in skip_words:
                return self._run_control("close_app", target_app)

        if re.search(r"\b(previous\s+(track|song)|last\s+song|go\s+back\s+a\s+song)\b", low):
            _tap_vk(VK_MEDIA_PREV_TRACK)
            return {"emotion": "smile", "speech": "Back to the previous track!", "log": "Media: Previous track"}

        if low in ("play", "pause", "play pause", "pause music", "resume music", "play music", "stop music"):
            _tap_vk(VK_MEDIA_STOP if low == "stop music" else VK_MEDIA_PLAY_PAUSE)
            return {"emotion": "smile", "speech": "Toggled playback!", "log": "Media: Play/Pause"}

        if re.search(r"\b(volume\s+up|turn\s+(?:it|the\s+volume)\s+up|louder)\b", low):
            _tap_vk(VK_VOLUME_UP, repeat=5)
            return {"emotion": "smile", "speech": "Turning the volume up!", "log": "System: Volume up"}

        if re.search(r"\b(volume\s+down|turn\s+(?:it|the\s+volume)\s+down|quieter|softer)\b", low):
            _tap_vk(VK_VOLUME_DOWN, repeat=5)
            return {"emotion": "smile", "speech": "Turning the volume down.", "log": "System: Volume down"}

        if re.search(r"\b(mute\s+(?:pc|system|audio|sound|volume)|unmute\s+(?:pc|system|audio|sound|volume))\b", low):
            _tap_vk(VK_VOLUME_MUTE)
            return {"emotion": "smile", "speech": "Toggled system mute!", "log": "System: Mute toggle"}

        open_match = re.match(r"^(?:open|launch|start)\s+(.+)$", low)
        if open_match:
            app_key = open_match.group(1).strip()
            if app_key in ("panel", "control panel", "aria panel", "aria settings"):
                return {"cmd": "open_panel", "emotion": "smile", "speech": "Opening my control panel!"}
            if app_key in APP_TARGETS:
                target, label = APP_TARGETS[app_key]
                ok = _launch_windows_target(target)
                return {
                    "emotion": "proud" if ok else "frustrated",
                    "speech": f"Opening {label}!" if ok else f"Couldn't launch {label}.",
                    "log": f"Opened {label}" if ok else f"Failed to open {label}",
                }

        # --- D. Quick System & Clock Utilities ---
        if re.search(r"\b(what\s+time|current\s+time|tell\s+me\s+the\s+time)\b", low) or low == "time":
            now_str = datetime.now().strftime("%I:%M %p").lstrip("0")
            return {"emotion": "smile", "speech": f"It's {now_str}, boss.", "log": f"Time check ({now_str})"}

        if re.search(r"\b(what(?:'s|\s+is)\s+(?:today'?s?\s+)?date|what\s+day\s+is\s+it)\b", low) or low == "date":
            date_str = datetime.now().strftime("%A, %B %d, %Y")
            return {"emotion": "smile", "speech": f"Today is {date_str}.", "log": "Date check"}

        if re.search(r"\b(battery|cpu|ram|system\s+status|laptop\s+status|vitals)\b", low):
            return {"cmd": "report_vitals", "emotion": "curious"}

        if re.search(r"\b(what\s+song|what(?:'s|\s+is)\s+playing|current\s+track)\b", low):
            return {"cmd": "report_media", "emotion": "curious"}

        # --- E. Aria Companion Controls ---
        if re.search(r"\b(focus\s+mode|enter\s+focus|study\s+mode)\b", low):
            return {"cmd": "set_mood", "arg": "focus"}

        if re.search(r"\b(exit\s+focus|leave\s+focus|normal\s+mode|warm\s+flame|idle\s+mode)\b", low):
            return {"cmd": "set_mood", "arg": "idle", "speech": "Back to warm flame!"}

        if re.search(r"\b(go\s+to\s+sleep|sleep\s+mode|good\s*night|take\s+a\s+nap)\b", low):
            return {"cmd": "set_mood", "arg": "sleep"}

        if re.search(r"\b(wake\s+up|rise\s+and\s+shine)\b", low):
            return {"cmd": "wake_up"}

        if re.search(r"\b(cuddle|hug\s+me|good\s+girl|good\s+flame)\b", low):
            return {"cmd": "cuddle"}

        if re.search(r"\b(wave|say\s+hi|say\s+hello)\b", low):
            return {"cmd": "wave"}

        if re.search(r"\b(pin\s+here|stay\s+put|stay\s+here|don't\s+move|stop\s+moving)\b", low):
            return {"cmd": "set_roam", "arg": "stay"}

        if re.search(r"\b(unpin|free\s+roam|wander|move\s+around)\b", low):
            return {"cmd": "set_roam", "arg": "wander"}

        if re.search(r"\b(perch|sit\s+on\s+(?:my\s+)?window)\b", low):
            return {"cmd": "set_roam", "arg": "perch"}

        if re.search(r"\b(play\s+a\s+game|let'?s\s+play|mini\s*game|chase\s+me|catch\s+me)\b", low):
            return {"cmd": "start_game"}

        if re.search(r"\b(zip|flee|zoom|run\s+away)\b", low):
            return {"cmd": "flee", "emotion": "giggle", "speech": "Catch me if you can!"}

        if re.search(r"\b(mute\s+voice|be\s+quiet|shut\s+up|silent\s+mode|voice\s+off)\b", low):
            return {"cmd": "set_voice", "arg": False}

        if re.search(r"\b(unmute\s+voice|voice\s+on|speak\s+up|you\s+can\s+talk)\b", low):
            return {"cmd": "set_voice", "arg": True}

        if re.search(r"\b(grow|get\s+bigger|bigger\s+flame)\b", low):
            return {"cmd": "resize", "arg": 16.0}

        if re.search(r"\b(shrink|get\s+smaller|smaller\s+flame)\b", low):
            return {"cmd": "resize", "arg": -16.0}

        if re.search(r"\b(clear\s+(?:chat|memory|history)|forget\s+our\s+chat)\b", low):
            self.chat.clear_history()
            return {"emotion": "smile", "speech": "Fresh slate! Chat memory cleared.", "log": "Cleared AI history"}

        return None

    # -----------------------------------------------------------------------
    # Layer 2: Translate Structured AI JSON Into Real Actions
    # -----------------------------------------------------------------------
    def _ai_json_to_action(
        self, parsed: Dict[str, str], source: str, backend: str
    ) -> Dict[str, Any]:
        reply = parsed.get("reply", "").strip()
        emotion = parsed.get("emotion", "smile")
        act = parsed.get("action", "none")
        arg = parsed.get("arg", "").strip()
        arg_low = arg.lower()

        if act == "search_pc" and arg:
            parts = arg.split("|", 1)
            query = parts[0].strip()
            scope = parts[1].strip() if len(parts) > 1 else ""
            res = self._run_pc_search(query, scope)
            res["source"] = source
            res["backend"] = f"{backend}->search_pc"
            return res
        
        if act in ("close_app", "hotkey", "scroll", "type_text", "click_ui", "focus_type_ui") and arg:
            res = self._run_control(act, arg)
            res["source"] = source
            res["backend"] = f"{backend}->{act}"
            if reply and not res.get("backend", "").endswith("confirm") and res.get("emotion") != "curious":
                res["speech"] = reply
            return res

        base: Dict[str, Any] = {
            "emotion": emotion,
            "speech": reply,
            "duration": max(4.0, min(9.0, len(reply) * 0.055 + 2.0)),
            "source": source,
            "backend": f"{backend}->{act}" if act != "none" else backend,
            "log": f"AI ({act}): {arg[:22]}" if act != "none" else f"AI chat ({backend})",
        }

        if act == "end_conversation":
            base["cmd"] = "end_conversation"
            base["hand"] = "wave"
            base["speech"] = reply or "Catch you later, boss!"
        elif act == "youtube_search" and arg:
            url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(arg)
            _launch_windows_target(url)
            base["speech"] = reply or f"Searching YouTube for {arg}!"
        elif act == "google_search" and arg:
            url = "https://www.google.com/search?q=" + urllib.parse.quote_plus(arg)
            _launch_windows_target(url)
            base["speech"] = reply or f"Googling {arg} for you!"
        elif act == "open_app" and arg_low:
            if arg_low in ("panel", "control panel", "aria panel"):
                base["cmd"] = "open_panel"
            elif arg_low in APP_TARGETS:
                target, label = APP_TARGETS[arg_low]
                _launch_windows_target(target)
                base["speech"] = reply or f"Opening {label}!"
        elif act == "media" and arg_low:
            vk_map = {
                "play_pause": (VK_MEDIA_PLAY_PAUSE, 1),
                "next": (VK_MEDIA_NEXT_TRACK, 1),
                "prev": (VK_MEDIA_PREV_TRACK, 1),
                "stop": (VK_MEDIA_STOP, 1),
                "vol_up": (VK_VOLUME_UP, 5),
                "vol_down": (VK_VOLUME_DOWN, 5),
                "mute": (VK_VOLUME_MUTE, 1),
            }
            if arg_low in vk_map:
                vk, rep = vk_map[arg_low]
                _tap_vk(vk, repeat=rep)
        elif act == "set_timer" and arg:
            parts = arg.split("|", 1)
            m = re.search(r"(\d+(?:\.\d+)?)", parts[0])
            if m:
                secs = max(1.0, float(m.group(1)))
                label = parts[1].strip() if len(parts) > 1 and parts[1].strip() else "Timer"
                self._timer_requested.emit(secs, label)
                base["hand"] = "cheer"
        elif act == "set_mood" and arg_low in ("idle", "focus", "sleep", "music"):
            base["cmd"] = "set_mood"
            base["arg"] = arg_low
        elif act == "set_roam" and arg_low in ("wander", "perch", "stay"):
            base["cmd"] = "set_roam"
            base["arg"] = arg_low
        elif act in ("wake_up", "cuddle", "wave", "start_game", "flee", "report_vitals", "report_media"):
            base["cmd"] = act
        elif act == "set_voice":
            base["cmd"] = "set_voice"
            base["arg"] = arg_low not in ("off", "false", "0", "mute")
        elif act == "resize":
            base["cmd"] = "resize"
            base["arg"] = -16.0 if "small" in arg_low or "shrink" in arg_low else 16.0
        elif act == "report_time":
            now_str = datetime.now().strftime("%I:%M %p").lstrip("0")
            base["speech"] = f"It's {now_str}, boss."
        elif act == "report_date":
            date_str = datetime.now().strftime("%A, %B %d, %Y")
            base["speech"] = f"Today is {date_str}."

        return base

    # -----------------------------------------------------------------------
    # Main-Thread Execution
    # -----------------------------------------------------------------------
    def _schedule_timer(self, seconds: float, label: str) -> None:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(int(seconds * 1000))

        def _on_done() -> None:
            if timer in self._active_timers:
                self._active_timers.remove(timer)
            msg = (
                f"Time's up, boss—reminder to {label}!"
                if label != "Timer"
                else "Ding! Your timer is up, boss!"
            )
            self._execute_action({
                "emotion": "hydrate",
                "hand": "cheer",
                "burst": True,
                "speech": msg,
                "duration": 6.0,
                "source": "timer",
                "backend": "timer",
                "log": f"Timer finished: {label[:20]}",
            })

        timer.timeout.connect(_on_done)
        self._active_timers.append(timer)
        timer.start()

    
    def _execute_action(self, action: Dict[str, Any]) -> None:
        source = str(action.get("source", "chat"))
        backend = str(action.get("backend", "local-cmd"))
        cmd = action.get("cmd")
        arg = action.get("arg")
        speech = str(action.get("speech", ""))
        duration = float(action.get("duration", 4.5))
        aria_log("ACTION", f"src={source} backend={backend} cmd={cmd} arg={arg!r} speech={speech!r}")
        aria = self.aria

        if aria is None:
            reply = speech or f"[cmd:{cmd} arg:{arg}]"
            self.reply_ready.emit(reply, backend, source)
            self.turn_finished.emit(source)
            return

        now = time.perf_counter()

        if cmd == "end_conversation":
            aria.end_conversation(reason="Ended conversation", announce=False)
        elif cmd == "set_mood":
            if str(arg) == "sleep":
                aria.end_conversation(reason="Went to sleep", announce=False)
            aria.set_mood(str(arg))
            if speech:
                aria.say(speech, duration, force_voice=(source == "voice"))
        elif cmd == "wake_up":
            aria.wake_up("Woken by command")
        elif cmd == "cuddle":
            aria.trigger_cuddle()
        elif cmd == "wave":
            aria.trigger_wave("Hey there, boss!")
        elif cmd == "set_roam":
            aria.set_roam_mode(str(arg))
        elif cmd == "start_game":
            aria.start_mini_game(via_poke=False)
        elif cmd == "flee":
            aria.flee_cursor()
        elif cmd == "open_panel":
            aria.open_panel()
        elif cmd == "set_voice":
            on = bool(arg)
            aria.set_setting("voice_enabled", on)
            speech = "Voice back on, boss!" if on else "Going quiet—bubbles only."
        elif cmd == "resize":
            new_h = float(aria.cfg.get("pet_height", 108.0)) + float(arg)
            aria.set_setting("pet_height", new_h)
            speech = "Growing taller!" if float(arg) > 0 else "Shrinking down a bit!"
        elif cmd == "report_vitals":
            snap = aria.latest_snap
            parts = []
            if snap.battery_pct is not None:
                plug = "charging" if snap.plugged else "on battery"
                parts.append(f"Battery {snap.battery_pct}% ({plug})")
            parts.append(f"CPU {int(snap.cpu_pct)}%")
            parts.append(f"RAM {int(snap.ram_pct)}%")
            speech = " · ".join(parts) + "."
        elif cmd == "report_media":
            snap = aria.latest_snap
            if snap.music_playing and snap.media_title:
                speech = f"Playing {snap.media_title} on {snap.media_app or 'media player'}."
            elif snap.music_playing:
                speech = f"Music is playing on {snap.media_app or 'your PC'}."
            else:
                speech = "Nothing is playing right now."

        emotion = action.get("emotion")
        if emotion:
            aria.anim.emote(str(emotion))
        hand = action.get("hand")
        if hand:
            aria.physics.trigger_hands(str(hand), now, 1.6)
        if action.get("burst"):
            aria.anim.burst(now, 10, 0.95, 1.25)

        if speech and cmd not in ("set_mood", "wake_up", "cuddle", "wave", "set_roam", "start_game"):
            aria.say(speech, duration=duration, force_voice=(source == "voice"))

        if action.get("log"):
            aria.log_event(str(action["log"]))

        if speech:
            self.reply_ready.emit(speech, backend, source)
        self.turn_finished.emit(source)

    def shutdown(self) -> None:
        for t in list(self._active_timers):
            t.stop()
        self._active_timers.clear()


if __name__ == "__main__":
    from PySide6.QtCore import QCoreApplication

    app = QCoreApplication(sys.argv)
    brain = AriaBrain()
    brain.reply_ready.connect(lambda r, b, _s: print(f"  [Aria · {b}] {r}", flush=True))

    print("=" * 64)
    print("Aria Brain Tester · Everything PC Search + Gemini Actions")
    print("Try: `find aria_v3 on my pc` -> then type `yes` or `no`")
    print("=" * 64, flush=True)

    def _cli() -> None:
        while True:
            try:
                line = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                app.quit()
                break
            if not line:
                continue
            if line in ("/quit", "/exit", "q"):
                brain.shutdown()
                app.quit()
                break
            brain.process_text(line, source="chat")

    threading.Thread(target=_cli, daemon=True).start()
    sys.exit(app.exec())