"""
Vision Agent — drives Playwright by looking at screenshots.
Works with any vision-capable LLM: Claude, GPT-4o, Gemini.

Two main functions:
  vision_extract(page, prompt)          — one-shot data extraction from a screenshot
  vision_act(page, task, max_steps)     — action loop (click/type/scroll) until done
"""

import base64
import json
import re
import asyncio
from typing import Any

import llm_client
from rich.console import Console

console = Console()

# ── Viewport ──────────────────────────────────────────────────────────────────
# Keep viewport consistent so LLM coordinates map correctly to Playwright clicks.
VIEWPORT = {"width": 1280, "height": 800}

# ── System prompts ────────────────────────────────────────────────────────────

_EXTRACT_SYSTEM = """You are a web page data extraction assistant.
You receive a screenshot and extract structured data from it.
Respond with ONLY valid JSON — no markdown fences, no explanation."""

_DOM_SYSTEM = """You are a browser automation agent. You receive a list of interactive elements on a web page and decide the next action to complete a task.

Respond with ONLY a JSON object — no markdown, no text outside the JSON:
{
  "thought": "what I see and what I will do next",
  "action": "click" | "type" | "select" | "scroll" | "wait" | "upload" | "done" | "fail",
  "selector": "css selector or empty string",
  "role": "ARIA role e.g. button, textbox, combobox",
  "name": "accessible name / label / visible text",
  "text": "text to type or select option value",
  "scroll_y": 600,
  "reason": "why failing"
}

Action rules:
- click   → provide selector OR (role + name)
- type    → provide selector OR (role + name), plus text to fill
- select  → provide selector OR (role + name), plus text = option value to choose
- scroll  → scroll_y required (pixels, positive = scroll down)
- wait    → pauses 2s for page to finish loading
- upload  → provide selector (input[type=file]) or role+name for upload area
- done    → task is complete
- fail    → cannot complete; include reason

Strategy:
1. Look for interactive elements matching the task (buttons, inputs, selects, links).
2. Prefer elements with clear labels or aria-labels.
3. If no relevant elements are visible, scroll down (action=scroll, scroll_y=600).
4. If a required field is empty, fill it before submitting.
5. Only say done when you see a success/confirmation message in the elements list."""

_ACTION_SYSTEM = """You are a browser automation agent. You see a screenshot of a web page and decide the next action to complete a task.

Respond with ONLY a JSON object — no markdown, no text outside the JSON:
{
  "thought": "what I see and what I will do next",
  "action": "click" | "type" | "scroll" | "wait" | "upload" | "refresh" | "done" | "fail",
  "x": 640,
  "y": 400,
  "text": "text to type",
  "scroll_y": 600,
  "data": {},
  "reason": "why failing"
}

Action rules:
- click   → x, y required (click the CENTER of the target element)
- type    → text required (types into the currently focused field)
- scroll  → scroll_y required (pixels, positive = scroll down)
- wait    → pauses 2 s for the page to finish loading
- upload  → x, y required (clicks the upload area and sets the resume file)
- refresh → reloads the current page
- done    → task is complete; optionally include data with extracted results
- fail    → cannot complete; include reason

Operational Strategy:
1.  OBSERVE: Look at the screenshot. Is this a job description? A login page? A multi-step form?
2.  PLAN: If it's a description, your goal is to find the 'Apply' button. If it's a form, your goal is to fill it.
3.  EXPLORE: If you don't see any input fields or an 'Apply' button, you MUST scroll down (e.g., scroll 500). Many forms are at the bottom.
4.  ADAPT: Every website is different. If a click didn't work, try a different element or refresh.
5.  FINISH: Only say 'done' when you see a 'Thank you' or 'Application Submitted' message.

Coordinate tips:
- The viewport is 1280 × 800 pixels
- Always click the visual center of buttons / links / inputs
- If you need to type, YOU MUST CLICK THE FIELD FIRST to ensure focus.
- If a button is partially off-screen, scroll first
- If a popup appears, find the 'X' or 'Close' button or click outside it.
"""


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _screenshot_b64(page) -> str:
    """Return a base-64 PNG of the current viewport."""
    raw = await page.screenshot(type="png", clip={"x": 0, "y": 0, "width": 1280, "height": 800})
    return base64.b64encode(raw).decode("utf-8")


def _parse(text: str) -> Any:
    """Parse JSON from an LLM response that may contain markdown fences."""
    text = re.sub(r"```(?:json)?\s*", "", text).strip().rstrip("`").strip()
    for pattern in [r"\{.*\}", r"\[.*\]"]:
        m = re.search(pattern, text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group())
            except json.JSONDecodeError:
                pass
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {}


# ── Core functions ────────────────────────────────────────────────────────────

