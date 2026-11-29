"""Build timed captions (build/captions.srt) from narration.json and the narration audio.

Each segment's text is split into short phrases. Phrase boundaries are first estimated from
character counts, then snapped to the nearest real pause in that segment's audio
(ffmpeg silencedetect). Segment start times come from the clip order in build/clips/list.txt,
so run this after assemble.py has built the clips.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).parent
BUILD = HERE / "build"
MAX_CHARS = 84   # one caption: at most two lines of ~42 characters
LINE = 44


def media_len(p: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def pauses(wav: Path) -> tuple[list[float], float, float]:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(wav), "-af", "silencedetect=noise=-35dB:d=0.2",
                        "-f", "null", "-"], capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    total = media_len(wav)
    speech_start = ends[0] if starts and starts[0] < 0.05 and ends else 0.0
    mids = [(s + e) / 2 for s, e in zip(starts, ends) if s > speech_start + 0.1]
    speech_end = starts[-1] if len(starts) > len(ends) else total
    return mids, speech_start, speech_end


def spoken(text: str) -> str:
    return text.replace("A I vengers", "AI vengers").replace("A I", "AI").replace("M R P", "MRP").replace("P D Fs", "PDFs")


def phrases(text: str) -> list[str]:
    parts = re.split(r"(?<=[.?!])\s+", spoken(text).strip())
    out: list[str] = []
    for p in parts:
        while len(p) > MAX_CHARS:
            comma = max(p.rfind(", ", 0, MAX_CHARS), p.rfind(": ", 0, MAX_CHARS))
            cut = comma if comma >= 25 else p.rfind(" ", 0, MAX_CHARS // 2 + 20)
            cut = cut if cut > 20 else p.rfind(" ", 0, MAX_CHARS)
            out.append(p[:cut + 1].strip())
            p = p[cut + 1:].strip()
        if p:
            out.append(p)
    return out


def wrap(t: str) -> str:
    if len(t) <= LINE:
        return t
    mid = len(t) // 2
    left, right = t.rfind(" ", 0, mid + 1), t.find(" ", mid)
    cut = left if right == -1 or (left != -1 and mid - left <= right - mid) else right
    return t[:cut] + "\n" + t[cut + 1:]


def stamp(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def main() -> None:
    segs = {s["id"]: s for s in json.loads((HERE / "narration.json").read_text(encoding="utf-8"))}
    order = [Path(line[6:-1]) for line in (BUILD / "clips" / "list.txt").read_text().splitlines() if line]
    cues: list[tuple[float, float, str]] = []
    t = 0.0
    for clip in order:
        sid = clip.stem
        if sid in segs:
            ph = phrases(segs[sid]["text"])
            mids, s0, s1 = pauses(BUILD / "audio" / f"{sid}.wav")
            total_chars = sum(len(p) for p in ph)
            bounds = [s0]
            acc = 0
            for p in ph[:-1]:
                acc += len(p)
                est = s0 + (s1 - s0) * acc / total_chars
                near = min(mids, key=lambda m: abs(m - est)) if mids else est
                bounds.append(near if abs(near - est) < 1.3 and near > bounds[-1] + 0.6 else est)
            bounds.append(s1)
            for i, p in enumerate(ph):
                a, b = bounds[i], bounds[i + 1]
                cues.append((t + a, t + max(b, a + 0.8), wrap(p)))
        t += media_len(clip)

    lines = []
    for i, (a, b, txt) in enumerate(cues, 1):
        lines += [str(i), f"{stamp(a)} --> {stamp(b - 0.05)}", txt, ""]
    out = BUILD / "captions.srt"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {out} ({len(cues)} captions)")


if __name__ == "__main__":
    main()
