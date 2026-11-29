"""BUK-33 behaviour tests for the apprentice's health check and traffic report.

Used by scripts/verify/buk-33.sh (locally) and .github/scripts/checks/buk-33.sh
(in CI). Prints one 'PASS  ...' or 'FAIL  ...' line per check; exit 1 if any fail.
"""

import http.server
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import threading
from collections import Counter
from pathlib import Path

HC = Path("scripts/ops/server-healthcheck.sh")
REPORT = Path("scripts/ops/traffic-report.sh")
CRON = Path("deploy/cron/bukka-ops")
RESULTS: list[str] = []


def check(name: str, ok: bool, hint: str = "") -> None:
    RESULTS.append(("PASS  " if ok else "FAIL  ") + name + ("" if ok or not hint else f" ({hint})"))


# --- Expected report, computed independently -------------------------------

def expected_report(lines: list[str]) -> dict:
    """What the report must say. top_paths is a list of (count, path), most
    first; ties may come in any order, so they're checked separately."""
    times, paths, errors = [], Counter(), 0
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict) or rec.get("msg") != "request":
            continue
        times.append(rec["response_time_ms"])
        paths[rec["path"]] += 1
        errors += rec["status"] >= 500
    n = len(times)
    return {
        "total_requests": n,
        "errors_5xx": errors,
        "error_rate_percent": errors / n * 100 if n else 0.0,
        "slow_requests": sum(t > 500 for t in times),
        "paths": paths,
        "status": "OK" if not n or errors * 100 < n * 5 else "CRITICAL",
    }


def parse_report(text: str) -> dict:
    """The report's plain-text output, read back into fields."""
    out, top, in_top = {}, [], False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^([a-z_0-9]+):\s*(.*)$", line)
        if m:
            in_top = m.group(1) == "top_paths"
            if not in_top:
                out[m.group(1)] = m.group(2).strip()
            continue
        m = re.match(r"^(\d+)\s+(\S+)$", line)
        if in_top and m:
            top.append((int(m.group(1)), m.group(2)))
    out["top_paths"] = top
    return out


def compare(got: dict, want: dict) -> list[str]:
    """Names of the fields that are wrong."""
    wrong = []
    for key in ("total_requests", "errors_5xx", "slow_requests"):
        if got.get(key) != str(want[key]):
            wrong.append(key)
    try:
        if abs(float(got.get("error_rate_percent", "")) - want["error_rate_percent"]) > 0.011:
            wrong.append("error_rate_percent")
    except ValueError:
        wrong.append("error_rate_percent")
    if got.get("status") != want["status"]:
        wrong.append("status")
    paths, top = want["paths"], got["top_paths"]
    counts = sorted(paths.values(), reverse=True)[:3]
    if ([c for c, _ in top] != counts or any(paths.get(p) != c for c, p in top)
            or len({p for _, p in top}) != len(top)):
        wrong.append("top_paths")
    return wrong


def make_log(seed: int, n: int, error_share: float) -> list[str]:
    rng = random.Random(seed)
    paths = ["/api/restaurants", "/api/restaurants/mama-put-yaba/menu", "/api/orders",
             "/api/kitchen/orders", "/healthz", "/api/orders/42"]
    lines = []
    for i in range(n):
        status = 500 if rng.random() < error_share else rng.choice([200, 200, 200, 201, 404, 422])
        lines.append(json.dumps({
            "ts": f"2026-11-0{rng.randint(1, 9)}T12:{i % 60:02d}:00.000+00:00", "level": "info",
            "msg": "request", "method": "GET", "path": rng.choice(paths), "status": status,
            "response_time_ms": int(rng.expovariate(1 / 120)), "client": "10.0.0.5",
        }))
        if rng.random() < 0.05:
            lines.append(json.dumps({"ts": "x", "level": "info", "msg": "order_placed", "order_id": i}))
        if rng.random() < 0.02:
            lines.append("this is not json {")
    return lines


def run_report(lines: list[str]) -> tuple[dict | None, str]:
    with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as f:
        f.write("\n".join(lines) + "\n")
        path = f.name
    try:
        out = subprocess.run(["bash", str(REPORT), path], capture_output=True, text=True, timeout=30)
    finally:
        os.unlink(path)
    if out.returncode != 0:
        return None, (out.stderr.strip() or f"exited {out.returncode}")[-200:]
    return parse_report(out.stdout), ""


# --- Fake health endpoint ---------------------------------------------------

class Health(http.server.BaseHTTPRequestHandler):
    code = 200

    def do_GET(self):  # noqa: N802
        self.send_response(Health.code)
        self.end_headers()
        self.wfile.write(b'{"status": "ok"}')

    def log_message(self, *a):
        pass


def run_hc(env: dict) -> tuple[int, list[dict]]:
    out = subprocess.run(["bash", str(HC)], capture_output=True, text=True, timeout=30,
                         env={**os.environ, **env})
    records = []
    for line in out.stdout.splitlines():
        try:
            records.append(json.loads(line))
        except ValueError:
            pass
    return out.returncode, records


