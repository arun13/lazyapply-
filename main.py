#!/usr/bin/env python3
"""
Job Application Agent
Automates resume analysis, job search, and application submission.

Usage:
  python main.py analyze --resume path/to/resume.pdf
  python main.py search
  python main.py apply --resume path/to/resume.pdf
  python main.py status
"""

import os
import sys
import asyncio
import argparse
from pathlib import Path
from dotenv import load_dotenv

# Windows: force ProactorEventLoop so Playwright can spawn the browser process
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt

load_dotenv()

console = Console()


def check_env():
    # Block startup only if LinkedIn credentials are missing
    required_missing = [k for k in ["LINKEDIN_EMAIL", "LINKEDIN_PASSWORD"] if not os.getenv(k)]
    if required_missing:
        console.print(f"[red]Missing required credentials: {', '.join(required_missing)}[/red]")
        console.print("[yellow]Add them to your .env file[/yellow]")
        return False

    # Warn (but don't block) if AI key is missing
    model = os.getenv("LLM_MODEL", "claude-sonnet-4-6")
    key_map = {
        "claude": "ANTHROPIC_API_KEY",
        "gpt-": "OPENAI_API_KEY",
        "o1": "OPENAI_API_KEY",
        "o3": "OPENAI_API_KEY",
        "o4": "OPENAI_API_KEY",
        "gemini": "GOOGLE_API_KEY",
    }
    for prefix, key in key_map.items():
        if model.startswith(prefix) and not os.getenv(key):
            console.print(f"[yellow]Warning: {key} not set — AI features (resume analysis, tailoring) will not work until added.[/yellow]")
            break

    return True


def cmd_analyze(resume_path: str, target_role: str = None):
    """Analyze resume and suggest improvements."""
    from resume_analyzer import analyze_resume

    if not os.path.exists(resume_path):
        console.print(f"[red]Resume not found: {resume_path}[/red]")
        return

    analyze_resume(resume_path, target_role)


async def cmd_apply(resume_path: str):
    """Full job search and application pipeline."""
    from playwright.async_api import async_playwright
    from job_searcher import linkedin_login, search_linkedin_jobs, get_job_details
    from resume_analyzer import analyze_resume, extract_resume_text
    from resume_tailor import tailor_resume_for_job, save_tailored_resume, generate_cover_letter
    from job_applier import apply_linkedin_easy_apply, handle_external_portal
    from tracker import log_application, show_applications

    if not os.path.exists(resume_path):
        console.print(f"[red]Resume not found: {resume_path}[/red]")
        return

    # Step 1: Analyze resume
    console.print(Panel(
        "[bold]STEP 1: Resume Analysis[/bold]",
        border_style="blue"
    ))
    analyze_first = Confirm.ask("Analyze resume before starting?", default=True)
    if analyze_first:
        analyze_resume(resume_path)

    base_resume_text = extract_resume_text(resume_path)

    # Step 2: Configure search
    console.print(Panel("[bold]STEP 2: Job Search Configuration[/bold]", border_style="blue"))

    raw_titles = os.getenv("JOB_TITLES", "AI Engineer,ML Engineer,Senior Software Engineer")
    job_titles = [t.strip() for t in raw_titles.split(",")]
    location = os.getenv("JOB_LOCATION", "United States")
    max_jobs = int(os.getenv("MAX_JOBS_PER_SESSION", "10"))
    auto_apply = os.getenv("AUTO_APPLY", "false").lower() == "true"
    headless = os.getenv("HEADLESS", "false").lower() == "true"

    console.print(f"  Searching for: [cyan]{', '.join(job_titles)}[/cyan]")
    console.print(f"  Location: [cyan]{location}[/cyan]")
    console.print(f"  Max jobs: [cyan]{max_jobs}[/cyan]")
    console.print(f"  Auto-apply: [cyan]{auto_apply}[/cyan]")

    if not Confirm.ask("\nProceed with these settings?", default=True):
        return

    # Step 3: Browser automation
    async with async_playwright() as pw:
        browser_type = os.getenv("BROWSER", "firefox").lower()
        launcher = getattr(pw, browser_type, pw.firefox)
        
        # Use a persistent user data directory to stay logged in and avoid "new device" emails
        user_data_dir = os.path.join(os.getcwd(), ".user_data")
        
        # Robustness: clear lock file if browser crashed
        lock_file = os.path.join(user_data_dir, "parent.lock")
        if os.path.exists(lock_file):
            try:
                os.remove(lock_file)
            except Exception:
                pass

        context = await launcher.launch_persistent_context(
            user_data_dir=user_data_dir,
            headless=headless,
            viewport={"width": 1280, "height": 800},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        )
        page = context.pages[0] if context.pages else await context.new_page()

        # Login (will skip automatically if session is valid)
        logged_in = await linkedin_login(
            page,
            os.getenv("LINKEDIN_EMAIL"),
            os.getenv("LINKEDIN_PASSWORD"),
        )
        if not logged_in:
            console.print("[red]Could not log in to LinkedIn. Exiting.[/red]")
            await context.close()
            return

        # Search jobs
        console.print(Panel("[bold]STEP 3: Searching Jobs[/bold]", border_style="blue"))
        jobs = await search_linkedin_jobs(
            page,
            job_titles,
            location,
            remote=os.getenv("JOB_REMOTE", "true").lower() == "true",
            max_jobs=max_jobs,
        )

        if not jobs:
            console.print("[red]No jobs found. Try adjusting search terms.[/red]")
            await browser.close()
            return

        # Display found jobs
        console.print(f"\n[bold green]Found {len(jobs)} jobs:[/bold green]")
        for i, job in enumerate(jobs, 1):
            console.print(f"  {i}. [bold]{job['title']}[/bold] at {job['company']} ({job['location']})")

        # Step 4: Apply to jobs
        console.print(Panel("[bold]STEP 4: Applying to Jobs[/bold]", border_style="blue"))

        applied_count = 0
        tailored_dir = str(Path(os.getcwd()) / "resumes" / "tailored")
        Path(tailored_dir).mkdir(parents=True, exist_ok=True)

        for i, job in enumerate(jobs, 1):
            console.print(f"\n[bold]Job {i}/{len(jobs)}: {job['title']} at {job['company']}[/bold]")

            # Get full job details
            details = await get_job_details(page, job["url"])
            job.update(details)

            # Skip if no description
            if not job.get("description"):
                console.print("  [dim]Skipping - could not get job description[/dim]")
                continue

            # Show job summary
            desc_preview = job["description"][:200].replace("\n", " ")
            console.print(f"  [dim]{desc_preview}...[/dim]")

            # Confirm application (unless auto_apply)
            if not auto_apply:
                if not Confirm.ask(f"  Apply to this job?", default=True):
                    console.print("  [dim]Skipped[/dim]")
                    continue

            # Tailor resume for this job
            tailored_text = tailor_resume_for_job(
                base_resume_text,
                job["title"],
                job["company"],
                job["description"],
            )
            tailored_path = save_tailored_resume(
                tailored_text,
                job["company"],
                job["title"],
                tailored_dir,
            )

            # Generate cover letter
            cover_letter = generate_cover_letter(
                base_resume_text,
                job["title"],
                job["company"],
                job["description"],
            )

            # Apply — Easy Apply or external portal
            success, screenshot = False, None
            if job.get("easy_apply"):
                success, screenshot = await apply_linkedin_easy_apply(
                    context, page, job, tailored_path, cover_letter
                )
            elif job.get("external_apply") or job.get("apply_type") == "external":
                success, screenshot = await handle_external_portal(
                    context, page, job, tailored_path, cover_letter
                )
            else:
                console.print("  [yellow]No apply button found — skipping[/yellow]")
            if screenshot:
                console.print(f"  [green]Confirmation screenshot: {screenshot}[/green]")

            if success:
                log_application(
                    company=job["company"],
                    job_title=job["title"],
                    job_url=job["url"],
                    location=job.get("location"),
                    platform=job.get("platform", "linkedin"),
                    resume_path=tailored_path,
                    job_description=job.get("description"),
                )
                applied_count += 1

            # Pause between applications to avoid rate limiting
            await asyncio.sleep(3)

        await context.close()

    # Summary
    console.print(Panel(
        f"[bold green]Session Complete![/bold green]\n"
        f"Applied to {applied_count} out of {len(jobs)} jobs found.",
        border_style="green"
    ))
    show_applications(limit=applied_count + 5)


