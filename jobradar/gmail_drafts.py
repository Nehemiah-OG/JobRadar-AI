"""
Strict Draft-Only Gmail API Module (Least Privilege).

SECURITY INVARIANTS:
1. OAuth scope is strictly limited to `https://www.googleapis.com/auth/gmail.compose`.
2. The ONLY Gmail write operation allowed is `service.users().drafts().create(userId="me", body=...)`.
3. Direct autonomous email dispatch is strictly prohibited by design and verified by automated tests.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import datetime
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from jobradar.config import CandidateConfig, ROOT_DIR

# Least-privilege scope: draft composition only
GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.compose"]
OAUTH_CLIENT_FILE = ROOT_DIR / "oauth_gmail.json"
DRAFTS_DIR = ROOT_DIR / "drafts"
REGISTRY_PATH = DRAFTS_DIR / "draft_registry.json"


def normalize_email_paragraphs(body: str) -> str:
    """Preserve real blank lines between greeting, body paragraphs, and sign-off."""
    text = (body or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""
    # Unescape literal '\n' sequences if an LLM returned escaped newlines
    if "\\n" in text and "\n\n" not in text:
        text = text.replace("\\n", "\n")
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return "\n\n".join(paragraphs)


def build_draft_mime_message(
    to_email: str,
    subject: str,
    body_text: str,
    attachment_path: Path | None = None,
) -> dict[str, dict[str, str]]:
    """Build a base64url-encoded MIME payload suitable ONLY for `drafts().create()`."""
    clean_body = normalize_email_paragraphs(body_text)
    msg = MIMEMultipart()
    msg["To"] = to_email.strip()
    msg["Subject"] = subject.strip()
    msg.attach(MIMEText(clean_body, "plain", "utf-8"))

    if attachment_path and attachment_path.exists() and attachment_path.is_file():
        pdf_bytes = attachment_path.read_bytes()
        part = MIMEApplication(pdf_bytes, _subtype="pdf")
        part.add_header("Content-Disposition", "attachment", filename=attachment_path.name)
        msg.attach(part)

    raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
    return {"message": {"raw": raw_b64}}


def make_dedup_key(candidate_id: str, to_email: str, company: str, role: str, kind: str = "initial") -> str:
    canonical = f"{kind}|{candidate_id.strip().lower()}|{to_email.strip().lower()}|{company.strip().lower()}|{role.strip().lower()}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def load_draft_registry(registry_path: Path | None = None) -> dict[str, dict]:
    path = registry_path or REGISTRY_PATH
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_draft_registry(registry: dict[str, dict], registry_path: Path | None = None) -> None:
    path = registry_path or REGISTRY_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(registry, indent=2, ensure_ascii=False), encoding="utf-8")


def authenticate_gmail_drafts(candidate: CandidateConfig, oauth_file: Path | None = None):
    """Authenticate an isolated per-candidate Gmail OAuth token with `gmail.compose` scope."""
    token_path = Path(candidate.gmail_token_path)
    if not token_path.is_absolute():
        token_path = (ROOT_DIR / token_path).resolve()
    client_secret = oauth_file or OAUTH_CLIENT_FILE

    creds: Credentials | None = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), GMAIL_SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not client_secret.exists():
                raise FileNotFoundError(
                    f"Missing Gmail OAuth client file at {client_secret}. "
                    "Download your Desktop App OAuth JSON from Google Cloud Console."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(client_secret), GMAIL_SCOPES)
            creds = flow.run_local_server(port=0)
        token_path.write_text(creds.to_json(), encoding="utf-8")

    return build("gmail", "v1", credentials=creds)


def create_gmail_draft(
    service,
    candidate: CandidateConfig,
    to_email: str,
    subject: str,
    body_text: str,
    company: str,
    role: str,
    job_url: str = "",
    attachment_path: Path | None = None,
    kind: str = "initial",
    registry_path: Path | None = None,
    force: bool = False,
) -> tuple[bool, str]:
    """
    Create a Gmail draft via `service.users().drafts().create(userId="me", body=...)`
    with strict local deduplication. NEVER dispatches emails automatically.
    Returns (created, draft_id_or_reason).
    """
    reg_path = registry_path or REGISTRY_PATH
    registry = load_draft_registry(reg_path)
    key = make_dedup_key(candidate.id, to_email, company, role, kind=kind)

    if not force and key in registry:
        return False, f"duplicate_skipped:{registry[key].get('draft_id', 'existing')}"

    payload = build_draft_mime_message(
        to_email=to_email,
        subject=subject,
        body_text=body_text,
        attachment_path=attachment_path,
    )
    created = service.users().drafts().create(userId="me", body=payload).execute()
    draft_id = str(created.get("id") or "")

    registry[key] = {
        "draft_id": draft_id,
        "kind": kind,
        "candidate_id": candidate.id,
        "to_email": to_email.strip(),
        "company": company.strip(),
        "role": role.strip(),
        "url": job_url.strip(),
        "subject": subject.strip(),
        "created_at": datetime.now().strftime("%Y-%m-%d"),
        "followup_created": False,
    }
    save_draft_registry(registry, reg_path)
    return True, draft_id
