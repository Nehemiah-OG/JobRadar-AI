"""Rich CLI entrypoint for JobRadar-AI."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from jobradar import __app_name__, __version__
from jobradar.application_prep import CACHE_DIR, prepare_approved_applications
from jobradar.config import AppConfig, ROOT_DIR, load_config, read_resume_text
from jobradar.discord_notifier import notify_new_jobs, test_discord_webhook
from jobradar.gemini_client import evaluate_job, init_gemini_client
from jobradar.models import JobEvaluation, RawJob, SourceStats
from jobradar.post_application import run_ats_analysis, run_followup_radar, run_interview_prep
from jobradar.sanitizer import normalize_company_title_key, normalize_url, prefilter_job, slugify
from jobradar.sheets_client import (
    backup_description_to_sheet_tab,
    build_benefit_tags,
    build_sheet_url,
    connect_spreadsheet,
    get_next_empty_row,
    insert_job_row,
    load_existing_dedup_sets,
)
from scrapers import SCRAPER_REGISTRY, get_enabled_scrapers

console = Console()


def _save_local_cache(job: RawJob, ev: JobEvaluation, config: AppConfig) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(job.url.encode("utf-8")).hexdigest()[:8]
    fname = f"{slugify(ev.company, 30)}_{slugify(ev.role, 40)}_{digest}.json"
    out = CACHE_DIR / fname
    payload = {
        "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": job.source,
        "url": job.url,
        "posted_date": job.posted_date,
        "tags": build_benefit_tags(ev, language=config.language),
        "evaluation": ev.model_dump(),
        "full_description": job.description,
    }
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return out


def _render_scan_summary(stats_list: list[SourceStats], qualified: list[tuple[RawJob, JobEvaluation]], config: AppConfig, dry_run: bool) -> None:
    table = Table(title=f"{__app_name__} v{__version__} — Scan Summary ({'DRY-RUN' if dry_run else 'LIVE'})")
    table.add_column("Source", style="cyan")
    table.add_column("Fetched", justify="right")
    table.add_column("Prefiltered", justify="right")
    table.add_column("Duplicates", justify="right")
    table.add_column("Evaluated", justify="right")
    table.add_column(f">={config.min_score}", justify="right", style="bold green")
    table.add_column("Status")

    for st in stats_list:
        status = f"[red]ERR: {st.error[:28]}[/red]" if st.error else "[green]OK[/green]"
        table.add_row(
            st.source,
            str(st.fetched),
            str(st.prefiltered),
            str(st.duplicates),
            str(st.evaluated),
            str(st.qualified),
            status,
        )
    console.print(table)

    if qualified:
        q_table = Table(title=f"Qualifying Opportunities (Score >= {config.min_score})")
        q_table.add_column("Score", justify="center", style="bold green")
        q_table.add_column("Company", style="bold")
        q_table.add_column("Role")
        q_table.add_column("Mode")
        q_table.add_column("Highlights")
        for job, ev in qualified:
            tags = " ".join(build_benefit_tags(ev, language=config.language)) or "-"
            q_table.add_row(f"{ev.overall_score}/10", ev.company, ev.role, ev.work_mode, tags)
        console.print(q_table)
    else:
        console.print(f"[yellow]No new jobs reached min_score >= {config.min_score} in this run.[/yellow]")


def cmd_scan(args: argparse.Namespace) -> int:
    config, cfg_path = load_config(args.config)
    console.print(
        Panel.fit(
            f"[bold cyan]{__app_name__} v{__version__}[/bold cyan]\n"
            f"Config: [white]{cfg_path.name}[/white] | Industry: [green]{config.industry}[/green] | "
            f"Level: [yellow]{config.experience_level}[/yellow] | Min Score: [bold]{config.min_score}[/bold]",
            title="Job Scan",
        )
    )

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        console.print("[bold red][ERROR] Missing GEMINI_API_KEY in .env or environment secrets.[/bold red]")
        return 1

    candidate_resumes: list[tuple[str, str]] = []
    for cand in config.profile.candidates[:2]:
        txt, src = read_resume_text(cand)
        candidate_resumes.append((cand.name, txt))
        console.print(f"  [green]✓[/green] Loaded profile '{cand.id}' ({src}, {len(txt)} chars)")

    spreadsheet = ws = None
    sheet_url = build_sheet_url(os.getenv("SHEET_ID", "") or os.getenv("SHEET_URL", ""))
    existing_urls: set[str] = set()
    existing_ct: set[str] = set()
    next_row = 2

    if not args.no_sheets:
        spreadsheet, ws, sheet_url, cred_src = connect_spreadsheet(config, readonly=args.dry_run)
        existing_urls, existing_ct = load_existing_dedup_sets(ws)
        next_row = get_next_empty_row(ws)
        console.print(
            f"  [green]✓[/green] Google Sheets connected ({cred_src}) | "
            f"Existing URLs: {len(existing_urls)} | Next empty row: {next_row}"
        )

    gemini_client, gemini_model, gemini_mode = init_gemini_client(api_key)
    console.print(f"  [green]✓[/green] Gemini ready via {gemini_mode} ({gemini_model})")

    only_list = [s.strip() for s in args.only_sources.split(",") if s.strip()] if args.only_sources else None
    plugins = get_enabled_scrapers(config, only_sources=only_list)
    if not plugins:
        console.print("[yellow]No scraper plugins enabled for the current filter.[/yellow]")
        return 0

    stats_by_source: dict[str, SourceStats] = {}
    candidates_for_ai: list[tuple[str, RawJob]] = []

    for scraper, default_max in plugins:
        limit = args.max_per_site if args.max_per_site is not None else default_max
        st = SourceStats(source=scraper.display_name)
        stats_by_source[scraper.display_name] = st
        console.print(f"\n[bold]Scanning:[/bold] {scraper.display_name} (limit={limit})")
        try:
            raw_jobs = scraper.fetch_jobs(config, max_items=limit)
            accepted_count = 0
            for job in raw_jobs:
                norm_u = normalize_url(job.url)
                ct = normalize_company_title_key(job.company, job.title)
                if norm_u in existing_urls or (ct and ct in existing_ct):
                    st.duplicates += 1
                    continue
                passes, _ = prefilter_job(job, config)
                if not passes:
                    st.prefiltered += 1
                    continue
                existing_urls.add(norm_u)
                if ct:
                    existing_ct.add(ct)
                candidates_for_ai.append((scraper.display_name, job))
                accepted_count += 1
                if accepted_count >= limit:
                    break
            st.fetched = accepted_count
            console.print(
                f"  -> New: [green]{st.fetched}[/green] | Prefiltered: {st.prefiltered} | Duplicates: {st.duplicates}"
            )
        except Exception as exc:
            st.error = f"{type(exc).__name__}: {exc}"
            console.print(f"  [red][WARN] Source failed ({st.error[:120]}). Continuing...[/red]")

    qualified: list[tuple[RawJob, JobEvaluation]] = []
    console.print(f"\n[bold]Evaluating {len(candidates_for_ai)} candidate job(s) with Gemini...[/bold]")

    for idx, (source_key, job) in enumerate(candidates_for_ai, start=1):
        st = stats_by_source[source_key]
        try:
            ev, inj_flags = evaluate_job(gemini_client, gemini_model, config, candidate_resumes, job)
            st.evaluated += 1
            if inj_flags:
                st.injection_warnings += 1
                console.print(f"  [yellow][SECURITY] Neutralized prompt-injection pattern(s) in '{job.title}': {inj_flags}[/yellow]")

            if ev.overall_score >= config.min_score:
                st.qualified += 1
                qualified.append((job, ev))
                cache_file = _save_local_cache(job, ev, config)
                if args.dry_run or args.no_sheets:
                    console.print(
                        f"  [{idx:02d}] [green]QUALIFIED {ev.overall_score}/10[/green] {ev.company} — {ev.role} "
                        f"(cached: {cache_file.name})"
                    )
                else:
                    assert ws is not None and spreadsheet is not None
                    insert_job_row(ws, next_row, job, ev, config)
                    backup_description_to_sheet_tab(spreadsheet, job, ev, config)
                    console.print(
                        f"  [{idx:02d}] [bold green]INSERTED row {next_row}[/bold green] ({ev.overall_score}/10) "
                        f"{ev.company} — {ev.role} (Column O intact)"
                    )
                    next_row += 1
            else:
                console.print(f"  [{idx:02d}] [dim]Discarded ({ev.overall_score}/10): {ev.company} — {ev.role}[/dim]")
        except Exception as exc:
            console.print(f"  [{idx:02d}] [red][WARN] Evaluation failed for '{job.title}': {exc}[/red]")

    _render_scan_summary(list(stats_by_source.values()), qualified, config, args.dry_run)

    if not args.dry_run and qualified:
        discord_items = [
            {
                "company": ev.company,
                "role": ev.role,
                "work_mode": ev.work_mode,
                "overall_score": ev.overall_score,
                "application_type": ev.application_type,
                "apply_target": ev.apply_target or job.apply_hint or job.url,
                "url": job.url,
                "source": job.source,
                "why_it_fits": ev.why_it_fits,
                "tags": build_benefit_tags(ev, language=config.language),
            }
            for job, ev in qualified
        ]
        if notify_new_jobs(discord_items, sheet_url=sheet_url):
            console.print(f"[green]✓ Discord alert sent for {len(discord_items)} new job(s).[/green]")

    return 0


def cmd_prepare(args: argparse.Namespace) -> int:
    config, _ = load_config(args.config)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        console.print("[bold red][ERROR] Missing GEMINI_API_KEY.[/bold red]")
        return 1

    results = prepare_approved_applications(
        config=config,
        api_key=api_key,
        user_id=args.user,
        create_gmail_drafts=args.gmail,
        portal_web_only=args.portal_web,
        dry_run=args.dry_run,
    )
    if not results:
        console.print(
            f"[yellow]No rows with Final_Status == '{config.sheets.approval_status_value}' found.[/yellow]"
        )
        return 0

    table = Table(title="Prepared Application Packs (Draft-Only / Human-in-the-Loop)")
    table.add_column("Company", style="bold")
    table.add_column("Role")
    table.add_column("Type")
    table.add_column("Status", style="green")
    for row in results:
        table.add_row(row["company"], row["role"], row["application_type"], row["status"])
    console.print(table)
    return 0


def cmd_ats(args: argparse.Namespace) -> int:
    config, _ = load_config(args.config)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        console.print("[bold red][ERROR] Missing GEMINI_API_KEY.[/bold red]")
        return 1
    files = run_ats_analysis(config, api_key=api_key, user_id=args.user)
    if not files:
        console.print("[yellow]No approved jobs found for ATS gap analysis.[/yellow]")
        return 0
    for f in files:
        console.print(f"  [green]✓[/green] Generated ATS report: {f}")
    return 0


def cmd_interview(args: argparse.Namespace) -> int:
    config, _ = load_config(args.config)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        console.print("[bold red][ERROR] Missing GEMINI_API_KEY.[/bold red]")
        return 1
    out = run_interview_prep(config, api_key=api_key, company_query=args.company, user_id=args.user)
    console.print(f"[green]✓ Interview prep guide saved to:[/green] {out}")
    return 0


def cmd_followup(args: argparse.Namespace) -> int:
    config, _ = load_config(args.config)
    api_key = os.getenv("GEMINI_API_KEY", "").strip() or None
    findings = run_followup_radar(config, api_key=api_key, user_id=args.user, dry_run=args.dry_run)
    if not findings:
        console.print("[yellow]No logged email drafts found for this candidate yet.[/yellow]")
        return 0
    table = Table(title="7-Business-Day Follow-Up Radar (Draft-Only)")
    table.add_column("Company", style="bold")
    table.add_column("Role")
    table.add_column("Draft Date")
    table.add_column("Status")
    for item in findings:
        table.add_row(item["company"], item["role"], item["created_at"], item["status"])
    console.print(table)
    return 0


def cmd_test_discord(args: argparse.Namespace) -> int:
    sheet_url = build_sheet_url(os.getenv("SHEET_ID", "") or os.getenv("SHEET_URL", ""))
    return test_discord_webhook(sheet_url=sheet_url)


def cmd_list_plugins(_: argparse.Namespace) -> int:
    table = Table(title="Available Scraper Plugins")
    table.add_column("Plugin ID", style="cyan")
    table.add_column("Display Name", style="bold")
    table.add_column("Description")
    for name, cls in SCRAPER_REGISTRY.items():
        table.add_row(name, cls.display_name, cls.description)
    console.print(table)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jobradar",
        description=f"{__app_name__} v{__version__} — Security-first, multi-industry AI job radar & application assistant.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Scan enabled job plugins, score with Gemini, update Sheets & Discord.")
    p_scan.add_argument("--config", type=str, default=None, help="Path to YAML config or preset.")
    p_scan.add_argument("--dry-run", action="store_true", help="Do not write to Google Sheets or post Discord alerts.")
    p_scan.add_argument("--no-sheets", action="store_true", help="Skip Google Sheets connection (local dry-run mode).")
    p_scan.add_argument("--max-per-site", type=int, default=None, help="Override max new jobs per source.")
    p_scan.add_argument("--only-sources", type=str, default="", help="Comma-separated source filter.")
    p_scan.set_defaults(func=cmd_scan)

    p_prep = sub.add_parser("prepare", help="Prepare draft emails and web-form answer packs for APPROVED jobs.")
    p_prep.add_argument("--config", type=str, default=None)
    p_prep.add_argument("--user", type=str, default=None, help="Candidate ID (defaults to LOCAL_USER env).")
    p_prep.add_argument("--gmail", action="store_true", help="Create real Gmail DRAFTS (never sends automatically).")
    p_prep.add_argument("--portal-web", action="store_true", help="Generate web-form answer sheets only.")
    p_prep.add_argument("--dry-run", action="store_true", help="Preview without creating Gmail drafts.")
    p_prep.set_defaults(func=cmd_prepare)

    p_ats = sub.add_parser("ats", help="Run ATS keyword gap analysis for APPROVED jobs.")
    p_ats.add_argument("--config", type=str, default=None)
    p_ats.add_argument("--user", type=str, default=None)
    p_ats.set_defaults(func=cmd_ats)

    p_int = sub.add_parser("interview", help="Generate tailored technical & behavioral interview prep guide.")
    p_int.add_argument("company", type=str, help="Company name substring from cached job descriptions.")
    p_int.add_argument("--config", type=str, default=None)
    p_int.add_argument("--user", type=str, default=None)
    p_int.set_defaults(func=cmd_interview)

    p_fup = sub.add_parser("followup", help="Check 7-business-day follow-up radar (creates Gmail DRAFTS only).")
    p_fup.add_argument("--config", type=str, default=None)
    p_fup.add_argument("--user", type=str, default=None)
    p_fup.add_argument("--dry-run", action="store_true", help="Preview eligible follow-ups without creating drafts.")
    p_fup.set_defaults(func=cmd_followup)

    p_disc = sub.add_parser("test-discord", help="Verify DISCORD_WEBHOOK_URL with a synthetic test embed.")
    p_disc.add_argument("--config", type=str, default=None)
    p_disc.set_defaults(func=cmd_test_discord)

    p_list = sub.add_parser("list-plugins", help="List all registered scraper plugins.")
    p_list.set_defaults(func=cmd_list_plugins)

    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ROOT_DIR / ".env")
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
