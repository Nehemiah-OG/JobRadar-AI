"""Google Sheets integration with strict Column O formula protection."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

import gspread
from google.oauth2.service_account import Credentials

from jobradar.config import AppConfig, ROOT_DIR
from jobradar.models import JobEvaluation, RawJob
from jobradar.sanitizer import normalize_company_title_key, normalize_url

SHEETS_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
]
SHEETS_READONLY_SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]

JOBS_HEADERS = [
    "URL",
    "Date_Detected",
    "Company",
    "Role",
    "Work_Mode",
    "Overall_Score",
    "Candidate_A_Score",
    "Candidate_B_Score",
    "Why_It_Fits",
    "Application_Type",
    "Apply_Target",
    "Special_Rules",
    "Review_A",
    "Review_B",
    "Final_Status",  # Column O — AUTOMATIC FORMULA (NEVER OVERWRITTEN BY ROW WRITES)
    "Notes",
]

CACHE_HEADERS = [
    "Saved_At",
    "URL",
    "Source",
    "Company",
    "Role",
    "Overall_Score",
    "Tags",
    "Full_Description",
]


def extract_sheet_id(sheet_id_or_url: str) -> str:
    raw = (sheet_id_or_url or "").strip()
    if not raw:
        return ""
    match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", raw)
    return match.group(1) if match else raw


def build_sheet_url(sheet_id: str) -> str:
    clean_id = extract_sheet_id(sheet_id)
    return f"https://docs.google.com/spreadsheets/d/{clean_id}/edit" if clean_id else ""


def build_benefit_tags(ev: JobEvaluation, language: str = "en") -> list[str]:
    """Build standardized schedule & benefit tags for Google Sheets (`Notes`) and Discord embeds."""
    tags: list[str] = []
    mode_low = (ev.work_mode or "").strip().lower()
    is_remote_or_hybrid = ev.remote_or_hybrid or mode_low in {"remote", "hybrid"}

    if language == "es":
        if ev.part_time_or_flexible:
            tags.append("[Medio Tiempo / Flexible]")
        if ev.adjustable_full_time:
            tags.append("[Tiempo Completo Ajustable]")
        if is_remote_or_hybrid:
            tags.append("[Remoto / Híbrido]")
        if ev.flexible_or_remote and not (ev.part_time_or_flexible or ev.adjustable_full_time):
            tags.append("[Medio Tiempo / Flexible]")
        if ev.mentions_training:
            tags.append("[Capacitación / Certificaciones]")
        if ev.mentions_compensation:
            tags.append("[Remuneración mencionada]")
    else:
        if ev.part_time_or_flexible:
            tags.append("[Part-Time / Flexible]")
        if ev.adjustable_full_time:
            tags.append("[Adjustable Full-Time]")
        if is_remote_or_hybrid:
            tags.append("[Remote / Hybrid]")
        if ev.flexible_or_remote and not (ev.part_time_or_flexible or ev.adjustable_full_time):
            tags.append("[Part-Time / Flexible]")
        if ev.mentions_training:
            tags.append("[Training / Certifications]")
        if ev.mentions_compensation:
            tags.append("[Paid / Compensation Listed]")
    return tags


def format_notes_with_tags(ev: JobEvaluation, language: str = "en") -> str:
    tags = build_benefit_tags(ev, language=language)
    base = (ev.notes or "").strip()
    if not tags:
        return base
    prefix = " ".join(tags)
    return f"{prefix} | {base}" if base else prefix


def _load_credentials(readonly: bool = False) -> tuple[Credentials, str]:
    scopes = SHEETS_READONLY_SCOPES if readonly else SHEETS_SCOPES
    raw_json = os.getenv("GOOGLE_CREDENTIALS_JSON", "").strip()
    if raw_json:
        info = json.loads(raw_json)
        return Credentials.from_service_account_info(info, scopes=scopes), "env GOOGLE_CREDENTIALS_JSON"

    cred_file = os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials_sheets.json").strip()
    cred_path = Path(cred_file)
    if not cred_path.is_absolute():
        cred_path = (ROOT_DIR / cred_path).resolve()
    if not cred_path.exists():
        raise FileNotFoundError(
            f"Google Sheets credentials not found at {cred_path} and GOOGLE_CREDENTIALS_JSON is not set."
        )
    return Credentials.from_service_account_file(str(cred_path), scopes=scopes), f"file ({cred_path.name})"


def connect_spreadsheet(
    config: AppConfig,
    readonly: bool = False,
) -> tuple[gspread.Spreadsheet, gspread.Worksheet, str, str]:
    """Connect to Google Sheets and ensure the configured jobs tab exists."""
    creds, cred_src = _load_credentials(readonly=readonly)
    gc = gspread.authorize(creds)

    sheet_id = extract_sheet_id(os.getenv("SHEET_ID", "") or os.getenv("SHEET_URL", ""))
    if not sheet_id:
        raise ValueError("Missing SHEET_ID or SHEET_URL in environment variables.")

    spreadsheet = gc.open_by_key(sheet_id)
    sheet_url = build_sheet_url(sheet_id)
    tab_name = config.sheets.jobs_tab

    try:
        ws = spreadsheet.worksheet(tab_name)
    except gspread.WorksheetNotFound:
        if readonly:
            raise
        ws = spreadsheet.add_worksheet(title=tab_name, rows=1000, cols=len(JOBS_HEADERS))
        ws.update(range_name="A1:P1", values=[JOBS_HEADERS])
        approval = config.sheets.approval_status_value
        formula_col = [
            [
                f'=IF(M{r}="","",IF(AND(M{r}="Approved",OR(N{r}="Approved",N{r}="N/A")),"{approval}",IF(OR(M{r}="Rejected",N{r}="Rejected"),"REJECTED","PENDING")))'
            ]
            for r in range(2, 202)
        ]
        ws.update(range_name="O2:O201", values=formula_col, value_input_option="USER_ENTERED")

    return spreadsheet, ws, sheet_url, cred_src


def load_existing_dedup_sets(ws: gspread.Worksheet) -> tuple[set[str], set[str]]:
    """Load existing normalized URLs and (company|role) keys for strict deduplication."""
    rows = ws.get_all_values()
    urls: set[str] = set()
    ct_keys: set[str] = set()
    for row in rows[1:]:
        padded = row + [""] * max(0, 4 - len(row))
        u = normalize_url(padded[0])
        if u:
            urls.add(u)
        ct = normalize_company_title_key(padded[2], padded[3])
        if ct:
            ct_keys.add(ct)
    return urls, ct_keys


def get_next_empty_row(ws: gspread.Worksheet) -> int:
    col_a = ws.col_values(1)
    for idx in range(2, len(col_a) + 1):
        if not col_a[idx - 1].strip():
            return idx
    return max(2, len(col_a) + 1)


def build_protected_row_payload(
    row_idx: int,
    job: RawJob,
    ev: JobEvaluation,
    config: AppConfig,
) -> list[dict[str, object]]:
    """
    Build the `batch_update` payload that writes ONLY columns A:N and P.
    Column O (`Final_Status`) is intentionally omitted so its formula is NEVER overwritten.
    """
    today = datetime.now().strftime("%Y-%m-%d")
    review_b_default = "Pending" if config.profile.mode == "team" else "N/A"
    notes_enriched = format_notes_with_tags(ev, language=config.language)

    values_a_to_n = [
        job.url,
        today,
        ev.company.strip(),
        ev.role.strip(),
        ev.work_mode.strip(),
        int(ev.overall_score),
        int(ev.candidate_a_score),
        int(ev.candidate_b_score),
        ev.why_it_fits.strip(),
        ev.application_type.strip(),
        ev.apply_target.strip() or job.apply_hint or job.url,
        ev.special_rules.strip() or "None",
        "Pending",
        review_b_default,
    ]
    return [
        {"range": f"A{row_idx}:N{row_idx}", "values": [values_a_to_n]},
        {"range": f"P{row_idx}:P{row_idx}", "values": [[notes_enriched]]},
    ]


def insert_job_row(
    ws: gspread.Worksheet,
    row_idx: int,
    job: RawJob,
    ev: JobEvaluation,
    config: AppConfig,
) -> None:
    """Insert a qualifying job row without touching Column O."""
    payload = build_protected_row_payload(row_idx, job, ev, config)
    ws.batch_update(payload, value_input_option="USER_ENTERED")


def backup_description_to_sheet_tab(
    spreadsheet: gspread.Spreadsheet,
    job: RawJob,
    ev: JobEvaluation,
    config: AppConfig,
) -> None:
    """Back up full job description to a dedicated cache tab for cloud runs."""
    tab_name = config.sheets.cache_tab
    try:
        try:
            ws_cache = spreadsheet.worksheet(tab_name)
        except gspread.WorksheetNotFound:
            ws_cache = spreadsheet.add_worksheet(title=tab_name, rows=1000, cols=len(CACHE_HEADERS))
            ws_cache.update(range_name="A1:H1", values=[CACHE_HEADERS])

        existing = {normalize_url(u) for u in ws_cache.col_values(2)[1:] if u.strip()}
        if normalize_url(job.url) in existing:
            return

        tags = " ".join(build_benefit_tags(ev, language=config.language))
        ws_cache.append_row(
            [
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                job.url,
                job.source,
                ev.company.strip(),
                ev.role.strip(),
                int(ev.overall_score),
                tags,
                job.description[:45000],
            ],
            value_input_option="RAW",
        )
    except Exception:
        pass


def read_approved_jobs(config: AppConfig) -> list[dict[str, str]]:
    """Read ONLY rows whose Final_Status (Column O) matches configured approval_status_value."""
    _, ws, _, _ = connect_spreadsheet(config, readonly=True)
    rows = ws.get_all_values()
    if len(rows) <= 1:
        return []

    target_status = config.sheets.approval_status_value.strip().upper()
    approved: list[dict[str, str]] = []
    for idx, row in enumerate(rows[1:], start=2):
        padded = row + [""] * max(0, 16 - len(row))
        status = padded[14].strip().upper()
        if status == target_status:
            approved.append(
                {
                    "row_num": str(idx),
                    "url": padded[0].strip(),
                    "date_detected": padded[1].strip(),
                    "company": padded[2].strip(),
                    "role": padded[3].strip(),
                    "work_mode": padded[4].strip(),
                    "overall_score": padded[5].strip(),
                    "why_it_fits": padded[8].strip(),
                    "application_type": padded[9].strip(),
                    "apply_target": padded[10].strip(),
                    "special_rules": padded[11].strip(),
                    "final_status": padded[14].strip(),
                    "notes": padded[15].strip(),
                }
            )
    return approved


def read_sheet_status_index(config: AppConfig) -> dict[str, str]:
    """Return mapping of normalized URL and (company|role) -> Final_Status + Notes (read-only)."""
    _, ws, _, _ = connect_spreadsheet(config, readonly=True)
    rows = ws.get_all_values()
    index: dict[str, str] = {}
    for row in rows[1:]:
        padded = row + [""] * max(0, 16 - len(row))
        status_blob = f"{padded[14]} {padded[15]}".strip().lower()
        u = normalize_url(padded[0])
        if u:
            index[u] = status_blob
        ct = normalize_company_title_key(padded[2], padded[3])
        if ct:
            index[ct] = status_blob
    return index
