"""Offline calibration / regression benchmark for the ABI listener.

Usage:
    .venv\\Scripts\\python.exe tools\\bench.py [--sensitivity balanced] [--quick]

The numbers are not a guarantee about real gameplay, but they catch DSP and
threshold regressions.  A clean self-test must stay at 76/76 and synthetic
negatives must stay near zero false positives.
"""
from __future__ import annotations

import argparse
import glob
import os
import sys
import time

import numpy as np
import soundfile as sf
from scipy import signal

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from listener import config as C
from listener.library import ReferenceLibrary
from listener.matcher import Matcher
from listener.live import HitTracker

ROOT = C.BASE_DIR
REF_DIR = os.path.join(ROOT, "reference")


def load_refs():
    paths = sorted(glob.glob(os.path.join(REF_DIR, "*.ogg")))
    out = []
    for path in paths:
        data, sr = sf.read(path, dtype="float32", always_2d=True)
        out.append((os.path.splitext(os.path.basename(path))[0], data.mean(axis=1), sr))
    return out


def sound_map(library):
    return {name: sid for name, sid in library.ref_to_sound.items()}


def synth_bg(kind: str, n: int, rng: np.random.Generator, sr: int = C.SR) -> np.ndarray:
    if kind == "white":
        return (rng.standard_normal(n) * 0.05).astype(np.float32)
    if kind in ("pink", "brown"):
        w = rng.standard_normal(n)
        f = np.fft.rfftfreq(n, 1.0 / sr)
        f[0] = f[1]
        spec = np.fft.rfft(w) / (np.sqrt(f) if kind == "pink" else f)
        y = np.fft.irfft(spec, n).astype(np.float32)
        return (y / max(float(np.sqrt(np.mean(y ** 2))), 1e-9) * 0.05).astype(np.float32)
    if kind == "music":
        t = np.arange(n) / sr
        y = 0.05 * np.sin(2 * np.pi * 220 * t) + 0.03 * np.sin(2 * np.pi * 330 * t)
        return (y * (0.6 + 0.4 * np.sin(2 * np.pi * 2 * t))).astype(np.float32)
    raise ValueError(kind)


def add_noise(x: np.ndarray, kind: str, snr_db: float, rng: np.random.Generator) -> np.ndarray:
    bg = synth_bg(kind, len(x), rng)
    sx = float(np.sqrt(np.mean(x ** 2)))
    sb = float(np.sqrt(np.mean(bg ** 2)))
    if sb < 1e-9:
        return x
    return (x + bg * (sx / (10 ** (snr_db / 20.0)) / sb)).astype(np.float32)


