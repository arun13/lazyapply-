# Job Application Agent (Work in Progress)

An AI-powered job application agent that searches LinkedIn, tailors your resume, and applies to jobs automatically — including company-specific portals. Available as a **web app** (recommended) or terminal CLI. Supports Claude, GPT, and Gemini models.

---

## Features

- **Web chat interface** — browser-based chat UI, no terminal needed
- **Document upload** — drag & drop resume directly in the browser
- **Multi-model AI** — Claude, OpenAI GPT, or Google Gemini (your choice)
- **Resume analysis** — EB-1A-aware feedback, ATS keyword gaps, improvement suggestions
- **Resume tailoring** — AI rewrites your resume per job description
- **Cover letter generation** — custom cover letter per job
- **LinkedIn job search** — searches by title, location, remote preference
- **Easy Apply** — fully automated LinkedIn Easy Apply flow
- **External portals** — auto-detects and handles 10 major ATS platforms
- **Screenshot capture** — saves confirmation page screenshot after every application
- **Application tracker** — SQLite database of all applications with status

### Supported External Portals

Workday · Greenhouse · Lever · iCIMS · SmartRecruiters · Taleo · SAP SuccessFactors · BambooHR · Ashby · Rippling · Generic fallback

---

## Project Structure

```
jobapplication/
├── web_app.py           # ★ Web server — FastAPI + WebSocket (recommended)
├── chat_agent.py        # Terminal chat interface
├── main.py              # CLI dispatcher (analyze / apply / status / chat)
├── llm_client.py        # Unified AI client (Claude / GPT / Gemini)
├── resume_analyzer.py   # Resume analysis with EB-1A awareness
├── resume_tailor.py     # Per-job resume tailoring + cover letter
├── job_searcher.py      # LinkedIn login and job search
├── job_applier.py       # Easy Apply + external portal automation
├── tracker.py           # SQLite application tracker
├── requirements.txt     # Python dependencies
├── .env.example         # Configuration template
├── venv/                # Python virtual environment
├── static/
│   └── index.html       # Web chat UI (single-page app)
├── resumes/
│   ├── original/        # Upload your base resume here
│   └── tailored/        # AI-tailored resumes saved here (auto)
└── screenshots/         # Confirmation screenshots saved here (auto)
```

---

## Setup

### 1. Create Virtual Environment & Install Dependencies

```bash
cd C:\Users\monik\IdeaProjects\jobapplication

python -m venv venv
venv\Scripts\activate

pip install -r requirements.txt
playwright install firefox
```

### 2. Configure Environment

```bash
cp .env.example .env
```

Edit `.env` with your credentials:

```env
# ── AI Model ──────────────────────────────────────────────────────────────────
# Pick ONE model. Set the matching API key below.
# Claude : claude-sonnet-4-6 | claude-opus-4-7 | claude-haiku-4-5
# OpenAI : gpt-4o | gpt-4o-mini | o3 | o4-mini
# Gemini : gemini-2.0-flash | gemini-2.0-flash-thinking | gemini-1.5-pro
LLM_MODEL=gpt-4o

ANTHROPIC_API_KEY=your_key_here    # required if using Claude
OPENAI_API_KEY=your_key_here       # required if using GPT
GOOGLE_API_KEY=your_key_here       # required if using Gemini

# ── LinkedIn ──────────────────────────────────────────────────────────────────
LINKEDIN_EMAIL=your_email@example.com
LINKEDIN_PASSWORD=your_password
LINKEDIN_PROFILE_URL=https://www.linkedin.com/in/your-profile

# ── Candidate Info (auto-fills application forms) ─────────────────────────────
FULL_NAME=Your Full Name
PHONE_NUMBER=+1-555-000-0000
CURRENT_CITY=San Francisco, CA
YEARS_EXPERIENCE=20
DESIRED_SALARY=250000
WORK_AUTHORIZATION=yes

# ── Job Search Preferences ────────────────────────────────────────────────────
JOB_TITLES=AI Engineer,ML Engineer,Senior Software Engineer,Principal Engineer
JOB_LOCATION=United States
JOB_REMOTE=true

# ── Browser & Application Settings ───────────────────────────────────────────
BROWSER=firefox          # chromium | firefox | webkit
HEADLESS=false           # true = run browser invisibly in background
MAX_JOBS_PER_SESSION=10
AUTO_APPLY=false         # true = skip per-job confirmation (use carefully)
```

