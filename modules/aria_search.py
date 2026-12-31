"""
Aria — Whole-PC Instant File Search via voidtools Everything
- Automatically uses `es.exe` CLI if available, otherwise Everything's localhost HTTP server.
- Supports optional folder scoping (desktop, downloads, documents, pictures, videos, music).
- Filters out system/cache noise so real user files surface first.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

NOISY_PATH_MARKERS = (
    "\\$recycle.bin\\",
    "\\appdata\\",
    "\\windows\\winsxs\\",
    "\\windows\\servicing\\",
    "\\node_modules\\",
    "\\.git\\",
    "\\__pycache__\\",
    "\\.venv",
)


def _user_folders() -> Dict[str, str]:
    home = os.path.expanduser("~")
    return {
        "desktop": os.path.join(home, "Desktop"),
        "downloads": os.path.join(home, "Downloads"),
        "documents": os.path.join(home, "Documents"),
        "pictures": os.path.join(home, "Pictures"),
        "photos": os.path.join(home, "Pictures"),
        "videos": os.path.join(home, "Videos"),
        "music": os.path.join(home, "Music"),
    }


@dataclass
class SearchHit:
    name: str
    path: str
    folder: str
    is_dir: bool = False

    def friendly_folder(self) -> str:
        home = os.path.expanduser("~")
        norm = os.path.normpath(self.folder)
        if norm.lower().startswith(home.lower()):
            rel = norm[len(home):].lstrip("\\/")
            return rel or "your user folder"
        parts = [p for p in norm.replace("/", "\\").split("\\") if p]
        if len(parts) <= 2:
            return norm
        return f"{parts[0]}\\...\\{parts[-1]}"


def open_file_location(full_path: str) -> bool:
    """Open Windows File Explorer directly to the folder with the file highlighted."""
    norm = os.path.normpath(full_path)
    if not os.path.exists(norm):
        return False
    try:
        if sys.platform == "win32":
            subprocess.Popen(f'explorer /select,"{norm}"')
            return True
        return False
    except Exception:
        return False


def open_file(full_path: str) -> bool:
    """Open the matched file or folder directly with its default Windows app."""
    norm = os.path.normpath(full_path)
    if not os.path.exists(norm):
        return False
    try:
        if sys.platform == "win32":
            os.startfile(norm)
            return True
        return False
    except Exception:
        return False


class EverythingSearcher:
    """Fast local PC search wrapper for voidtools Everything."""

    def __init__(self, http_port: int = 8888, host: str = "127.0.0.1") -> None:
        self.host = host
        self.http_port = http_port
        self._es_exe: Optional[str] = self._find_es_exe()

    @staticmethod
    def _find_es_exe() -> Optional[str]:
        found = shutil.which("es")
        if found:
            return found
        candidates = (
            r"C:\Program Files\Everything\es.exe",
            r"C:\Program Files (x86)\Everything\es.exe",
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Everything", "es.exe"),
        )
        for path in candidates:
            if path and os.path.isfile(path):
                return path
        return None

    def _build_query(self, query: str, scope: str = "") -> str:
        clean_q = query.strip()
        sc = (scope or "").strip().lower()
        if not sc or sc in ("pc", "computer", "laptop", "system", "all", "everywhere"):
            return clean_q
        folders = _user_folders()
        if sc in folders and os.path.isdir(folders[sc]):
            return f'"{folders[sc]}\\" {clean_q}'
        if len(sc) == 1 and sc.isalpha():
            return f"{sc.upper()}:\\ {clean_q}"
        if os.path.isdir(scope):
            return f'"{os.path.normpath(scope)}\\" {clean_q}'
        return clean_q

    def search(self, query: str, scope: str = "", limit: int = 12) -> Tuple[List[SearchHit], str]:
        """Returns (ranked_hits, error_message). Empty error_message means search succeeded."""
        expr = self._build_query(query, scope)
        if not expr:
            return [], "Empty search query."

        raw_paths: List[Tuple[str, bool]] = []
        last_err = ""

        # 1. Try es.exe CLI first if installed
        if self._es_exe:
            try:
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.run(
                    [self._es_exe, "-n", str(limit * 2), expr],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                    creationflags=flags,
                )
                if proc.returncode == 0:
                    for line in proc.stdout.splitlines():
                        p = line.strip()
                        if p:
                            raw_paths.append((p, os.path.isdir(p)))
                else:
                    last_err = proc.stderr.strip() or "es.exe returned an error"
            except Exception as exc:
                last_err = str(exc)

        # 2. Otherwise query Everything's local HTTP server (port 8888, fallback 80)
        if not raw_paths:
            for port in (self.http_port, 80):
                url = (
                    f"http://{self.host}:{port}/?s={urllib.parse.quote(expr)}"
                    f"&json=1&path_column=1&count={limit * 2}"
                )
                try:
                    req = urllib.request.Request(url, method="GET")
                    with urllib.request.urlopen(req, timeout=2.5) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                    for item in data.get("results") or []:
                        name = str(item.get("name") or "").strip()
                        folder = str(item.get("path") or "").strip()
                        if name and folder:
                            full = os.path.join(folder, name)
                            raw_paths.append((full, item.get("type") == "folder"))
                    last_err = ""
                    break
                except Exception as exc:
                    last_err = str(exc)

        if not raw_paths and last_err:
            return [], (
                "Couldn't reach Everything. Enable Tools -> Options -> HTTP Server "
                f"(127.0.0.1, port {self.http_port}) in Everything."
            )

        hits = self._rank_hits(raw_paths, query, limit)
        return hits, ""

    def _rank_hits(
        self, raw_paths: List[Tuple[str, bool]], query: str, limit: int
    ) -> List[SearchHit]:
        q_low = query.strip().lower()
        clean_hits: List[SearchHit] = []
        noisy_hits: List[SearchHit] = []

        for full_path, is_dir in raw_paths:
            norm = os.path.normpath(full_path)
            name = os.path.basename(norm)
            folder = os.path.dirname(norm)
            hit = SearchHit(name=name, path=norm, folder=folder, is_dir=is_dir)
            low_path = norm.lower()
            if any(marker in low_path for marker in NOISY_PATH_MARKERS):
                noisy_hits.append(hit)
            else:
                clean_hits.append(hit)

        pool = clean_hits if clean_hits else noisy_hits

        def _score(h: SearchHit) -> Tuple[int, int, int]:
            n_low = h.name.lower()
            exact = 0 if n_low == q_low or os.path.splitext(n_low)[0] == q_low else 1
            starts = 0 if n_low.startswith(q_low) else 1
            return (exact, starts, len(h.path))

        pool.sort(key=_score)
        return pool[:limit]


if __name__ == "__main__":
    searcher = EverythingSearcher()
    q = " ".join(sys.argv[1:]).strip() or input("Search PC for: ").strip()
    hits, err = searcher.search(q)
    if err:
        print(f"[ERROR] {err}")
    elif not hits:
        print("No matches found.")
    else:
        for i, h in enumerate(hits[:5], 1):
            print(f"{i}. {h.name}  ({h.path})")