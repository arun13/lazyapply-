"""
Web-based Job Application Agent
Run: python web_app.py
Open: http://localhost:8000
"""

import os
import sys
import json
import shutil
import asyncio
from pathlib import Path


from fastapi import FastAPI, WebSocket, WebSocketDisconnect, UploadFile, File
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, JSONResponse
from dotenv import load_dotenv

load_dotenv()


sys.path.insert(0, str(Path(__file__).parent))
from chat_agent import AgentState, ask_llm, parse_response, execute_action, close_browser
import job_applier

# ── Directories ───────────────────────────────────────────────────────────────

RESUMES_DIR   = Path("resumes/original")
TAILORED_DIR  = Path("resumes/tailored")
SCREENSHOTS_DIR = Path("screenshots")
STATIC_DIR    = Path("static")

for d in [RESUMES_DIR, TAILORED_DIR, SCREENSHOTS_DIR, STATIC_DIR]:
    d.mkdir(parents=True, exist_ok=True)

# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(title="Job Application Agent")
app.mount("/screenshots", StaticFiles(directory=str(SCREENSHOTS_DIR)), name="screenshots")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index():
    return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))


@app.post("/upload")
async def upload_file(file: UploadFile = File(...)):
    allowed = {".pdf", ".docx", ".doc", ".txt"}
    suffix = Path(file.filename).suffix.lower()
    if suffix not in allowed:
        return JSONResponse({"error": f"Unsupported file type: {suffix}. Use PDF, DOCX, or TXT."}, status_code=400)

    save_path = RESUMES_DIR / file.filename
    with open(save_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    return {"filename": file.filename, "path": str(save_path), "size": save_path.stat().st_size}


@app.get("/api/screenshots")
async def list_screenshots():
    files = sorted(SCREENSHOTS_DIR.glob("*.png"), reverse=True)
    return [{"name": f.name, "url": f"/screenshots/{f.name}"} for f in files[:30]]


@app.get("/api/resumes")
async def list_resumes():
    files = list(RESUMES_DIR.glob("*.*"))
    return [{"name": f.name, "path": str(f)} for f in files]


# ── WebSocket Chat ────────────────────────────────────────────────────────────

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    state = AgentState()

    # Auto-load resume if one already exists in resumes/original
    existing = [
        f for f in RESUMES_DIR.glob("*.*")
        if f.suffix.lower() in {".pdf", ".docx", ".doc", ".txt"}
        and "cover" not in f.name.lower()
    ]
    if existing:
        state.resume_path = str(existing[0])

    # asyncio.Event-based bridge for manual portal intervention
    input_event  = asyncio.Event()
    input_holder = {"value": "done"}

    async def ws_send(msg_type: str, content: str, extra: dict = None):
        payload = {"type": msg_type, "content": content}
        if extra:
            payload.update(extra)
        await websocket.send_text(json.dumps(payload))

    async def ws_input(prompt: str) -> str:
        """Called by job_applier when manual browser action is needed."""
        await ws_send("input_needed", prompt)
        input_event.clear()
        await input_event.wait()
        return input_holder["value"]

    # Install web input hook
    job_applier._async_input = ws_input

    model = os.getenv("LLM_MODEL", "claude-sonnet-4-6")

    # Warn if the API key for the configured model is missing
    key_map = {"claude": "ANTHROPIC_API_KEY", "gpt-": "OPENAI_API_KEY",
               "o1": "OPENAI_API_KEY", "o3": "OPENAI_API_KEY", "o4": "OPENAI_API_KEY",
               "gemini": "GOOGLE_API_KEY"}
    missing_key = next((v for k, v in key_map.items() if model.startswith(k) and not os.getenv(v)), None)
    if missing_key:
        await ws_send("error", f"**{missing_key}** is not set in `.env` — please add it, then restart the server. Current model: `{model}`")

    if state.resume_path:
        resume_name = Path(state.resume_path).name
        await ws_send("system", f"Connected · Model: **{model}** · Resume auto-loaded: **{resume_name}**. Start chatting!")
    else:
        await ws_send("system", f"Connected · Model: **{model}** · Upload your resume using the 📎 button, then start chatting.")

    try:
        while True:
            raw  = await websocket.receive_text()
            data = json.loads(raw)

            # ── Resume set after upload ───────────────────────────────────
            if data.get("type") == "set_resume":
                state.resume_path = data["path"]
                name = Path(data["path"]).name
                await ws_send("system", f"Resume set to **{name}**")
                continue

            # ── User responding to an input_needed prompt ─────────────────
            if data.get("type") == "user_input":
                input_holder["value"] = data.get("text", "done")
                input_event.set()
                continue

            user_text = data.get("text", "").strip()
            if not user_text:
                continue

            # ── Regular chat message ──────────────────────────────────────
            await ws_send("status", "thinking")

            try:
                raw_response = ask_llm(state, user_text)
            except Exception as e:
                await ws_send("error", f"AI error: {e}")
                continue

            natural, action = parse_response(raw_response)

            if natural:
                await ws_send("message", natural)

            if action["action"] != "none":
                await ws_send("status", f"Running: {action['action']}...")
                try:
                    result = await execute_action(state, action)
                    if result:
                        await ws_send("result", result)

                    # Push any new screenshots to the UI
                    screenshots = sorted(SCREENSHOTS_DIR.glob("*.png"), reverse=True)
                    if screenshots:
                        latest = screenshots[0]
                        await ws_send("screenshot", latest.name, {"url": f"/screenshots/{latest.name}"})

                except Exception as e:
                    await ws_send("error", f"Error during {action['action']}: {e}")

            await ws_send("status", "ready")

    except WebSocketDisconnect:
        pass
    finally:
        job_applier._async_input = None
        await close_browser(state)


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn

    # server.run() uses uvicorn's own loop factory which correctly selects
    # ProactorEventLoop on Windows (needed by Playwright for subprocesses).
    config = uvicorn.Config(app, host="0.0.0.0", port=8000, reload=False)
    server = uvicorn.Server(config)
    server.run()
