"""Arbeitnow public JSON API scraper plugin (global & European remote/on-site jobs)."""

from __future__ import annotations

from datetime import datetime, timezone

from jobradar.config import AppConfig
from jobradar.models import RawJob
from jobradar.sanitizer import clean_html_to_text, normalize_url
from scrapers.base import BaseScraper

ARBEITNOW_API_URL = "https://www.arbeitnow.com/api/job-board-api"


class ArbeitnowScraper(BaseScraper):
    """Fetches public job listings from Arbeitnow's unauthenticated JSON API."""

    name = "arbeitnow"
    display_name = "Arbeitnow (Public API)"
    description = "Public JSON job board covering tech, business, engineering, and remote roles."

    def fetch_jobs(self, config: AppConfig, max_items: int = 10) -> list[RawJob]:
        resp = self.get(ARBEITNOW_API_URL, headers={"Accept": "application/json"})
        resp.raise_for_status()
        payload = resp.json()
        entries = payload.get("data", []) if isinstance(payload, dict) else []

        now = datetime.now(timezone.utc)
        jobs: list[RawJob] = []

        for item in entries:
            if not isinstance(item, dict):
                continue
            job_url = normalize_url(str(item.get("url") or ""))
            title = str(item.get("title") or "").strip()
            if not job_url or not title:
                continue

            created_at = item.get("created_at")
            posted_date = ""
            days_ago: int | None = None
            if isinstance(created_at, (int, float)) and created_at > 0:
                dt = datetime.fromtimestamp(created_at, tz=timezone.utc)
                posted_date = dt.strftime("%Y-%m-%d")
                days_ago = max(0, (now - dt).days)

            is_remote = bool(item.get("remote"))
            work_mode = "Remote" if is_remote else "Unspecified"
            tags = [str(t) for t in (item.get("tags") or []) if t]
            job_types = [str(t) for t in (item.get("job_types") or []) if t]

            jobs.append(
                RawJob(
                    url=job_url,
                    source=self.display_name,
                    title=title,
                    company=str(item.get("company_name") or "").strip(),
                    location=str(item.get("location") or ("Remote" if is_remote else "")).strip(),
                    work_mode=work_mode,
                    description=clean_html_to_text(str(item.get("description") or "")),
                    apply_hint=job_url,
                    posted_date=posted_date,
                    posted_days_ago=days_ago,
                    tags=tags + job_types,
                )
            )
            if len(jobs) >= max_items * 4:
                break

        return jobs