---

## Running the Web App (Recommended)

```bash
# Activate venv first
venv\Scripts\activate

# Start the server
uvicorn web_app:app --host 0.0.0.0 --port 8000 --reload
```

Then open **http://localhost:8000** in your browser.

---

## Web UI Guide

```
┌─────────────────────┬──────────────────────────────────────────────┐
│      SIDEBAR        │                CHAT AREA                     │
│                     │                                              │
│  📎 Upload Resume   │   🤖 Hello! Upload your resume and...        │
│                     │                                              │
│  Documents          │             You: search for ML jobs ──────►  │
│  📄 resume.pdf ●    │                                              │
│  📃 resume_v2.docx  │   🤖 Found 8 jobs:                           │
│                     │       1. Principal ML Eng at Google...       │
│  Screenshots        │       2. Senior AI Eng at Meta...            │
│  [img] [img]        │                                              │
│  [img] [img]        │   ┌──────────────────────────────────────┐   │
│                     │   │ Type a message...            📎  ➤   │   │
└─────────────────────┴──────────────────────────────────────────────┘
```

### Sidebar

| Element | Description |
|---|---|
| **Upload zone** | Drag & drop or click to upload PDF / DOCX / TXT files |
| **Documents list** | All uploaded files — click any to set as the active resume |
| **Screenshots** | Thumbnails of application confirmations — click to view full size |

### Chat

| Message type | Appearance |
|---|---|
| Your message | Right-aligned blue bubble |
| Agent reply | Left-aligned white bubble, markdown rendered |
| Action result | Green-bordered box (job list, application results) |
| Error | Red-bordered box |
| System notice | Centered gray text |
| Manual step needed | Yellow banner with **"Done — Continue"** button |

### Manual Step Banner

When an external portal requires human input (filling CAPTCHA, creating account, etc.):

1. A **yellow banner** appears in the chat
2. Complete the required action in the Firefox window that opened
3. Click **"✅ Done — Continue"** in the chat to resume the agent

### Keyboard Shortcuts

| Key | Action |
|---|---|
| `Enter` | Send message |
| `Shift + Enter` | New line in message |

---

## Example Chat Session

```
You: analyze my resume
Agent: Score: 7/10. Top improvements: 1. Add metrics to ML projects...

You: search for principal AI engineer jobs in New York
Agent: Found 8 jobs:
       1. Principal AI Engineer at Google — ⚡ Easy Apply
       2. Staff ML Engineer at Meta — 🔗 External
       ...

You: apply to jobs 1 and 3
Agent: Tailoring resume for Google...
       Applying via Easy Apply...
       ✅ Applied! Screenshot saved.

You: show my applications
Agent: [shows tracker table]
```

---

## Terminal CLI (Alternative)

If you prefer the terminal over the browser:

```bash
# Interactive chat in terminal
python main.py chat --resume resumes/original/resume.pdf

# Analyze resume only
python main.py analyze --resume resumes/original/resume.pdf

# Full automated search + apply (non-interactive)
python main.py apply --resume resumes/original/resume.pdf

# View application history
python main.py status
```

---

## Supported AI Models

| Provider | Models | Env Key |
|---|---|---|
| Anthropic Claude | `claude-sonnet-4-6` `claude-opus-4-7` `claude-haiku-4-5` | `ANTHROPIC_API_KEY` |
| OpenAI GPT | `gpt-4o` `gpt-4o-mini` `o3` `o4-mini` | `OPENAI_API_KEY` |
| Google Gemini | `gemini-2.0-flash` `gemini-2.0-flash-thinking` `gemini-1.5-pro` | `GOOGLE_API_KEY` |

Set `LLM_MODEL` in `.env` to switch models. Only the matching API key needs to be set — the others can be blank.

---

## How It Works