def burst(rng: np.random.Generator) -> np.ndarray:
    dur = int(rng.uniform(0.03, 0.5) * C.SR)
    t = np.arange(dur) / C.SR
    kind = int(rng.integers(0, 4))
    if kind == 0:
        y = rng.standard_normal(dur)
    elif kind == 1:
        f = rng.uniform(150, 6000)
        y = np.sin(2 * np.pi * f * t) + 0.4 * rng.standard_normal(dur)
    elif kind == 2:
        f0 = rng.uniform(80, 2000)
        f1 = f0 * rng.uniform(0.2, 5)
        ph = 2 * np.pi * np.cumsum(np.linspace(f0, f1, dur) / C.SR)
        y = np.sin(ph) + 0.3 * np.sign(np.sin(ph * 2.01))
    else:
        y = rng.standard_normal(dur) * np.hanning(dur)
    y = y * np.exp(-t * rng.uniform(8, 90))
    lo = rng.uniform(60, 1500)
    hi = min(rng.uniform(3000, 20000), C.SR / 2 - 100)
    y = signal.sosfilt(signal.butter(2, [lo, hi], btype="band", fs=C.SR, output="sos"), y)
    return (y / max(float(np.max(np.abs(y))), 1e-9) * rng.uniform(0.05, 0.8)).astype(np.float32)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sensitivity", default="balanced", choices=list(C.SENSITIVITY))
    ap.add_argument("--quick", action="store_true", help="fewer noise/negative trials")
    args = ap.parse_args()

    lib = ReferenceLibrary(ROOT)
    if not lib.templates:
        print("No templates: check reference/*.ogg")
        return 2
    matcher = Matcher(lib)
    refs = load_refs()
    want = sound_map(lib)
    total = len(refs)
    print(f"ABI listener benchmark · sensitivity={args.sensitivity}")
    print(f"library: {lib.status()}")
    print(f"references: {total}")

    # 1. self recognition
    t0 = time.perf_counter()
    ok = 0
    first_ok = 0
    for name, x, sr in refs:
        dets = matcher.analyze_waveform(x, sr, args.sensitivity, limit=10)
        expected = want[name]
        if dets and dets[0]["soundId"] == expected:
            first_ok += 1
        if any(d["soundId"] == expected for d in dets):
            ok += 1
    self_ms = (time.perf_counter() - t0) * 1000 / max(total, 1)
    print(f"[self]        any correct {ok}/{total} · first correct {first_ok}/{total} · {self_ms:.0f} ms/ref")

    # 1b. simulate the live sliding window + tracker, including the first hit.
    live_no = live_bad = 0
    for name, x, sr in refs:
        total_len = int(C.SR * 3.4)
        stream = np.zeros(total_len, dtype=np.float32)
        start = int(0.6 * C.SR)
        stream[start:start + len(x)] = x[:total_len - start]
        tracker = HitTracker()
        emitted = []
        pos = 0.0
        while pos + C.LIVE_WINDOW_SEC <= 3.4 + 1e-6:
            window = stream[int(pos * C.SR): int((pos + C.LIVE_WINDOW_SEC) * C.SR)]
            dets = matcher.analyze_waveform(window, C.SR, args.sensitivity, limit=10)
            for ev in tracker.feed(dets, pos):
                emitted.append(ev)
            pos += C.LIVE_STEP_SEC
        if not emitted:
            live_no += 1
        elif emitted[0]["soundId"] != want[name]:
            live_bad += 1
    print(f"[live-first]  no hit {live_no}/{total} · wrong first {live_bad}/{total}")

    # 2. noisy
    rng = np.random.default_rng(123)
    noisy_rows = []
    for kind in ("white", "pink", "brown"):
        for snr in (12, 6, 3):
            ok = 0
            for name, x, sr in refs:
                x = np.pad(x, (int(rng.integers(0, 4800)), int(rng.integers(0, 4800))))
                x = add_noise(x, kind, snr, rng)
                dets = matcher.analyze_waveform(x, sr, args.sensitivity, limit=10)
                if any(d["soundId"] == want[name] for d in dets):
                    ok += 1
            noisy_rows.append((kind, snr, ok))
    for kind, snr, ok in noisy_rows:
        print(f"[{kind:5s} {snr:2d} dB]  correct {ok}/{total}")

    # 3. truncated
    for frac in (0.5, 0.3):
        ok = 0
        for name, x, sr in refs:
            cut = max(int(len(x) * frac), int(0.05 * sr))
            dets = matcher.analyze_waveform(x[:cut], sr, args.sensitivity, limit=10)
            if any(d["soundId"] == want[name] for d in dets):
                ok += 1
        print(f"[trunc {int(frac*100):2d}%]   correct {ok}/{total}")

    # 4. negatives
    negatives = []
    for kind in ("white", "pink", "brown", "music"):
        for trial in range(1 if args.quick else 3):
            bg = synth_bg(kind, int(C.SR * 4.5), np.random.default_rng(trial))
            for pos in range(0, len(bg) - int(C.SR * 1.5), int(C.SR * 0.75)):
                dets = matcher.analyze_waveform(bg[pos:pos + int(C.SR * 1.5)], C.SR, args.sensitivity, limit=10)
                negatives.extend((kind, d) for d in dets)
    print(f"[negative]    events {len(negatives)}")
    for kind in ("white", "pink", "brown", "music"):
        n = sum(1 for k, _ in negatives if k == kind)
        print(f"  {kind:5s}: {n}")

    # 5. sustained tones / clicks (fan, music note, UI beep)
    tone_events = 0
    t = np.arange(int(C.SR * 1.5)) / C.SR
    for freq in (220.0, 440.0, 880.0, 1760.0):
        for click in (False, True):
            x = (0.08 * np.sin(2 * np.pi * freq * t)).astype(np.float32)
            if click:
                x[0] = 0.8
            tone_events += len(matcher.analyze_waveform(x, C.SR, args.sensitivity, limit=10))
    print(f"[tones]       events {tone_events}")

    # 6. burst/music transients
    burst_events = 0
    for trial in range(40 if args.quick else 120):
        n = int(C.SR * 1.5)
        x = rng.standard_normal(n).astype(np.float32) * 0.0005
        for _ in range(int(rng.integers(1, 4))):
            y = burst(rng)
            pos = int(rng.integers(0, n - len(y)))
            x[pos:pos + len(y)] += y
        burst_events += len(matcher.analyze_waveform(x, C.SR, args.sensitivity, limit=10))
    print(f"[impact]      events {burst_events}")

    # 7. latency on 1.5 s
    x = np.zeros(int(C.SR * 1.5), dtype=np.float32)
    x[: int(C.SR * 0.4)] = refs[0][1][: int(C.SR * 0.4)]
    t0 = time.perf_counter()
    for _ in range(5):
        matcher.analyze_waveform(x, C.SR, args.sensitivity, limit=10)
    print(f"[latency]     {(time.perf_counter()-t0)*1000/5:.1f} ms / 1.5 s chunk")

    hard_fail = first_ok < total or len(negatives) > 0 or tone_events > 0 or live_no > 0 or live_bad > 0
    print("RESULT:", "FAIL" if hard_fail else "OK")
    return 1 if hard_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