async def vision_extract(page, prompt: str, model: str = None) -> Any:
    """
    One-shot extraction: screenshot → LLM → parsed JSON.
    Use this to scrape data without interacting with the page.

    Example:
        jobs = await vision_extract(page, "Extract all job cards as a JSON array with title, company, url, easy_apply.")
    """
    img = await _screenshot_b64(page)
    raw = llm_client.complete_with_image(
        prompt=prompt,
        image_b64=img,
        system=_EXTRACT_SYSTEM,
        max_tokens=2000,
        model=model,
    )
    return _parse(raw)


    return _parse(raw)


async def _move_cursor(page, x, y):
    """Move the virtual mouse and the visual cursor dot."""
    try:
        await page.evaluate(f"""
            const cursor = document.getElementById('automation-cursor');
            if (cursor) {{
                cursor.style.transform = `translate(${{x}}px, ${{y}}px)`;
            }}
        """)
    except Exception:
        pass
    await page.mouse.move(x, y, steps=10)


async def _execute(page, action: dict, resume_path: str = None) -> str:
    """Execute one action on the Playwright page. Returns a short log string."""
    act = action.get("action", "")

    if act == "click":
        x, y = int(action.get("x", 0)), int(action.get("y", 0))
        await _move_cursor(page, x, y)
        await page.mouse.click(x, y)
        await asyncio.sleep(1.5)
        return f"click({x},{y})"

    if act == "type":
        text = action.get("text", "")
        await page.keyboard.type(text, delay=40)
        await asyncio.sleep(0.3)
        return f"type({text[:50]!r})"

    if act == "scroll":
        dy = int(action.get("scroll_y", 600))
        await page.evaluate(f"window.scrollBy(0, {dy})")
        await asyncio.sleep(0.8)
        return f"scroll({dy}px)"

    if act == "wait":
        await asyncio.sleep(2)
        return "wait(2s)"

    if act == "refresh":
        await page.reload()
        await asyncio.sleep(2)
        return "refresh()"

    if act == "upload":
        if not resume_path:
            return "upload(failed: no resume_path provided)"
        x, y = int(action.get("x", 0)), int(action.get("y", 0))
        try:
            # Try to find the file input near the click coordinates
            async with page.expect_file_chooser(timeout=5000) as fc_info:
                await _move_cursor(page, x, y)
                await page.mouse.click(x, y)
            file_chooser = await fc_info.value
            await file_chooser.set_files(resume_path)
            await asyncio.sleep(1.5)
            return f"upload({resume_path})"
        except Exception as e:
            # Fallback: just try to find ANY file input and set it
            try:
                file_input = await page.query_selector('input[type="file"]')
                if file_input:
                    await file_input.set_input_files(resume_path)
                    return f"upload(fallback_success: {resume_path})"
            except:
                pass
            return f"upload(failed: {e})"

    return f"noop({act})"


