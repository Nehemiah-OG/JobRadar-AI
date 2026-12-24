"""Public LinkedIn Jobs Guest API scraper plugin (no login required)."""

from __future__ import annotations

import re
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from jobradar.config import AppConfig
from jobradar.models import RawJob
from jobradar.sanitizer import clean_html_to_text, normalize_url
from scrapers.base import BaseScraper

GUEST_SEARCH_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
GUEST_DETAIL_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"


def _extract_job_id(url: str) -> str:
    match = re.search(r"-(\d{7,12})(?:\?|$|/)", url or "")
    if match:
        return match.group(1)
    match = re.search(r"/view/(\d{7,12})", url or "")
    return match.group(1) if match else ""


class LinkedInGuestScraper(BaseScraper):
    """Fetches recent public job cards and descriptions via LinkedIn's guest endpoints."""

    name = "linkedin_guest"
    display_name = "LinkedIn Jobs (Public Guest)"
    description = "Public unauthenticated LinkedIn Jobs search configurable by keywords and country."

    def fetch_jobs(self, config: AppConfig, max_items: int = 10) -> list[RawJob]:
        queries = config.effective_linkedin_queries()
        location = config.location or "Worldwide"
        time_window = config.sources.linkedin_guest.time_window_seconds

        candidates: list[RawJob] = []
        seen_urls: set[str] = set()

        for query in queries:
            if len(candidates) >= max_items * 2:
                break
            url = (
                f"{GUEST_SEARCH_URL}?keywords={quote_plus(query)}"
                f"&location={quote_plus(location)}&f_TPR=r{time_window}&start=0"
            )
            resp = self.get(url)
            if resp.status_code != 200 or not resp.text.strip():
                self.polite_pause(1.0, 2.0)
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            for card in soup.select("li"):
                link_el = card.select_one("a.base-card__full-link, a[href*='/jobs/view/']")
                title_el = card.select_one("h3.base-search-card__title, h3")
                company_el = card.select_one("h4.base-search-card__subtitle, a.hidden-nested-link")
                loc_el = card.select_one("span.job-search-card__location")
                time_el = card.select_one("time")

                if not link_el or not title_el:
                    continue
                job_url = normalize_url(link_el.get("href", "").split("?")[0])
                if not job_url or job_url in seen_urls:
                    continue
                seen_urls.add(job_url)

                title = " ".join(title_el.get_text(" ", strip=True).split())
                company = " ".join(company_el.get_text(" ", strip=True).split()) if company_el else ""
                loc_text = " ".join(loc_el.get_text(" ", strip=True).split()) if loc_el else location
                posted_date = (time_el.get("datetime") or "").strip() if time_el else ""

                candidates.append(
                    RawJob(
                        url=job_url,
                        source=self.display_name,
                        title=title,
                        company=company,
                        location=loc_text,
                        apply_hint=job_url,
                        posted_date=posted_date,
                    )
                )

            self.polite_pause(1.5, 3.0)

        # Fetch full descriptions for top candidates
        enriched: list[RawJob] = []
        for job in candidates[:max_items]:
            job_id = _extract_job_id(job.url)
            if job_id:
                try:
                    detail_resp = self.get(GUEST_DETAIL_URL.format(job_id=job_id))
                    if detail_resp.status_code == 200 and detail_resp.text.strip():
                        detail_soup = BeautifulSoup(detail_resp.text, "html.parser")
                        desc_node = detail_soup.select_one(".show-more-less-html__markup, .description__text")
                        if desc_node:
                            job.description = clean_html_to_text(str(desc_node))
                except Exception:
                    pass
                self.polite_pause(1.2, 2.4)
            if not job.description:
                job.description = f"{job.title} at {job.company} ({job.location})"
            enriched.append(job)

        return enriched
