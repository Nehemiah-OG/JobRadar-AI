"""Offline unit tests for modular scraper plugins and deterministic pre-filtering."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from jobradar.config import ROOT_DIR, load_config
from jobradar.models import RawJob
from jobradar.sanitizer import prefilter_job
from scrapers import SCRAPER_REGISTRY, get_enabled_scrapers
from scrapers.arbeitnow import ArbeitnowScraper
from scrapers.linkedin_guest import LinkedInGuestScraper
from scrapers.remoteok import RemoteOKScraper
from scrapers.rss_json_feed import RssJsonFeedScraper


def test_plugin_registry_contains_all_builtin_connectors() -> None:
    assert {"linkedin_guest", "remoteok", "arbeitnow", "rss_json_feed"}.issubset(SCRAPER_REGISTRY.keys())
    config, _ = load_config(ROOT_DIR / "config.example.yaml")
    plugins = get_enabled_scrapers(config)
    assert len(plugins) == 4
    filtered = get_enabled_scrapers(config, only_sources=["remoteok"])
    assert len(filtered) == 1
    assert filtered[0][0].name == "remoteok"


def test_remoteok_scraper_parses_public_json() -> None:
    config, _ = load_config(ROOT_DIR / "presets" / "software_remote.yaml")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = [
        {"legal": "RemoteOK API notice"},
        {
            "position": "Python Backend Engineer",
            "company": "CloudScale",
            "url": "/remote-jobs/python-backend-123",
            "apply_url": "https://cloudscale.example.com/apply",
            "date": "2026-12-20T00:00:00Z",
            "salary_min": 90000,
            "salary_max": 120000,
            "tags": ["python", "api"],
            "description": "<p>Build distributed Python APIs remotely.</p>",
        },
    ]
    scraper = RemoteOKScraper()
    with patch.object(scraper, "get", return_value=mock_resp):
        jobs = scraper.fetch_jobs(config, max_items=5)
    assert len(jobs) == 1
    assert jobs[0].company == "CloudScale"
    assert jobs[0].work_mode == "Remote"
    assert "90,000" in jobs[0].description


def test_arbeitnow_scraper_parses_public_json() -> None:
    config, _ = load_config(ROOT_DIR / "config.example.yaml")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "data": [
            {
                "title": "Junior Python Developer",
                "company_name": "EuroTech",
                "url": "https://arbeitnow.example.com/jobs/junior-python",
                "remote": True,
                "location": "Berlin / Remote",
                "tags": ["python", "junior"],
                "job_types": ["Full-time"],
                "description": "<p>Entry level backend team.</p>",
            }
        ]
    }
    scraper = ArbeitnowScraper()
    with patch.object(scraper, "get", return_value=mock_resp):
        jobs = scraper.fetch_jobs(config, max_items=5)
    assert len(jobs) == 1
    assert jobs[0].work_mode == "Remote"
    assert jobs[0].company == "EuroTech"


def test_linkedin_guest_scraper_parses_html_cards_and_details() -> None:
    config, _ = load_config(ROOT_DIR / "presets" / "cybersecurity_intern.yaml")
    search_html = """
    <ul>
      <li>
        <a class="base-card__full-link" href="https://www.linkedin.com/jobs/view/cybersecurity-intern-123456789?trk=test"></a>
        <h3 class="base-search-card__title">Cybersecurity Intern</h3>
        <h4 class="base-search-card__subtitle">SecureBank</h4>
        <span class="job-search-card__location">Remote</span>
        <time datetime="2026-12-22">2 days ago</time>
      </li>
    </ul>
    """
    detail_html = '<div class="show-more-less-html__markup">Learn SOC monitoring, SIEM, and ISO 27001.</div>'

    search_resp = MagicMock(status_code=200, text=search_html)
    detail_resp = MagicMock(status_code=200, text=detail_html)

    scraper = LinkedInGuestScraper()
    with (
        patch.object(scraper, "get", side_effect=[search_resp, search_resp, search_resp, search_resp, detail_resp]),
        patch.object(scraper, "polite_pause", return_value=None),
    ):
        jobs = scraper.fetch_jobs(config, max_items=2)

    assert len(jobs) == 1
    assert jobs[0].title == "Cybersecurity Intern"
    assert jobs[0].company == "SecureBank"
    assert "SIEM" in jobs[0].description


def test_rss_and_json_feed_scraper() -> None:
    config, _ = load_config(ROOT_DIR / "config.example.yaml")
    remotive_resp = MagicMock(status_code=200)
    remotive_resp.json.return_value = {
        "jobs": [
            {
                "title": "Junior Backend Engineer",
                "company_name": "RemoteCo",
                "url": "https://remotive.example.com/job/1",
                "candidate_required_location": "Worldwide",
                "description": "<p>Python APIs</p>",
            }
        ]
    }
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>OpenLabs: Python Developer Intern</title>
        <link>https://wwr.example.com/jobs/2</link>
        <description>&lt;p&gt;Paid remote internship.&lt;/p&gt;</description>
      </item>
    </channel></rss>
    """
    rss_resp = MagicMock(status_code=200, text=rss_xml)

    scraper = RssJsonFeedScraper()
    with (
        patch.object(scraper, "get", side_effect=[remotive_resp, rss_resp]),
        patch.object(scraper, "polite_pause", return_value=None),
    ):
        jobs = scraper.fetch_jobs(config, max_items=5)

    assert len(jobs) == 2
    assert jobs[0].company == "RemoteCo"
    assert jobs[1].company == "OpenLabs"
    assert jobs[1].title == "Python Developer Intern"


def test_prefilter_enforces_keywords_experience_company_and_remote() -> None:
    config, _ = load_config(ROOT_DIR / "presets" / "cybersecurity_intern.yaml")

    good = RawJob(
        url="https://example.com/1",
        source="Test",
        title="Cybersecurity Intern (SOC L1)",
        company="TrustedBank",
        work_mode="Hybrid",
        description="Paid internship for students learning SIEM and incident response.",
    )
    assert prefilter_job(good, config)[0] is True

    too_senior = RawJob(
        url="https://example.com/2",
        source="Test",
        title="Cybersecurity Analyst",
        company="TrustedBank",
        description="Requires minimum 5 years of experience in SIEM.",
    )
    ok, reason = prefilter_job(too_senior, config)
    assert ok is False and "exceeds_max_experience" in reason

    blocked_company = RawJob(
        url="https://example.com/3",
        source="Test",
        title="Cybersecurity Intern",
        company="ExampleSpamRecruiter",
        description="SOC internship.",
    )
    ok, reason = prefilter_job(blocked_company, config)
    assert ok is False and "excluded_company" in reason

    excluded_role = RawJob(
        url="https://example.com/4",
        source="Test",
        title="Physical Security Guard",
        company="BuildingCo",
        description="Night shift CCTV monitoring.",
    )
    assert prefilter_job(excluded_role, config)[0] is False
