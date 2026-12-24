"""Base interface and shared HTTP helpers for JobRadar-AI scraper plugins."""

from __future__ import annotations

import random
import time
from abc import ABC, abstractmethod

import requests

from jobradar.config import AppConfig
from jobradar.models import RawJob

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/132.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,es;q=0.8",
}


class BaseScraper(ABC):
    """
    Plugin interface for all job source connectors.
    To contribute a new source, subclass `BaseScraper`, set `name` and
    `display_name`, implement `fetch_jobs`, and register it in `scrapers/__init__.py`.
    """

    name: str = "base"
    display_name: str = "Base Scraper"
    description: str = "Abstract job scraper plugin"

    def __init__(self, timeout: int = 20) -> None:
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)

    @staticmethod
    def polite_pause(min_seconds: float = 1.0, max_seconds: float = 2.5) -> None:
        time.sleep(random.uniform(min_seconds, max_seconds))

    def get(self, url: str, **kwargs) -> requests.Response:
        kwargs.setdefault("timeout", self.timeout)
        return self.session.get(url, **kwargs)

    @abstractmethod
    def fetch_jobs(self, config: AppConfig, max_items: int = 10) -> list[RawJob]:
        """Fetch raw job postings from this public source without login."""
        raise NotImplementedError
