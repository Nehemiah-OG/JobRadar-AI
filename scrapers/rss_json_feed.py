"""Generic configurable RSS / Atom / JSON feed scraper plugin."""

from __future__ import annotations

import email.utils
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from jobradar.config import AppConfig, FeedItemConfig
from jobradar.models import RawJob
from jobradar.sanitizer import clean_html_to_text, normalize_url
from scrapers.base import BaseScraper


def _parse_rfc2822_days_ago(raw_date: str) -> tuple[str, int | None]:
    if not raw_date:
        return "", None
    try:
        dt = email.utils.parsedate_to_datetime(raw_date)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        days = max(0, (datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).days)
        return dt.strftime("%Y-%m-%d"), days
    except Exception:
        pass
    try:
        iso_clean = raw_date.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso_clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        days = max(0, (datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).days)
        return dt.strftime("%Y-%m-%d"), days
    except Exception:
        return raw_date[:10], None


class RssJsonFeedScraper(BaseScraper):
    """
    Generic connector that ingests any public RSS/Atom feed or JSON job API
    declared under `sources.rss_json_feed.feeds` in `config.yaml`.
    """

    name = "rss_json_feed"
    display_name = "RSS / Public JSON Feeds"
    description = "Configurable RSS/Atom and public JSON job feed connector (Remotive, WeWorkRemotely, custom portals)."

    def _parse_rss(self, xml_text: str, feed: FeedItemConfig) -> list[RawJob]:
        jobs: list[RawJob] = []
        root = ET.fromstring(xml_text)

        # Support RSS <item> and Atom <entry>
        items = root.findall(".//item")
        if not items:
            items = root.findall(".//{http://www.w3.org/2005/Atom}entry")

        for node in items:
            title_raw = (
                node.findtext("title")
                or node.findtext("{http://www.w3.org/2005/Atom}title")
                or ""
            ).strip()
            link_raw = (node.findtext("link") or "").strip()
            if not link_raw:
                atom_link = node.find("{http://www.w3.org/2005/Atom}link")
                if atom_link is not None:
                    link_raw = (atom_link.attrib.get("href") or "").strip()

            desc_raw = (
                node.findtext("description")
                or node.findtext("{http://www.w3.org/2005/Atom}summary")
                or node.findtext("{http://www.w3.org/2005/Atom}content")
                or ""
            )
            pub_raw = (
                node.findtext("pubDate")
                or node.findtext("{http://www.w3.org/2005/Atom}updated")
                or node.findtext("{http://www.w3.org/2005/Atom}published")
                or ""
            ).strip()

            job_url = normalize_url(link_raw)
            if not job_url or not title_raw:
                continue

            # Many RSS boards format title as "Company: Role"
            company = ""
            title = title_raw
            if ":" in title_raw:
                left, right = title_raw.split(":", 1)
                if 2 <= len(left.strip()) <= 50 and len(right.strip()) >= 3:
                    company = left.strip()
                    title = right.strip()

            posted_date, days_ago = _parse_rfc2822_days_ago(pub_raw)
            work_mode = "Remote" if "remote" in (feed.name + " " + title_raw).lower() else "Unspecified"

            jobs.append(
                RawJob(
                    url=job_url,
                    source=f"{self.display_name} ({feed.name})",
                    title=title,
                    company=company,
                    location="Remote" if work_mode == "Remote" else "",
                    work_mode=work_mode,
                    description=clean_html_to_text(desc_raw),
                    apply_hint=job_url,
                    posted_date=posted_date,
                    posted_days_ago=days_ago,
                )
            )
        return jobs

    def _parse_json(self, payload: object, feed: FeedItemConfig) -> list[RawJob]:
        if isinstance(payload, dict):
            records = payload.get("jobs") or payload.get("data") or payload.get("results") or []
        elif isinstance(payload, list):
            records = payload
        else:
            records = []

        jobs: list[RawJob] = []
        for item in records:
            if not isinstance(item, dict):
                continue
            job_url = normalize_url(str(item.get("url") or item.get("link") or item.get("apply_url") or ""))
            title = str(item.get("title") or item.get("position") or "").strip()
            if not job_url or not title:
                continue

            company = str(item.get("company_name") or item.get("company") or "").strip()
            location = str(item.get("candidate_required_location") or item.get("location") or "").strip()
            salary = str(item.get("salary") or "").strip()
            pub_raw = str(item.get("publication_date") or item.get("published_at") or item.get("date") or "")
            posted_date, days_ago = _parse_rfc2822_days_ago(pub_raw)
            desc = clean_html_to_text(str(item.get("description") or ""))
            if salary:
                desc = f"Compensation: {salary}\n\n{desc}"
            tags = [str(t) for t in (item.get("tags") or []) if t]
            category = str(item.get("category") or "").strip()
            if category:
                tags.append(category)

            work_mode = "Remote" if ("remote" in feed.url.lower() or "remote" in location.lower()) else "Unspecified"
            jobs.append(
                RawJob(
                    url=job_url,
                    source=f"{self.display_name} ({feed.name})",
                    title=title,
                    company=company,
                    location=location,
                    work_mode=work_mode,
                    description=desc,
                    apply_hint=job_url,
                    posted_date=posted_date,
                    posted_days_ago=days_ago,
                    salary_hint=salary,
                    tags=tags,
                )
            )
        return jobs

    def fetch_jobs(self, config: AppConfig, max_items: int = 10) -> list[RawJob]:
        feeds = config.sources.rss_json_feed.feeds
        all_jobs: list[RawJob] = []
        for feed in feeds:
            try:
                resp = self.get(feed.url)
                resp.raise_for_status()
                if feed.format == "rss":
                    all_jobs.extend(self._parse_rss(resp.text, feed))
                else:
                    all_jobs.extend(self._parse_json(resp.json(), feed))
            except Exception:
                continue
            self.polite_pause(0.8, 1.5)
        return all_jobs[: max_items * 4]
