"""
Conversational Job Application Agent.
Understands natural language, runs browser automation, captures screenshots.

Usage:
  python chat_agent.py
  python chat_agent.py --resume resumes/original/resume.pdf
"""

import os
import re
import json
import asyncio
import argparse
from datetime import datetime
from pathlib import Path
from dataclasses import dataclass, field
from typing import List, Dict, Optional

from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel
from rich.markdown import Markdown
from rich.prompt import Prompt
from rich.table import Table

import llm_client

load_dotenv()
console = Console()

SCREENSHOTS_DIR = Path("screenshots")
SCREENSHOTS_DIR.mkdir(exist_ok=True)

# ── Agent system prompt ───────────────────────────────────────────────────────

SYSTEM = """You are a friendly, efficient job application assistant.
You help users: analyze resumes, search LinkedIn for jobs, match jobs to a resume, and apply.

After understanding the user's intent, respond with:
1. A conversational reply (markdown supported)
2. Followed by an action block (required every turn):

```action
{"action": "<name>", "params": {<params>}}
```

ACTIONS:
  set_resume     params: {"path": "path/to/resume.pdf"}
  analyze        params: {}   (full resume analysis — requires resume set)
  search         params: {"titles": ["Title1","Title2"], "location": "City, State"}
  show_jobs      params: {}   (list jobs found so far)
  match_jobs     params: {}   (rank found jobs by resume fit — requires resume + jobs in memory)
  apply          params: {"indices": [1,2,3]}  (1-based, from last search/match)
  apply_all      params: {}   (apply to all found jobs)
  status         params: {}   (show application tracker)
  help           params: {}
  none           params: {}   (no action — just chat)

RULES:
- If user mentions a file path, call set_resume.
- If user says "search for X jobs", call search with sensible titles/location.
- If user says "which jobs match", "best match", or "check my profile", call match_jobs.
- If user says "apply to 1 and 3" or "apply to all", call apply or apply_all.
- CHAINING: If the user's overall goal requires multiple steps, chain them:
    * User gives resume path while wanting match → set_resume first, then immediately call match_jobs next turn.
    * User asks to match but no resume set → ask for resume path.
    * User asks to match but no jobs found → call search first, then match_jobs.
- Keep replies concise. Summarize results rather than dumping raw data.
- Always include the ```action block — never omit it.
"""


# ── State ─────────────────────────────────────────────────────────────────────

@dataclass
class AgentState:
    resume_path: Optional[str] = None
    found_jobs: List[Dict] = field(default_factory=list)
    history: List[Dict] = field(default_factory=list)
    browser: object = None
    context: object = None
    page: object = None
    playwright: object = None
    logged_in: bool = False


# ── LLM dialogue ──────────────────────────────────────────────────────────────

def ask_llm(state: AgentState, user_message: str) -> str:
    state.history.append({"role": "user", "content": user_message})

    # Build a context summary to inject
    context_lines = []
    if state.resume_path:
        context_lines.append(f"Resume set: {state.resume_path}")
    if state.found_jobs:
        context_lines.append(f"Jobs in memory: {len(state.found_jobs)}")
        for i, j in enumerate(state.found_jobs[:5], 1):
            context_lines.append(f"  {i}. {j['title']} at {j['company']} ({j.get('apply_type','?')})")

    context_block = ("\n\nCurrent state:\n" + "\n".join(context_lines)) if context_lines else ""

    full_prompt = "\n".join(
        f"{'User' if m['role']=='user' else 'Assistant'}: {m['content']}"
        for m in state.history[-10:]  # last 10 turns
    ) + context_block

    response = llm_client.complete(full_prompt, system=SYSTEM, max_tokens=1000)
    state.history.append({"role": "assistant", "content": response})
    return response


def parse_response(raw: str):
    """Split LLM response into (natural_text, action_dict)."""
    action = {"action": "none", "params": {}}
    match = re.search(r"```action\s*(\{.*?\})\s*```", raw, re.DOTALL)
    if match:
        try:
            action = json.loads(match.group(1))
        except json.JSONDecodeError:
            pass
    natural = re.sub(r"```action.*?```", "", raw, flags=re.DOTALL).strip()
    return natural, action


