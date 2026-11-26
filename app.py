"""ABI Sound Listener — Flask application.

Two audio sources are supported:

* browser capture (getDisplayMedia) — works on the deployed site;
* local game capture (WASAPI Process Loopback) — works when the app runs on the
  gaming PC via ``start.bat`` / ``run_local.py`` and captures only the selected
  game process, not the whole Windows mix.
"""
from __future__ import annotations

import io
import logging
import os
import time
from typing import Any

import numpy as np
import soundfile as sf
from flask import Flask, abort, jsonify, render_template, request, send_from_directory

from listener import capture
from listener import config as C
from listener.library import ReferenceLibrary
from listener.live import LiveEngine
from listener.matcher import Matcher

VERSION = "2.0.3"
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("abi-listener")

app = Flask(__name__, static_folder="static", template_folder="templates")
app.config["MAX_CONTENT_LENGTH"] = C.MAX_UPLOAD_BYTES
app.config["JSON_AS_ASCII"] = False
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 3600

BASE_DIR = C.BASE_DIR
library = ReferenceLibrary(BASE_DIR)
matcher = Matcher(library)
live_engine = LiveEngine(library, matcher)
LOCAL_OK, LOCAL_REASON = capture.local_available()
if os.environ.get("ABI_DISABLE_LOCAL") == "1":
    LOCAL_OK, LOCAL_REASON = False, "Локальный захват отключён в этой установке."

log.info("Catalog: %s", library.status())


# --------------------------------------------------------------------- helpers
def _boot_payload() -> dict[str, Any]:
    return {
        "version": VERSION,
        "local": LOCAL_OK,
        "localReason": LOCAL_REASON,
        "defaultSensitivity": C.DEFAULT_SENSITIVITY,
        "presets": C.SENSITIVITY,
        "pollMs": C.LIVE_POLL_MS,
        "maxUploadMb": round(C.MAX_UPLOAD_BYTES / (1024 * 1024)),
        "gameHints": list(C.GAME_EXE_HINTS),
    }


def _sound_summary(sound_id: int) -> dict[str, Any]:
    s = library.sounds_by_id.get(int(sound_id))
    if not s:
        return {"id": int(sound_id), "label": f"Звук {sound_id}", "itemCount": 0}
    return {
        "id": s["id"],
        "label": s["label"],
        "pickup": s["pickup"],
        "drop": s["drop"],
        "itemCount": s["itemCount"],
    }


def _serialize_detection(det: dict[str, Any], t0: float | None = None) -> dict[str, Any]:
    out = dict(det)
    out["sound"] = _sound_summary(int(det.get("soundId") or 0))
    if t0 is not None:
        out["chunkStart"] = round(t0, 3)
    if out.get("direction") == "up":
        out["directionLabel"] = "Поднят"
    elif out.get("direction") == "down":
        out["directionLabel"] = "Положить"
    else:
        out["directionLabel"] = "Звук"
    return out


def _decode_audio(raw: bytes) -> tuple[np.ndarray, int]:
    try:
        data, sr = sf.read(io.BytesIO(raw), dtype="float32", always_2d=True)
    except Exception as exc:
        raise ValueError(f"Не удалось прочитать аудио: {exc}") from exc
    if data.size == 0 or sr <= 0:
        raise ValueError("Пустой аудиофайл")
    return data, int(sr)


def _is_api() -> bool:
    return request.path.startswith("/api/")


# ----------------------------------------------------------------------- pages
@app.get("/")
def index():
    return render_template("index.html", boot=_boot_payload(), version=VERSION)


@app.get("/health")
def health_root():
    return jsonify({"ok": True, "version": VERSION, "local": LOCAL_OK})


@app.get("/api/health")
def api_health():
    return jsonify(
        {
            "ok": True,
            "version": VERSION,
            "local": LOCAL_OK,
            "localReason": LOCAL_REASON,
            "library": library.status(),
            "live": live_engine.status() if LOCAL_OK else None,
            "time": round(time.time(), 3),
        }
    )


@app.get("/api/config")
def api_config():
    return jsonify(_boot_payload())


@app.get("/api/catalog")
def api_catalog():
    payload = library.catalog_public()
    payload["version"] = VERSION
    return jsonify(payload)


# ------------------------------------------------------------------- reference
def _reference_path(name: str) -> str | None:
    for ext in (".ogg", ".wav"):
        path = os.path.join(C.REFERENCE_DIR, name + ext)
        if os.path.isfile(path):
            return path
    return None


@app.get("/api/sound/<int:sound_id>/<direction>")
def api_sound(sound_id: int, direction: str):
    if direction not in ("up", "down"):
        abort(404)
    sound = library.sounds_by_id.get(int(sound_id))
    if not sound:
        abort(404)
    name = sound["pickup"] if direction == "up" else sound["drop"]
    if not name:
        abort(404)
    path = _reference_path(name)
    if not path:
        abort(404)
    return send_from_directory(
        os.path.dirname(path),
        os.path.basename(path),
        mimetype="audio/ogg" if path.endswith(".ogg") else "audio/wav",
        conditional=True,
        max_age=86400,
    )


