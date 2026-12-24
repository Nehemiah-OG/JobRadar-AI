# JobRadar-AI

[![CI](https://github.com/Nehemiah-OG/JobRadar-AI/actions/workflows/ci.yml/badge.svg)](https://github.com/Nehemiah-OG/JobRadar-AI/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Security: First](https://img.shields.io/badge/Security-Draft--Only%20%7C%20Anti--Injection-brightgreen.svg)](SECURITY.md)

**Security-first, AI-powered job radar and application assistant for any industry and country.**  
Automate 24/7 job discovery via GitHub Actions, score roles with Google Gemini against your YAML profile, receive real-time Discord alerts, and accelerate applications with **draft-only Gmail integration**, ATS gap analysis, interview prep, and 7-day follow-ups — while keeping **100% human control** before anything is ever submitted.

---

## Why JobRadar-AI?

Most job automation scripts either spam recruiters autonomously (hurting your reputation) or hardcode a single niche/country. **JobRadar-AI** separates all domain logic into a clean YAML configuration and enforces strict security guardrails verified in CI on every commit:

| Capability | Description |
| :--- | :--- |
| **100% YAML-Driven Engine** | Configure industry, roles, experience level (`intern`/`entry`/`mid`/`senior`), country/remote preference, keyword rules, priorities, `en`/`es` output, and `solo` or `team` mode without touching Python code. |
| **3 Ready-to-Use Presets** | Start in 60 seconds with `presets/cybersecurity_intern.yaml`, `presets/software_remote.yaml`, or `presets/general_entry_level.yaml`. |
| **Modular Plugin Scrapers** | Built-in unauthenticated plugins for LinkedIn Guest Search, RemoteOK, Arbeitnow, and generic RSS/Atom/JSON feeds (Remotive, WeWorkRemotely, custom boards). |
| **Prompt-Injection Defense** | Every scraped title and description passes through an HTML/Unicode sanitizer, directive neutralizer, and `<UNTRUSTED_JOB_DATA>` boundary wrapper before hitting Gemini. |
| **Google Sheets + Formula Safety** | Writes only columns `A:N` and `P` via `batch_update`, preserving your automatic approval formula in Column `O` (`Final_Status`), plus backs up descriptions to a separate `Descriptions_Cache` tab. |
| **Discord Rich Alerts** | Sends clean embeds with scores, benefit tags (`[Flexible/Hybrid/Remote]`, `[Training/Certifications]`, `[Salary/Paid Mentioned]`), and direct Sheet links. |
| **Draft-Only Gmail API** | Least-privilege `gmail.compose` scope; uses **only** `drafts().create()` with real paragraph breaks (`\n\n`) and local deduplication. Autonomous email dispatch is prohibited and blocked by AST tests. |
| **Human-in-the-Loop Form Packs** | Generates tailored portal answers (`form_answers_<user>.md`) and validates `ASK_MANUAL` placeholders for sensitive PII fields. |
| **Post-Application Intelligence** | Built-in `--ats` keyword gap reports, `--interview "<Company>"` prep guides, and 7-business-day `--followup` draft radar. |
| **Free 24/7 Cloud Execution** | Ready-to-run GitHub Actions workflow runs twice daily while your computer is off. |

---

## Architecture

```mermaid
flowchart LR
    YAML["config.yaml / presets/*.yaml"] --> CLI["JobRadar-AI CLI (Rich)"]
    CLI --> PLUGINS["Scraper Plugins (scrapers/)"]
    PLUGINS --> PRE["Deterministic Pre-Filter + Dedup"]
    PRE --> SAN["Anti-Prompt-Injection Sanitizer"]
    SAN --> GEMINI["Gemini Structured Scoring (0-10)"]
    GEMINI -->|"Score >= min_score"| SHEETS["Google Sheets (A:N & P; Col O Protected)"]
    GEMINI -->|"Score >= min_score"| CACHE["Descriptions Cache (Local + Sheet Tab)"]
    GEMINI -->|"Score >= min_score"| DISCORD["Discord Webhook Embeds"]
    SHEETS -->|"Human marks APPROVED"| PREP["Application Prep (Draft-Only)"]
    CACHE --> PREP
    PREP --> GMAIL["Gmail Drafts Only (gmail.compose)"]
    PREP --> FORMS["Web Form Packs + ASK_MANUAL Guard"]
    PREP --> POST["ATS Gap / Interview Prep / 7d Follow-Up Drafts"]
```

---

## 5-Minute Quickstart (Local)

### 1. Clone & Install
```bash
git clone https://github.com/Nehemiah-OG/JobRadar-AI.git
cd JobRadar-AI
python -m venv .venv

# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Configure Credentials & Target Profile
```bash
cp .env.example .env
# Pick any preset or copy config.example.yaml
cp presets/software_remote.yaml config.yaml
```
Fill in `.env`:
- `GEMINI_API_KEY` — Get a free key in [Google AI Studio](https://aistudio.google.com/) (Vertex AI Express Mode fallback is also supported automatically).
- `SHEET_ID` or `SHEET_URL` — Create a Google Sheet and share it as **Editor** with your Service Account email (`credentials_sheets.json`).
- `DISCORD_WEBHOOK_URL` — Optional; leave blank to skip Discord alerts silently.

### 3. Run Your First Dry-Run Scan
```bash
# Test without touching Google Sheets or Discord
python main.py scan --config config.yaml --dry-run --no-sheets

# Verify Discord webhook connectivity
python main.py test-discord

# Run live scan (writes qualifying roles to Sheets + sends Discord alerts)
python main.py scan --config config.yaml
```

---

## Run 24/7 for Free in the Cloud (GitHub Actions)

JobRadar-AI ships with `.github/workflows/daily_radar.yml` configured to run twice daily (`08:00` and `16:00` UTC-4 / `12:00` and `20:00` UTC) plus on-demand via `workflow_dispatch`.

1. Fork or clone this repository into your own **private** repo (recommended if committing a customized `config.yaml`).
2. Add your secrets in **Settings -> Secrets and variables -> Actions**:
   - `GEMINI_API_KEY`
   - `SHEET_ID`
   - `GOOGLE_CREDENTIALS_JSON` (raw contents of your Service Account JSON)
   - `DISCORD_WEBHOOK_URL` (optional)
   - `EXCLUDED_COMPANIES` (optional comma-separated list)
3. Open the **Actions** tab -> **Daily Job Radar** -> **Run workflow**:
   - Set `test_discord=true` first to verify Discord alerts.
   - Then run with `test_discord=false`, `dry_run=false`, and choose your `config_path` (e.g., `presets/cybersecurity_intern.yaml`).

---

## Multi-Industry `config.yaml` Examples

Adapt JobRadar-AI to **any field** by editing a few YAML keys:

### Cybersecurity Intern
```yaml
language: en
min_score: 6
industry: Cybersecurity & Information Security
experience_level: intern
max_required_years_experience: 1
location: Canada
remote_only: false
target_roles: [Cybersecurity Intern, Junior SOC Analyst, GRC Intern]
keywords_include: [cybersecurity, soc, siem, grc, iam, appsec, firewall]
keywords_exclude: [senior, director, physical security, cctv, unpaid]
```

### Remote Software Engineer
```yaml
language: en
min_score: 7
industry: Software Engineering
experience_level: mid
max_required_years_experience: 4
location: Worldwide
remote_only: true
target_roles: [Python Backend Engineer, Full Stack Engineer]
keywords_include: [python, typescript, backend, api, distributed systems]
priorities:
  remote_friendly: true
  salary_transparency: true
  min_salary_usd: 80000
```

### Finance / Marketing / Data (Spanish or English)
```yaml
language: es
min_score: 6
industry: Finance & Business Analytics
experience_level: entry
max_required_years_experience: 2
location: Spain
remote_only: false
target_roles: [Junior Financial Analyst, Entry-Level Data Analyst, Marketing Coordinator]
keywords_include: [analyst, excel, sql, finance, marketing, graduate, junior]
keywords_exclude: [senior, vp, manager, commission only]
```

---

## CLI Command Reference

| Command | Purpose |
| :--- | :--- |
| `python main.py list-plugins` | List all installed scraper plugins |
| `python main.py scan --dry-run --no-sheets` | Test scraping, pre-filtering, and Gemini scoring locally |
| `python main.py scan --config presets/software_remote.yaml` | Full scan -> Google Sheets (`A:N`, `P`) + Discord alerts |
| `python main.py test-discord` | Test your Discord webhook with a synthetic embed |
| `python main.py prepare --gmail` | Create local packs + **Gmail DRAFTS** for `APPROVED` rows |
| `python main.py prepare --portal-web` | Generate tailored web-portal answer sheets (`form_answers_<user>.md`) |
| `python main.py ats` | Generate ATS keyword gap analysis for `APPROVED` rows |
| `python main.py interview "Acme"` | Build an 8-technical / 5-behavioral / 3-recruiter-question prep guide |
| `python main.py followup --dry-run` | Check which applications are ready for a 7-business-day follow-up draft |
| `python security_audit.py` | Run the full pre-commit security & secret-leak audit |

---

## Security Architecture

Security is not an afterthought in JobRadar-AI — it is enforced in code and verified by CI:

1. **Zero Autonomous Dispatch:** Gmail integration uses only the `https://www.googleapis.com/auth/gmail.compose` scope and invokes only `drafts().create()`. Both `security_audit.py` and `tests/test_security.py` parse the Python AST across the entire repository to fail immediately if any autonomous message-dispatch call is introduced.
2. **Prompt-Injection Neutralization:** Scraped job pages are treated as untrusted input, stripped of invisible Unicode and hidden tags, scanned for instruction-override phrases, and isolated inside `<UNTRUSTED_JOB_DATA>` XML boundaries.
3. **Human-in-the-Loop Web Forms:** Follow [FORM_ASSISTANT_GUIDE.md](FORM_ASSISTANT_GUIDE.md) — sensitive attributes (`government_id`, `street_address`, `date_of_birth`) default to `"ASK_MANUAL"`, and automation must pause before any login, CAPTCHA, 2FA prompt, or final Submit button.
4. **Strict Per-Candidate Profile Isolation:** In `team` mode, each candidate uses an isolated resume, OAuth token, and form profile so credentials and skills are never mixed.

Read the full threat model in [SECURITY.md](SECURITY.md).

---

## Contributing

Want to add a scraper plugin for a regional or niche job board? See [CONTRIBUTING.md](CONTRIBUTING.md) for the 15-line `BaseScraper` plugin template and security checklist.

## License

Released under the [MIT License](LICENSE).
