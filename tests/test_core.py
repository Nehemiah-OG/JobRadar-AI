"""Core unit tests for YAML config/presets, schedule tags, budget guard, Discord alerts, and 7-day follow-up radar."""

from __future__ import annotations

from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from jobradar.actions_budget import calculate_monthly_usage, evaluate_budget
from jobradar.application_prep import should_include_schedule_coordination_note
from jobradar.config import ROOT_DIR, load_config, read_resume_text
from jobradar.discord_notifier import build_job_embed, notify_new_jobs
from jobradar.gemini_client import build_scoring_prompt
from jobradar.models import JobEvaluation, RawJob
from jobradar.post_application import business_days_between, is_eligible_for_followup
from jobradar.sheets_client import build_benefit_tags, format_notes_with_tags


@pytest.mark.parametrize(
    "relative_path",
    [
        "config.example.yaml",
        "presets/cybersecurity_intern.yaml",
        "presets/software_remote.yaml",
        "presets/general_entry_level.yaml",
    ],
)
def test_all_yaml_configs_and_presets_are_valid(relative_path: str) -> None:
    cfg, loaded_path = load_config(ROOT_DIR / relative_path)
    assert loaded_path.exists()
    assert 1 <= cfg.min_score <= 10
    assert cfg.industry
    assert cfg.profile.candidates
    assert isinstance(cfg.priorities.allow_flexible_full_time, bool)
    assert isinstance(cfg.priorities.academic_schedule_friendly, bool)
    assert isinstance(cfg.priorities.offer_schedule_coordination_note, bool)
    resume_txt, source_lbl = read_resume_text(cfg.profile.candidates[0])
    assert len(resume_txt) > 30
    assert "fallback" in source_lbl.lower()


def test_five_schedule_and_benefit_tags_and_coordination_note() -> None:
    cfg_student, _ = load_config(ROOT_DIR / "presets" / "cybersecurity_intern.yaml")
    cfg_mid, _ = load_config(ROOT_DIR / "presets" / "software_remote.yaml")

    ev_part_time = JobEvaluation(
        company="CyberShield",
        role="Cybersecurity Intern",
        work_mode="Hybrid",
        overall_score=9,
        candidate_a_score=9,
        candidate_b_score=9,
        why_it_fits="Paid part-time internship with mentorship.",
        application_type="Web Portal",
        apply_target="https://example.com/intern",
        part_time_or_flexible=True,
        adjustable_full_time=False,
        remote_or_hybrid=True,
        flexible_or_remote=True,
        mentions_training=True,
        mentions_compensation=True,
        notes="Flexible hours for students.",
    )
    tags_pt = build_benefit_tags(ev_part_time, language="en")
    assert "[Part-Time / Flexible]" in tags_pt
    assert "[Remote / Hybrid]" in tags_pt
    assert "[Training / Certifications]" in tags_pt
    assert "[Paid / Compensation Listed]" in tags_pt

    ev_adj_ft = JobEvaluation(
        company="GlobalSec",
        role="Junior SOC Analyst",
        work_mode="Hybrid",
        overall_score=8,
        candidate_a_score=8,
        candidate_b_score=8,
        why_it_fits="Adjustable full-time schedule welcoming university students.",
        application_type="Email",
        apply_target="careers@example.com",
        part_time_or_flexible=False,
        adjustable_full_time=True,
        remote_or_hybrid=True,
        flexible_or_remote=True,
        mentions_training=True,
        mentions_compensation=True,
        notes="Flexible full-time hours coordinated around classes.",
    )
    notes_ft = format_notes_with_tags(ev_adj_ft, language="en")
    assert "[Adjustable Full-Time]" in notes_ft
    assert "[Remote / Hybrid]" in notes_ft
    assert "[Training / Certifications]" in notes_ft
    assert "[Paid / Compensation Listed]" in notes_ft

    # Scoring prompt reflects academic-schedule-friendly adjustable full-time rubric
    sample_job = RawJob(
        url="https://example.com/soc",
        source="Mock",
        title="Junior SOC Analyst",
        company="GlobalSec",
        description="Full-time role with flexible hours for students.",
    )
    prompt_student, _ = build_scoring_prompt(cfg_student, [("Jordan Patel", "SIEM, Linux")], sample_job)
    assert "ADJUSTABLE FULL-TIME" in prompt_student
    assert "Strictly rigid on-site full-time" in prompt_student

    # Schedule coordination note honors YAML toggle
    job_dict = {"role": "Junior SOC Analyst", "notes": "[Adjustable Full-Time] Flexible schedule"}
    assert should_include_schedule_coordination_note(cfg_student, job_dict) is True
    assert should_include_schedule_coordination_note(cfg_mid, job_dict) is False


