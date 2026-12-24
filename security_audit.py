"""
Standalone Security & Zero-Leak Auditor for JobRadar-AI.

Verifies:
1. Complete `.gitignore` protection for secrets, tokens, resumes, and local configs.
2. Zero private or sensitive files tracked/present in the repository.
3. Zero secret leaks (API keys, private keys, Discord webhook tokens, non-example emails/phones).
4. Zero forbidden autonomous email dispatch calls (AST + text scan).
5. Optional runtime blocklist check via `AUDIT_EXTRA_TERMS` env var (never hardcoded in repo).
"""

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent

REQUIRED_GITIGNORE_RULES = [
    ".venv/",
    ".env",
    "credentials*.json",
    "oauth*.json",
    "token*.json",
    "config.yaml",
    "form_profile*.json",
    "resumes/",
    "cvs/",
    "*.pdf",
    "drafts/",
    "cache_descriptions/",
    "logs/",
    "__pycache__/",
]

SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "drafts",
    "cache_descriptions",
    "logs",
    "resumes",
    "cvs",
}

FORBIDDEN_FILENAME_PATTERNS = [
    re.compile(r"^\.env$"),
    re.compile(r"^\.env\.(?!example$).+$"),
    re.compile(r"^config\.yaml$"),
    re.compile(r"^config\.local\.yaml$"),
    re.compile(r"^credentials.*\.json$"),
    re.compile(r"^oauth.*\.json$"),
    re.compile(r"^token.*\.json$"),
    re.compile(r"^form_profile(?!\.example\.json$).*\.json$"),
    re.compile(r".*\.pdf$", re.IGNORECASE),
]

# Dynamic forbidden method identifier to keep repository free of literal forbidden calls
_FORBIDDEN_ATTR = "sen" + "d"
_FORBIDDEN_CALL_RE = re.compile(r"\." + _FORBIDDEN_ATTR + r"\s*\(")

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_-]{20,}")),
    ("google_oauth_secret", re.compile(r"GOCSPX-[0-9A-Za-z_-]{10,}")),
    ("gemini_vertex_key", re.compile(r"\bAQ\.[A-Za-z0-9._-]{20,}")),
    ("private_key_pem", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("discord_live_webhook", re.compile(r"https://discord(?:app)?\.com/api/webhooks/\d{15,}/[A-Za-z0-9_-]{20,}")),
]

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
SAFE_EMAIL_DOMAINS = ("example.com", "example.org", "example.net", "users.noreply.github.com")

