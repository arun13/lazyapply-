import os
import asyncio
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Tuple
from rich.console import Console

import vision_agent

console = Console()
SCREENSHOTS_DIR = Path("screenshots")
SCREENSHOTS_DIR.mkdir(exist_ok=True)

# Web mode hook — set by web_app.py to route prompts to browser UI instead of terminal
_async_input = None

async def _prompt_user(message: str) -> str:
    """Prompt user for input. Routes to web UI if running in web mode, else terminal."""
    if _async_input is not None:
        return await _async_input(message)
    return await asyncio.to_thread(input, message)


async def _screenshot(page, company: str, job_title: str) -> str:
    """Capture full-page screenshot and save to screenshots/ dir."""
    safe = lambda s: "".join(c for c in s if c.isalnum() or c in " _-").strip().replace(" ", "_")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"{ts}_{safe(company)}_{safe(job_title)}.png"
    path = SCREENSHOTS_DIR / filename
    try:
        await page.screenshot(path=str(path), full_page=True)
        console.print(f"  [green]Screenshot saved: {path}[/green]")
        return str(path)
    except Exception as e:
        console.print(f"  [yellow]Screenshot failed: {e}[/yellow]")
        return None

# Portal detection map: substring in URL -> handler name
PORTAL_MAP = {
    "myworkdayjobs": "workday",
    "workday.com": "workday",
    "boards.greenhouse.io": "greenhouse",
    "greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever",
    "lever.co": "lever",
    "icims.com": "icims",
    "smartrecruiters.com": "smartrecruiters",
    "jobs.smartrecruiters.com": "smartrecruiters",
    "taleo.net": "taleo",
    "successfactors.com": "sap",
    "successfactors.eu": "sap",
    "bamboohr.com": "bamboohr",
    "ashbyhq.com": "ashby",
    "app.ashbyhq.com": "ashby",
    "rippling.com": "rippling",
    "myworkday.com": "workday",
    "oraclecloud.com": "taleo",
    "jobvite.com": "jobvite",
    "brassring.com": "kenexa",
    "successfactors": "sap",
    "phenompeople.com": "phenom",
}


def _detect_portal(url: str) -> Optional[str]:
    url_lower = url.lower()
    for key, portal in PORTAL_MAP.items():
        if key in url_lower:
            return portal
    return None


async def _dismiss_overlays(page):
    """Dismiss common LinkedIn overlays (cookie banners, login prompts)."""
    overlays = [
        'button[aria-label="Dismiss"]',
        'button[aria-label="Close"]',
        '.artdeco-modal__dismiss',
        'button:has-text("Accept cookies")',
        'button:has-text("Agree & Join")',
        'button:has-text("Continue")',
        'a:has-text("Continue")',
        'button:has-text("Allow all")',
        'button:has-text("I agree")',
    ]
    for selector in overlays:
        try:
            btn = await page.query_selector(selector)
            if btn and await btn.is_visible():
                await btn.click()
                await asyncio.sleep(0.5)
        except Exception:
            pass


