import os
import asyncio
from typing import List, Dict
from rich.console import Console

import vision_agent

console = Console()


async def linkedin_login(page, email: str, password: str) -> bool:
    """Login to LinkedIn."""
    console.print("[cyan]Logging into LinkedIn...[/cyan]")
    await page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")
    await asyncio.sleep(2)

    # Already logged in — LinkedIn redirected away from /login
    if "login" not in page.url:
        if "feed" in page.url or "mynetwork" in page.url or "linkedin.com" in page.url:
            console.print("[green]Already logged into LinkedIn[/green]")
            return True

    # Checkpoint/CAPTCHA shown before login form
    if "checkpoint" in page.url or "challenge" in page.url:
        console.print("[yellow]LinkedIn requires verification. Complete it in the browser, then press Enter...[/yellow]")
        input()
        return "feed" in page.url or "mynetwork" in page.url or "linkedin.com" in page.url

    # Wait for login form
    username_field = await page.query_selector("#username")
    if not username_field:
        console.print(f"[yellow]Login form not found at {page.url} — waiting for manual login...[/yellow]")
        console.print("[yellow]Log in manually in the browser, then press Enter...[/yellow]")
        input()
        return True

    await page.fill("#username", email)
    await page.fill("#password", password)
    await page.click('[type="submit"]')
    await asyncio.sleep(3)

    if "feed" in page.url or "mynetwork" in page.url or "jobs" in page.url:
        console.print("[green]LinkedIn login successful[/green]")
        return True

    if "checkpoint" in page.url or "challenge" in page.url:
        console.print("[yellow]LinkedIn requires verification. Complete it in the browser, then press Enter...[/yellow]")
        input()
        return True

    console.print(f"[red]LinkedIn login failed. Current URL: {page.url}[/red]")
    return False


async def search_linkedin_jobs(
    page,
    job_titles: List[str],
    location: str,
    remote: bool = True,
    max_jobs: int = 20,
) -> List[Dict]:
    """Search LinkedIn for matching jobs."""
    all_jobs = []

    for title in job_titles[:3]:  # Limit to 3 titles per session
        console.print(f"\n[cyan]Searching: {title} in {location}...[/cyan]")

        search_url = (
            f"https://www.linkedin.com/jobs/search/"
            f"?keywords={title.replace(' ', '%20')}"
            f"&location={location.replace(' ', '%20')}"
            f"&f_TPR=r86400"  # last 24 hours
        )
        if remote:
            search_url += "&f_WT=2"  # remote filter

        await page.goto(search_url, wait_until="domcontentloaded")
        await asyncio.sleep(3)  # let JS render job cards

        # Scroll to load more jobs via JS (keyboard.press triggers anti-bot detection)
        for _ in range(3):
            await page.evaluate("window.scrollBy(0, 800)")
            await asyncio.sleep(1)

        # Extract REAL URLs from the DOM (Vision can't see the underlying link targets)
        dom_jobs = []
        try:
            # Common LinkedIn job card selectors
            cards = await page.query_selector_all('.job-card-container, [data-job-id], .jobs-search-results__list-item')
            for card in cards:
                try:
                    title_el = await card.query_selector('.job-card-list__title, .job-card-container__link, h3')
                    link_el = await card.query_selector('a[href*="/jobs/view/"]')
                    company_el = await card.query_selector(
                        '.job-card-container__primary-description, '
                        '.job-card-container__company-name, '
                        '.artdeco-entity-lockup__subtitle, '
                        '.jobs-search-results__list-item__subtitle'
                    )
                    
                    if title_el and link_el:
                        t = (await title_el.inner_text()).strip()
                        u = await link_el.get_attribute("href")
                        c = (await company_el.inner_text()).strip() if company_el else "Unknown"
                        
                        if u.startswith("/"):
                            u = "https://www.linkedin.com" + u
                        # Strip tracking params
                        u = u.split("?")[0]
                        
                        dom_jobs.append({"title": t, "url": u, "company": c})
                except Exception:
                    continue
        except Exception as e:
            console.print(f"  [yellow]DOM extraction failed: {e}[/yellow]")

        # Vision-based extraction — works regardless of LinkedIn's HTML changes
        console.print("  [dim]Extracting job details via vision...[/dim]")
        extracted = await vision_agent.vision_extract(
            page,
            prompt=(
                f"This is a LinkedIn job search results page for '{title}' jobs in '{location}'. "
                f"Look at the left-side job listings panel and extract ALL visible job cards. "
                f"For each job return: title, company, location, easy_apply (true if there is an 'Easy Apply' badge). "
                f"Return a JSON array. If no jobs are visible return []."
            ),
        )

        if not isinstance(extracted, list):
            console.print("  [yellow]Vision extraction returned no list — skipping title[/yellow]")
            continue

        console.print(f"  Found {len(extracted)} jobs via vision")
        for item in extracted:
            if not isinstance(item, dict):
                continue
            
            job_title_text = item.get("title", "").strip()
            if not job_title_text:
                continue
            
            # Match vision-extracted job with a REAL URL from the DOM
            # We use fuzzy matching or just find the first DOM job with a similar title/company
            match = None
            for dj in dom_jobs:
                if job_title_text.lower() in dj["title"].lower() or dj["title"].lower() in job_title_text.lower():
                    if item.get("company", "").lower() in dj["company"].lower() or dj["company"].lower() in item.get("company", "").lower():
                        match = dj
                        break
            
            if not match and dom_jobs:
                # Fallback: if vision found it but DOM match failed, just take the next available DOM job
                # (LinkedIn usually displays them in the same order)
                match = dom_jobs.pop(0)

            if match:
                all_jobs.append({
                    "title": match["title"],
                    "company": match["company"],
                    "location": (item.get("location") or "").strip(),
                    "url": match["url"],
                    "platform": "linkedin",
                    "easy_apply": bool(item.get("easy_apply", False)),
                })

        if len(all_jobs) >= max_jobs:
            break

    console.print(f"\n[green]Total jobs found: {len(all_jobs)}[/green]")
    return all_jobs[:max_jobs]


