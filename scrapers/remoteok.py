"""RemoteOK public JSON API scraper plugin (no login required)."""

from __future__ import annotations

from datetime import datetime, timezone

from jobradar.config import AppConfig
from jobradar.models import RawJob
from jobradar.sanitizer import clean_html_to_text, normalize_url
from scrapers.base import BaseScraper

REMOTEOK_API_URL = "https://remoteok.com/api"


class RemoteOKScraper(BaseScraper):
    """Fetches global remote jobs across industries from RemoteOK's public API."""

    name = "remoteok"
    display_name = "RemoteOK (Public API)"
    description = "Global remote job board with public JSON feed across tech, security, design, and ops."

    def fetch_jobs(self, config: AppConfig, max_items: int = 10) -> list[RawJob]:
        resp = self.get(REMOTEOK_API_URL, headers={"Accept": "application/json"})
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, list):
            return []

        now = datetime.now(timezone.utc)
        jobs: list[RawJob] = []

        # First item in RemoteOK API is legal/metadata; actual jobs are dicts with `position`
        for item in payload:
            if not isinstance(item, dict) or not item.get("position"):
                continue
            raw_url = item.get("url") or item.get("apply_url") or ""
            if raw_url.startswith("/"):
                raw_url = f"https://remoteok.com{raw_url}"
            job_url = normalize_url(raw_url)
            if not job_url:
                continue

            posted_date = str(item.get("date") or "")[:10]
            days_ago: int | None = None
            epoch = item.get("epoch")
            if isinstance(epoch, (int, float)) and epoch > 0:
                dt = datetime.fromtimestamp(epoch, tz=timezone.utc)
                days_ago = max(0, (now - dt).days)

            sal_min = item.get("salary_min") or 0
            sal_max = item.get("salary_max") or 0
            salary_hint = f"${sal_min:,}-${sal_max:,} USD" if sal_min or sal_max else ""
            tags = [str(t) for t in (item.get("tags") or []) if t]
            desc = clean_html_to_text(str(item.get("description") or ""))
            if salary_hint:
                desc = f"Compensation: {salary_hint}\n\n{desc}"

            jobs.append(
                RawJob(
                    url=job_url,
                    source=self.display_name,
                    title=str(item.get("position") or "").strip(),
                    company=str(item.get("company") or "").strip(),
                    location=str(item.get("location") or "Worldwide / Remote").strip() or "Worldwide / Remote",
                    work_mode="Remote",
                    description=desc,
                    apply_hint=str(item.get("apply_url") or job_url),
                    posted_date=posted_date,
                    posted_days_ago=days_ago,
                    salary_hint=salary_hint,
                    tags=tags,
                )
            )
            if len(jobs) >= max_items * 4:
                break

        return jobs
