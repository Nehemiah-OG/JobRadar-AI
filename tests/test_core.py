"""Core unit tests for YAML config/presets, Discord alerts, and 7-day follow-up radar."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from jobradar.config import ROOT_DIR, load_config, read_resume_text
from jobradar.discord_notifier import build_job_embed, notify_new_jobs
from jobradar.post_application import business_days_between, is_eligible_for_followup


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
    resume_txt, source_lbl = read_resume_text(cfg.profile.candidates[0])
    assert len(resume_txt) > 30
    assert "fallback" in source_lbl.lower()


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
        "tags": ["[Flexible/Hybrid/Remote]"],
        "why_it_fits": "Matches entry-level criteria.",
    }
    assert notify_new_jobs([sample], webhook_url="") is False

    embed = build_job_embed(sample, sheet_url="https://docs.google.com/spreadsheets/d/123/edit")
    assert "Acme" in embed["title"]
    assert embed["color"] == 0x2ECC71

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
