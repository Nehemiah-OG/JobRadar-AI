"""
Lightweight GitHub Actions Monthly Budget Guard (Python stdlib only).

Queries the official GitHub REST API (`GET /repos/{owner}/{repo}/actions/runs`)
from the 1st of the current UTC month using `GITHUB_TOKEN` (zero extra secrets),
sums billed minutes by rounding each completed run up (`ceil(seconds / 60)`), and:
  - If `MAX_MONTHLY_ACTIONS_MINUTES > 0` (default: `1920` to protect the 2,000 free
    min/month allowance on private forks) and a `schedule` run reaches the cap,
    exports `budget_ok=false` to `GITHUB_OUTPUT` and exits cleanly with code 0
    (`success`) while waiting for the 1st-of-month UTC reset.
  - If `MAX_MONTHLY_ACTIONS_MINUTES == 0` (recommended for public repositories with
    unlimited free Actions minutes), disables the cap cleanly.
  - Always permits manual `workflow_dispatch` runs so operators stay in control.
"""

from __future__ import annotations

import json
import math
import os
import sys
from datetime import datetime, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DEFAULT_MAX_MONTHLY_MINUTES = 1920


def parse_iso_utc(raw: str | None) -> datetime | None:
    """Parse GitHub ISO-8601 UTC timestamps into timezone-aware UTC datetimes."""
    text = (raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def calculate_run_billed_minutes(run: dict[str, Any]) -> int:
    """Estimate billed minutes for a completed workflow run using `ceil(seconds / 60)`."""
    if str(run.get("status") or "").lower() != "completed":
        return 0
    started = parse_iso_utc(run.get("run_started_at")) or parse_iso_utc(run.get("created_at"))
    finished = parse_iso_utc(run.get("updated_at"))
    if not started or not finished:
        return 0
    elapsed_seconds = (finished - started).total_seconds()
    if elapsed_seconds <= 0:
        return 0
    return int(math.ceil(elapsed_seconds / 60.0))


def calculate_monthly_usage(
    runs: list[dict[str, Any]],
    month_start_utc: datetime,
    current_run_id: int | None = None,
) -> tuple[int, int]:
    """Sum billed minutes for runs started on or after `month_start_utc`."""
    total_minutes = 0
    counted_runs = 0
    for run in runs:
        if current_run_id is not None and run.get("id") == current_run_id:
            continue
        started = parse_iso_utc(run.get("run_started_at")) or parse_iso_utc(run.get("created_at"))
        if not started or started < month_start_utc:
            continue
        mins = calculate_run_billed_minutes(run)
        if mins > 0:
            total_minutes += mins
            counted_runs += 1
    return total_minutes, counted_runs


def evaluate_budget(
    used_minutes: int,
    max_minutes: int,
    event_name: str,
) -> tuple[bool, str]:
    """
    Decide whether execution proceeds (`True`) or pauses cleanly (`False`).
    - `max_minutes <= 0`: unlimited mode (public repositories).
    - Non-`schedule` events (`workflow_dispatch`): always permitted.
    - `schedule` with `used_minutes >= max_minutes`: auto-pause cleanly (`success`).
    """
    event = (event_name or "").strip().lower()
    if max_minutes <= 0:
        return True, f"Estimated monthly usage: {used_minutes} min (budget cap disabled; unlimited mode active)."

    if event != "schedule":
        return (
            True,
            f"Estimated monthly usage: {used_minutes} / {max_minutes} min "
            f"(manual trigger '{event or 'local'}' always allowed).",
        )

    if used_minutes >= max_minutes:
        return (
            False,
            f"[AUTO-BUDGET PAUSE] Estimated monthly usage: {used_minutes} / {max_minutes} min. "
            "Monthly safety cap reached for scheduled runs; pausing cleanly with status 'success' "
            "until the 1st of next UTC month (manual workflow_dispatch runs remain enabled).",
        )

    remaining = max_minutes - used_minutes
    return (
        True,
        f"Estimated monthly usage: {used_minutes} / {max_minutes} min ({remaining} min remaining before auto-pause).",
    )


def fetch_monthly_runs(
    repo: str,
    token: str,
    month_start_utc: datetime,
    max_pages: int = 10,
) -> list[dict[str, Any]]:
    """Fetch paginated workflow runs since the 1st of the current UTC month."""
    since_date = month_start_utc.strftime("%Y-%m-%d")
    all_runs: list[dict[str, Any]] = []

    for page in range(1, max_pages + 1):
        query = urlencode({"created": f">={since_date}", "per_page": 100, "page": page})
        url = f"https://api.github.com/repos/{repo}/actions/runs?{query}"
        req = Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "JobRadar-AI-BudgetGuard",
            },
        )
        with urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))

        batch = payload.get("workflow_runs") or []
        if not batch:
            break
        all_runs.extend(batch)
        if len(batch) < 100:
            break

    return all_runs