async def get_job_details(page, job_url: str) -> Dict:
    """Get full job description and apply type using vision + DOM fallback."""
    await page.goto(job_url, wait_until="domcontentloaded")
    await asyncio.sleep(2)

    # Click "Show more" to reveal full description
    desc_container = None
    try:
        show_more_selectors = [
            'button.jobs-description__footer-button',
            'button[aria-label="Click to see more description"]',
            'button:has-text("Show more")',
            '.jobs-description__show-more'
        ]
        for sel in show_more_selectors:
            btn = await page.query_selector(sel)
            if btn and await btn.is_visible():
                await btn.scroll_into_view_if_needed()
                await btn.click()
                await asyncio.sleep(0.5)
                break
        
        # Pre-emptive scroll to ensure description is visible for vision
        for desc_sel in [".jobs-description__content", "#job-details", ".jobs-description-content"]:
            desc_container = await page.query_selector(desc_sel)
            if desc_container:
                await desc_container.scroll_into_view_if_needed()
                # Gentle scroll to trigger any lazy loading
                await page.evaluate("(el) => el.scrollBy(0, 300)", desc_container)
                await asyncio.sleep(0.5)
                await page.evaluate("(el) => el.scrollBy(0, -300)", desc_container)
                break
    except Exception:
        pass

    details = {
        "url": job_url,
        "description": "",
        "easy_apply": False,
        "external_apply": False,
        "apply_type": "unknown",
    }

    # Use vision to detect apply type and extract description
    # We tell vision it might need to look at what's currently scrolled into view
    extracted = await vision_agent.vision_extract(
        page,
        prompt=(
            "Look at this LinkedIn job page. The job description area should be visible. Extract: "
            "1. apply_type: 'easy_apply' if there is an 'Easy Apply' button, 'external' if there is an 'Apply' button that opens an external site, 'unknown' if neither. "
            "2. description: the full job description text visible in the scrollable area. "
            "Return JSON: {\"apply_type\": \"...\", \"description\": \"...\"}"
        ),
    )

    if isinstance(extracted, dict):
        apply_type = extracted.get("apply_type", "unknown")
        details["apply_type"] = apply_type
        details["easy_apply"] = apply_type == "easy_apply"
        details["external_apply"] = apply_type == "external"
        details["description"] = extracted.get("description", "")

    # DOM fallback for apply type if vision returned unknown
    if details["apply_type"] == "unknown":
        try:
            easy_apply_btn = await page.query_selector('button:has-text("Easy Apply")')
            if easy_apply_btn:
                details["apply_type"] = "easy_apply"
                details["easy_apply"] = True
            else:
                apply_btn = await page.query_selector('button:has-text("Apply")')
                if apply_btn:
                    details["apply_type"] = "external"
                    details["external_apply"] = True
        except Exception:
            pass

    # DOM fallback for description if vision returned nothing
    if not details["description"]:
        try:
            for desc_sel in [".jobs-description__content", ".jobs-box__html-content", "#job-details", ".jobs-description-content"]:
                desc_el = await page.query_selector(desc_sel)
                if desc_el:
                    details["description"] = await desc_el.inner_text()
                    break
        except Exception:
            pass

    apply_label = {"easy_apply": "Easy Apply", "external": "External Portal", "unknown": "Unknown"}
    console.print(f"  [dim]Apply type: {apply_label.get(details['apply_type'], '?')}[/dim]")
    return details