async def vision_act(
    page,
    task: str,
    max_steps: int = 20,
    model: str = None,
    resume_path: str = None,
) -> dict:
    """
    Action loop: screenshot → LLM decides → execute → repeat until done/fail/max_steps.
    Returns the final action dict (action == 'done' or 'fail'), which may contain
    a 'data' field with extracted results.

    Example:
        result = await vision_act(page, "Click the Easy Apply button and submit the application.")
        if result["action"] == "done":
            print("Applied!")
    """
    history: list[str] = []

    # Inject visual cursor dot
    try:
        await page.evaluate("""
            if (!document.getElementById('automation-cursor')) {
                const cursor = document.createElement('div');
                cursor.id = 'automation-cursor';
                cursor.style.position = 'fixed';
                cursor.style.width = '16px';
                cursor.style.height = '16px';
                cursor.style.background = 'rgba(255, 0, 0, 0.8)';
                cursor.style.borderRadius = '50%';
                cursor.style.border = '2px solid white';
                cursor.style.boxShadow = '0 0 10px rgba(0,0,0,0.5)';
                cursor.style.zIndex = '9999999';
                cursor.style.pointerEvents = 'none';
                cursor.style.top = '0';
                cursor.style.left = '0';
                cursor.style.transition = 'transform 0.3s cubic-bezier(0.25, 0.1, 0.25, 1.0)';
                document.body.appendChild(cursor);
            }
        """)
    except Exception:
        pass

    # Inject resume path into task if provided
    if resume_path:
        task = f"{task}\n\n[RESUME PATH: {resume_path}]"

    for step in range(max_steps):
        # Always use the newest page in the context (in case a click opened a new tab)
        pages = page.context.pages
        if pages and pages[-1] != page:
            page = pages[-1]
            console.print(f"  [dim]Vision switched to new tab: {page.url[:60]}[/dim]")
            await page.wait_for_load_state("domcontentloaded")

        # Capture screenshot
        img_raw = await page.screenshot(type="png", clip={"x": 0, "y": 0, "width": 1280, "height": 800})
        
        # If there was a previous action with coordinates, draw a red dot to show where we clicked
        if history and ("click" in history[-1] or "upload" in history[-1]):
            try:
                from PIL import Image, ImageDraw
                import io
                
                # Parse last coordinates from history
                last_log = history[-1]
                match = re.search(r"\((\d+),(\d+)\)", last_log)
                if match:
                    lx, ly = int(match.group(1)), int(match.group(2))
                    img_pil = Image.open(io.BytesIO(img_raw))
                    draw = ImageDraw.Draw(img_pil)
                    # Draw a red circle with a crosshair
                    r = 10
                    draw.ellipse([lx-r, ly-r, lx+r, ly+r], outline="red", width=3)
                    draw.line([lx-r-5, ly, lx+r+5, ly], fill="red", width=2)
                    draw.line([lx, ly-r-5, lx, ly+r+5], fill="red", width=2)
                    
                    buffer = io.BytesIO()
                    img_pil.save(buffer, format="PNG")
                    img_raw = buffer.getvalue()
            except Exception as e:
                console.print(f"  [dim]Visualizer error: {e}[/dim]")

        img_b64 = base64.b64encode(img_raw).decode("utf-8")

        ctx = ""
        if history:
            ctx = "\n\nRecent History:\n" + "\n".join(history[-10:])
            ctx += "\n\n(Note: The screenshot has a RED DOT at the coordinates of your LAST click/action to help you see where you interacted.)"

        prompt = (
            f"Task: {task}{ctx}\n\n"
            "Analyze the current screenshot and the recent history. "
            "If the red dot is NOT on the button you intended to click, adjust your coordinates. "
            "If the page didn't change after clicking, try clicking a different spot or wait. "
            "What is the next action?"
        )

        raw = llm_client.complete_with_image(
            prompt=prompt,
            image_b64=img_b64,
            system=_ACTION_SYSTEM,
            max_tokens=400,
            model=model,
        )

        action = _parse(raw)
        if not isinstance(action, dict):
            action = {"action": "fail", "reason": f"Invalid JSON response: {raw[:100]}"}

        act = action.get("action", "fail")
        thought = action.get("thought", "")
        coords = f" ({action.get('x')}, {action.get('y')})" if "x" in action else ""
        console.print(f"  [dim]Vision [{step + 1}/{max_steps}] {act}{coords}: {thought[:90]}[/dim]")

        if act in ("done", "fail"):
            return action

        log = await _execute(page, action, resume_path=resume_path)
        # Store both the execution result and the thought for context
        history.append(f"- Step {step+1}: {thought} -> Result: {log}")
        await asyncio.sleep(0.5)

    return {"action": "fail", "reason": f"Reached max_steps ({max_steps})"}


# ── DOM-based automation ──────────────────────────────────────────────────────

async def _get_dom_snapshot(page) -> list:
    """Extract simplified interactive elements from the live DOM."""
    return await page.evaluate("""() => {
        const sel = 'button,a,input,select,textarea,label,h1,h2,h3,[role]';
        const els = Array.from(document.querySelectorAll(sel)).slice(0, 200);
        return els.map((el, idx) => {
            const rect = el.getBoundingClientRect();
            const visible = rect.width > 0 && rect.height > 0 &&
                            rect.top < window.innerHeight && rect.bottom > 0;
            return {
                idx,
                tag: el.tagName.toLowerCase(),
                type: el.type || null,
                id: el.id || null,
                name: el.name || null,
                text: (el.innerText || el.value || '').slice(0, 100).trim(),
                placeholder: el.placeholder || null,
                role: el.getAttribute('role') || null,
                ariaLabel: el.getAttribute('aria-label') || null,
                label: el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') || null,
                disabled: el.disabled || false,
                visible,
            };
        }).filter(e => e.visible);
    }""")