# ── Browser helpers ───────────────────────────────────────────────────────────

async def ensure_browser(state: AgentState):
    if state.browser:
        return
    from playwright.async_api import async_playwright
    state.playwright = await async_playwright().start()
    headless = os.getenv("HEADLESS", "false").lower() == "true"
    browser_type = os.getenv("BROWSER", "chromium").lower()
    launcher = getattr(state.playwright, browser_type, state.playwright.chromium)
    state.browser = await launcher.launch(headless=headless)
    state.context = await state.browser.new_context(
        viewport={"width": 1280, "height": 800},  # fixed viewport for vision agent coordinates
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
    )
    state.page = await state.context.new_page()


async def ensure_logged_in(state: AgentState):
    if state.logged_in:
        return True
    await ensure_browser(state)
    from job_searcher import linkedin_login
    ok = await linkedin_login(
        state.page,
        os.getenv("LINKEDIN_EMAIL"),
        os.getenv("LINKEDIN_PASSWORD"),
    )
    state.logged_in = ok
    return ok


async def close_browser(state: AgentState):
    if state.browser:
        await state.browser.close()
        state.browser = None
        state.context = None
        state.page = None
        state.logged_in = False
    if state.playwright:
        await state.playwright.stop()
        state.playwright = None


# ── Screenshot capture ────────────────────────────────────────────────────────

async def capture_screenshot(page, company: str, job_title: str) -> str:
    safe = lambda s: "".join(c for c in s if c.isalnum() or c in " _-").strip().replace(" ", "_")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"{ts}_{safe(company)}_{safe(job_title)}.png"
    path = SCREENSHOTS_DIR / filename
    await page.screenshot(path=str(path), full_page=True)
    console.print(f"  [green]Screenshot saved: {path}[/green]")
    return str(path)


# ── Action handlers ───────────────────────────────────────────────────────────

def action_set_resume(state: AgentState, params: dict) -> str:
    path = params.get("path", "")
    if not path:
        return "Please provide a resume path."
    if not os.path.exists(path):
        return f"File not found: `{path}`"
    state.resume_path = path
    return f"Resume set to `{path}`"


def action_analyze(state: AgentState, params: dict) -> str:
    if not state.resume_path:
        return "Please set a resume first. Example: *analyze my resume at resumes/original/resume.pdf*"
    from resume_analyzer import analyze_resume
    result = analyze_resume(state.resume_path)
    return result["analysis"]


async def action_search(state: AgentState, params: dict) -> str:
    titles_raw = params.get("titles", [])
    if not titles_raw:
        raw = os.getenv("JOB_TITLES", "AI Engineer,ML Engineer,Senior Software Engineer")
        titles_raw = [t.strip() for t in raw.split(",")]

    location = params.get("location", os.getenv("JOB_LOCATION", "United States"))
    max_jobs = int(os.getenv("MAX_JOBS_PER_SESSION", "10"))

    if not await ensure_logged_in(state):
        return "LinkedIn login failed. Check credentials in .env"

    from job_searcher import search_linkedin_jobs
    jobs = await search_linkedin_jobs(
        state.page, titles_raw, location,
        remote=os.getenv("JOB_REMOTE", "true").lower() == "true",
        max_jobs=max_jobs,
    )
    state.found_jobs = jobs

    if not jobs:
        return "No jobs found. Try different titles or location."

    lines = [f"Found **{len(jobs)} jobs**:\n"]
    for i, j in enumerate(jobs, 1):
        apply_tag = "⚡ Easy Apply" if j.get("easy_apply") else "🔗 External"
        lines.append(f"{i}. **{j['title']}** at {j['company']} — {j.get('location','')} {apply_tag}")
    return "\n".join(lines)


def action_show_jobs(state: AgentState, params: dict) -> str:
    if not state.found_jobs:
        return "No jobs in memory yet. Try searching first."
    lines = [f"**{len(state.found_jobs)} jobs found:**\n"]
    for i, j in enumerate(state.found_jobs, 1):
        apply_tag = "⚡ Easy Apply" if j.get("easy_apply") else "🔗 External"
        lines.append(f"{i}. **{j['title']}** at {j['company']} — {j.get('location','')} {apply_tag}")
    return "\n".join(lines)


