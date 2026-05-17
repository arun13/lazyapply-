import os
import llm_client
from pathlib import Path
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm

try:
    import PyPDF2
except ImportError:
    PyPDF2 = None

try:
    from docx import Document
except ImportError:
    Document = None

console = Console()

SYSTEM_PROMPT = """You are an expert resume coach specializing in AI/ML and software engineering roles,
with deep knowledge of EB-1A visa requirements. You review resumes and provide:
1. Specific improvement suggestions
2. Missing keywords for ATS systems
3. Quantification opportunities (add numbers/impact)
4. Formatting improvements
5. How well it supports EB-1A criteria (extraordinary ability evidence)

Be specific, actionable, and prioritized."""


def extract_text_from_pdf(path: str) -> str:
    if PyPDF2 is None:
        raise ImportError("PyPDF2 not installed. Run: pip install pypdf2")
    with open(path, "rb") as f:
        reader = PyPDF2.PdfReader(f)
        return "\n".join(page.extract_text() for page in reader.pages)


def extract_text_from_docx(path: str) -> str:
    if Document is None:
        raise ImportError("python-docx not installed. Run: pip install python-docx")
    doc = Document(path)
    return "\n".join(para.text for para in doc.paragraphs)


def extract_resume_text(resume_path: str) -> str:
    path = Path(resume_path)
    if not path.exists():
        raise FileNotFoundError(f"Resume not found: {resume_path}")

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return extract_text_from_pdf(resume_path)
    elif suffix in (".docx", ".doc"):
        return extract_text_from_docx(resume_path)
    elif suffix == ".txt":
        return path.read_text(encoding="utf-8")
    else:
        raise ValueError(f"Unsupported resume format: {suffix}. Use PDF, DOCX, or TXT.")


def analyze_resume(resume_path: str, target_role: str = None) -> dict:
    """Analyze resume and return suggestions using Claude."""
    console.print("\n[bold cyan]Analyzing your resume...[/bold cyan]")

    resume_text = extract_resume_text(resume_path)
    role_context = f"Target role: {target_role}" if target_role else "General AI/ML & Software Engineering roles"

    prompt = f"""Please analyze this resume for {role_context}.

RESUME:
{resume_text}

Provide:
1. **Overall Score** (1-10) with brief reasoning
2. **Top 5 Improvements** (most impactful first)
3. **Missing Keywords** for ATS (list 10-15 relevant terms)
4. **Quantification Gaps** (where to add numbers/metrics)
5. **EB-1A Evidence Gaps** (what's missing to show extraordinary ability)
6. **Improved Summary Section** (rewrite the professional summary)

Format your response clearly with these exact section headers."""

    analysis = llm_client.complete(prompt, system=SYSTEM_PROMPT, max_tokens=2000)

    console.print(Panel(analysis, title="[bold green]Resume Analysis[/bold green]", border_style="green"))

    output_path = Path(resume_path).parent / "resume_analysis.md"
    output_path.write_text(f"# Resume Analysis\n\n{analysis}", encoding="utf-8")
    console.print(f"[green]Analysis saved to {output_path}[/green]")

    return {"analysis": analysis, "resume_text": resume_text}
