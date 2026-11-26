"""Windows per-process audio capture (WASAPI Process Loopback via proctap)."""
from __future__ import annotations

import logging
import platform
import subprocess
from collections.abc import Callable
from typing import Any

import numpy as np

from . import config as C

log = logging.getLogger(__name__)

IS_WINDOWS = platform.system().lower() == "windows"


def _proctap_import():
    try:
        from proctap import ProcessAudioCapture  # type: ignore

        return ProcessAudioCapture, None
    except Exception as exc:  # pragma: no cover - depends on Windows wheel
        return None, f"{type(exc).__name__}: {exc}"


def local_available() -> tuple[bool, str]:
    """Whether the game-only capture backend can run on this machine."""
    if not IS_WINDOWS:
        return False, "Захват только игры доступен лишь в Windows."
    cls, err = _proctap_import()
    if cls is None:
        return False, f"Не установлен proctap (pip install proc-tap): {err}"
    return True, ""


def _psutil_processes() -> list[dict[str, Any]] | None:
    try:
        import psutil  # type: ignore

        out = []
        for p in psutil.process_iter(["pid", "name", "exe"]):
            try:
                info = p.info
                name = info.get("name") or ""
                if not name:
                    continue
                out.append(
                    {
                        "pid": int(info["pid"]),
                        "name": name,
                        "exe": info.get("exe") or "",
                        "isGame": is_game_process(name, info.get("exe") or ""),
                    }
                )
            except Exception:
                continue
        return out
    except Exception:
        return None


def _tasklist_processes() -> list[dict[str, Any]]:
    try:
        out = subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH"],
            text=True,
            encoding="oem",
            errors="replace",
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return []
    rows = []
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith('"'):
            continue
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) < 2:
            continue
        name, pid_s = parts[0], parts[1]
        try:
            pid = int(pid_s)
        except ValueError:
            continue
        rows.append({"pid": pid, "name": name, "exe": "", "isGame": is_game_process(name, "")})
    return rows


def is_game_process(name: str, exe: str = "") -> bool:
    n = (name or "").lower()
    e = (exe or "").lower().replace("/", "\\")
    if n in C.GAME_EXE_HINTS:
        return True
    if any(h in n for h in C.GAME_EXE_HINTS):
        return True
    return any(h in e for h in C.GAME_PATH_HINTS)


def game_priority(name: str) -> int:
    """UAGame.exe produces the audio; the launcher usually does not."""
    n = (name or "").lower()
    if n == "uagame.exe":
        return 0
    if n == "gameloader.exe":
        return 2
    return 1


def list_processes() -> list[dict[str, Any]]:
    """List candidate processes, game processes first."""
    if not IS_WINDOWS:
        return []
    rows = _psutil_processes()
    if rows is None:
        rows = _tasklist_processes()
    seen: set[int] = set()
    clean: list[dict[str, Any]] = []
    for row in rows:
        pid = int(row["pid"])
        if pid in seen or pid <= 4:
            continue
        seen.add(pid)
        name = row["name"] or ""
        low = name.lower()
        if low in {"system", "registry", "memory compression", "idle"}:
            continue
        if not name:
            continue
        clean.append(row)
    # game first, then likely foreground apps, then the rest
    def sort_key(p: dict[str, Any]):
        return (
            0 if p["isGame"] else 1,
            game_priority(p["name"]) if p["isGame"] else 9,
            0 if p["name"].lower() not in {"svchost.exe", "conhost.exe", "dllhost.exe"} else 1,
            p["name"].lower(),
            p["pid"],
        )

    clean.sort(key=sort_key)
    return clean[:250]


def find_game_process(processes: list[dict[str, Any]]) -> dict[str, Any] | None:
    games = [p for p in processes if p["isGame"]]
    if not games:
        return None
    return min(games, key=lambda p: (game_priority(p["name"]), p["name"].lower()))


def pid_alive(pid: int) -> bool:
    try:
        import psutil  # type: ignore

        return psutil.pid_exists(int(pid))
    except Exception:
        if not IS_WINDOWS or pid <= 0:
            return False
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                # Access denied still means the process exists (protected game
                # processes are common); only "invalid parameter" is gone.
                return int(kernel32.GetLastError()) == 5
            kernel32.CloseHandle(handle)
            return True
        except Exception:
            return True


class ProcessCapture:
    """Thin wrapper around proctap that yields mono float32 at 48 kHz."""

    def __init__(self, on_audio: Callable[[np.ndarray], None]) -> None:
        self.on_audio = on_audio
        self._tap = None
        self._pid = 0
        self._name = ""
        self.error = ""

    @property
    def pid(self) -> int:
        return self._pid

    @property
    def name(self) -> str:
        return self._name

    def start(self, pid: int, name: str = "") -> None:
        cls, err = _proctap_import()
        if cls is None:
            raise RuntimeError(err or "proctap недоступен")
        self._pid = int(pid)
        self._name = name or f"PID {pid}"
        self.error = ""
        self._tap = cls(pid=int(pid), on_data=self._on_data, resample_quality="best")
        self._tap.start()

    def _on_data(self, pcm: bytes, _frames: int) -> None:
        try:
            samples = np.frombuffer(pcm, dtype=np.float32)
            if samples.size == 0:
                return
            if samples.size % 2 == 0:
                samples = samples.reshape(-1, 2).mean(axis=1)
            self.on_audio(samples.astype(np.float32, copy=False))
        except Exception as exc:
            self.error = f"Ошибка чтения аудио: {exc}"

    def stop(self) -> None:
        if self._tap is not None:
            try:
                self._tap.stop()
            except Exception:
                pass
            try:
                self._tap.close()
            except Exception:
                pass
            self._tap = None
