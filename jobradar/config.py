"""YAML configuration schema, validation, and resume loading helpers."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator
from pypdf import PdfReader

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT_DIR / "config.yaml"
EXAMPLE_CONFIG_PATH = ROOT_DIR / "config.example.yaml"


class CandidateConfig(BaseModel):
    """Single candidate entry supporting solo or team mode."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    resume_path: str = "resumes/resume_primary.pdf"
    form_profile_path: str = "form_profile_primary.json"
    gmail_token_path: str = "token_gmail_primary.json"
    summary_fallback: str = ""

    @field_validator("id")
    @classmethod
    def _clean_id(cls, value: str) -> str:
        return value.strip().lower()


class ProfileConfig(BaseModel):
    mode: Literal["solo", "team"] = "solo"
    candidates: list[CandidateConfig] = Field(min_length=1)


class PrioritiesConfig(BaseModel):
    flexible_schedule: bool = True
    allow_flexible_full_time: bool = True
    academic_schedule_friendly: bool = True
    offer_schedule_coordination_note: bool = True
    training_and_certifications: bool = True
    remote_friendly: bool = True
    salary_transparency: bool = True
    reject_unpaid: bool = True
    min_salary_usd: int = Field(default=0, ge=0)
    custom_guidance: str = ""


class LinkedInSourceConfig(BaseModel):
    enabled: bool = True
    max_per_source: int = Field(default=10, ge=1, le=50)
    queries: list[str] = Field(default_factory=list)
    time_window_seconds: int = Field(default=1209600, ge=3600)


class SimpleSourceConfig(BaseModel):
    enabled: bool = True
    max_per_source: int = Field(default=10, ge=1, le=50)


class FeedItemConfig(BaseModel):
    name: str
    url: str
    format: Literal["rss", "remotive_json", "generic_json"] = "rss"


class RssJsonSourceConfig(BaseModel):
    enabled: bool = True
    max_per_source: int = Field(default=10, ge=1, le=50)
    feeds: list[FeedItemConfig] = Field(default_factory=list)


class SourcesConfig(BaseModel):
    linkedin_guest: LinkedInSourceConfig = Field(default_factory=LinkedInSourceConfig)
    remoteok: SimpleSourceConfig = Field(default_factory=SimpleSourceConfig)
    arbeitnow: SimpleSourceConfig = Field(default_factory=SimpleSourceConfig)
    rss_json_feed: RssJsonSourceConfig = Field(default_factory=RssJsonSourceConfig)


class SheetsConfig(BaseModel):
    jobs_tab: str = "Jobs_Radar"
    cache_tab: str = "Descriptions_Cache"
    approval_status_value: str = "APPROVED"


class AppConfig(BaseModel):
    """Complete global multi-industry configuration loaded from YAML."""

    language: Literal["en", "es"] = "en"
    min_score: int = Field(default=6, ge=1, le=10)
    profile: ProfileConfig
    industry: str = "Technology"
    target_roles: list[str] = Field(default_factory=list)
    experience_level: Literal["intern", "entry", "mid", "senior"] = "entry"
    max_required_years_experience: int = Field(default=2, ge=0, le=20)
    location: str = "Worldwide"
    remote_only: bool = False
    max_posting_age_days: int = Field(default=14, ge=1, le=90)
    keywords_include: list[str] = Field(default_factory=list)
    keywords_exclude: list[str] = Field(default_factory=list)
    excluded_companies: list[str] = Field(default_factory=list)
    priorities: PrioritiesConfig = Field(default_factory=PrioritiesConfig)
    sources: SourcesConfig = Field(default_factory=SourcesConfig)
    sheets: SheetsConfig = Field(default_factory=SheetsConfig)

    def all_excluded_companies(self) -> list[str]:
        """Merge YAML excluded_companies with optional EXCLUDED_COMPANIES env var."""
        items = [c.strip() for c in self.excluded_companies if c.strip()]
        env_raw = os.getenv("EXCLUDED_COMPANIES", "").strip()
        if env_raw:
            for entry in env_raw.split(","):
                clean = entry.strip()
                if clean and clean.lower() not in {x.lower() for x in items}:
                    items.append(clean)
        return items

    def get_active_candidate(self, user_id: str | None = None) -> CandidateConfig:
        """Resolve candidate strictly by LOCAL_USER env var or explicit id (isolated profile)."""
        target = (user_id or os.getenv("LOCAL_USER", "")).strip().lower()
        if target:
            for cand in self.profile.candidates:
                if cand.id == target or cand.name.strip().lower() == target:
                    return cand
            available = ", ".join(c.id for c in self.profile.candidates)
            raise ValueError(
                f"Candidate '{target}' not found in config profile.candidates. Available: {available}"
            )
        return self.profile.candidates[0]

    def effective_linkedin_queries(self) -> list[str]:
        if self.sources.linkedin_guest.queries:
            return self.sources.linkedin_guest.queries
        if self.target_roles:
            return self.target_roles[:4]
        return self.keywords_include[:4] or [self.industry]


def resolve_config_path(explicit_path: str | Path | None = None) -> Path:
    """Resolve config file path: CLI flag > JOBRADAR_CONFIG env > config.yaml > config.example.yaml."""
    if explicit_path:
        path = Path(explicit_path)
        if not path.is_absolute():
            path = (ROOT_DIR / path).resolve()
        if not path.exists():
            raise FileNotFoundError(f"Configuration file not found: {path}")
        return path

    env_path = os.getenv("JOBRADAR_CONFIG", "").strip()
    if env_path:
        candidate = Path(env_path)
        if not candidate.is_absolute():
            candidate = (ROOT_DIR / candidate).resolve()
        if candidate.exists():
            return candidate

    if DEFAULT_CONFIG_PATH.exists():
        return DEFAULT_CONFIG_PATH
    if EXAMPLE_CONFIG_PATH.exists():
        return EXAMPLE_CONFIG_PATH
    raise FileNotFoundError("Neither config.yaml nor config.example.yaml exists in project root.")


def load_config(explicit_path: str | Path | None = None) -> tuple[AppConfig, Path]:
    """Load and validate an AppConfig from YAML."""
    cfg_path = resolve_config_path(explicit_path)
    raw_data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    config = AppConfig.model_validate(raw_data)
    return config, cfg_path


def read_resume_text(candidate: CandidateConfig, base_dir: Path | None = None) -> tuple[str, str]:
    """
    Read strictly the specified candidate's PDF resume, with a non-PII fallback
    for cloud environments where private resume PDFs are intentionally excluded.
    Returns (text, source_label).
    """
    root = base_dir or ROOT_DIR
    pdf_path = Path(candidate.resume_path)
    if not pdf_path.is_absolute():
        pdf_path = (root / pdf_path).resolve()

    if pdf_path.exists() and pdf_path.is_file():
        reader = PdfReader(str(pdf_path))
        chunks = [(page.extract_text() or "").strip() for page in reader.pages]
        full_text = "\n\n".join(c for c in chunks if c).strip()
        if full_text:
            return full_text, f"PDF ({pdf_path.name})"

    if candidate.summary_fallback.strip():
        return candidate.summary_fallback.strip(), "YAML summary_fallback (no local PDF)"

    return (
        f"Candidate {candidate.name} (resume PDF not present locally; rely only on configured target role and level).",
        "minimal fallback",
    )
