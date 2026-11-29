"""Live checks from docs/MVP_MANUAL_TEST.md that go through the API only: 6.5, 6.6, 7.1-7.4.

Needs the API in live mode (MOCK=0, ANTHROPIC_API_KEY in .env) on :8000. Costs real API money
(the checklist estimates USD 0.03-0.15 per plan). 6.8 (bad key) needs a second API started with
an invalid key; pass its URL with --badkey-api to include it.
    python tests/e2e/live_scenarios.py --out test-results/live_scenarios [--badkey-api http://localhost:8001/api/v1]
"""
from __future__ import annotations

import argparse
import io
import json
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / "judge_kit"


def call(base: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(base + path, method="POST" if body is not None else "GET",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def upload(base: str, files: list[tuple[str, bytes]], name: str) -> str:
    boundary = uuid.uuid4().hex
    buf = io.BytesIO()
    for fname, data in files:
        buf.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"{fname}\"\r\n"
                  "Content-Type: application/octet-stream\r\n\r\n".encode())
        buf.write(data + b"\r\n")
    buf.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"name\"\r\n\r\n{name}\r\n--{boundary}--\r\n".encode())
    req = urllib.request.Request(base + "/bundles", data=buf.getvalue(), method="POST",
                                 headers={"content-type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())["bundle_id"]


def zip_files(name: str, only: callable = lambda n: True) -> list[tuple[str, bytes]]:
    with zipfile.ZipFile(KIT / name) as z:
        return [(Path(i.filename).name, z.read(i)) for i in z.infolist()
                if not i.is_dir() and only(Path(i.filename).name)]


def run_and_wait(base: str, bundle_id: str, mode: str = "multi_agent", timeout: float = 600) -> tuple[str, dict]:
    code, r = call(base, "/runs", {"bundle_id": bundle_id, "mode": mode, "model_profile": "mix"})
    if code >= 400:
        return "", {"status": "start_error", "error": r}
    run_id = r["run_id"]
    return run_id, wait(base, run_id, timeout)


def wait(base: str, run_id: str, timeout: float = 600) -> dict:
    end = time.monotonic() + timeout
    st: dict = {}
    while time.monotonic() < end:
        _, st = call(base, f"/runs/{run_id}")
        if st.get("status") in ("awaiting_approval", "completed", "failed"):
            return st
        time.sleep(4)
    st["status"] = f"timeout ({st.get('status')})"
    return st


def plan_of(base: str, run_id: str) -> dict:
    code, p = call(base, f"/runs/{run_id}/plan")
    return p.get("plan", p) if code == 200 else {}


def flag_types(plan: dict) -> list[str]:
    return [f.get("type", "?") for f in plan.get("flags", [])]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000/api/v1")
    ap.add_argument("--badkey-api", default="")
    ap.add_argument("--out", default=str(ROOT / "test-results" / "live_scenarios"))
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    only = set(filter(None, args.only.split(",")))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    res_path = out / "results.json"
    results: dict = json.loads(res_path.read_text()) if res_path.exists() else {}

    def record(cid: str, status: str, note: str, run_id: str = "", plan: dict | None = None) -> None:
        results[cid] = {"status": status, "note": note, "run_id": run_id}
        if plan:
            (out / f"{cid}_plan.json").write_text(json.dumps(plan, indent=2))
        res_path.write_text(json.dumps(results, indent=2))
        print(f"{cid:5s} {status:4s} {note}", flush=True)

    def want(cid: str) -> bool:
        return not only or cid in only

    base = args.api

    if want("7.1"):
        b = upload(base, zip_files("2_steel_furniture_machine_breakdown.zip"), "Live 7.1 steel")
        rid, st = run_and_wait(base, b)
        p = plan_of(base, rid)
        ft = flag_types(p)
        record("7.1", "PASS" if "machine_down" in ft else "FAIL", f"{st.get('status')}; flags {ft}", rid, p)

    if want("7.2"):
        b = upload(base, zip_files("3_tea_packing_supplier_delay.zip"), "Live 7.2 tea")
        rid, st = run_and_wait(base, b)
        p = plan_of(base, rid)
        ft = flag_types(p)
        cites_email = any("supplier_email" in (s.get("document") or "")
                          for f in p.get("flags", []) if f.get("type") == "supplier_delay" for s in f.get("sources", []))
        record("7.2", "PASS" if "supplier_delay" in ft and cites_email else "FAIL",
               f"{st.get('status')}; flags {ft}; supplier_delay cites the email={cites_email}", rid, p)

    if want("7.3"):
        b = upload(base, zip_files("4_apparel_messy_scans_machine_breakdown.zip"), "Live 7.3 messy scans")
        rid, st = run_and_wait(base, b)
        p = plan_of(base, rid)
        wos = [(w.get("customer_po"), w.get("qty"), w.get("due_date")) for w in p.get("work_orders", [])]
        record("7.3", "NOTE" if wos else "FAIL",
               f"{st.get('status')}; work orders (PO, qty, due) read from the scanned PO: {wos}; compare with the scan by eye",
               rid, p)

    if want("7.4"):
        b = upload(base, zip_files("1_apparel_material_shortage.zip"), "Live 7.4 single agent")
        rid, st = run_and_wait(base, b, mode="baseline")
        ok1 = st.get("status") == "awaiting_approval"
        call(base, f"/runs/{rid}/approval", {"decision": "reject", "notes": "Do not use overtime on Saturday"})
        st2 = wait(base, rid)
        v = st2.get("plan_version")
        record("7.4", "PASS" if ok1 and st2.get("status") == "awaiting_approval" and (v or 0) >= 2 else "FAIL",
               f"baseline first plan {st.get('status')}; after Request changes {st2.get('status')}, plan_version={v}",
               rid, plan_of(base, rid))

    if want("6.5"):
        b = upload(base, zip_files("1_apparel_material_shortage.zip", lambda n: n.startswith("customer_po_")),
                   "Live 6.5 PO only")
        rid, st = run_and_wait(base, b)
        p = plan_of(base, rid)
        ft = flag_types(p)
        ok = st.get("status") == "failed" or any(t in ("missing_field", "needs_approval", "conflict") for t in ft) \
            or any(f.get("needs_human") for f in p.get("flags", []))
        record("6.5", "PASS" if ok else "FAIL",
               f"{st.get('status')}; flags {ft}; error={st.get('error')}; check the plan invents no stock/routing", rid, p)

    if want("6.6"):
        receipt = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj "
                   b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 300]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj "
                   b"4 0 obj<</Length 88>>stream\nBT /F1 14 Tf 20 250 Td (CAFE COLOMBO - RECEIPT) Tj 0 -24 Td (2 x Coffee  LKR 1,200) Tj ET\nendstream endobj "
                   b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF")
        b = upload(base, [("receipt.pdf", receipt)], "Live 6.6 unrelated receipt")
        rid, st = run_and_wait(base, b)
        p = plan_of(base, rid)
        n_wo = len(p.get("work_orders", []))
        record("6.6", "PASS" if n_wo == 0 else "FAIL",
               f"{st.get('status')}; {n_wo} work orders; flags {flag_types(p)}; error={st.get('error')}", rid, p)

    if want("6.8") and args.badkey_api:
        b = upload(args.badkey_api, zip_files("1_apparel_material_shortage.zip"), "Live 6.8 bad key")
        rid, st = run_and_wait(args.badkey_api, b, timeout=240)
        record("6.8", "PASS" if st.get("status") == "failed" and st.get("error") else "FAIL",
               f"{st.get('status')}; error={json.dumps(st.get('error'))[:200]}", rid)


if __name__ == "__main__":
    main()