def cmd_status():
    """Show application tracker."""
    from tracker import show_applications
    show_applications()


def main():
    parser = argparse.ArgumentParser(
        description="Job Application Agent — AI-powered job search and application automation"
    )
    subparsers = parser.add_subparsers(dest="command")

    # chat command (recommended)
    chat_parser = subparsers.add_parser("chat", help="Launch interactive chat agent (recommended)")
    chat_parser.add_argument("--resume", help="Path to resume (can also set during chat)")

    # analyze command
    analyze_parser = subparsers.add_parser("analyze", help="Analyze resume and suggest improvements")
    analyze_parser.add_argument("--resume", required=True, help="Path to resume (PDF, DOCX, or TXT)")
    analyze_parser.add_argument("--role", help="Target role (optional)")

    # apply command
    apply_parser = subparsers.add_parser("apply", help="Search jobs and apply automatically")
    apply_parser.add_argument("--resume", required=True, help="Path to resume (PDF, DOCX, or TXT)")

    # status command
    subparsers.add_parser("status", help="Show application history")

    args = parser.parse_args()

    model = os.getenv("LLM_MODEL", "claude-sonnet-4-6")
    console.print(Panel(
        f"[bold blue]Job Application Agent[/bold blue]\n"
        f"AI Model: [cyan]{model}[/cyan]  |  Browser: Playwright\n"
        f"Screenshots: [cyan]screenshots/[/cyan]",
        border_style="blue"
    ))

    if not check_env():
        return

    if args.command == "chat":
        from chat_agent import chat_loop
        asyncio.run(chat_loop(initial_resume=getattr(args, "resume", None)))

    elif args.command == "analyze":
        cmd_analyze(args.resume, getattr(args, "role", None))

    elif args.command == "apply":
        asyncio.run(cmd_apply(args.resume))

    elif args.command == "status":
        cmd_status()

    else:
        # Default: launch chat mode
        from chat_agent import chat_loop
        asyncio.run(chat_loop())


if __name__ == "__main__":
    main()
