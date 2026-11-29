"""Compose an original, calm background track (no samples, no licences): build/music.wav.

Soft pad chords + a gentle plucked arpeggio + a light pulse, with a simple reverb.
Usage: python make_music.py [--seconds 600]
"""
from __future__ import annotations

import argparse
import wave
from pathlib import Path

import numpy as np

SR = 48000
BPM = 96
BEAT = 60 / BPM
# Am - F - C - G, two bars each (MIDI note numbers)
CHORDS = [[57, 60, 64, 69], [53, 57, 60, 65], [48, 55, 60, 64], [55, 59, 62, 67]]
BARS_PER_CHORD = 2


def hz(m: float) -> float:
    return 440.0 * 2 ** ((m - 69) / 12)


def env(n: int, a: float, r: float) -> np.ndarray:
    t = np.arange(n) / SR
    e = np.minimum(1, t / a) * np.minimum(1, (n / SR - t) / r)
    return np.clip(e, 0, 1)


def pad(notes: list[int], dur: float) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    out = np.zeros(n)
    for m in notes:
        for det in (-0.08, 0.0, 0.08):
            f = hz(m + det)
            out += np.sin(2 * np.pi * f * t) + 0.25 * np.sin(4 * np.pi * f * t)
    return out / (len(notes) * 3) * env(n, 1.6, 1.8)


def pluck(m: int, dur: float) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = hz(m)
    tone = np.sin(2 * np.pi * f * t) + 0.3 * np.sin(4 * np.pi * f * t) + 0.1 * np.sin(6 * np.pi * f * t)
    return tone * np.exp(-t * 5.5) * env(n, 0.004, 0.05)


def pulse(dur: float) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = 55 * np.exp(-t * 18) + 42
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 9)


def lowpass(x: np.ndarray, cutoff: float) -> np.ndarray:
    a = np.exp(-2 * np.pi * cutoff / SR)
    y = np.empty_like(x)
    acc = 0.0
    for i in range(0, len(x), 1):
        acc = (1 - a) * x[i] + a * acc
        y[i] = acc
    return y


def reverb(x: np.ndarray, seconds: float = 2.4, wet: float = 0.35, seed: int = 3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    ir = rng.standard_normal(n) * np.exp(-np.arange(n) / SR * 3.2)
    ir /= np.sqrt(np.sum(ir ** 2))
    size = 1 << int(np.ceil(np.log2(len(x) + n)))
    y = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), size)[: len(x)]
    return (1 - wet) * x + wet * y


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=600)
    args = ap.parse_args()

    bar = 4 * BEAT
    seg = bar * BARS_PER_CHORD
    total = int(args.seconds * SR)
    L = np.zeros(total + SR * 4)
    R = np.zeros_like(L)
    arp_pattern = [0, 2, 1, 3, 2, 1, 3, 2]
    k = 0
    t = 0.0
    while t < args.seconds:
        ch = CHORDS[k % len(CHORDS)]
        i0 = int(t * SR)
        p = pad([m - 12 for m in ch[:1]] + ch, seg + 1.5)
        L[i0:i0 + len(p)] += 0.55 * p
        R[i0:i0 + len(p)] += 0.55 * p
        # arpeggio in eighth notes, starts after the first 4 chords
        if k >= 2:
            for e in range(int(seg / (BEAT / 2))):
                m = ch[arp_pattern[e % 8]] + 12
                s = pluck(m, 1.2)
                j = i0 + int(e * BEAT / 2 * SR)
                pan = 0.35 + 0.3 * ((e % 4) / 3)
                L[j:j + len(s)] += 0.10 * s * (1 - pan)
                R[j:j + len(s)] += 0.10 * s * pan
        # soft pulse on beats 1 and 3, from the 4th chord on
        if k >= 4:
            for b in range(0, int(seg / BEAT), 2):
                s = pulse(0.5)
                j = i0 + int(b * BEAT * SR)
                L[j:j + len(s)] += 0.16 * s
                R[j:j + len(s)] += 0.16 * s
        t += seg
        k += 1

    L, R = L[:total], R[:total]
    L, R = reverb(L, seed=3), reverb(R, seed=7)
    fade = int(3 * SR)
    for ch in (L, R):
        ch[:fade] *= np.linspace(0, 1, fade)
        ch[-fade:] *= np.linspace(1, 0, fade)
    peak = max(np.abs(L).max(), np.abs(R).max())
    stereo = np.stack([L, R], axis=1) / peak * 0.8
    out = Path(__file__).parent / "build" / "music.wav"
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((stereo * 32767).astype("<i2").tobytes())
    print("wrote", out, f"{args.seconds:.0f}s")


if __name__ == "__main__":
    main()