# ------------------------------------------------------------------ recognize
@app.post("/api/recognize")
def api_recognize():
    raw = b""
    file = request.files.get("audio") or request.files.get("file")
    if file is not None:
        raw = file.read()
    else:
        raw = request.get_data(cache=False) or b""
    if not raw:
        return jsonify({"ok": False, "error": "Нет аудиофайла (поле audio или file)."}), 400
    if len(raw) > C.MAX_UPLOAD_BYTES:
        return jsonify({"ok": False, "error": "Файл слишком большой."}), 413
    sensitivity = request.form.get("sensitivity") or request.args.get("sensitivity") or C.DEFAULT_SENSITIVITY
    try:
        data, sr = _decode_audio(raw)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    duration = len(data) / sr
    if duration < 0.08:
        return jsonify({"ok": False, "error": "Слишком короткий фрагмент."}), 200
    if duration > C.MAX_ANALYZE_SEC:
        data = data[: int(C.MAX_ANALYZE_SEC * sr)]
        duration = len(data) / sr
    t0 = time.perf_counter()
    detections = matcher.analyze_waveform(
        data, sr=sr, sensitivity=sensitivity, limit=100, source="file"
    )
    elapsed = time.perf_counter() - t0
    return jsonify(
        {
            "ok": True,
            "duration": round(duration, 3),
            "sampleRate": sr,
            "elapsedMs": round(elapsed * 1000, 1),
            "sensitivity": sensitivity,
            "detections": [_serialize_detection(d) for d in detections],
            "count": len(detections),
        }
    )


# ---------------------------------------------------------------- local source
@app.get("/api/local/status")
def api_local_status():
    status = live_engine.status()
    if LOCAL_OK and not status.get("running"):
        procs = capture.list_processes()
        game = capture.find_game_process(procs)
        status["game"] = game
        status["processCount"] = len(procs)
    status["available"] = LOCAL_OK
    status["availableReason"] = LOCAL_REASON
    return jsonify(status)


@app.get("/api/local/processes")
def api_local_processes():
    if not LOCAL_OK:
        return jsonify({"ok": False, "error": LOCAL_REASON, "processes": [], "game": None})
    processes = capture.list_processes()
    return jsonify(
        {
            "ok": True,
            "processes": processes,
            "game": capture.find_game_process(processes),
            "count": len(processes),
        }
    )


@app.post("/api/local/start")
def api_local_start():
    if not LOCAL_OK:
        return jsonify({"ok": False, "error": LOCAL_REASON}), 503
    payload = request.get_json(silent=True) or request.form
    try:
        pid = int(payload.get("pid") or 0)
    except (TypeError, ValueError):
        pid = 0
    if pid <= 0:
        return jsonify({"ok": False, "error": "Не выбран процесс игры."}), 400
    name = str(payload.get("name") or "").strip()
    sensitivity = str(payload.get("sensitivity") or C.DEFAULT_SENSITIVITY)
    if not name:
        for p in capture.list_processes():
            if int(p["pid"]) == pid:
                name = p["name"]
                break
    try:
        live_engine.start(pid, name, sensitivity)
    except Exception as exc:
        log.exception("Could not start local capture")
        return jsonify({"ok": False, "error": str(exc)}), 500
    status = live_engine.status()
    status["available"] = LOCAL_OK
    status["availableReason"] = LOCAL_REASON
    return jsonify({"ok": True, **status})


@app.post("/api/local/stop")
def api_local_stop():
    live_engine.stop()
    status = live_engine.status()
    status["available"] = LOCAL_OK
    status["availableReason"] = LOCAL_REASON
    return jsonify({"ok": True, **status})


@app.post("/api/local/sensitivity")
def api_local_sensitivity():
    payload = request.get_json(silent=True) or request.form
    sensitivity = str(payload.get("sensitivity") or C.DEFAULT_SENSITIVITY)
    if sensitivity not in C.SENSITIVITY:
        return jsonify({"ok": False, "error": "Неизвестный режим чувствительности."}), 400
    live_engine.set_sensitivity(sensitivity)
    return jsonify({"ok": True, "sensitivity": sensitivity})


@app.get("/api/local/events")
def api_local_events():
    try:
        since = int(request.args.get("since") or 0)
    except ValueError:
        since = 0
    events = live_engine.events_since(since)
    out = []
    for ev in events:
        out.append(_serialize_detection(ev))
    last_id = max((int(e["id"]) for e in events), default=since)
    return jsonify({"ok": True, "events": out, "lastId": last_id})


# ---------------------------------------------------------------- error pages
@app.errorhandler(413)
def too_large(_exc):
    if _is_api():
        return jsonify({"ok": False, "error": "Файл слишком большой."}), 413
    return "Файл слишком большой", 413


@app.errorhandler(404)
def not_found(_exc):
    if _is_api():
        return jsonify({"ok": False, "error": "Не найдено."}), 404
    return render_template("index.html", boot=_boot_payload(), version=VERSION), 404


@app.after_request
def _headers(resp):
    if _is_api():
        resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


if __name__ == "__main__":
    port = int(os.environ.get("ABI_PORT", "8756"))
    app.run(host=os.environ.get("ABI_HOST", "127.0.0.1"), port=port, debug=False, threaded=True)
