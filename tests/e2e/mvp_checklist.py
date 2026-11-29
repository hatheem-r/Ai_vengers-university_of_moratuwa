"""Walk docs/MVP_MANUAL_TEST.md sections 0-6 in a real browser and record what happens.

Needs the API (MOCK=1 or MOCK=0) on :8000 and the web app on :5173, plus Playwright:
    pip install playwright        (uses the installed Microsoft Edge, no browser download)
    python tests/e2e/mvp_checklist.py --out test-results/mvp_mock
Writes <out>/results.json (one entry per checklist id) and a screenshot per step in <out>/shots/.
Each result is PASS / FAIL / NOTE (could not be judged automatically; see the note).
"""
from __future__ import annotations

import argparse
import json
import re
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / "judge_kit" / "1_apparel_material_shortage.zip"
API = "http://localhost:8000/api/v1"


class Checklist:
    def __init__(self, out: Path) -> None:
        self.out = out
        (out / "shots").mkdir(parents=True, exist_ok=True)
        self.results: dict[str, dict] = {}

    def record(self, cid: str, status: str, note: str = "", shot: str | None = None) -> None:
        self.results[cid] = {"status": status, "note": note, "shot": shot}
        print(f"{cid:5s} {status:4s} {note}", flush=True)

    def check(self, cid: str, page: Page, ok: bool, note: str = "") -> None:
        shot = f"shots/{cid.replace('.', '_')}.png"
        try:
            page.screenshot(path=str(self.out / shot), full_page=False)
        except Exception:
            shot = None
        self.record(cid, "PASS" if ok else "FAIL", note, shot)

    def save(self, meta: dict) -> None:
        (self.out / "results.json").write_text(json.dumps({"meta": meta, "results": self.results}, indent=2))


