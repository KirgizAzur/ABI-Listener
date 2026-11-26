"""Live game-audio engine: ring buffer, matcher polling, hit confirmation."""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

import numpy as np

from . import capture as cap
from . import config as C
from . import dsp
from .library import ReferenceLibrary
from .matcher import Matcher

log = logging.getLogger(__name__)


class HitTracker:
    """Confirms a detection across overlapping analysis windows.

    A single 1.35 s window is enough for a clean sound, but a short random
    transient can occasionally look like a template.  Requiring the same sound
    in two consecutive windows (or an exceptionally strong single window)
    removes most one-off false positives.  It also de-duplicates the same
    physical event, which appears in several overlapping windows.
    """

    def __init__(self) -> None:
        self._pending: dict[int, dict[str, Any]] = {}
        self._last_emit: dict[int, float] = {}
        self._recent: list[dict[str, Any]] = []

    def reset(self) -> None:
        self._pending.clear()
        self._last_emit.clear()
        self._recent.clear()

    def feed(self, detections: list[dict[str, Any]], base_time: float) -> list[dict[str, Any]]:
        now = time.time()
        emitted: list[dict[str, Any]] = []
        for det in detections:
            sid = int(det["soundId"])
            abs_start = base_time + float(det.get("start") or 0.0)
            abs_end = base_time + float(det.get("end") or det.get("start") or 0.0)
            abs_time = base_time + float(det.get("peakTime") or det.get("start") or 0.0)
            duration = max(0.0, abs_end - abs_start)
            if duration < C.MIN_LIVE_EVENT_SEC:
                # A 1-3 frame onset/tail patch is not a complete item sound.
                continue
            # Echo of an already emitted longer sound (short decay tail).
            echo = False
            for prev in self._recent:
                if now - prev["wall"] > 3.0:
                    continue
                if (
                    prev["sid"] != sid
                    and abs_start >= prev["start"] - 0.06
                    and abs_start <= prev["start"] + C.ECHO_WINDOW_SEC
                    and duration < C.ECHO_SHORT_SEC
                    and float(det.get("score") or 0) <= prev["score"] + C.NMS_SCORE_TOLERANCE
                ):
                    echo = True
                    break
            if echo:
                continue
            last = self._last_emit.get(sid)
            if last is not None and abs_time - last < C.HIT_COOLDOWN_SEC:
                continue
            strong = (
                float(det.get("score") or 0) >= C.HIT_STRONG_SCORE
                and float(det.get("gap") or 0) >= C.HIT_STRONG_GAP
            )
            complete = (
                duration >= C.HIT_IMMEDIATE_SEC
                and float(det.get("score") or 0) >= C.HIT_IMMEDIATE_SCORE
                and float(det.get("gap") or 0) >= C.HIT_IMMEDIATE_GAP
            )
            if strong or complete:
                emitted.append(self._emit(det, abs_start, abs_end, abs_time, now))
                continue
            pending = self._pending.get(sid)
            if pending is not None and abs_time - pending["last_abs"] <= C.HIT_CONFIRM_WINDOW_SEC:
                pending["count"] += 1
                pending["last_abs"] = max(pending["last_abs"], abs_time)
                if det["score"] > pending["best"]["score"]:
                    pending["best"] = det
                if pending["count"] >= 2:
                    emitted.append(self._emit(pending["best"], abs_start, abs_end, abs_time, now))
                    self._pending.pop(sid, None)
                continue
            self._pending[sid] = {"count": 1, "last_abs": abs_time, "best": det, "seen_wall": now}
        # prune stale pending candidates
        for sid in list(self._pending):
            if now - self._pending[sid].get("seen_wall", now) > 2.0:
                self._pending.pop(sid, None)
        self._recent = [r for r in self._recent if now - r["wall"] <= 4.0]
        return emitted

    def _emit(
        self,
        det: dict[str, Any],
        abs_start: float,
        abs_end: float,
        abs_time: float,
        now: float,
    ) -> dict[str, Any]:
        sid = int(det["soundId"])
        self._last_emit[sid] = abs_time
        ev = dict(det)
        ev["id"] = 0  # filled by LiveEngine
        ev["time"] = round(now, 3)
        ev["audioTime"] = round(abs_time, 3)
        ev["source"] = "local"
        self._recent.append(
            {
                "sid": sid,
                "start": abs_start,
                "end": abs_end,
                "duration": max(0.0, abs_end - abs_start),
                "score": float(det.get("score") or 0),
                "wall": now,
            }
        )
        return ev