async def _open_portal_page(context, page, job: Dict):
    """
    Click the Apply button on a LinkedIn job page and return the portal page.
    Uses vision to find the button, handles new tab or same-tab navigation.
    """
    await page.goto(job["url"], wait_until="domcontentloaded")
    await asyncio.sleep(2)
    await _dismiss_overlays(page)

    # Use vision to find the Apply button coordinates
    extracted = await vision_agent.vision_extract(
        page,
        prompt=(
            "Look at this LinkedIn job page. Find the main Apply button "
            "(NOT Easy Apply — the regular 'Apply' button that opens an external company portal). "
            "Return JSON: {\"found\": true/false, \"x\": <center x pixel>, \"y\": <center y pixel>}. "
            "If only an Easy Apply button exists, return {\"found\": false}."
        ),
    )

    found_via_vision = isinstance(extracted, dict) and extracted.get("found")
    x, y = 0, 0
    if found_via_vision:
        x, y = int(extracted.get("x", 0)), int(extracted.get("y", 0))

    # Strategy: try selectors first (more accurate), fallback to vision coordinates
    selectors = [
        'button.jobs-apply-button:not(:has-text("Easy Apply"))',
        'a.jobs-apply-button:not(:has-text("Easy Apply"))',
        'button[data-control-name="jobdetails_topcard_inapply"]',
        'a[data-control-name="jobdetails_topcard_inapply"]',
        'button:has-text("Apply")',
        'a:has-text("Apply")',
        '.jobs-s-apply button',
        '.jobs-s-apply a',
        '.jobs-apply-button'
    ]

    initial_pages = context.pages
    clicked = False
    
    # 1. Try DOM selectors
    for sel in selectors:
        try:
            btn = await page.query_selector(sel)
            if btn and await btn.is_visible():
                console.print(f"  [dim]Clicking Apply button via selector: {sel}[/dim]")
                await btn.scroll_into_view_if_needed()
                await asyncio.sleep(0.5)
                # Try real click first, fallback to JS
                try:
                    await btn.click(timeout=3000)
                except Exception:
                    await page.evaluate("el => el.click()", btn)
                clicked = True
                break
        except Exception:
            continue
    
    # 2. Fallback to vision coordinates if selectors failed but vision found it
    if not clicked and found_via_vision:
        console.print(f"  [yellow]Selectors failed — clicking at vision coordinates ({x}, {y})[/yellow]")
        await page.mouse.click(x, y)
        clicked = True
    
    if not clicked:
        console.print("[yellow]  No Apply button found on page[/yellow]")
        return page

    # Wait for new tab or navigation
    for _ in range(10):  # Wait up to 10 seconds
        await asyncio.sleep(1)
        current_pages = context.pages
        if len(current_pages) > len(initial_pages):
            portal_page = current_pages[-1]
            await portal_page.wait_for_load_state("domcontentloaded")
            console.print(f"  [dim]Opened external portal in new tab: {portal_page.url[:80]}[/dim]")
            return portal_page
        
        if "linkedin.com" not in page.url:
            console.print(f"  [dim]Portal in same tab: {page.url[:80]}[/dim]")
            await page.wait_for_load_state("domcontentloaded")
            return page

    # One last check for any dismissible LinkedIn "leaving" popup
    await _dismiss_overlays(page)
    await asyncio.sleep(2)
    
    current_pages = context.pages
    if len(current_pages) > len(initial_pages):
        portal_page = current_pages[-1]
        return portal_page
    
    if "linkedin.com" not in page.url:
        return page

    console.print(f"[yellow]  External Apply button clicked but no portal opened[/yellow]")
    return page


async def apply_linkedin_easy_apply(
    context,
    page,
    job: Dict,
    resume_path: str,
    cover_letter: str = None,
) -> Tuple[bool, Optional[str]]:
    """Handle LinkedIn Easy Apply multi-step flow. Returns (success, screenshot_path)."""
    console.print(f"[cyan]  Easy Apply: {job['title']} at {job['company']}[/cyan]")

    await page.goto(job["url"], wait_until="domcontentloaded")
    await page.wait_for_load_state("load")
    await asyncio.sleep(2)

    await _dismiss_overlays(page)

    # Check if modal is ALREADY open (sometimes LinkedIn remembers state)
    modal_selectors = ['.jobs-easy-apply-modal', '.jp-modal', '.artdeco-modal']
    modal_open = False
    for sel in modal_selectors:
        try:
            if await page.query_selector(sel):
                console.print("  [dim]Easy Apply modal already open[/dim]")
                open_result = {"action": "done"}
                modal_open = True
                break
        except Exception:
            continue

    if not modal_open:
        # Find Easy Apply button via vision
        open_result = await vision_agent.smart_act(
            page,
            task="Find and click the 'Easy Apply' button. "
                 "It is a blue button. Once the application modal/panel appears, "
                 "you MUST immediately stop and say 'done'.",
            max_steps=20,
        )
        if open_result.get("action") == "fail":
            console.print("[yellow]  Easy Apply button not found via vision — trying selector fallback[/yellow]")
            # Fallback to selector
            for sel in ['.jobs-apply-button:has-text("Easy Apply")', 'button:has-text("Easy Apply")', '.jobs-s-apply button']:
                try:
                    btn = await page.query_selector(sel)
                    if btn and await btn.is_visible():
                        await btn.click()
                        await asyncio.sleep(1)
                        open_result = {"action": "done"}
                        modal_open = True
                        break
                except Exception:
                    continue
    
    # Verify if modal is open now
    if not modal_open:
        for sel in modal_selectors:
            try:
                if await page.query_selector(sel):
                    modal_open = True
                    break
            except Exception:
                continue
    
    if not modal_open and open_result.get("action") == "fail":
        console.print("[red]  Easy Apply button not found and modal not open[/red]")
        return False, None

    await asyncio.sleep(2)

    # Upload resume directly — more reliable than asking vision to find the file input
    file_input = await page.query_selector('input[type="file"]')
    if file_input:
        await file_input.set_input_files(resume_path)
        await asyncio.sleep(1)

    # Vision navigates the rest of the multi-step form
    env_context = (
        f"Years of experience: {os.getenv('YEARS_EXPERIENCE', '10')}. "
        f"Phone: {os.getenv('PHONE_NUMBER', '')}. "
        f"City: {os.getenv('CURRENT_CITY', '')}. "
        f"Desired salary: {os.getenv('DESIRED_SALARY', '')}."
    )
    result = await vision_agent.smart_act(
        page,
        task=(
            "Complete this LinkedIn Easy Apply form. "
            f"Personal info if needed — {env_context} "
            "For yes/no questions about work authorization or availability, choose Yes. "
            "Click 'Next', 'Continue', or 'Review' to advance through steps. "
            "Click 'Submit application' when it appears. "
            "Say done once the application is submitted successfully."
        ),
        max_steps=25,
    )

    success = result.get("action") == "done"
    if success:
        console.print("[bold green]  Applied via Easy Apply![/bold green]")
    ss = await _screenshot(page, job["company"], job["title"])
    return success, ss