async def action_apply(state: AgentState, params: dict, indices: List[int] = None) -> str:
    if not state.found_jobs:
        return "No jobs found yet. Search first."
    if not state.resume_path:
        return "Please set your resume first."
    if not await ensure_logged_in(state):
        return "LinkedIn login failed."

    from job_searcher import get_job_details
    from resume_tailor import tailor_resume_for_job, save_tailored_resume, generate_cover_letter
    from resume_analyzer import extract_resume_text
    from job_applier import apply_linkedin_easy_apply, handle_external_portal
    from tracker import log_application

    if indices is None:
        raw_indices = params.get("indices", list(range(1, len(state.found_jobs) + 1)))
    else:
        raw_indices = indices

    # Clamp to valid range
    valid = [i for i in raw_indices if 1 <= i <= len(state.found_jobs)]
    if not valid:
        return f"Invalid job indices. Choose between 1 and {len(state.found_jobs)}."

    base_resume_text = extract_resume_text(state.resume_path)
    tailored_dir = str(Path(state.resume_path).parent.parent / "resumes" / "tailored")
    Path(tailored_dir).mkdir(parents=True, exist_ok=True)

    results = []
    for idx in valid:
        job = state.found_jobs[idx - 1]
        console.print(f"\n[bold]Applying to Job {idx}: {job['title']} at {job['company']}[/bold]")

        # Get details if not already fetched
        if not job.get("description"):
            details = await get_job_details(state.page, job["url"])
            job.update(details)
            state.found_jobs[idx - 1] = job

        # Tailor resume + cover letter (use job title as fallback if description empty)
        description = job.get("description") or f"{job['title']} role at {job['company']}"
        tailored_text = tailor_resume_for_job(
            base_resume_text, job["title"], job["company"], description
        )
        tailored_path = save_tailored_resume(tailored_text, job["company"], job["title"], tailored_dir)
        cover_letter = generate_cover_letter(
            base_resume_text, job["title"], job["company"], description
        )

        # Apply
        success = False
        screenshot_path = None
        if job.get("easy_apply"):
            success, screenshot_path = await apply_linkedin_easy_apply(
                state.context, state.page, job, tailored_path, cover_letter
            )
        elif job.get("external_apply") or job.get("apply_type") == "external":
            success, screenshot_path = await handle_external_portal(
                state.context, state.page, job, tailored_path, cover_letter
            )
        else:
            # apply_type unknown — let vision figure it out on the job page
            success, screenshot_path = await handle_external_portal(
                state.context, state.page, job, tailored_path, cover_letter
            )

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
            ss_note = f" | Screenshot: `{screenshot_path}`" if screenshot_path else ""
            results.append(f"- **{job['company']}** ({job['title']}): Applied{ss_note}")
        else:
            results.append(f"- {job['company']}: not applied")

        await asyncio.sleep(3)

    return "**Application results:**\n" + "\n".join(results)


def action_match_jobs(state: AgentState, params: dict) -> str:
    if not state.resume_path:
        return "Please set your resume first."
    if not state.found_jobs:
        return "No jobs in memory yet. Search for jobs first."

    from resume_analyzer import extract_resume_text
    resume_text = extract_resume_text(state.resume_path)

    # Build compact job list for LLM (use cached descriptions where available)
    jobs_text = ""
    for i, j in enumerate(state.found_jobs, 1):
        desc = j.get("description", "")[:800] or "(description not yet fetched)"
        jobs_text += f"\n---\nJob {i}: {j['title']} at {j['company']} ({j.get('location','')})\n{desc}\n"

    prompt = f"""Given this resume, rank the following jobs from best to worst match.
For each job provide: rank, job number, job title, company, match score (1-10), and 1-sentence reason.
Focus on skills, seniority, and domain alignment.

RESUME (excerpt):
{resume_text[:3000]}

JOBS:
{jobs_text}

Respond in this exact markdown format:
| Rank | # | Title | Company | Score | Why |
|------|---|-------|---------|-------|-----|
| 1 | 3 | ... | ... | 9/10 | ... |
...

Then add a short recommendation paragraph."""

    result = llm_client.complete(prompt, system="You are an expert technical recruiter.", max_tokens=1500)
    return result


