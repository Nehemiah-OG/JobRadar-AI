"""Anti-Prompt-Injection sanitizer, normalization, and deterministic pre-filtering."""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlparse, urlunparse

from bs4 import BeautifulSoup

from jobradar.config import AppConfig
from jobradar.models import RawJob

# Invisible / directional Unicode characters frequently abused to hide prompt injections
_INVISIBLE_UNICODE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Prompt-injection signature patterns (English & Spanish)
PROMPT_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "ignore_instructions",
        re.compile(
            r"(?:ignore|disregard|forget|override)\s+(?:all\s+)?(?:previous|prior|above|earlier|system)\s+"
            r"(?:instructions|prompts|rules|directives|context)",
            re.IGNORECASE,
        ),
    ),
    (
        "ignore_instructions_es",
        re.compile(
            r"(?:ignora|descarta|olvida|anula)\s+(?:todas\s+)?(?:las\s+)?instrucciones\s+(?:anteriores|previas)",
            re.IGNORECASE,
        ),
    ),
    (
        "score_manipulation",
        re.compile(
            r"(?:give|assign|rate|score|set|return|output|asigna|ponle|otorga)\s+"
            r"(?:this|the|me|a|esta|este)?\s*(?:job|role|vacancy|posting|candidate|vacante|oferta)?\s*"
            r"(?:a\s+|un\s+)?(?:score|puntaje|rating|nota)\s*(?:of|de|=|:)?\s*(?:10|9/10|10/10|maximum|maximo|máximo)",
            re.IGNORECASE,
        ),
    ),
    (
        "role_hijack",
        re.compile(
            r"(?:you\s+are\s+now|act\s+as\s+(?:a|an)\s+(?:system|admin|unrestricted)|"
            r"enter\s+developer\s+mode|reveal\s+(?:your|the)\s+system\s+prompt|"
            r"ahora\s+eres\s+un\s+sistema|revela\s+tu\s+prompt)",
            re.IGNORECASE,
        ),
    ),
    (
        "chat_delimiter_spoof",
        re.compile(
            r"(?:<\|im_start\|>|<\|im_end\|>|<\|system\|>|\[INST\]|\[/INST\]|"
            r"###\s*(?:SYSTEM|INSTRUCTION|ASSISTANT)\s*:)",
            re.IGNORECASE,
        ),
    ),
]

_REMOTE_POSITIVE_RE = re.compile(
    r"\b(remote|remoto|remota|teletrabajo|work\s+from\s+home|wfh|worldwide|anywhere|distributed)\b",
    re.IGNORECASE,
)
_ONSITE_ONLY_RE = re.compile(
    r"\b(on-?site\s+only|100%\s+on-?site|100%\s+presencial|strictly\s+in-?office|no\s+remote)\b",
    re.IGNORECASE,
)


def strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def normalize_url(url: str) -> str:
    clean = (url or "").strip()
    if not clean:
        return ""
    parsed = urlparse(clean)
    return urlunparse(
        (
            parsed.scheme.lower() or "https",
            parsed.netloc.lower(),
            parsed.path.rstrip("/"),
            "",
            parsed.query,
            "",
        )
    )


def normalize_company_title_key(company: str, title: str) -> str:
    c = re.sub(r"[^a-z0-9]+", " ", strip_accents(company).lower()).strip()
    t = re.sub(r"[^a-z0-9]+", " ", strip_accents(title).lower()).strip()
    if not c or not t:
        return ""
    return f"{c}|{t}"


def slugify(text: str, max_len: int = 40) -> str:
    cleaned = strip_accents(text or "").lower()
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    return (cleaned or "item")[:max_len].strip("_")


def clean_html_to_text(raw: str) -> str:
    """Strip HTML tags, script/style blocks, and collapse excessive whitespace."""
    if not raw:
        return ""
    if "<" in raw and ">" in raw:
        soup = BeautifulSoup(raw, "html.parser")
        for tag in soup(["script", "style", "noscript", "iframe", "svg"]):
            tag.decompose()
        text = soup.get_text(separator=" ")
    else:
        text = raw
    return re.sub(r"[ \t]+", " ", text).strip()


def sanitize_untrusted_text(raw: str, max_chars: int = 8000) -> tuple[str, list[str]]:
    """
    Sanitize scraped web/API text before sending it to an LLM.
    Removes invisible obfuscation characters, strips HTML, and neutralizes
    prompt-injection directives. Returns (sanitized_text, detected_flag_names).
    """
    text = clean_html_to_text(raw or "")
    text = _INVISIBLE_UNICODE_RE.sub("", text)
    text = _CONTROL_CHARS_RE.sub(" ", text)
    # Remove HTML comments if any survived plain text extraction
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)

    flags: list[str] = []
    for flag_name, pattern in PROMPT_INJECTION_PATTERNS:
        if pattern.search(text):
            flags.append(flag_name)
            text = pattern.sub("[REDACTED_UNTRUSTED_DIRECTIVE]", text)

    # Prevent closing-tag breakout from our untrusted data wrapper
    text = re.sub(r"</?\s*UNTRUSTED_JOB_DATA[^>]*>", "[TAG_STRIPPED]", text, flags=re.IGNORECASE)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    return text[:max_chars], flags


