"""Windows integration test: capture only one process, not the whole mix.

    .venv\\Scripts\\python.exe tests\\test_capture.py

Starts two child processes: one loops the coin reference, the other loops the
glass reference.  Only the coin process is captured; the test asserts that the
glass event never appears.  You will hear both sounds while it runs.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import wave

import numpy as np
import soundfile as sf

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from listener.library import ReferenceLibrary
from listener.live import LiveEngine
from listener.matcher import Matcher

PY = sys.executable
COIN_ID = 29
GLASS_ID = 26

CHILD = r"""
import sys, time, winsound
wav, dur = sys.argv[1], float(sys.argv[2])
winsound.PlaySound(wav, winsound.SND_FILENAME | winsound.SND_LOOP | winsound.SND_ASYNC)
print("playing", flush=True)
time.sleep(dur)
winsound.PlaySound(None, winsound.SND_PURGE)
"""


def make_wav(ogg: str, out: str) -> None:
    data, sr = sf.read(ogg, dtype="float32", always_2d=True)
    pcm = (np.clip(data, -1, 1) * 32767).astype(np.int16)
    with wave.open(out, "wb") as w:
        w.setnchannels(pcm.shape[1])
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def main() -> int:
    if os.name != "nt":
        print("SKIP: per-process capture is Windows-only")
        return 0
    tmp = tempfile.mkdtemp(prefix="abi-capture-test-")
    coin_wav = os.path.join(tmp, "coin.wav")
    glass_wav = os.path.join(tmp, "glass.wav")
    make_wav(os.path.join(BASE, "reference", "Item_Coin_Up.ogg"), coin_wav)
    make_wav(os.path.join(BASE, "reference", "Item_Glass_Down.ogg"), glass_wav)
    player = os.path.join(tmp, "player.py")
    with open(player, "w", encoding="utf-8") as fh:
        fh.write(CHILD)

    coin = subprocess.Popen([PY, player, coin_wav, "45"], stdout=subprocess.PIPE, text=True)
    glass = subprocess.Popen([PY, player, glass_wav, "45"], stdout=subprocess.PIPE, text=True)
    print(f"coin pid={coin.pid}  glass pid={glass.pid}")
    coin.stdout.readline()
    glass.stdout.readline()
    time.sleep(0.5)

    lib = ReferenceLibrary(BASE)
    engine = LiveEngine(lib, Matcher(lib))
    try:
        engine.start(coin.pid, "coin-test", "balanced")
        print("capturing coin process for ~6 seconds...")
        deadline = time.time() + 6.5
        while time.time() < deadline:
            time.sleep(0.5)
            st = engine.status()
            if st["error"]:
                raise AssertionError(st["error"])
        events = engine.events_since(0)
        print("events:", [(e["soundId"], e["score"], e["direction"]) for e in events])
        if not events:
            raise AssertionError("no events: check the output device / proc-tap")
        ids = {int(e["soundId"]) for e in events}
        if COIN_ID not in ids:
            raise AssertionError(f"coin sound {COIN_ID} not found in {ids}")
        if GLASS_ID in ids:
            raise AssertionError(f"glass sound {GLASS_ID} leaked from the other process")
        print("PASS: only the target process was captured")
        return 0
    finally:
        engine.stop()
        coin.terminate()
        glass.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