class LiveEngine:
    """Captures one process and runs the matcher over a sliding window."""

    def __init__(self, library: ReferenceLibrary, matcher: Matcher) -> None:
        self.library = library
        self.matcher = matcher
        self._lock = threading.RLock()
        self._ring = np.zeros(int(C.LIVE_RING_SEC * C.SR), dtype=np.float32)
        self._write = 0
        self._total = 0
        self._running = False
        self._thread: threading.Thread | None = None
        self._wake = threading.Event()
        self._capture: cap.ProcessCapture | None = None
        self._capture_thread: threading.Thread | None = None
        self._capture_stop = threading.Event()
        self._capture_ready = threading.Event()
        self._capture_error = ""
        self._pid = 0
        self._process_name = ""
        self._sensitivity = C.DEFAULT_SENSITIVITY
        self._error = ""
        self._started_at = 0.0
        self._last_analyzed = 0
        self._last_audio_wall = 0.0
        self._last_analyze_ms = 0.0
        self._passes = 0
        self._level_db = -120.0
        self._peak_db = -120.0
        self._spectrum = [0.0] * 32
        self._events: list[dict[str, Any]] = []
        self._next_event_id = 1
        self._tracker = HitTracker()
        self._available, self._available_reason = cap.local_available()

    # ---------------------------------------------------------------- public
    @property
    def running(self) -> bool:
        return self._running

    @property
    def pid(self) -> int:
        return self._pid

    def start(self, pid: int, name: str = "", sensitivity: str = C.DEFAULT_SENSITIVITY) -> None:
        ok, reason = cap.local_available()
        if not ok:
            raise RuntimeError(reason)
        self.stop()
        if sensitivity not in C.SENSITIVITY:
            sensitivity = C.DEFAULT_SENSITIVITY
        with self._lock:
            self._sensitivity = sensitivity
            self._error = ""
            self._pid = int(pid)
            self._process_name = name or f"PID {pid}"
            self._ring[:] = 0.0
            self._write = 0
            self._total = 0
            self._last_analyzed = 0
            self._last_audio_wall = 0.0
            self._level_db = -120.0
            self._peak_db = -120.0
            self._spectrum = [0.0] * 32
            self._events.clear()
            self._next_event_id = 1
            self._tracker.reset()
            self._passes = 0
            self._started_at = time.time()
            self._capture = None
            self._capture_error = ""
            self._capture_ready.clear()
            self._capture_stop.clear()
            self._running = True

        # WASAPI/COM objects must be created and kept alive on one dedicated
        # thread.  A Flask request thread dies right after /api/local/start, and
        # proc-tap's process-loopback stream does not survive that.
        self._capture_thread = threading.Thread(
            target=self._capture_main, args=(int(pid), name), name="abi-capture", daemon=True
        )
        self._capture_thread.start()
        if not self._capture_ready.wait(timeout=7.0):
            self._running = False
            self._capture_stop.set()
            raise RuntimeError("Не удалось запустить захват процесса (таймаут WASAPI).")
        if self._capture_error:
            msg = self._capture_error
            self._running = False
            self._capture_stop.set()
            raise RuntimeError(f"Не удалось запустить захват: {msg}")

        self._thread = threading.Thread(target=self._loop, name="abi-live", daemon=True)
        self._thread.start()
        log.info("Live capture started for %s (%s)", name, pid)

    def _capture_main(self, pid: int, name: str) -> None:
        """Own the process-loopback stream for its entire lifetime."""
        capture: cap.ProcessCapture | None = None
        try:
            capture = cap.ProcessCapture(self._on_audio)
            capture.start(pid, name)
            with self._lock:
                self._capture = capture
            self._capture_ready.set()
            self._capture_stop.wait()
        except Exception as exc:  # noqa: BLE001 - surfaced to the API
            self._capture_error = f"{type(exc).__name__}: {exc}"
            self._capture_ready.set()
        finally:
            if capture is not None:
                try:
                    capture.stop()
                except Exception:
                    log.exception("Error stopping process capture")
            with self._lock:
                if self._capture is capture:
                    self._capture = None

    def stop(self) -> None:
        with self._lock:
            was_running = self._running
            self._running = False
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self._capture_stop.set()
        if self._capture_thread is not None:
            self._capture_thread.join(timeout=3.0)
            self._capture_thread = None
        if was_running:
            log.info("Live capture stopped (pid=%s)", self._pid)

    def set_sensitivity(self, sensitivity: str) -> None:
        if sensitivity in C.SENSITIVITY:
            with self._lock:
                self._sensitivity = sensitivity

    # ---------------------------------------------------------------- audio
    def _on_audio(self, mono: np.ndarray) -> None:
        if not self._running:
            return
        x = np.asarray(mono, dtype=np.float32).reshape(-1)
        if x.size == 0:
            return
        with self._lock:
            n = x.size
            cap_n = self._ring.size
            pos = self._write
            first = min(n, cap_n - pos)
            self._ring[pos:pos + first] = x[:first]
            if first < n:
                self._ring[: n - first] = x[first:]
            self._write = (pos + n) % cap_n
            self._total += n
            self._last_audio_wall = time.time()
            tail = x[-min(len(x), int(C.SR * 0.1)):]
            self._level_db = dsp.dbfs(tail)
            self._peak_db = 20.0 * np.log10(max(float(np.max(np.abs(tail))), 1e-7))
        self._wake.set()

    def _window(self, seconds: float) -> tuple[np.ndarray, int]:
        n = min(int(seconds * C.SR), self._total, self._ring.size)
        if n <= 0:
            return np.zeros(0, dtype=np.float32), 0
        with self._lock:
            start = (self._write - n) % self._ring.size
            if start + n <= self._ring.size:
                out = self._ring[start:start + n].copy()
            else:
                first = self._ring.size - start
                out = np.concatenate([self._ring[start:], self._ring[: n - first]])
            total = self._total
        return out, total - n

    # ----------------------------------------------------------------- loop
    def _loop(self) -> None:
        min_samples = int(C.LIVE_WINDOW_SEC * 0.55 * C.SR)
        step_samples = int(C.LIVE_STEP_SEC * C.SR)
        last_alive_check = 0.0
        while self._running:
            self._wake.wait(timeout=0.1)
            self._wake.clear()
            with self._lock:
                total = self._total
                last = self._last_analyzed
                sensitivity = self._sensitivity
                capture = self._capture
            if total < min_samples:
                continue
            if total - last < step_samples:
                # Decay the meter when the game is not producing audio.
                if time.time() - self._last_audio_wall > 0.6:
                    with self._lock:
                        self._level_db = max(-120.0, self._level_db - 2.0)
                        self._spectrum = [max(0.0, v * 0.82) for v in self._spectrum]
                continue
            window, base = self._window(C.LIVE_WINDOW_SEC)
            if len(window) < min_samples:
                continue
            t0 = time.perf_counter()
            try:
                detections = self.matcher.analyze_waveform(
                    window, sr=C.SR, sensitivity=sensitivity, source="local"
                )
                emitted = self._tracker.feed(detections, base / C.SR)
                if emitted:
                    with self._lock:
                        for ev in emitted:
                            ev["id"] = self._next_event_id
                            self._next_event_id += 1
                            self._events.append(ev)
                        self._events = self._events[-60:]
            except Exception as exc:
                log.exception("Live analysis failed")
                self._error = f"Ошибка распознавания: {exc}"
            with self._lock:
                self._last_analyzed = total
                self._passes += 1
                self._last_analyze_ms = (time.perf_counter() - t0) * 1000.0
                tail = window[-int(C.SR * 0.1):]
                self._level_db = dsp.dbfs(tail)
                self._peak_db = 20.0 * np.log10(max(float(np.max(np.abs(tail))), 1e-7))
                self._spectrum = dsp.spectrum_bars(tail)
            now = time.time()
            if now - last_alive_check > 2.0:
                last_alive_check = now
                if capture is not None and capture.error:
                    self._error = capture.error
                    self._running = False
                    break
                if capture is not None and not cap.pid_alive(capture.pid):
                    self._error = "Процесс игры закрылся — захват остановлен."
                    self._running = False
                    break
        # final flush of the last window when stopping
        if self._total > self._last_analyzed:
            try:
                window, base = self._window(C.LIVE_WINDOW_SEC)
                detections = self.matcher.analyze_waveform(
                    window, sr=C.SR, sensitivity=self._sensitivity, source="local"
                )
                for ev in self._tracker.feed(detections, base / C.SR):
                    ev["id"] = self._next_event_id
                    self._next_event_id += 1
                    self._events.append(ev)
            except Exception:
                pass
        # The analysis loop is gone: make sure the capture thread does not keep
        # a WASAPI stream (and a CPU callback) alive after an error/stop.
        self._capture_stop.set()

    # ---------------------------------------------------------------- status
    def status(self) -> dict[str, Any]:
        with self._lock:
            recent = self._events[-1] if self._events else None
            return {
                "available": self._available,
                "availableReason": self._available_reason,
                "running": self._running,
                "pid": self._pid,
                "process": self._process_name,
                "sensitivity": self._sensitivity,
                "levelDb": round(float(self._level_db), 1),
                "peakDb": round(float(self._peak_db), 1),
                "spectrum": list(self._spectrum),
                "passes": self._passes,
                "analyzeMs": round(float(self._last_analyze_ms), 1),
                "error": self._error,
                "uptime": round(time.time() - self._started_at, 1) if self._running else 0.0,
                "lastEvent": recent,
                "eventCount": len(self._events),
            }

    def events_since(self, since: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(e) for e in self._events if int(e["id"]) > int(since)]
