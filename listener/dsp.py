"""DSP primitives: resampling, log-mel patches, noise reduction.

The feature is intentionally a plain log-mel spectrogram.  Unlike MFCC it keeps
the high-frequency detail that makes the difference between, say, a glass
bottle and a metal can.  Matching works on L2-normalised 2-D patches, which are
insensitive to the overall volume (important because the game/Windows mixer
volume changes all the time).
"""
from __future__ import annotations

from math import gcd

import numpy as np
from scipy import signal

from . import config as C


def resample(x: np.ndarray, sr: int, target: int = C.SR) -> np.ndarray:
    """Polyphase resampling to the internal 48 kHz rate."""
    x = np.asarray(x, dtype=np.float32)
    if sr == target:
        return x
    g = gcd(int(sr), int(target))
    up, down = target // g, sr // g
    return signal.resample_poly(x, up, down).astype(np.float32)


def highpass(x: np.ndarray, cutoff: float = 90.0, sr: int = C.SR) -> np.ndarray:
    if len(x) < 32:
        return x.astype(np.float32, copy=False)
    sos = signal.butter(4, cutoff, btype="highpass", fs=sr, output="sos")
    return signal.sosfiltfilt(sos, x).astype(np.float32)


def _mel_filterbank() -> np.ndarray:
    def hz2mel(f: float) -> float:
        return 2595.0 * np.log10(1.0 + f / 700.0)

    def mel2hz(m: float) -> float:
        return 700.0 * (10.0 ** (m / 2595.0) - 1.0)

    mels = np.linspace(hz2mel(C.FMIN), hz2mel(C.FMAX), C.N_MELS + 2)
    freqs = np.linspace(0.0, C.SR / 2.0, C.N_FFT // 2 + 1)
    fb = np.zeros((C.N_MELS, freqs.size), dtype=np.float32)
    for i in range(C.N_MELS):
        lo, ce, hi = mel2hz(mels[i]), mel2hz(mels[i + 1]), mel2hz(mels[i + 2])
        fb[i] = np.maximum(
            0.0,
            np.minimum(
                (freqs - lo) / max(ce - lo, 1e-9),
                (hi - freqs) / max(hi - ce, 1e-9),
            ),
        )
    return fb


MEL_FB = _mel_filterbank()
WINDOW = signal.get_window("hann", C.N_FFT, fftbins=True).astype(np.float32)


def logmel(x: np.ndarray) -> np.ndarray:
    """(frames, N_MELS) log-mel powers in dB relative to each frame.

    The relative floor is important: a stream captured at -30 dBFS must produce
    the same features as one captured at -10 dBFS.
    """
    x = np.asarray(x, dtype=np.float32)
    if len(x) < C.N_FFT:
        x = np.pad(x, (0, C.N_FFT - len(x)))
    n_frames = 1 + (len(x) - C.N_FFT) // C.HOP
    idx = np.arange(C.N_FFT)[None, :] + C.HOP * np.arange(n_frames)[:, None]
    spec = np.fft.rfft(x[idx] * WINDOW, n=C.N_FFT, axis=1)
    power = (spec.real ** 2 + spec.imag ** 2).astype(np.float32)
    mel = power @ MEL_FB.T
    db = 10.0 * np.log10(np.maximum(mel, 1e-10))
    db -= db.max(axis=1, keepdims=True)
    return np.maximum(db, -20.0).astype(np.float32)


def normalize_patch(patch: np.ndarray) -> np.ndarray:
    """Mean-remove + L2-normalise one time-frequency patch."""
    v = np.asarray(patch, dtype=np.float32).reshape(-1)
    v = v - v.mean()
    n = float(np.linalg.norm(v))
    if n < 1e-6:
        return np.zeros_like(v)
    return v / n


def spectral_denoise(
    x: np.ndarray,
    strength: float = 2.0,
    floor_db: float = -18.0,
    hp: float = 120.0,
    sr: int = C.SR,
) -> np.ndarray:
    """Offline spectral-subtraction gate.

    ``strength`` is the over-subtraction factor; ``floor_db`` is the maximum
    attenuation of a bin.  The noise profile is estimated from the quietest
    fifth of the STFT frames.  A transient-protection rule keeps the attack of
    a real item sound from being gated away.

    This is a mild post-processor, not a source separator.  It improves the
    patch matcher under steady background noise but does not try to remove
    music or gunfire.
    """
    x = np.asarray(x, dtype=np.float32)
    if len(x) < C.N_FFT * 2:
        return highpass(x, cutoff=hp, sr=sr)
    x = highpass(x, cutoff=hp, sr=sr)
    _, _, z = signal.stft(
        x,
        fs=sr,
        window="hann",
        nperseg=C.N_FFT,
        noverlap=C.N_FFT - C.HOP,
        boundary="zeros",
        padded=True,
    )
    power = np.abs(z) ** 2
    energy = power.sum(axis=0)
    k = max(4, int(energy.size * 0.22))
    quiet = np.argsort(energy)[:k]
    noise = np.median(power[:, quiet], axis=1, keepdims=True)
    kernel = np.ones(5, dtype=np.float32) / 5.0
    noise = np.apply_along_axis(lambda m: np.convolve(m, kernel, mode="same"), 0, noise)
    snr = power / np.maximum(noise, 1e-12)
    gain = np.maximum(0.0, 1.0 - strength / np.maximum(snr, 1e-6))
    gain = np.maximum(gain, 10.0 ** (floor_db / 20.0))
    local = np.convolve(energy, np.ones(3) / 3.0, mode="same")
    transient = energy > 2.0 * np.maximum(local, 1e-12)
    gain[:, transient] = np.maximum(
        gain[:, transient],
        1.0 - (strength * 0.5) / np.maximum(snr[:, transient], 1e-6),
    )
    _, y = signal.istft(
        z * gain,
        fs=sr,
        window="hann",
        nperseg=C.N_FFT,
        noverlap=C.N_FFT - C.HOP,
        boundary=True,
    )
    if len(y) > len(x):
        y = y[: len(x)]
    elif len(y) < len(x):
        y = np.pad(y, (0, len(x) - len(y)))
    return y.astype(np.float32)


def prepare(x: np.ndarray, sr: int, for_template: bool = False) -> np.ndarray:
    """Full mono -> 48k -> denoise -> peak-normalise pipeline."""
    x = np.asarray(x, dtype=np.float32)
    if x.ndim > 1:
        x = x.mean(axis=1)
    x = resample(x, sr)
    if for_template:
        # Conservative settings: templates must stay recognisable themselves.
        x = spectral_denoise(x, strength=0.8, floor_db=-6.0, hp=60.0)
    else:
        x = spectral_denoise(x, strength=2.0, floor_db=-18.0, hp=120.0)
    peak = float(np.max(np.abs(x))) if len(x) else 0.0
    if peak > 1e-7:
        x = x / peak
    else:
        x = np.zeros_like(x)
    return x.astype(np.float32)


def frame_rms(x: np.ndarray, win: float = 0.02, hop: float = 0.01, sr: int = C.SR) -> np.ndarray:
    n = max(1, int(sr * win))
    h = max(1, int(sr * hop))
    if len(x) < n:
        return np.array([float(np.sqrt(np.mean(x ** 2)))], dtype=np.float32)
    count = 1 + (len(x) - n) // h
    idx = np.arange(n)[None, :] + h * np.arange(count)[:, None]
    return np.sqrt(np.mean(x[idx] ** 2, axis=1)).astype(np.float32)


def dbfs(x: np.ndarray) -> float:
    if len(x) == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(np.asarray(x, dtype=np.float32) ** 2)))
    return 20.0 * np.log10(max(rms, 1e-7))


def spectrum_bars(x: np.ndarray, bars: int = 32, sr: int = C.SR) -> list[float]:
    """Log-spaced normalised spectrum for the UI meter (0..1)."""
    if len(x) < 256:
        return [0.0] * bars
    n = 2048
    if len(x) < n:
        x = np.pad(x, (0, n - len(x)))
    frame = x[-n:] * np.hanning(n)
    power = np.abs(np.fft.rfft(frame)) ** 2
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    edges = np.logspace(np.log10(40.0), np.log10(16000.0), bars + 1)
    out = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        mask = (freqs >= lo) & (freqs < hi)
        out.append(float(power[mask].mean()) if np.any(mask) else 0.0)
    out = np.array(out, dtype=np.float32)
    db = 10.0 * np.log10(np.maximum(out, 1e-12))
    # Absolute-ish dBFS scale: a quiet room should not look like a full meter.
    ref = (n / 2.0) ** 2
    db -= 10.0 * np.log10(ref)
    return np.clip((db + 80.0) / 80.0, 0.0, 1.0).round(3).tolist()
