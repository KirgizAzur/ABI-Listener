"""Smoke tests for the HTTP API (no running server required).

    .venv\\Scripts\\python.exe tests\\test_api.py
"""
from __future__ import annotations

import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print(f"  ok  {message}")


def main() -> int:
    app.config.update(TESTING=True)
    client = app.test_client()

    print("health")
    r = client.get("/api/health")
    check(r.status_code == 200, "health 200")
    data = r.get_json()
    check(data.get("ok") is True, "ok=true")
    check(data["library"]["sounds"] == 38, "38 sounds")
    check(data["library"]["items"] == 189, "189 items")
    check(data["library"]["templates"] > 300, "template bank present")

    print("catalog")
    r = client.get("/api/catalog")
    data = r.get_json()
    check(r.status_code == 200, "catalog 200")
    check(len(data["sounds"]) == 38, "catalog sounds")
    check(sum(s["itemCount"] for s in data["sounds"]) == 189, "catalog item count")

    print("reference audio")
    r = client.get("/api/sound/29/up")
    check(r.status_code == 200, "sound 200")
    check("audio/ogg" in (r.headers.get("Content-Type") or ""), "ogg content type")
    r = client.get("/api/sound/999/up")
    check(r.status_code == 404, "unknown sound 404")

    print("recognize a reference file")
    path = os.path.join(BASE, "reference", "Item_Coin_Up.ogg")
    with open(path, "rb") as fh:
        r = client.post(
            "/api/recognize",
            data={"audio": (io.BytesIO(fh.read()), "coin.ogg"), "sensitivity": "balanced"},
            content_type="multipart/form-data",
        )
    check(r.status_code == 200, "recognize 200")
    data = r.get_json()
    check(data["ok"] is True, "recognize ok")
    check(data["count"] >= 1, "at least one detection")
    ids = [d["soundId"] for d in data["detections"]]
    check(29 in ids, f"Coin detected (got {ids})")
    check(data["detections"][0]["confidence"] > 0.7, "confidence")

    print("recognize empty")
    r = client.post("/api/recognize", data={}, content_type="multipart/form-data")
    check(r.status_code == 400, "empty upload 400")

    print("local status/processes")
    r = client.get("/api/local/status")
    check(r.status_code == 200, "local status 200")
    check("available" in r.get_json(), "availability reported")
    r = client.get("/api/local/processes")
    check(r.status_code == 200, "local processes 200")

    print("api 404 is json")
    r = client.get("/api/nope")
    check(r.status_code == 404, "404 status")
    check(r.is_json, "404 json")

    print("ALL API TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
