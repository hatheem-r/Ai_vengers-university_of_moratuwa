"""Record each animated scene in scenes.html as a 1080p video, timed to its narration.

Usage: python record_scenes.py [--only 05_team,06_planner]
Writes build/scenes/<id>.webm and build/scenes/offsets.json (seconds of blank lead-in to trim).
Chapter cards are recorded as build/scenes/chapter_<n>.webm.
"""
from __future__ import annotations

import argparse
import json
import time
import wave
from pathlib import Path
from urllib.parse import quote

from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
BUILD = HERE / "build"
PAD = 1.6
CHAPTER_LEN = 3.2


def audio_len(seg: str) -> float:
    with wave.open(str(BUILD / "audio" / f"{seg}.wav")) as w:
        return w.getnframes() / w.getframerate()


def chapters(segs: list[dict]) -> list[str]:
    out: list[str] = []
    for s in segs:
        if s["chapter"] not in out:
            out.append(s["chapter"])
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    only = set(filter(None, args.only.split(",")))

    segs = json.loads((HERE / "narration.json").read_text(encoding="utf-8"))
    out = BUILD / "scenes"
    out.mkdir(parents=True, exist_ok=True)
    offsets_path = out / "offsets.json"
    offsets = json.loads(offsets_path.read_text()) if offsets_path.exists() else {}
    base = (HERE / "scenes.html").resolve().as_uri()

    jobs: list[tuple[str, str, float]] = []
    for i, ch in enumerate(chapters(segs), 1):
        name = f"chapter_{i:02d}"
        jobs.append((name, f"{base}?s=chapter&num={i:02d}&title={quote(ch)}", CHAPTER_LEN))
    for s in segs:
        if s["kind"] == "scene":
            d = audio_len(s["id"]) + PAD
            jobs.append((s["id"], f"{base}?s={s['id']}&dur={d:.2f}", d))

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        for name, url, d in jobs:
            if only and name not in only:
                continue
            ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, record_video_dir=str(out / "tmp"),
                                      record_video_size={"width": 1920, "height": 1080})
            page = ctx.new_page()
            t0 = time.monotonic()
            page.goto(url, wait_until="load")
            offsets[name] = round(time.monotonic() - t0, 3)
            time.sleep(d + 0.4)
            video = page.video
            ctx.close()
            target = out / f"{name}.webm"
            target.unlink(missing_ok=True)
            Path(video.path()).rename(target)
            print(f"{name:18s} {d:5.1f}s  lead-in {offsets[name]:.2f}s", flush=True)
        browser.close()
    offsets_path.write_text(json.dumps(offsets, indent=2))


if __name__ == "__main__":
    main()
