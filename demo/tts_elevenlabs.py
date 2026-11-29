"""Generate natural narration with ElevenLabs: build/audio/<id>.wav for every segment.

Reads ELEVENLABS_API_KEY from the repository's .env (never printed).
Usage: python tts_elevenlabs.py [--voice JBFqnCBsd6RMkjVDRZzb] [--speed 0.95] [--only 01_cold_open]
       python tts_elevenlabs.py --list-voices
Each call sends the neighbouring segments' text as context so the delivery flows across cuts.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
ENV = HERE.parent / ".env"
API = "https://api.elevenlabs.io/v1"


def api_key() -> str:
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("ELEVENLABS_API_KEY="):
            key = line.split("=", 1)[1].strip().strip('"').strip("'")
            if key:
                return key
    raise SystemExit("ELEVENLABS_API_KEY is missing from .env")


def spoken(text: str) -> str:
    # The Windows voice needed "A I" spelled out; ElevenLabs reads "AI" correctly.
    return text.replace("A I vengers", "AI vengers").replace("A I", "AI")


def request(path: str, key: str, body: dict | None = None) -> bytes:
    req = urllib.request.Request(API + path, method="POST" if body else "GET",
                                 headers={"xi-api-key": key, "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body else None)
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="JBFqnCBsd6RMkjVDRZzb")  # "George": warm, clear narrator
    ap.add_argument("--model", default="eleven_multilingual_v2")
    ap.add_argument("--speed", type=float, default=0.95)
    ap.add_argument("--only", default="")
    ap.add_argument("--list-voices", action="store_true")
    args = ap.parse_args()
    key = api_key()

    if args.list_voices:
        for v in json.loads(request("/voices", key))["voices"]:
            print(v["voice_id"], v["name"], v.get("labels", {}))
        return

    segs = json.loads((HERE / "narration.json").read_text(encoding="utf-8"))
    only = set(filter(None, args.only.split(",")))
    out = HERE / "build" / "audio"
    out.mkdir(parents=True, exist_ok=True)
    for i, s in enumerate(segs):
        if only and s["id"] not in only:
            continue
        body = {
            "text": spoken(s["text"]),
            "model_id": args.model,
            "previous_text": spoken(segs[i - 1]["text"]) if i > 0 else None,
            "next_text": spoken(segs[i + 1]["text"]) if i + 1 < len(segs) else None,
            "voice_settings": {"stability": 0.45, "similarity_boost": 0.8, "style": 0.25,
                               "use_speaker_boost": True, "speed": args.speed},
        }
        mp3 = request(f"/text-to-speech/{args.voice}?output_format=mp3_44100_128", key, body)
        mp3_path = out / f"{s['id']}.mp3"
        mp3_path.write_bytes(mp3)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(mp3_path), "-ar", "48000", "-ac", "1",
                        str(out / f"{s['id']}.wav")], check=True)
        print("ok", s["id"], flush=True)


if __name__ == "__main__":
    main()