async def _execute_dom(page, action: dict, resume_path: str = None) -> str:
    """Execute one DOM-based action. Returns a short log string."""
    act = action.get("action", "")
    selector = action.get("selector", "").strip()
    role = action.get("role", "").strip()
    name = action.get("name", "").strip()
    text = action.get("text", "")

    def _locator():
        if selector:
            return page.locator(selector).first
        if role and name:
            return page.get_by_role(role, name=name).first
        if name:
            return page.get_by_text(name, exact=False).first
        return None

    if act == "click":
        loc = _locator()
        if loc is None:
            return "click(failed: no selector/role)"
        await loc.scroll_into_view_if_needed()
        await loc.click()
        await asyncio.sleep(1.5)
        return f"click({selector or name!r})"

    if act in ("type", "fill"):
        loc = _locator()
        if loc is None:
            return "type(failed: no selector/role)"
        await loc.scroll_into_view_if_needed()
        await loc.fill(text)
        await asyncio.sleep(0.3)
        return f"type({selector or name!r}, {text[:40]!r})"

    if act == "select":
        loc = _locator()
        if loc is None:
            return "select(failed: no selector/role)"
        await loc.scroll_into_view_if_needed()
        await loc.select_option(text)
        await asyncio.sleep(0.5)
        return f"select({selector or name!r}, {text!r})"

    if act == "scroll":
        dy = int(action.get("scroll_y", 600))
        await page.evaluate(f"window.scrollBy(0, {dy})")
        await asyncio.sleep(0.8)
        return f"scroll({dy}px)"

    if act == "wait":
        await asyncio.sleep(2)
        return "wait(2s)"

    if act == "upload":
        if not resume_path:
            return "upload(failed: no resume_path)"
        loc = _locator()
        if loc:
            try:
                async with page.expect_file_chooser(timeout=4000) as fc_info:
                    await loc.click()
                fc = await fc_info.value
                await fc.set_files(resume_path)
                await asyncio.sleep(1.5)
                return f"upload({resume_path})"
            except Exception:
                pass
        # Fallback: find any file input
        fi = await page.query_selector('input[type="file"]')
        if fi:
            await fi.set_input_files(resume_path)
            return f"upload(fallback: {resume_path})"
        return "upload(failed: no file input found)"

    return f"noop({act})"


async def dom_act(
    page,
    task: str,
    max_steps: int = 20,
    model: str = None,
    resume_path: str = None,
) -> dict:
    """
    DOM-based action loop: extract elements → LLM chooses selector → execute → repeat.
    Much more reliable than coordinate-based vision clicks for standard web forms.
    Falls back gracefully — callers should use smart_act() instead.
    """
    history: list[str] = []

    if resume_path:
        task = f"{task}\n\n[RESUME PATH: {resume_path}]"

    for step in range(max_steps):
        # Always track the newest tab
        pages = page.context.pages
        if pages and pages[-1] != page:
            page = pages[-1]
            console.print(f"  [dim][DOM] Switched to new tab: {page.url[:60]}[/dim]")
            await page.wait_for_load_state("domcontentloaded")

        elements = await _get_dom_snapshot(page)

        ctx = ""
        if history:
            ctx = "\n\nRecent history:\n" + "\n".join(history[-8:])

        prompt = (
            f"Task: {task}{ctx}\n\n"
            f"Current page URL: {page.url}\n"
            f"Visible interactive elements:\n{json.dumps(elements, indent=2)}\n\n"
            "Decide the next action."
        )

        raw = llm_client.complete(
            prompt=prompt,
            system=_DOM_SYSTEM,
            max_tokens=400,
            model=model,
        )

        action = _parse(raw)
        if not isinstance(action, dict):
            action = {"action": "fail", "reason": f"Invalid JSON: {raw[:100]}"}

        act = action.get("action", "fail")
        thought = action.get("thought", "")
        console.print(f"  [dim][DOM {step+1}/{max_steps}] {act}: {thought[:90]}[/dim]")

        if act in ("done", "fail"):
            return action

        log = await _execute_dom(page, action, resume_path=resume_path)
        history.append(f"Step {step+1}: {thought} → {log}")
        await asyncio.sleep(0.5)

    return {"action": "fail", "reason": f"dom_act reached max_steps ({max_steps})"}


async def smart_act(
    page,
    task: str,
    max_steps: int = 20,
    model: str = None,
    resume_path: str = None,
) -> dict:
    """
    Hybrid action loop: tries DOM-based approach first (fast, reliable, no vision cost).
    Falls back to screenshot-based vision_act if DOM extraction returns too few elements
    or if the DOM approach fails early.

    This is the recommended entry point for all form-filling and navigation tasks.
    """
    # Try DOM approach first
    try:
        elements = await _get_dom_snapshot(page)
        if len(elements) >= 3:
            console.print(f"  [dim][smart_act] Using DOM mode ({len(elements)} elements found)[/dim]")
            result = await dom_act(page, task, max_steps=max_steps, model=model, resume_path=resume_path)
            # If DOM succeeded or explicitly failed with a reason, return it
            if result.get("action") == "done":
                return result
            # DOM failed — fall through to vision
            console.print(f"  [dim][smart_act] DOM mode failed ({result.get('reason', '')}), falling back to vision[/dim]")
        else:
            console.print(f"  [dim][smart_act] Too few DOM elements ({len(elements)}), using vision mode[/dim]")
    except Exception as e:
        console.print(f"  [dim][smart_act] DOM extraction error: {e}, falling back to vision[/dim]")

    # Fall back to screenshot-based vision
    return await vision_act(page, task, max_steps=max_steps, model=model, resume_path=resume_path)