```
1. You describe what you want in the chat
2. AI model interprets your intent and decides which action to take
3. Agent executes the action (search / analyze / apply / status)
4. For each job application:
   a. AI tailors your resume to match the job description
   b. AI writes a custom cover letter
   c. Firefox opens LinkedIn → clicks Apply
   d. Easy Apply: agent fills multi-step form automatically
      External portal: agent detects ATS type and fills forms
   e. If manual step needed → yellow banner appears in chat
   f. Screenshot of confirmation page saved to screenshots/
   g. Application logged to applications.db
```

---

## API Endpoints

The web server exposes these REST endpoints alongside the WebSocket:

| Method | Path | Description |
|---|---|---|
| `GET` | `/` | Web chat UI |
| `POST` | `/upload` | Upload resume file (multipart/form-data) |
| `GET` | `/api/resumes` | List uploaded resumes |
| `GET` | `/api/screenshots` | List application screenshots |
| `GET` | `/screenshots/{file}` | Serve screenshot image |
| `WS` | `/ws` | WebSocket chat endpoint |

### WebSocket Message Protocol

**Client → Server:**
```json
{ "type": "message",    "text": "search for ML jobs in NYC" }
{ "type": "set_resume", "path": "resumes/original/resume.pdf" }
{ "type": "user_input", "text": "done" }
```

**Server → Client:**
```json
{ "type": "message",     "content": "Found 8 jobs..." }
{ "type": "result",      "content": "Applied to Google..." }
{ "type": "system",      "content": "Resume set to resume.pdf" }
{ "type": "status",      "content": "thinking" }
{ "type": "error",       "content": "AI error: ..." }
{ "type": "input_needed","content": "Complete the form in the browser..." }
{ "type": "screenshot",  "content": "file.png", "url": "/screenshots/file.png" }
```

---

## Screenshots

Every successful application saves a full-page screenshot:

```
screenshots/
├── 20260424_142301_Google_Principal_ML_Engineer.png
├── 20260424_143512_Meta_Senior_AI_Engineer.png
└── 20260424_150023_OpenAI_Research_Engineer.png
```

Thumbnails appear in the sidebar automatically. Click any thumbnail to open the full image.

---

## Application Tracker

All applications logged to `applications.db` (SQLite). View via web chat or CLI:

```bash
python main.py status
```

```
┌───┬──────────┬─────────────────────┬──────────┬───────────┬────────────┐
│ # │ Company  │ Role                │ Status   │ Platform  │ Applied    │
├───┼──────────┼─────────────────────┼──────────┼───────────┼────────────┤
│ 1 │ Google   │ Principal ML Eng... │ applied  │ linkedin  │ 2026-04-24 │
│ 2 │ Meta     │ Senior AI Engineer  │ applied  │ linkedin  │ 2026-04-24 │
└───┴──────────┴─────────────────────┴──────────┴───────────┴────────────┘
```

---

## Important Notes

- **LinkedIn ToS** — Automated job applications may violate LinkedIn's Terms of Service. Use responsibly and at your own risk.
- **CAPTCHA** — If LinkedIn shows a CAPTCHA, the Firefox window pauses. Complete it manually; the agent resumes automatically.
- **Review before submitting** — `AUTO_APPLY=false` (default) asks for confirmation before each job. Recommended until you trust the agent.
- **External portals** — iCIMS, SAP SuccessFactors, and Taleo require account creation. The agent pauses with a yellow banner so you can complete those steps manually.
- **Credentials security** — Never commit `.env` to version control. Add it to `.gitignore`.
- **Single user** — The web app is designed for personal use. Running multiple browser sessions simultaneously is not supported.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `ModuleNotFoundError` | Run `pip install -r requirements.txt` inside venv |
| Firefox not found | Run `playwright install firefox` |
| Port 8000 in use | Use `--port 8001` in the uvicorn command |
| LinkedIn login fails | Check credentials in `.env`; complete CAPTCHA manually if prompted |
| No jobs found | Adjust `JOB_TITLES` or `JOB_LOCATION` in `.env` |
| AI features not working | Check the API key matching your `LLM_MODEL` is set in `.env` |
| WebSocket disconnected | Refresh the browser page — it reconnects automatically |
| Screenshot not appearing | Check `screenshots/` directory exists (created automatically) |