def action_status(state: AgentState, params: dict) -> str:
    from tracker import show_applications
    show_applications()
    return "Application history shown above."


def action_help(state: AgentState, params: dict) -> str:
    return """**Available commands (just type naturally):**

- *Set my resume* -> `set my resume to resumes/original/resume.pdf`
- *Analyze* -> `analyze my resume`
- *Search* -> `search for ML engineer jobs in New York`
- *View jobs* -> `show me the jobs you found`
- *Apply* -> `apply to jobs 1, 3 and 5` or `apply to all jobs`
- *Status* -> `show my applications`
- *Quit* -> `exit` or `quit`
"""


# ── Main action dispatcher ────────────────────────────────────────────────────

async def execute_action(state: AgentState, action: dict) -> Optional[str]:
    name = action.get("action", "none")
    params = action.get("params", {})

    if name == "set_resume":
        return action_set_resume(state, params)
    elif name == "analyze":
        return action_analyze(state, params)
    elif name == "search":
        return await action_search(state, params)
    elif name == "show_jobs":
        return action_show_jobs(state, params)
    elif name == "match_jobs":
        return action_match_jobs(state, params)
    elif name == "apply":
        indices = params.get("indices", [])
        return await action_apply(state, params, indices if indices else None)
    elif name == "apply_all":
        return await action_apply(state, {}, list(range(1, len(state.found_jobs) + 1)))
    elif name == "status":
        return action_status(state, params)
    elif name == "help":
        return action_help(state, params)
    return None


# ── Chat loop ─────────────────────────────────────────────────────────────────

async def chat_loop(initial_resume: str = None):
    state = AgentState()
    if initial_resume:
        state.resume_path = initial_resume
        console.print(f"[green]Resume loaded: {initial_resume}[/green]")

    model = os.getenv("LLM_MODEL", "claude-sonnet-4-6")
    console.print(Panel(
        f"[bold blue]Job Application Agent[/bold blue] — Chat Mode\n"
        f"AI: [cyan]{model}[/cyan]  |  Screenshots: [cyan]{SCREENSHOTS_DIR}/[/cyan]\n"
        f"Type [bold]help[/bold] for commands, [bold]exit[/bold] to quit.",
        border_style="blue",
        title="Welcome",
    ))

    while True:
        try:
            user_input = Prompt.ask("\n[bold cyan]You[/bold cyan]")
        except (EOFError, KeyboardInterrupt):
            break

        if user_input.strip().lower() in ("exit", "quit", "bye", "q"):
            console.print("[dim]Closing browser and exiting...[/dim]")
            break

        if not user_input.strip():
            continue

        # Get LLM response
        with console.status("[dim]Thinking...[/dim]"):
            raw_response = ask_llm(state, user_input)

        natural_text, action = parse_response(raw_response)

        # Show agent reply
        if natural_text:
            console.print(Panel(
                Markdown(natural_text),
                title="[bold green]Agent[/bold green]",
                border_style="green",
                padding=(0, 1),
            ))

        # Execute action
        if action["action"] != "none":
            with console.status(f"[dim]Running: {action['action']}...[/dim]"):
                action_result = await execute_action(state, action)

            if action_result:
                console.print(Panel(
                    Markdown(action_result),
                    title="[bold yellow]Result[/bold yellow]",
                    border_style="yellow",
                    padding=(0, 1),
                ))

    await close_browser(state)
    console.print("[green]Session ended. Goodbye![/green]")


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Job Application Agent — Chat Mode")
    parser.add_argument("--resume", help="Path to your resume (optional, can set during chat)")
    args = parser.parse_args()
    asyncio.run(chat_loop(initial_resume=args.resume))


if __name__ == "__main__":
    main()
