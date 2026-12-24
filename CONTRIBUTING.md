# Contributing to JobRadar-AI

Thank you for helping make **JobRadar-AI** better for job seekers across every industry and country!  
Contributions are especially welcome for new **public, unauthenticated scraper plugins**, industry YAML presets, bug fixes, and security improvements.

---

## Quick Development Setup

```bash
git clone https://github.com/Nehemiah-OG/JobRadar-AI.git
cd JobRadar-AI
python -m venv .venv
source .venv/bin/activate  # On Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pytest -v
python security_audit.py
```

---

## How to Add a New Scraper Plugin

JobRadar-AI uses a clean plugin interface in `scrapers/base.py`. Adding a new public job source takes 3 steps:

### Step 1: Create `scrapers/my_board.py`

Subclass `BaseScraper` and return normalized `RawJob` instances. **Only scrape public endpoints that require no login and respect polite rate limits.**

```python
"""Public job board connector for ExampleBoard."""

from __future__ import annotations

from jobradar.config import AppConfig
from jobradar.models import RawJob
from jobradar.sanitizer import clean_html_to_text, normalize_url
from scrapers.base import BaseScraper


class ExampleBoardScraper(BaseScraper):
    name = "example_board"
    display_name = "ExampleBoard (Public API)"
    description = "Fetches public listings from ExampleBoard JSON API."

    def fetch_jobs(self, config: AppConfig, max_items: int = 10) -> list[RawJob]:
        resp = self.get("https://api.exampleboard.com/v1/jobs")
        resp.raise_for_status()
        jobs: list[RawJob] = []

        for item in resp.json().get("jobs", []):
            url = normalize_url(item.get("url", ""))
            title = str(item.get("title", "")).strip()
            if not url or not title:
                continue
            jobs.append(
                RawJob(
                    url=url,
                    source=self.display_name,
                    title=title,
                    company=str(item.get("company", "")).strip(),
                    location=str(item.get("location", "")).strip(),
                    work_mode="Remote" if item.get("remote") else "Unspecified",
                    description=clean_html_to_text(str(item.get("description", ""))),
                    apply_hint=url,
                )
            )
            if len(jobs) >= max_items * 4:
                break

        return jobs
```

### Step 2: Register the Plugin

1. Add your plugin class to `SCRAPER_REGISTRY` in `scrapers/__init__.py`.
2. Add its configuration schema block to `SourcesConfig` in `jobradar/config.py` and document it in `config.example.yaml`.

### Step 3: Add Offline Unit Tests

Add mocked-HTTP tests in `tests/test_scrapers.py` (never depend on live external network calls inside unit tests so CI remains fast and deterministic).

---

## Adding an Industry Preset

Create a clean YAML file under `presets/<track>.yaml` following `config.example.yaml` (using strictly fictional placeholder names and generic examples) and confirm it passes `tests/test_core.py`.

---

## Mandatory Security & Quality Checklist (Enforced by CI)

Before submitting a Pull Request, confirm:

- [ ] **No autonomous email dispatch:** Gmail remains strictly draft-only (`gmail.compose` + `drafts().create()`).
- [ ] **No CAPTCHA bypasses or credentialed scraping:** Only public job endpoints/APIs/feeds are used.
- [ ] **Zero secrets or personal data:** No real API keys, tokens, personal names, emails, or resumes in any file.
- [ ] **Column `O` formula untouched:** Any Sheets write preserves Column `O` (`Final_Status`).
- [ ] **All checks pass:** `pytest -v` and `python security_audit.py` both return exit code `0`.