def write_github_output(outputs: dict[str, str]) -> None:
    gh_out = os.getenv("GITHUB_OUTPUT", "").strip()
    if not gh_out:
        return
    with open(gh_out, "a", encoding="utf-8") as fh:
        for key, value in outputs.items():
            fh.write(f"{key}={value}\n")


def main() -> int:
    repo = os.getenv("GITHUB_REPOSITORY", "").strip()
    token = os.getenv("GITHUB_TOKEN", "").strip()
    event_name = os.getenv("GITHUB_EVENT_NAME", "workflow_dispatch").strip()
    raw_limit = os.getenv("MAX_MONTHLY_ACTIONS_MINUTES", str(DEFAULT_MAX_MONTHLY_MINUTES)).strip()
    max_minutes = int(raw_limit) if raw_limit.lstrip("-").isdigit() else DEFAULT_MAX_MONTHLY_MINUTES
    raw_run_id = os.getenv("GITHUB_RUN_ID", "").strip()
    current_run_id = int(raw_run_id) if raw_run_id.isdigit() else None

    now_utc = datetime.now(timezone.utc)
    month_start_utc = datetime(now_utc.year, now_utc.month, 1, tzinfo=timezone.utc)

    if max_minutes <= 0:
        msg = "Budget cap disabled (MAX_MONTHLY_ACTIONS_MINUTES=0; ideal for public repos with unlimited Actions minutes)."
        print(f"=== GitHub Actions Monthly Budget Guard ({month_start_utc.strftime('%Y-%m')} UTC) ===")
        print(f"  {msg}")
        write_github_output({"budget_ok": "true", "used_minutes": "0"})
        return 0

    if not repo or not token:
        print(f"[INFO] Local mode (no GITHUB_REPOSITORY/GITHUB_TOKEN). Budget cap={max_minutes} min; continuing.")
        write_github_output({"budget_ok": "true", "used_minutes": "0"})
        return 0

    try:
        runs = fetch_monthly_runs(repo, token, month_start_utc)
        used_minutes, counted_runs = calculate_monthly_usage(runs, month_start_utc, current_run_id=current_run_id)
    except (HTTPError, URLError, TimeoutError, ValueError) as exc:
        print(f"[WARN] Could not query GitHub Actions usage API ({exc}). Continuing without blocking.")
        write_github_output({"budget_ok": "true", "used_minutes": "unknown"})
        return 0

    allowed, message = evaluate_budget(used_minutes, max_minutes, event_name)
    print(f"=== GitHub Actions Monthly Budget Guard ({month_start_utc.strftime('%Y-%m')} UTC) ===")
    print(f"  Counted runs : {counted_runs}")
    print(f"  {message}")

    write_github_output(
        {
            "budget_ok": "true" if allowed else "false",
            "used_minutes": str(used_minutes),
        }
    )
    # Always exit 0 so an intentional monthly budget pause finishes cleanly with status `success`
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
