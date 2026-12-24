"""Scraper plugin registry for JobRadar-AI."""

from __future__ import annotations

from jobradar.config import AppConfig
from scrapers.arbeitnow import ArbeitnowScraper
from scrapers.base import BaseScraper
from scrapers.linkedin_guest import LinkedInGuestScraper
from scrapers.remoteok import RemoteOKScraper
from scrapers.rss_json_feed import RssJsonFeedScraper

SCRAPER_REGISTRY: dict[str, type[BaseScraper]] = {
    LinkedInGuestScraper.name: LinkedInGuestScraper,
    RemoteOKScraper.name: RemoteOKScraper,
    ArbeitnowScraper.name: ArbeitnowScraper,
    RssJsonFeedScraper.name: RssJsonFeedScraper,
}


def get_enabled_scrapers(
    config: AppConfig,
    only_sources: list[str] | None = None,
) -> list[tuple[BaseScraper, int]]:
    """Return instantiated (scraper, max_per_source) pairs enabled in config."""
    filters = {s.strip().lower() for s in (only_sources or []) if s.strip()}
    enabled: list[tuple[BaseScraper, int]] = []

    source_map = {
        "linkedin_guest": config.sources.linkedin_guest,
        "remoteok": config.sources.remoteok,
        "arbeitnow": config.sources.arbeitnow,
        "rss_json_feed": config.sources.rss_json_feed,
    }

    for name, scraper_cls in SCRAPER_REGISTRY.items():
        source_cfg = source_map.get(name)
        if source_cfg is None or not source_cfg.enabled:
            continue
        if filters and not any(f in name.lower() or f in scraper_cls.display_name.lower() for f in filters):
            continue
        enabled.append((scraper_cls(), source_cfg.max_per_source))

    return enabled
