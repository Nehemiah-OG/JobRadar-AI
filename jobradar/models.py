"""Shared Pydantic and dataclass models for JobRadar-AI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field


@dataclass
class RawJob:
    """Normalized job posting returned by any scraper plugin."""

    url: str
    source: str
    title: str
    company: str = ""
    location: str = ""
    work_mode: str = ""
    description: str = ""
    apply_hint: str = ""
    posted_date: str = ""
    posted_days_ago: int | None = None
    salary_hint: str = ""
    tags: list[str] = field(default_factory=list)


@dataclass
class SourceStats:
    """Execution metrics for a single scraper plugin."""

    source: str
    fetched: int = 0
    prefiltered: int = 0
    duplicates: int = 0
    evaluated: int = 0
    qualified: int = 0
    injection_warnings: int = 0
    error: str = ""


class JobEvaluation(BaseModel):
    """Structured AI compatibility evaluation returned by Gemini."""

    company: str = Field(description="Clean official company name")
    role: str = Field(description="Clean job title")
    work_mode: Literal["Remote", "Hybrid", "On-site", "Unspecified"] = Field(
        default="Unspecified",
        description="Normalized work arrangement",
    )
    overall_score: int = Field(ge=0, le=10, description="Overall fit score (0-10)")
    candidate_a_score: int = Field(ge=0, le=10, description="Primary candidate fit score (0-10)")
    candidate_b_score: int = Field(
        ge=0,
        le=10,
        default=0,
        description="Secondary candidate fit score (0-10) when running in team mode; mirrors primary in solo mode",
    )
    why_it_fits: str = Field(description="Concise rationale grounded strictly in candidate profile and job description")
    application_type: Literal["Email", "Web Portal", "LinkedIn", "Other"] = Field(
        default="Web Portal",
        description="How candidates apply",
    )
    apply_target: str = Field(description="Direct application URL or hiring email address")
    special_rules: str = Field(
        default="None",
        description="Specific application rules (e.g. exact email subject, portfolio link, language requirement)",
    )
    part_time_or_flexible: bool = Field(
        default=False,
        description="True ONLY if posting explicitly offers part-time, hourly, student-program, or flexible hours",
    )
    adjustable_full_time: bool = Field(
        default=False,
        description="True ONLY if posting is full-time but offers flexible/adjustable hours (e.g., compatible with academic schedules, student-friendly, or flexible remote/hybrid)",
    )
    remote_or_hybrid: bool = Field(
        default=False,
        description="True ONLY if work mode is Remote or Hybrid",
    )
    flexible_or_remote: bool = Field(
        default=False,
        description="True if posting offers flexible/part-time hours, adjustable full-time, or remote/hybrid flexibility",
    )
    mentions_training: bool = Field(
        default=False,
        description="True ONLY if posting explicitly mentions training, mentorship, academy, or certification support",
    )
    mentions_compensation: bool = Field(
        default=False,
        description="True ONLY if posting mentions salary, stipend, or paid internship/compensation",
    )
    notes: str = Field(default="", description="Concise caveats, missing info, or interview/application hints")