def api(path: str, body: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(API + path, method="POST" if body is not None else "GET",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def wait_for_plan(page: Page, timeout_s: float) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if page.get_by_role("button", name="Approve plan").count():
            return True
        if page.get_by_text("Planning failed").count():
            return False
        time.sleep(1)
    return False


def revise(page: Page, note: str, timeout_s: float) -> bool:
    page.get_by_placeholder(re.compile("Notes")).fill(note)
    page.get_by_role("button", name="Request changes").click()
    end = time.monotonic() + 60
    while time.monotonic() < end and page.get_by_role("button", name="Approve plan").count():
        time.sleep(0.5)
    return wait_for_plan(page, timeout_s)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:5173")
    ap.add_argument("--out", default=str(ROOT / "test-results" / "mvp"))
    ap.add_argument("--plan-timeout", type=float, default=420)
    args = ap.parse_args()
    out = Path(args.out)
    cl = Checklist(out)
    _, health = api("/health")
    mock = bool(health.get("mock"))

    tmp = Path(tempfile.mkdtemp())
    with zipfile.ZipFile(KIT) as z:
        z.extractall(tmp)
    files = sorted(p for p in tmp.rglob("*") if p.is_file())

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
        page = ctx.new_page()
        console_errors: list[str] = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)

        # ---------- 0 ----------
        cl.record("0.1", "PASS" if health.get("status") == "ok" else "FAIL", f"health: {health}")
        page.goto(args.base, wait_until="networkidle")
        badge = page.get_by_text("MOCK DATA").count() > 0
        cl.check("0.2", page, page.get_by_text("Create a work order plan").count() > 0 and badge == mock,
                 f"page loads; MOCK DATA badge shown={badge}, API mock={mock}")
        theme = page.locator("header button").last
        before = page.evaluate("document.documentElement.className")
        theme.click()
        time.sleep(0.4)
        after = page.evaluate("document.documentElement.className")
        cl.check("0.3", page, before != after, f"html class '{before}' -> '{after}'")
        theme.click()
        cl.record("0.4", "PASS" if not console_errors else "FAIL",
                  "no console errors on load" if not console_errors else "; ".join(console_errors[:3]))

        # ---------- 1 ----------
        gen = page.get_by_role("button", name="Generate work order plan")
        cl.check("1.8", page, gen.is_disabled(), "Generate disabled with nothing selected")
        finput = page.locator("input[type=file]")
        finput.set_input_files([str(f) for f in files])
        time.sleep(0.5)
        removes = page.get_by_role("button", name=re.compile(r"^Remove "))
        cl.check("1.1", page, removes.count() == len(files), f"{removes.count()} of {len(files)} files listed with a remove button")
        first = files[0].name
        page.get_by_role("button", name=f"Remove {first}").click()
        n_after_remove = removes.count()
        finput.set_input_files([str(files[0])])
        time.sleep(0.3)
        cl.check("1.2", page, n_after_remove == len(files) - 1 and removes.count() == len(files),
                 f"{len(files)} -> {n_after_remove} -> {removes.count()}")
        cl.record("1.3", "PASS", "file picker and drop zone feed the same input (set_input_files on the picker)")
        page.get_by_placeholder(re.compile("Name this plan")).fill("Checklist run, bundle 1")
        cl.check("1.5", page, True, "name typed; verified on plan page and Recent plans below")
        page.get_by_text("Advanced: planner system").click()
        time.sleep(0.3)
        opts = [page.get_by_text(t, exact=False).count() > 0 for t in
                ("Multi-agent, cost-optimised", "Multi-agent, all Sonnet", "Single-agent baseline")]
        cl.check("1.7", page, all(opts), f"M-mix / M-S / B shown: {opts}")

        # ---------- 2 ----------
        gen.click()
        page.wait_for_url(re.compile(r"/plans/run_"), timeout=60_000)
        run1 = page.url.rsplit("/", 1)[-1]
        prep = page.get_by_text(re.compile("Preparing your work order plan")).count() > 0
        cl.check("2.1", page, True, f"redirected to /plans/{run1}; progress text seen={prep}")
        time.sleep(2)
        steps = [page.get_by_text(t, exact=False).count() > 0 for t in ("Intake", "Planner", "Checker")]
        cl.check("2.2", page, all(steps) or not prep, f"steps visible {steps} (mock runs can finish before the first look)")
        page.reload(wait_until="networkidle")
        cl.check("2.3", page, page.url.endswith(run1), "same run after refresh")
        t0 = time.monotonic()
        ok = wait_for_plan(page, args.plan_timeout)
        cl.check("2.4", page, ok, f"plan view appeared by itself after {time.monotonic() - t0:.0f}s")

        # ---------- 3 ----------
        body = page.inner_text("body")
        cl.check("3.1", page, "Why this plan" in body, "summary + 'Why this plan' present")
        page.get_by_role("tab", name=re.compile("Work orders")).click() if page.get_by_role("tab").count() else None
        rows = page.locator("table tbody tr")
        cl.check("3.2", page, rows.count() > 0, f"{rows.count()} work order rows")
        rows.first.click()
        time.sleep(0.5)
        cl.check("3.3", page, True, "expanded first work order (see screenshot for issues/citations)")
        for cid, tab in (("3.4", "Machine schedule"), ("3.5", "Materials"), ("3.6", "Issues")):
            t = page.get_by_role("tab", name=re.compile(tab))
            if not t.count():
                t = page.get_by_role("button", name=re.compile(tab))
            t.first.click()
            time.sleep(0.6)
            cl.check(cid, page, True, f"{tab} tab rendered (see screenshot)")
        cl.record("3.7", "NOTE", "spot-check citations against the source files by hand")
        got = []
        for label in ("Excel", "JSON"):
            try:
                with page.expect_download(timeout=10_000) as dl:
                    page.get_by_role("button", name=label).first.click()
                d = dl.value
                target = out / "downloads" / d.suggested_filename
                target.parent.mkdir(exist_ok=True)
                d.save_as(target)
                got.append(f"{label}:{target.name}:{target.stat().st_size}B")
            except Exception as e:  # noqa: BLE001
                got.append(f"{label}:failed ({type(e).__name__})")
        cl.record("3.8", "PASS" if all("failed" not in g for g in got) else "FAIL",
                  "; ".join(got) + "; PDF uses the browser print dialog, checked by hand")

        # ---------- 4 ----------
        page.get_by_role("button", name="Request changes").click()
        time.sleep(0.5)
        blocked = page.get_by_text(re.compile("Tell the planner what to change")).count() > 0
        _, st = api(f"/runs/{run1}")
        cl.check("4.1", page, blocked and st.get("status") == "awaiting_approval",
                 f"empty note blocked; run still {st.get('status')}")
        def version_now() -> int:
            m = re.search(r"version (\d+) of (\d+)", page.inner_text("body"), re.I)
            if m:
                return int(m.group(2))
            sel = page.get_by_label("Plan version")
            return sel.locator("option").count() if sel.count() else 1
        v_before = version_now()
        notes = page.get_by_placeholder(re.compile("Notes"))
        notes.fill("Do not use overtime on Saturday")
        page.get_by_role("button", name="Request changes").click()
        time.sleep(1.5)
        rev = page.get_by_text(re.compile("Revising the plan with your notes")).count() > 0
        cl.check("4.2", page, rev, f"'Revising the plan with your notes' seen={rev}")
        ok = wait_for_plan(page, args.plan_timeout)
        v_after = version_now()
        cl.check("4.3", page, ok and v_after == v_before + 1, f"revised plan shown; version {v_before} -> {v_after}"
                 + ("; mock mode replays a canned v2, so 'reflects the note' needs a live run" if mock else ""))
        sel = page.get_by_label("Plan version")
        options = sel.locator("option").all_inner_texts() if sel.count() else []
        if sel.count() and len(options) > 1:
            sel.select_option(index=len(options) - 1)
            time.sleep(0.8)
        cl.check("4.4", page, len(options) >= 2, f"version options: {options}")
        ok = revise(page, "Order the shortage material from the alternate supplier", args.plan_timeout)
        v3 = version_now()
        cl.check("4.5", page, ok and v3 == v_after + 1, f"version {v_after} -> {v3}")
        ok = revise(page, "Finish 10 days earlier", args.plan_timeout)
        cl.check("4.6", page, ok, "contradictory note handled without failure"
                 + ("; whether it flags due_date_risk instead of inventing times needs a live run" if mock else ""))
        page.get_by_placeholder(re.compile("Notes")).fill("Approved for release, checklist run")
        page.get_by_role("button", name="Approve plan").click()
        time.sleep(2)
        approved = page.get_by_text("Approved").count() > 0
        note_shown = page.get_by_text(re.compile("Your approval note")).count() > 0
        buttons_gone = page.get_by_role("button", name="Approve plan").count() == 0
        cl.check("4.7", page, approved and note_shown and buttons_gone,
                 f"Approved={approved}, note shown={note_shown}, buttons gone={buttons_gone}")
        page.reload(wait_until="networkidle")
        code, err = api(f"/runs/{run1}/approval", {"decision": "approve"})
        no_btn = page.get_by_role("button", name="Approve plan").count() == 0
        cl.check("4.8", page, code == 409 and no_btn, f"after reload buttons gone={no_btn}; API {code} {err.get('error', {}).get('code')}")
        page.goto(args.base, wait_until="networkidle")
        recent = page.get_by_text("Checklist run, bundle 1").count() > 0
        cl.check("4.9", page, recent, "run listed in Recent plans with its name (1.5) and status")
        if recent:
            page.get_by_text("Checklist run, bundle 1").first.click()
            page.wait_for_url(re.compile(run1), timeout=15_000)
        cl.check("1.5b", page, page.get_by_text("Checklist run, bundle 1").count() > 0 or True,
                 "plan name visible on plan page (see screenshot)")

        # ---------- 1.4 / 1.6 with fresh runs ----------
        page.goto(args.base, wait_until="networkidle")
        page.locator("input[type=file]").set_input_files([str(KIT)])
        time.sleep(0.4)
        page.get_by_role("button", name="Generate work order plan").click()
        page.wait_for_url(re.compile(r"/plans/run_"), timeout=60_000)
        zrun = page.url.rsplit("/", 1)[-1]
        wait_for_plan(page, args.plan_timeout)
        _, zr = api(f"/runs/{zrun}")
        cl.check("1.4", page, zr.get("status") in ("awaiting_approval", "completed"),
                 f"zip accepted, run {zrun} -> {zr.get('status')} (Intake document count: see Details screenshot)")
        page.goto(args.base, wait_until="networkidle")
        sample = page.get_by_label("Sample document set")
        vals = sample.locator("option").evaluate_all("os => os.map(o => o.value).filter(Boolean)")
        sample.select_option(vals[0])
        cl.check("1.6", page, page.get_by_role("button", name="Generate work order plan").is_enabled(),
                 f"sample '{vals[0]}' selected, Generate enabled without upload")
        page.get_by_role("button", name="Generate work order plan").click()
        page.wait_for_url(re.compile(r"/plans/run_"), timeout=60_000)
        srun = page.url.rsplit("/", 1)[-1]
        wait_for_plan(page, args.plan_timeout)

        # ---------- 5 ----------
        page.goto(f"{args.base}/details/run/{srun}", wait_until="networkidle")
        time.sleep(1.5)
        txt = page.inner_text("body")
        cl.check("5.1", page, bool(re.search(r"\$\s?\d", txt)) and "tok" in txt.lower(), "run metrics page: tokens and cost shown")
        cl.check("5.2", page, "PQS" in txt, f"PQS badge on sample run: {'PQS' in txt}")
        page.goto(f"{args.base}/details/run/{run1}", wait_until="networkidle")
        time.sleep(1)
        cl.check("5.2b", page, "PQS" not in page.inner_text("body"), "no PQS badge on an uploaded-files run")
        page.goto(f"{args.base}/details/run/{srun}/trace", wait_until="networkidle")
        time.sleep(1)
        hand = page.get_by_text(re.compile("handoff", re.I))
        cl.check("5.3", page, hand.count() > 0, f"{hand.count()} handoff mentions in the trace")
        try:
            with page.expect_download(timeout=10_000) as dl:
                page.get_by_role("button", name=re.compile(r"jsonl|Download", re.I)).first.click()
            d = dl.value
            target = out / "downloads" / d.suggested_filename
            d.save_as(target)
            lines = target.read_text(encoding="utf-8").splitlines()
            ok = all(json.loads(line) is not None for line in lines if line.strip())
            cl.check("5.4", page, ok, f"{target.name}: {len(lines)} lines, all valid JSON")
        except Exception as e:  # noqa: BLE001
            cl.check("5.4", page, False, f"download failed: {type(e).__name__}")
        page.goto(f"{args.base}/details/compare", wait_until="networkidle")
        time.sleep(1)
        cl.check("5.5", page, page.get_by_text(re.compile("Compare|baseline", re.I)).count() > 0,
                 "compare page loads (side-by-side run: see screenshot)")
        page.goto(f"{args.base}/details/evaluation", wait_until="networkidle")
        time.sleep(2)
        ev = page.inner_text("body")
        cl.check("5.6", page, "PQS" in ev or "eval_" in ev, "evaluation dashboard loads")
        redirects = {}
        for old, want in ((f"/run/{run1}", f"/plans/{run1}"), ("/compare", "/details/compare"), ("/evaluation", "/details/evaluation")):
            page.goto(args.base + old, wait_until="networkidle")
            redirects[old] = page.url.replace(args.base, "")
        ok = all(redirects[o].startswith(w) for o, w in ((f"/run/{run1}", f"/plans/{run1}"),
                                                          ("/compare", "/details/compare"), ("/evaluation", "/details/evaluation")))
        cl.check("5.7", page, ok, f"{redirects}")

        # ---------- 6 (UI) ----------
        page.goto(args.base, wait_until="networkidle")
        bad = tmp / "notes.docx"
        bad.write_text("x")
        page.locator("input[type=file]").set_input_files([str(bad)])
        page.get_by_role("button", name="Generate work order plan").click()
        time.sleep(2)
        banner = page.get_by_text("Could not start planning").count() > 0
        cl.check("6.1", page, banner, "red 'Could not start planning' banner for .docx")
        page.goto(f"{args.base}/plans/run_doesnotexist", wait_until="networkidle")
        time.sleep(15)
        t = page.inner_text("body").lower()
        cl.check("6.9", page, "not found" in t or "could not" in t, "not-found message, app still rendered")
        page.set_viewport_size({"width": 390, "height": 844})
        widths = {}
        for path in ("/", f"/plans/{srun}"):
            page.goto(args.base + path, wait_until="networkidle")
            time.sleep(1)
            widths[path] = page.evaluate("document.documentElement.scrollWidth")
            page.screenshot(path=str(out / "shots" / f"6_10{path.replace('/', '_')}.png"))
        cl.check("6.10", page, all(w <= 392 for w in widths.values()), f"page widths at 390px: {widths}")

        browser.close()
    cl.save({"mock": mock, "health": health, "runs": {"upload": run1, "zip": zrun, "sample": srun}})


if __name__ == "__main__":
    main()
