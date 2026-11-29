"""Drive the web app and record the live demo as a 1080p video.

Usage: python record_demo.py --sample dev_A_S1_clean --system M-mix --out build/screen
Writes <out>/screen.webm and <out>/markers.json (seconds from the start of the video at which
each narration segment's screen action begins), used by assemble.py to cut the clips.
"""
from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent


def seg_len(seg_id: str) -> float:
    import wave
    with wave.open(str(HERE / "build" / "audio" / f"{seg_id}.wav")) as w:
        return w.getnframes() / w.getframerate()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:5173")
    ap.add_argument("--sample", default="dev_A_S1_clean")
    ap.add_argument("--system", default="M-mix")
    ap.add_argument("--out", default=str(HERE / "build" / "screen"))
    ap.add_argument("--max-wait", type=float, default=900)
    args = ap.parse_args()

    out = Path(args.out)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    markers: dict[str, float] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(
            viewport={"width": 1920, "height": 1080},
            record_video_dir=str(out),
            record_video_size={"width": 1920, "height": 1080},
            color_scheme="light",
        )
        # Lay the app out as at 1280x720 but render it sharp at 1080p.
        ctx.add_init_script(
            "document.addEventListener('DOMContentLoaded', () =>"
            " { document.documentElement.style.zoom = '1.5'; });"
        )
        page = ctx.new_page()
        t0 = time.monotonic()

        def mark(name: str) -> None:
            markers[name] = round(time.monotonic() - t0, 2)
            print(f"{markers[name]:8.2f}s  {name}", flush=True)

        def smooth_scroll(dy: int, steps: int = 40, pause: float = 0.03) -> None:
            for _ in range(steps):
                page.mouse.wheel(0, dy / steps)
                time.sleep(pause)

        page.goto(args.base, wait_until="networkidle")
        time.sleep(1.0)

        # 09: start screen, choose the system and a sample, generate
        mark("10_demo_new")
        seg = seg_len("10_demo_new")
        page.mouse.move(640, 300)
        time.sleep(seg * 0.30)
        page.get_by_text("Advanced: planner system").click()
        time.sleep(seg * 0.25)
        page.get_by_text("Multi-agent, cost-optimised", exact=False).first.click() if args.system == "M-mix" else None
        sel = page.get_by_label("Sample document set")
        values = sel.locator("option").evaluate_all("os => os.map(o => [o.value, o.textContent])")
        pick = next((v for v, t in values if args.sample in (v or "") or args.sample in (t or "")), None)
        if not pick:
            raise SystemExit(f"sample {args.sample!r} not in {values}")
        sel.select_option(pick)
        time.sleep(seg * 0.30)
        page.get_by_role("button", name="Generate work order plan").click()

        # 10: running; wait for the plan
        mark("11_demo_running")
        page.wait_for_url("**/plans/**", timeout=60_000)
        deadline = time.monotonic() + args.max_wait
        while time.monotonic() < deadline:
            if page.get_by_role("button", name="Approve plan").count() > 0:
                break
            if page.get_by_text("Planning failed").count() > 0:
                mark("failed")
                break
            time.sleep(1.0)
        mark("plan_ready")
        time.sleep(1.5)

        # 11: walk through the plan
        mark("12_demo_plan")
        seg = seg_len("12_demo_plan")
        time.sleep(seg * 0.12)  # summary cards and "Why this plan"
        tabs = ["Work orders", "Machine schedule", "Materials", "Issues"]
        share = [0.22, 0.24, 0.20, 0.22]
        for name, frac in zip(tabs, share):
            tab = page.get_by_role("tab", name=name)
            if not tab.count():
                tab = page.get_by_role("button", name=name)
            if tab.count():
                tab.first.scroll_into_view_if_needed()
                tab.first.click()
                time.sleep(0.4)
                page.evaluate("window.scrollTo({top: document.body.scrollHeight * 0.35, behavior: 'smooth'})")
            time.sleep(seg * frac)

        # 12: approve
        mark("13_demo_approve")
        seg = seg_len("13_demo_approve")
        approve = page.get_by_role("button", name="Approve plan")
        if approve.count():
            approve.scroll_into_view_if_needed()
            time.sleep(seg * 0.45)
            approve.click()
        time.sleep(seg * 0.55)

        # 13: trace in the details view
        mark("14_demo_trace")
        seg = seg_len("14_demo_trace")
        run_id = page.url.rstrip("/").split("/")[-1]
        page.goto(f"{args.base}/details/run/{run_id}/trace", wait_until="networkidle")
        time.sleep(seg * 0.4)
        smooth_scroll(500)
        time.sleep(seg * 0.6)
        mark("end")
        (out / "run_id.txt").write_text(run_id)

        video = page.video
        ctx.close()
        browser.close()
        Path(video.path()).rename(out / "screen.webm")

    (out / "markers.json").write_text(json.dumps(markers, indent=2))


if __name__ == "__main__":
    main()