def test_actions_budget_guard_and_workflow_config() -> None:
    month_start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    mock_runs = [
        # 61 seconds -> ceil(61/60) = 2 min
        {
            "id": 201,
            "status": "completed",
            "run_started_at": "2026-12-10T12:00:00Z",
            "updated_at": "2026-12-10T12:01:01Z",
        },
        # 305 seconds (5m05s) -> ceil(305/60) = 6 min
        {
            "id": 202,
            "status": "completed",
            "run_started_at": "2026-12-10T13:00:00Z",
            "updated_at": "2026-12-10T13:05:05Z",
        },
        # Previous month -> excluded
        {
            "id": 200,
            "status": "completed",
            "run_started_at": "2026-11-30T23:50:00Z",
            "updated_at": "2026-11-30T23:59:00Z",
        },
        # Active current run -> excluded
        {
            "id": 999,
            "status": "completed",
            "run_started_at": "2026-12-24T12:00:00Z",
            "updated_at": "2026-12-24T12:05:00Z",
        },
    ]
    used, counted = calculate_monthly_usage(mock_runs, month_start, current_run_id=999)
    assert used == 8
    assert counted == 2

    # Private fork default cap (1920)
    ok_under, _ = evaluate_budget(1919, 1920, "schedule")
    assert ok_under is True

    ok_cap, msg_cap = evaluate_budget(1920, 1920, "schedule")
    assert ok_cap is False
    assert "AUTO-BUDGET PAUSE" in msg_cap

    # Manual workflow_dispatch always permitted even above cap
    ok_manual, _ = evaluate_budget(2050, 1920, "workflow_dispatch")
    assert ok_manual is True

    # Unlimited mode (0) for public repos
    ok_unlimited, msg_unlim = evaluate_budget(5000, 0, "schedule")
    assert ok_unlimited is True
    assert "unlimited" in msg_unlim.lower()

    # Verify daily_radar.yml enforces timeout-minutes: 8, actions: read, and budget step
    wf_text = (ROOT_DIR / ".github" / "workflows" / "daily_radar.yml").read_text(encoding="utf-8")
    assert "timeout-minutes: 8" in wf_text
    assert "actions: read" in wf_text
    assert "jobradar.actions_budget" in wf_text
    assert "MAX_MONTHLY_ACTIONS_MINUTES" in wf_text


def test_discord_notifier_silent_skip_and_valid_embed() -> None:
    sample = {
        "company": "Acme",
        "role": "Junior Analyst",
        "work_mode": "Remote",
        "overall_score": 9,
        "application_type": "Web Portal",
        "apply_target": "https://example.com/apply",
        "url": "https://example.com/apply",
        "source": "RemoteOK",
        "tags": ["[Adjustable Full-Time]", "[Remote / Hybrid]", "[Paid / Compensation Listed]"],
        "why_it_fits": "Matches entry-level criteria.",
    }
    assert notify_new_jobs([sample], webhook_url="") is False

    embed = build_job_embed(sample, sheet_url="https://docs.google.com/spreadsheets/d/123/edit")
    assert "Acme" in embed["title"]
    assert embed["color"] == 0x2ECC71
    field_blob = " ".join(f["value"] for f in embed["fields"])
    assert "[Adjustable Full-Time]" in field_blob
    assert "[Remote / Hybrid]" in field_blob
    assert "[Paid / Compensation Listed]" in field_blob

    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    with patch("jobradar.discord_notifier.requests.post", return_value=mock_resp) as mocked_post:
        sent = notify_new_jobs([sample], webhook_url="https://example.com/mock-webhook")
    assert sent is True
    mocked_post.assert_called_once()


def test_followup_business_days_and_exclusions() -> None:
    # Mon Dec 7 to Wed Dec 16 = 7 business days
    assert business_days_between(date(2026, 12, 7), date(2026, 12, 16)) == 7

    eligible_entry = {"created_at": "2026-12-01", "kind": "initial", "followup_created": False}
    ok, reason = is_eligible_for_followup(eligible_entry, sheet_status_blob="approved", today=date(2026, 12, 15))
    assert ok is True and "eligible" in reason

    # Too recent
    ok_recent, _ = is_eligible_for_followup(
        {"created_at": "2026-12-11", "kind": "initial", "followup_created": False},
        sheet_status_blob="approved",
        today=date(2026, 12, 15),
    )
    assert ok_recent is False

    # Already in interview
    ok_interview, _ = is_eligible_for_followup(
        eligible_entry,
        sheet_status_blob="interview scheduled",
        today=date(2026, 12, 15),
    )
    assert ok_interview is False

    # Rejected
    ok_rejected, _ = is_eligible_for_followup(
        eligible_entry,
        sheet_status_blob="rejected",
        today=date(2026, 12, 15),
    )
    assert ok_rejected is False