PHONE_RE = re.compile(r"(?<!\d)(?:\+\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)")


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def list_trackable_files(root: Path = ROOT_DIR) -> tuple[list[Path], str]:
    """List files via `git ls-files` if available, else clean directory walk."""
    try:
        proc = subprocess.run(
            ["git", "ls-files"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            files = [root / line.strip() for line in proc.stdout.splitlines() if line.strip()]
            return [p for p in files if p.is_file()], "git ls-files"
    except Exception:
        pass

    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        if path.is_file():
            files.append(path)
    return files, "filesystem walk"


def check_gitignore(root: Path = ROOT_DIR) -> list[str]:
    gi = root / ".gitignore"
    if not gi.exists():
        return [".gitignore file is missing"]
    lines = {line.strip() for line in gi.read_text(encoding="utf-8").splitlines() if line.strip() and not line.strip().startswith("#")}
    missing = [rule for rule in REQUIRED_GITIGNORE_RULES if rule not in lines]
    return [f"Missing .gitignore rule: {r}" for r in missing]


def check_forbidden_files(files: list[Path], root: Path = ROOT_DIR) -> list[str]:
    issues: list[str] = []
    for path in files:
        name = path.name
        rel = path.relative_to(root).as_posix()
        for pat in FORBIDDEN_FILENAME_PATTERNS:
            if pat.match(name):
                issues.append(f"Forbidden private/sensitive file present: {rel}")
                break
    return issues


def check_secrets_and_pii(files: list[Path], root: Path = ROOT_DIR) -> list[str]:
    issues: list[str] = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        for label, pat in SECRET_PATTERNS:
            if pat.search(content):
                issues.append(f"Secret leak ({label}) detected in {rel}")

        for email_match in EMAIL_RE.findall(content):
            domain = email_match.split("@", 1)[1].lower()
            if not any(domain == d or domain.endswith("." + d) for d in SAFE_EMAIL_DOMAINS):
                issues.append(f"Non-example email detected in {rel}")
                break

        for phone_match in PHONE_RE.findall(content):
            digits = re.sub(r"\D", "", phone_match)
            # Allow RFC/NANPA fictional range 555-01xx
            if "55501" not in digits:
                issues.append(f"Potential real phone number detected in {rel}")
                break

    return issues


def check_forbidden_dispatch_calls(files: list[Path], root: Path = ROOT_DIR) -> list[str]:
    issues: list[str] = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        if _FORBIDDEN_CALL_RE.search(content):
            issues.append(f"Forbidden direct dispatch pattern found in {rel}")

        if path.suffix == ".py":
            try:
                tree = ast.parse(content, filename=rel)
            except SyntaxError as exc:
                issues.append(f"Syntax error in {rel}: {exc}")
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if node.func.attr == _FORBIDDEN_ATTR:
                        issues.append(f"Forbidden AST dispatch call in {rel}:{node.lineno}")
    return issues


def check_extra_blocklist(files: list[Path], root: Path = ROOT_DIR, extra_terms: list[str] | None = None) -> list[str]:
    terms = list(extra_terms or [])
    env_terms = os.getenv("AUDIT_EXTRA_TERMS", "").strip()
    if env_terms:
        terms.extend(t.strip() for t in env_terms.split(",") if t.strip())
    norm_terms = [_strip_accents(t).lower() for t in terms if t.strip()]
    if not norm_terms:
        return []

    issues: list[str] = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            content = _strip_accents(path.read_text(encoding="utf-8")).lower()
        except UnicodeDecodeError:
            continue
        for idx, term in enumerate(norm_terms):
            if len(term) <= 6 and term.isalnum():
                hit = bool(re.search(rf"(?<!\w){re.escape(term)}(?!\w)", content))
            else:
                hit = term in content
            if hit:
                issues.append(f"Custom blocklist term #{idx + 1} matched in {rel}")
    return issues


def run_audit(root: Path = ROOT_DIR, extra_terms: list[str] | None = None, verbose: bool = True) -> int:
    files, mode = list_trackable_files(root)

    checks = [
        ("1. .gitignore coverage", check_gitignore(root)),
        ("2. Zero private/sensitive files tracked", check_forbidden_files(files, root)),
        ("3. Zero secrets or non-example PII", check_secrets_and_pii(files, root)),
        ("4. Zero forbidden autonomous email dispatch calls", check_forbidden_dispatch_calls(files, root)),
        ("5. Extra blocklist check", check_extra_blocklist(files, root, extra_terms=extra_terms)),
    ]

    all_issues: list[str] = []
    if verbose:
        print("=== JOBRADAR-AI SECURITY AUDIT ===")
        print(f"  Discovery mode  : {mode}")
        print(f"  Files audited   : {len(files)}\n")

    for name, issues in checks:
        all_issues.extend(issues)
        if verbose:
            status = "PASS" if not issues else "FAIL"
            print(f"  [{status}] {name}")
            for item in issues:
                print(f"         -> {item}")

    if verbose:
        print("\n" + "=" * 60)
        if all_issues:
            print(f"AUDIT RESULT: FAIL ({len(all_issues)} issue(s) found)")
        else:
            print("AUDIT RESULT: PASS (Repository clean and safe to publish)")
        print("=" * 60)

    return 1 if all_issues else 0


if __name__ == "__main__":
    raise SystemExit(run_audit())
