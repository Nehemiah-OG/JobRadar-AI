"""Discord Webhook notifier with silent-skip behavior when unconfigured."""

from __future__ import annotations

import os
from datetime import datetime, timezone

import requests


def _score_color(score: int) -> int:
    if score >= 9:
        return 0x2ECC71  # Green
    if score >= 7:
        return 0x3498DB  # Blue
    return 0xF1C40F  # Amber


def build_job_embed(job_item: dict, sheet_url: str = "") -> dict:
    """Build a clean Discord embed dictionary for a qualifying job match."""
    score = int(job_item.get("overall_score", 0))
    tags = [str(t).strip() for t in (job_item.get("tags") or []) if str(t).strip()]
    tags_line = " ".join(f"`{t}`" for t in tags) if tags else "Standard listing"
    company = str(job_item.get("company") or "Company").strip()
    role = str(job_item.get("role") or "Role").strip()
    work_mode = str(job_item.get("work_mode") or "Unspecified").strip()
    apply_type = str(job_item.get("application_type") or "Web Portal").strip()
    apply_target = str(job_item.get("apply_target") or job_item.get("url") or "").strip()
    why = str(job_item.get("why_it_fits") or "").strip()[:320]

    fields = [
        {"name": "Score", "value": f"**{score}/10**", "inline": True},
        {"name": "Work Mode", "value": work_mode, "inline": True},
        {"name": "Apply Via", "value": apply_type, "inline": True},
        {"name": "Schedule & Benefits", "value": tags_line[:512], "inline": False},
    ]
    if why:
        fields.append({"name": "Why It Fits", "value": why, "inline": False})
    if apply_target:
        fields.append({"name": "Apply Target", "value": apply_target[:250], "inline": False})
    if sheet_url:
        fields.append({"name": "Tracking Sheet", "value": f"[Open Google Sheet]({sheet_url})", "inline": False})

    return {
        "title": f"{company} — {role}"[:250],
        "url": str(job_item.get("url") or sheet_url or ""),
        "color": _score_color(score),
        "fields": fields,
        "footer": {"text": f"JobRadar-AI | Source: {job_item.get('source', 'Plugin')}"},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def notify_new_jobs(jobs: list[dict], sheet_url: str = "", webhook_url: str | None = None) -> bool:
    """
    Post Discord embeds for qualifying new jobs.
    Silently skips without raising if DISCORD_WEBHOOK_URL is empty or unset.
    """
    url = (webhook_url if webhook_url is not None else os.getenv("DISCORD_WEBHOOK_URL", "")).strip()
    if not url or not jobs:
        return False

    embeds = [build_job_embed(item, sheet_url=sheet_url) for item in jobs[:10]]
    payload = {
        "username": "JobRadar-AI",
        "content": f"New high-fit job alert: **{len(jobs)}** opportunity(ies) matched your criteria.",
        "embeds": embeds,
    }
    resp = requests.post(url, json=payload, timeout=15)
    resp.raise_for_status()
    return True


def test_discord_webhook(sheet_url: str = "") -> int:
    """Trigger a safe synthetic test card to verify DISCORD_WEBHOOK_URL connectivity."""
    url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if not url:
        print("[INFO] DISCORD_WEBHOOK_URL is not configured; skipping test cleanly.")
        return 0

    sample = {
        "company": "JobRadar-AI Cloud Test",
        "role": "Webhook Connectivity Verification",
        "work_mode": "Remote",
        "overall_score": 10,
        "application_type": "Web Portal",
        "apply_target": "https://github.com/Nehemiah-OG/JobRadar-AI",
        "url": "https://github.com/Nehemiah-OG/JobRadar-AI",
        "source": "CLI / GitHub Actions",
        "tags": [
            "[Part-Time / Flexible]",
            "[Adjustable Full-Time]",
            "[Remote / Hybrid]",
            "[Training / Certifications]",
            "[Paid / Compensation Listed]",
        ],
        "why_it_fits": "Synthetic test alert confirming your Discord webhook is reachable with schedule & benefit tags.",
    }
    notify_new_jobs([sample], sheet_url=sheet_url, webhook_url=url)
    print("[OK] Discord test alert delivered successfully.")
    return 0