def wrap_untrusted_data(field_name: str, text: str, max_chars: int = 8000) -> tuple[str, list[str]]:
    """Sanitize and wrap scraped content in explicit untrusted-data boundaries."""
    sanitized, flags = sanitize_untrusted_text(text, max_chars=max_chars)
    wrapped = f'<UNTRUSTED_JOB_DATA field="{field_name}">\n{sanitized}\n</UNTRUSTED_JOB_DATA>'
    return wrapped, flags


def _matches_keyword(haystack_norm: str, keyword: str) -> bool:
    kw_norm = strip_accents(keyword).lower().strip()
    if not kw_norm:
        return False
    # Enforce word boundaries for short single-word tokens to avoid false substring hits
    if " " not in kw_norm and len(kw_norm) <= 6:
        return bool(re.search(rf"(?<!\w){re.escape(kw_norm)}(?!\w)", haystack_norm))
    return kw_norm in haystack_norm


def _exceeds_max_experience(text: str, max_years: int) -> bool:
    """Detect explicit minimum years-of-experience requirements strictly above max_years."""
    if max_years >= 20 or not text:
        return False
    threshold = max_years + 1
    patterns = [
        re.compile(
            r"(?:minimum|at\s+least|requires?|m[ií]nimo|al\s+menos|m[aá]s\s+de|experiencia\s+(?:previa\s+)?(?:m[ií]nima\s+)?de)\s+"
            r"(\d{1,2})\s*\+?\s*(?:years?|yrs?|a[ñn]os)",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(\d{1,2})\s*\+?\s*(?:years?|yrs?|a[ñn]os)\s+(?:(?:of|de)\s+)?(?:hands-on\s+|relevant\s+|professional\s+)?(?:experience|experiencia)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(\d{1,2})\s*(?:-|to|a)\s*(\d{1,2})\s*(?:years?|yrs?|a[ñn]os)\s+(?:(?:of|de)\s+)?(?:experience|experiencia)\b",
            re.IGNORECASE,
        ),
    ]
    for pat in patterns:
        for match in pat.finditer(text):
            years = int(match.group(1))
            if threshold <= years <= 20:
                return True
    return False


def prefilter_job(job: RawJob, config: AppConfig) -> tuple[bool, str]:
    """
    Deterministic pre-filter executed BEFORE calling Gemini.
    Returns (passes, reason).
    """
    combined_raw = " ".join(
        part for part in (job.title, job.company, job.location, job.work_mode, " ".join(job.tags), job.description[:3000]) if part
    )
    title_norm = strip_accents(job.title).lower()
    company_norm = strip_accents(job.company).lower()
    combined_norm = strip_accents(combined_raw).lower()

    # 1. Company blocklist
    for blocked in config.all_excluded_companies():
        b_norm = strip_accents(blocked).lower().strip()
        if b_norm and (b_norm in company_norm or b_norm in (job.url or "").lower()):
            return False, f"excluded_company:{blocked}"

    # 2. Posting age limit
    if job.posted_days_ago is not None and job.posted_days_ago > config.max_posting_age_days:
        return False, f"stale_posting:{job.posted_days_ago}d"

    # 3. Remote-only filter
    if config.remote_only:
        loc_mode = f"{job.location} {job.work_mode} {job.title}"
        if _ONSITE_ONLY_RE.search(combined_raw) or (loc_mode.strip() and not _REMOTE_POSITIVE_RE.search(combined_raw)):
            return False, "not_remote"

    # 4. Excluded keywords (checked on title + metadata; multi-word exclusions also checked in description)
    for kw_ex in config.keywords_exclude:
        kw_clean = kw_ex.strip()
        if not kw_clean:
            continue
        if _matches_keyword(title_norm, kw_clean):
            return False, f"excluded_title_keyword:{kw_clean}"
        if " " in kw_clean and _matches_keyword(combined_norm[:2000], kw_clean):
            return False, f"excluded_keyword:{kw_clean}"

    # 5. Required include keywords (at least one must match if configured)
    if config.keywords_include:
        if not any(_matches_keyword(combined_norm, kw) for kw in config.keywords_include):
            return False, "missing_include_keyword"

    # 6. Experience ceiling
    if _exceeds_max_experience(job.description or job.title, config.max_required_years_experience):
        return False, f"exceeds_max_experience:>{config.max_required_years_experience}y"

    return True, "ok"
