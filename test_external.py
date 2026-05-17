import asyncio
import os
from pathlib import Path
from dotenv import load_dotenv
from playwright.async_api import async_playwright

load_dotenv()

async def test_apply():
    from job_applier import handle_external_portal
    from job_searcher import linkedin_login, get_job_details
    
    resume_path = "resumes/original/ARUN_TANEJA.pdf"
    job_url = "https://www.linkedin.com/jobs/view/4403262723/"
    
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=False)
        context = await browser.new_context(viewport={"width": 1280, "height": 800})
        page = await context.new_page()
        
        # Login
        await linkedin_login(page, os.getenv("LINKEDIN_EMAIL"), os.getenv("LINKEDIN_PASSWORD"))
        
        # Get details
        job = await get_job_details(page, job_url)
        job["company"] = "Distyl"
        job["title"] = "AI Production Engineer"
        
        print(f"Testing application for {job['title']} at {job['company']}...")
        
        # We need a tailored resume path (using original for test)
        success, screenshot = await handle_external_portal(
            context, page, job, resume_path, "Test cover letter"
        )
        
        print(f"Result: success={success}, screenshot={screenshot}")
        await browser.close()

if __name__ == "__main__":
    asyncio.run(test_apply())