async def handle_external_portal(
    context,
    page,
    job: Dict,
    resume_path: str,
    cover_letter: str = None,
) -> Tuple[bool, Optional[str]]:
    """Navigate to company portal opened from LinkedIn and fill the application. Returns (success, screenshot_path)."""
    console.print(f"[cyan]  External portal: {job['title']} at {job['company']}[/cyan]")

    portal_page = await _open_portal_page(context, page, job)
    portal_url = portal_page.url
    portal = _detect_portal(portal_url)

    console.print(f"  [dim]Portal type: {portal or 'unknown'} ({portal_url[:60]})[/dim]")

    handlers = {
        "workday": handle_workday,
        "greenhouse": handle_greenhouse,
        "lever": handle_lever,
        "icims": handle_icims,
        "smartrecruiters": handle_smartrecruiters,
        "taleo": handle_taleo,
        "sap": handle_sap,
        "bamboohr": handle_bamboohr,
        "ashby": handle_ashby,
        "rippling": handle_rippling,
    }

    handler = handlers.get(portal, handle_generic)
    success = await handler(portal_page, resume_path, cover_letter)
    ss = await _screenshot(portal_page, job["company"], job["title"]) if success else None
    return success, ss


# ── Portal Handlers — each returns bool (success) ───────────────────────────

async def _finish_with_vision(page, resume_path: str) -> bool:
    """Use vision agent to review the form and click the final submit button."""
    env_context = (
        f"Name: {os.getenv('FULL_NAME', '')}. "
        f"Email: {os.getenv('EMAIL', '')}. "
        f"Phone: {os.getenv('PHONE_NUMBER', '')}. "
        f"City: {os.getenv('CURRENT_CITY', '')}. "
        f"LinkedIn: {os.getenv('LINKEDIN_PROFILE_URL', '')}."
    )
    console.print("  [dim]Smart agent reviewing and submitting form...[/dim]")
    result = await vision_agent.smart_act(
        page,
        task=f"Goal: Apply for this job. Use these details if needed:\n{env_context}\n"
             "Workflow:\n"
             "1. Dismiss any cookie banners or marketing popups.\n"
             "2. If this is a Job Description page, find and click 'Apply' or 'Apply Now'.\n"
             "3. If asked to login/register, look for 'Apply as Guest' or 'Skip' or 'Register later'.\n"
             "4. Fill in all required fields in the application form.\n"
             "5. Click 'Submit' or 'Finish' to complete the application.\n"
             "Say 'done' ONLY after you see a 'Thank you' or 'Success' message.",
        max_steps=25,
        resume_path=resume_path,
    )
    return result.get("action") == "done"


async def handle_workday(page, resume_path: str, cover_letter: str = None) -> bool:
    console.print("  [dim]Workday ATS[/dim]")
    await asyncio.sleep(2)

    # Click Apply button if on job listing page
    for sel in ['[data-automation-id="applyButton"]', 'a[href*="apply"]']:
        btn = await page.query_selector(sel)
        if btn:
            await btn.click()
            await asyncio.sleep(3)
            break

    # Upload resume
    upload = await page.query_selector('[data-automation-id="fileUploadButton"], input[type="file"]')
    if upload:
        tag = await upload.get_attribute("tagName") or ""
        if tag.lower() == "input":
            await upload.set_input_files(resume_path)
        else:
            file_input = await page.query_selector('input[type="file"]')
            if file_input:
                await file_input.set_input_files(resume_path)
        await asyncio.sleep(3)

    return await _finish_with_vision(page, resume_path)


async def handle_greenhouse(page, resume_path: str, cover_letter: str = None) -> bool:
    console.print("  [dim]Greenhouse ATS[/dim]")
    await asyncio.sleep(2)

    for sel in ['input#resume', 'input[name="resume"]', 'input[type="file"]']:
        file_input = await page.query_selector(sel)
        if file_input:
            await file_input.set_input_files(resume_path)
            await asyncio.sleep(2)
            break

    if cover_letter:
        for sel in ['textarea#cover_letter', 'textarea[name="cover_letter"]', 'textarea[id*="cover"]']:
            cover_el = await page.query_selector(sel)
            if cover_el:
                await cover_el.fill(cover_letter[:2000])
                break

    linkedin_url = os.getenv("LINKEDIN_PROFILE_URL", "")
    if linkedin_url:
        linkedin_el = await page.query_selector('input[name*="linkedin"], input[id*="linkedin"]')
        if linkedin_el:
            await linkedin_el.fill(linkedin_url)

    return await _finish_with_vision(page, resume_path)


