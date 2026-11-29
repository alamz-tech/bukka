# BUK-33: Add a server health-check script and daily traffic report

| | |
|---|---|
| **Type** | Task |
| **Priority** | Medium |
| **Epic** | BUK-1 Platform foundations |
| **Month** | 1 |
| **Sprint** | 4 |
| **Skills** | bash, jq, cron, log-analysis |
| **Reporter** | Hussein Alamutu (Product Manager & Lead DevOps Engineer) |
| **Assignee** | You |
| **Due** | End of the week |

## Context

### Why this matters

Last Tuesday the disk on bukka-web-1 filled up with logs and the API stopped
taking orders. We found out when restaurants called, not from our own
monitoring. I also can't answer basic product questions like "how did lunch
go?" without someone squinting at raw logs every evening.

### What I need from you

- A health-check script that checks disk, memory and the API every few
  minutes and **shouts** (with a proper exit code) before customers notice.
- A small daily traffic report built from the API's JSON logs: how many
  requests, how many failed, how many were slow, and what people used most.
- Both scheduled with cron, with their output kept under `/var/log/bukka/`.

— Hussein Alamutu, Product Manager & Lead DevOps Engineer

## Acceptance criteria

### Health-check script: `scripts/ops/server-healthcheck.sh`

1. Bash, with `set -euo pipefail`, executable, and clean under `shellcheck`.
2. Checks, printing **one JSON line per check** to stdout, like
   `{"check": "disk", "status": "ok", "used_percent": 41}`:
   - **disk**: usage of `/`. `status` is `alert` when it's above
     `BUKKA_DISK_THRESHOLD` percent (default `85`)
   - **memory**: available memory in MB. `status` is `warn` below
     `BUKKA_MIN_FREE_MB` (default `100`). A warning never changes the exit code
   - **api**: an HTTP request to `BUKKA_HEALTH_URL` (default
     `http://127.0.0.1:8080/healthz`), with a timeout of 5 seconds or less.
     `status` is `alert` unless it returns HTTP 200
3. Exit codes: `0` when everything is fine, `1` when the API check fails,
   `2` when the disk check fails. If both fail, exit `2` (a full disk is
   the bigger emergency).

### Traffic report: `scripts/ops/traffic-report.sh`

4. Bash and `jq`, with `set -euo pipefail`, executable, and clean under
   `shellcheck`. Usage: `scripts/ops/traffic-report.sh <api-log-file>`.
5. Reads the API's JSON log lines and counts only request records
   (`"msg": "request"`). Lines that aren't valid JSON, or aren't request
   records, are ignored, not fatal.
6. Prints a short plain-text report, one line per item, in this order:

   ```
   total_requests: 412
   errors_5xx: 9
   error_rate_percent: 2.18
   slow_requests: 14
   top_paths:
       120 /api/restaurants
        95 /api/orders
        61 /healthz
   status: OK
   ```

   | Line | Meaning |
   |---|---|
   | `total_requests` | number of request records |
   | `errors_5xx` | requests with status 500 or above |
   | `error_rate_percent` | `errors_5xx / total_requests × 100`, with 2 decimals (`0.00` when there are no requests) |
   | `slow_requests` | requests that took more than 500 ms |
   | `top_paths` | the 3 most requested paths, most first, one per line as `<count> <path>` |
   | `status` | `OK` when the error rate is below 5%, otherwise `CRITICAL` |

### Schedule them: `deploy/cron/bukka-ops`

7. A cron file (the `/etc/cron.d` format, with a user column) that runs the
   health check **every 5 minutes** and the report **every day at 23:55**,
   each appending to its own file under `/var/log/bukka/`.

### Submit

8. Work on a branch called `buk-33-healthcheck-and-report`, from
   `upstream/apprentice/<your-github-username>`.
9. Run `bash scripts/verify/buk-33.sh`. It runs your scripts against
   generated logs and fake servers and compares the results. It writes
   `artifacts/buk-33-audit.txt`.
10. Commit `scripts/ops/`, `deploy/cron/` and the audit file, push, and open a
    pull request into `apprentice/<your-github-username>`, titled
    `feat: add health check and daily traffic report (BUK-33)`.

## Definition of done

- [ ] `verify` passes on your pull request. It runs the same tests again on GitHub's servers
- [ ] A teammate has reviewed and approved it
- [ ] Someone outside the team could read the report without asking you what anything means

## Notes

- Try them on real logs: run the API (`make api-run`) and click around the web
  app, or use the logs from bukka-web-1 (`journalctl -u bukka-api -o cat`).
- **Install jq** if you don't have it: `sudo apt install jq` (Ubuntu or
  WSL), `sudo dnf install jq` (Fedora), `brew install jq` (Mac).
- **Why jq?** Almost every tool you'll use from here on speaks JSON:
  `kubectl -o json`, `gcloud --format=json`, `terraform output -json`, cloud
  APIs. jq is how engineers read it from the command line.
- Useful: `df -P /`, `/proc/meminfo` (`MemAvailable`), `curl -s -o /dev/null
  -w '%{http_code}' -m 5`, `jq -R 'fromjson?'` (skip lines that aren't JSON),
  `jq -s`, `sort | uniq -c | sort -rn | head -n 3`, `awk` for the decimals.
- Why exit codes matter: monitoring tools, cron wrappers and CI all decide
  "is this broken?" from the exit code, not from what you print.