def main() -> int:
    # Traffic report
    if not REPORT.exists():
        check("traffic-report.sh exists", False, f"create {REPORT}")
    else:
        check("traffic-report.sh exists", True)
        check("traffic-report.sh is executable", os.access(REPORT, os.X_OK), f"chmod +x {REPORT}")
        if subprocess.run(["which", "shellcheck"], capture_output=True).returncode == 0:
            sc = subprocess.run(["shellcheck", str(REPORT)], capture_output=True, text=True)
            check("traffic-report.sh is clean under shellcheck", sc.returncode == 0,
                  sc.stdout.strip().splitlines()[0] if sc.stdout.strip() else "")
        crafted = [json.dumps({"msg": "request", "path": f"/api/p{i % 4}", "status": 500 if i % 10 == 0 else 200,
                               "response_time_ms": t}) for i, t in enumerate(random.Random(5).sample(range(400, 601, 10), 20))]
        crafted += ["not json {", "42", json.dumps({"msg": "order_placed", "order_id": 1}), ""]
        cases = [("crafted", crafted), ("normal day", make_log(7, 400, 0.02)), ("bad lunch rush", make_log(11, 250, 0.12)),
                 ("one request", make_log(3, 1, 0.0)), ("empty log", []),
                 ("exactly 5% errors", [json.dumps({"msg": "request", "path": "/api/orders", "status": 500 if i == 0 else 200,
                                                    "response_time_ms": 50}) for i in range(20)])]
        for label, lines in cases:
            got, err = run_report(lines)
            if got is None:
                check(f"Report is correct: {label}", False, err or "crashed")
                continue
            wrong = compare(got, expected_report(lines))
            check(f"Report is correct: {label}", not wrong, f"wrong: {', '.join(wrong)}" if wrong else "")

    # Health check
    if not HC.exists():
        check("server-healthcheck.sh exists", False, f"create {HC}")
    else:
        text = HC.read_text()
        check("server-healthcheck.sh uses set -euo pipefail", "set -euo pipefail" in text)
        check("server-healthcheck.sh is executable", os.access(HC, os.X_OK), f"chmod +x {HC}")
        sc = subprocess.run(["shellcheck", str(HC)], capture_output=True, text=True) if \
            subprocess.run(["which", "shellcheck"], capture_output=True).returncode == 0 else None
        if sc is not None:
            check("server-healthcheck.sh is clean under shellcheck", sc.returncode == 0,
                  sc.stdout.strip().splitlines()[0] if sc.stdout.strip() else "")

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Health)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_address[1]}/healthz"
        try:
            Health.code = 200
            code, recs = run_hc({"BUKKA_HEALTH_URL": url, "BUKKA_DISK_THRESHOLD": "100", "BUKKA_MIN_FREE_MB": "1"})
            checks = {r.get("check"): r for r in recs}
            check("Healthy server: exits 0", code == 0, f"exited {code}")
            check("Prints disk, memory and api checks as JSON lines",
                  {"disk", "memory", "api"} <= set(checks), f"got {sorted(checks)}")
            check("Disk check reports used_percent",
                  isinstance(checks.get("disk", {}).get("used_percent"), (int, float)))

            Health.code = 503
            code, _ = run_hc({"BUKKA_HEALTH_URL": url, "BUKKA_DISK_THRESHOLD": "100"})
            check("API unhealthy (HTTP 503): exits 1", code == 1, f"exited {code}")

            code, _ = run_hc({"BUKKA_HEALTH_URL": "http://127.0.0.1:9/healthz", "BUKKA_DISK_THRESHOLD": "100"})
            check("API unreachable: exits 1", code == 1, f"exited {code}")

            Health.code = 200
            code, recs = run_hc({"BUKKA_HEALTH_URL": url, "BUKKA_DISK_THRESHOLD": "0"})
            disk = next((r for r in recs if r.get("check") == "disk"), {})
            check("Disk over threshold: exits 2 and status alert", code == 2 and disk.get("status") == "alert",
                  f"exited {code}, disk status {disk.get('status')}")

            Health.code = 503
            code, _ = run_hc({"BUKKA_HEALTH_URL": url, "BUKKA_DISK_THRESHOLD": "0"})
            check("Disk and API both failing: exits 2", code == 2, f"exited {code}")

            Health.code = 200
            code, recs = run_hc({"BUKKA_HEALTH_URL": url, "BUKKA_DISK_THRESHOLD": "100",
                                 "BUKKA_MIN_FREE_MB": "99999999"})
            mem = next((r for r in recs if r.get("check") == "memory"), {})
            check("Low memory warns but still exits 0", code == 0 and mem.get("status") == "warn",
                  f"exited {code}, memory status {mem.get('status')}")
        finally:
            srv.shutdown()

    # Cron
    if not CRON.exists():
        check("Cron file deploy/cron/bukka-ops exists", False)
    else:
        jobs = [l.split() for l in CRON.read_text().splitlines() if l.strip() and not l.lstrip().startswith("#")
                and not re.match(r"^\s*\w+=", l)]
        hc = [j for j in jobs if any("server-healthcheck.sh" in w for w in j)]
        rp = [j for j in jobs if any("traffic-report.sh" in w for w in j)]
        check("Cron runs the health check every 5 minutes with a user column",
              any(j[:5] == ["*/5", "*", "*", "*", "*"] and len(j) > 6 for j in hc))
        check("Cron runs the report daily at 23:55",
              any(j[:2] == ["55", "23"] and j[2:5] == ["*", "*", "*"] for j in rp))
        check("Cron output goes to /var/log/bukka/", all(any("/var/log/bukka/" in w for w in j) for j in hc + rp)
              and bool(hc and rp))

    print("\n".join(RESULTS))
    return 1 if any(r.startswith("FAIL") for r in RESULTS) else 0


if __name__ == "__main__":
    sys.exit(main())