async def handle_lever(page, resume_path: str, cover_letter: str = None) -> bool:
    console.print("  [dim]Lever ATS[/dim]")
    await asyncio.sleep(2)

    file_input = await page.query_selector('input[type="file"]')
    if file_input:
        await file_input.set_input_files(resume_path)
        await asyncio.sleep(2)

    if cover_letter:
        cover_el = await page.query_selector('textarea[name="comments"], textarea[placeholder*="cover"], textarea[id*="additional"]')
        if cover_el:
            await cover_el.fill(cover_letter[:2000])

    linkedin_url = os.getenv("LINKEDIN_PROFILE_URL", "")
    if linkedin_url:
        li_el = await page.query_selector('input[name="urls[LinkedIn]"], input[placeholder*="LinkedIn"]')
        if li_el:
            await li_el.fill(linkedin_url)

    return await _finish_with_vision(page, resume_path)


async def handle_icims(page, resume_path: str, cover_letter: str = None) -> bool:
    console.print("  [dim]iCIMS ATS — attempting autonomous navigation[/dim]")
    return await _finish_with_vision(page, resume_path)


async def handle_smartrecruiters(page, resume_path: str, cover_letter: str = None) -> bool:
    console.print("  [dim]SmartRecruiters ATS[/dim]")
    await asyncio.sleep(2)

    # Click Apply
    apply_btn = await page.query_selector('button[data-qa="btn-apply"], button[class*="apply"]')
    if apply_btn:
        await apply_btn.click()
        await asyncio.sleep(2)

    file_input = await page.query_selector('input[type="file"]')
    if file_input:
        await file_input.set_input_files(resume_path)
        await asyncio.sleep(2)

    return await _finish_with_vision(page, resume_path)


async def handle_taleo(page, resume_path: str, cover_letter: str = None) -> bool:
    console.print("  [dim]Taleo ATS — attempting autonomous navigation[/dim]")
    file_input = await page.query_selector('input[type="file"]')
    if file_input:
        await file_input.set_input_files(resume_path)
        await asyncio.sleep(1)
    return await _finish_with_vision(page, resume_path)


async def handle_sap(page, resume_path: str, cover_letter: str = None) -> bool:
    console.print("  [dim]SAP SuccessFactors ATS — attempting autonomous navigation[/dim]")
    return await _finish_with_vision(page, resume_path)


async def handle_bamboohr(page, resume_path: str, cover_letter: str = None) -> bool:
    console.print("  [dim]BambooHR ATS[/dim]")
    await asyncio.sleep(2)

    file_input = await page.query_selector('input[type="file"]')
    if file_input:
        await file_input.set_input_files(resume_path)
        await asyncio.sleep(2)

    return await _finish_with_vision(page, resume_path)


async def handle_ashby(page, resume_path: str, cover_letter: str = None) -> bool:
    console.print("  [dim]Ashby ATS[/dim]")
    await asyncio.sleep(2)

    file_input = await page.query_selector('input[type="file"]')
    if file_input:
        await file_input.set_input_files(resume_path)
        await asyncio.sleep(2)

    return await _finish_with_vision(page, resume_path)


async def handle_rippling(page, resume_path: str, cover_letter: str = None) -> bool:
    console.print("  [dim]Rippling ATS[/dim]")
    await asyncio.sleep(2)

    file_input = await page.query_selector('input[type="file"]')
    if file_input:
        await file_input.set_input_files(resume_path)
        await asyncio.sleep(2)

    return await _finish_with_vision(page, resume_path)


async def handle_generic(page, resume_path: str, cover_letter: str = None) -> bool:
    """Vision-powered handler — works on any ATS portal without hardcoded selectors."""
    console.print("  [dim]Vision agent navigating portal...[/dim]")
    await asyncio.sleep(2)

    # Upload resume via direct file input (faster and more reliable than vision for files)
    file_input = await page.query_selector('input[type="file"]')
    if file_input:
        try:
            await file_input.set_input_files(resume_path)
            await asyncio.sleep(2)
            console.print("  [green]Resume uploaded.[/green]")
        except Exception:
            pass

    # Guard: if still on LinkedIn, the portal didn't open
    if "linkedin.com" in page.url:
        console.print("  [red]Could not reach external portal.[/red]")
        return False

    # First, let vision handle the "Landing Page" (clicking Apply on the ATS itself)
    # This ensures we get to the actual form.
    return await _finish_with_vision(page, resume_path)


def _fill_personal_info(page):
    """Helper called synchronously to fill obvious personal info fields."""
    pass
