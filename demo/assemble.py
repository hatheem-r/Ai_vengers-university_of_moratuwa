"""Join scenes, chapter cards, the app walkthrough, narration and music into project-demo.mp4.

Usage: python assemble.py --screen build/screen_walk [--out ../project-demo.mp4] [--vbitrate 1300k]
Inputs (from the other scripts in this folder):
  build/audio/<id>.wav         narration per segment (tts_elevenlabs.py or tts.ps1)
  build/scenes/<id>.webm       animated scenes + chapter_NN.webm (record_scenes.py)
  <screen>/screen.webm         app walkthrough + markers.json (record_demo.py)
  build/music.wav              background music (make_music.py)
Output: H.264 High + AAC, 1920x1080, 30 fps, +faststart.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"
PAD = 1.6          # must match record_scenes.py
CHAPTER_LEN = 3.2  # must match record_scenes.py
FONT = "C\\:/Windows/Fonts/segoeuib.ttf"


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def audio_len(seg: str) -> float:
    with wave.open(str(BUILD / "audio" / f"{seg}.wav")) as w:
        return w.getnframes() / w.getframerate()


def media_len(p: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


V = ["-r", "30", "-c:v", "libx264", "-preset", "medium", "-crf", "14", "-pix_fmt", "yuv420p"]
A = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
LABEL = ("drawtext=fontfile='{font}':text='{text}':x=(w-tw)/2:y=26:fontsize=30:fontcolor=white:"
         "box=1:boxcolor=0x0b111b@0.78:boxborderw=16")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--screen", required=True)
    ap.add_argument("--out", default=str(HERE.parent / "project-demo.mp4"))
    ap.add_argument("--vbitrate", default="1300k")
    ap.add_argument("--captions", action="store_true", help="burn in captions (captions.py)")
    ap.add_argument("--final-only", action="store_true", help="reuse joined.mp4 + mixed.m4a, redo the final encode")
    args = ap.parse_args()
    args.out = str(Path(args.out).resolve())
    if args.final_only:
        final(args)
        return

    screen = Path(args.screen)
    markers = json.loads((screen / "markers.json").read_text())
    offsets = json.loads((BUILD / "scenes" / "offsets.json").read_text())
    segs = json.loads((HERE / "narration.json").read_text(encoding="utf-8"))
    clips_dir = BUILD / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    clips: list[Path] = []
    seen_chapters: list[str] = []

    for s in segs:
        sid, kind, chapter = s["id"], s["kind"], s["chapter"]

        if chapter not in seen_chapters:
            seen_chapters.append(chapter)
            name = f"chapter_{len(seen_chapters):02d}"
            clip = clips_dir / f"{name}.mp4"
            run(["ffmpeg", "-v", "error", "-y", "-ss", str(offsets[name]), "-i", str(BUILD / "scenes" / f"{name}.webm"),
                 "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-vf", "tpad=stop_mode=clone:stop_duration=5",
                 "-t", f"{CHAPTER_LEN:.2f}", "-map", "0:v", "-map", "1:a", *V, *A, str(clip)])
            clips.append(clip)
            print(f"ok   {name}")

        wav = BUILD / "audio" / f"{sid}.wav"
        dur = audio_len(sid) + PAD
        clip = clips_dir / f"{sid}.mp4"
        afilter = f"apad=whole_dur={dur:.3f}"
        label = "," + LABEL.format(font=FONT, text="Sample walkthrough · test data")

        if kind == "scene":
            run(["ffmpeg", "-v", "error", "-y", "-ss", str(offsets[sid]), "-i", str(BUILD / "scenes" / f"{sid}.webm"),
                 "-i", str(wav), "-af", afilter, "-vf", "tpad=stop_mode=clone:stop_duration=5",
                 "-t", f"{dur:.3f}", "-map", "0:v", "-map", "1:a", *V, *A, str(clip)])
        elif sid == "11_demo_running":
            start, end = markers["11_demo_running"], markers["plan_ready"]
            real = max(end - start, 0.1)
            factor = max(real / dur, 1.0)
            vf = f"setpts=(PTS-STARTPTS)/{factor:.4f},tpad=stop_mode=clone:stop_duration=30" + label
            run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.2f}", "-t", f"{real:.2f}", "-i", str(screen / "screen.webm"),
                 "-i", str(wav), "-af", afilter, "-vf", vf,
                 "-t", f"{dur:.3f}", "-map", "0:v", "-map", "1:a", *V, *A, str(clip)])
        else:
            start = markers[sid]
            run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.2f}", "-i", str(screen / "screen.webm"), "-i", str(wav),
                 "-af", afilter, "-vf", "setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=30" + label,
                 "-t", f"{dur:.3f}", "-map", "0:v", "-map", "1:a", *V, *A, str(clip)])
        clips.append(clip)
        print(f"ok   {sid}  {dur:5.1f}s")

    # 1) join everything with the voice track
    listing = clips_dir / "list.txt"
    listing.write_text("".join(f"file '{c.as_posix()}'\n" for c in clips))
    joined = BUILD / "joined.mp4"
    run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined)])
    total = media_len(joined)

    # 2) mix music under the voice (ducked while speaking), fade out, normalise
    mixed = BUILD / "mixed.m4a"
    run(["ffmpeg", "-v", "error", "-y", "-i", str(joined), "-i", str(BUILD / "music.wav"), "-filter_complex",
         f"[1:a]atrim=0:{total:.3f},volume=0.30[m];"
         "[0:a]asplit=2[v1][v2];"
         "[m][v1]sidechaincompress=threshold=0.02:ratio=8:attack=30:release=600[md];"
         f"[v2][md]amix=inputs=2:duration=first:normalize=0,afade=t=out:st={total - 3:.3f}:d=3,"
         "loudnorm=I=-16:TP=-1.5:LRA=11[a]",
         "-map", "[a]", *A, str(mixed)])

    final(args)


def final(args: argparse.Namespace) -> None:
    """3) Final two-pass encode to a predictable size (target 50-100 MB), captions optional."""
    joined, mixed = BUILD / "joined.mp4", BUILD / "mixed.m4a"
    vf: list[str] = []
    if args.captions:
        import captions
        captions.main()
        style = ("FontName=Segoe UI Semibold,FontSize=12,PrimaryColour=&H00FFFFFF,BackColour=&H22000000,"
                 "BorderStyle=4,Outline=0,Shadow=0,MarginV=22,Alignment=2")
        vf = ["-vf", f"subtitles=captions.srt:force_style='{style}'"]
    passlog = str(BUILD / "x264pass")
    common = ["-c:v", "libx264", "-preset", "slow", "-profile:v", "high", "-pix_fmt", "yuv420p", "-r", "30",
              "-b:v", args.vbitrate, "-maxrate", "6M", "-bufsize", "12M", "-passlogfile", passlog]
    # run from build/ so the subtitles filter can use a plain relative path
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(joined), *vf, *common, "-pass", "1", "-an",
                    "-f", "mp4", "NUL"], check=True, cwd=BUILD)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(joined), "-i", str(mixed), "-map", "0:v", "-map", "1:a",
                    *vf, *common, "-pass", "2", *A, "-movflags", "+faststart", "-shortest", args.out],
                   check=True, cwd=BUILD)
    print("wrote", args.out, f"{media_len(Path(args.out)):.1f}s")


if __name__ == "__main__":
    main()
