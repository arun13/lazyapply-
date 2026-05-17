import os
import llm_client
from pathlib import Path
from rich.console import Console
from rich.panel import Panel
from reportlab.lib.pagesizes import LETTER
from reportlab.pdfgen import canvas
from reportlab.lib.utils import simpleSplit

console = Console()

ORIGINAL_DIR = Path(__file__).parent / "resumes" / "original"


def load_resume(resume_path: str = None) -> tuple[str, str]:
    """Read resume text from a PDF/TXT file. Auto-discovers first PDF in resumes/original/ if no path given.
    Returns (text, resolved_path)."""
    if resume_path:
        path = Path(resume_path)
    else:
        pdfs = list(ORIGINAL_DIR.glob("*.pdf")) + list(ORIGINAL_DIR.glob("*.PDF"))
        if not pdfs:
            raise FileNotFoundError(f"No PDF found in {ORIGINAL_DIR}. Add your resume there.")
        # Prefer files that look like resumes over cover letters
        resume_pdfs = [p for p in pdfs if "cover" not in p.name.lower()]
        path = resume_pdfs[0] if resume_pdfs else pdfs[0]
        console.print(f"[dim]Auto-detected resume: {path.name}[/dim]")

    if not path.exists():
        raise FileNotFoundError(f"Resume not found: {path}")

    if path.suffix.lower() == ".pdf":
        try:
            from PyPDF2 import PdfReader
            reader = PdfReader(str(path))
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except Exception as e:
            raise RuntimeError(f"Failed to read PDF {path}: {e}")
    else:
        text = path.read_text(encoding="utf-8")

    if not text.strip():
        raise ValueError(f"Resume at {path} appears empty or unreadable.")

    return text, str(path)

TAILOR_SYSTEM = """You are an expert resume writer specializing in AI/ML and software engineering.
Given a base resume and a job description, you tailor the resume to maximize ATS score and
relevance while keeping everything truthful and accurate. You reorder, rephrase, and emphasize
existing experience to match the job requirements. Never fabricate experience."""


def tailor_resume_for_job(
    base_resume_text: str,
    job_title: str,
    company: str,
    job_description: str,
) -> str:
    """Use Claude to tailor resume for a specific job."""
    console.print(f"\n[cyan]Tailoring resume for {job_title} at {company}...[/cyan]")

    prompt = f"""Tailor this resume for the following job posting. Keep all facts true but optimize for relevance.

JOB TITLE: {job_title}
COMPANY: {company}

JOB DESCRIPTION:
{job_description[:3000]}

BASE RESUME:
{base_resume_text[:3000]}

Instructions:
1. Rewrite the professional summary to directly address this role
2. Reorder bullet points to highlight most relevant experience first
3. Add keywords from the job description that are truthfully represented in the experience
4. Adjust skill emphasis to match what the role needs
5. Keep the same overall structure and all factual information intact

Output the complete tailored resume text, ready to use."""

    tailored = llm_client.complete(prompt, system=TAILOR_SYSTEM, max_tokens=3000)
    console.print(Panel(
        tailored[:500] + "...",
        title=f"[green]Tailored for {company}[/green]",
        border_style="green"
    ))
    return tailored


def save_tailored_resume(tailored_text: str, company: str, job_title: str, output_dir: str) -> str:
    """Save tailored resume as a PDF file."""
    safe_company = "".join(c for c in company if c.isalnum() or c in " _-").strip().replace(" ", "_")
    safe_title = "".join(c for c in job_title if c.isalnum() or c in " _-").strip().replace(" ", "_")
    filename = f"resume_{safe_company}_{safe_title}.pdf"
    output_path = Path(output_dir) / filename
    
    try:
        # Create PDF using reportlab
        c = canvas.Canvas(str(output_path), pagesize=LETTER)
        width, height = LETTER
        
        # Basic formatting
        c.setFont("Helvetica", 10)
        margin = 50
        y_position = height - margin
        line_height = 12
        
        lines = tailored_text.split('\n')
        for line in lines:
            if y_position < margin:
                c.showPage()
                y_position = height - margin
                c.setFont("Helvetica", 10)
            
            # Wrap text to fit page width
            wrapped_lines = simpleSplit(line, "Helvetica", 10, width - 2 * margin)
            for wrapped in wrapped_lines:
                c.drawString(margin, y_position, wrapped)
                y_position -= line_height
                if y_position < margin:
                    c.showPage()
                    y_position = height - margin
                    c.setFont("Helvetica", 10)
        
        c.save()
        console.print(f"[green]Tailored resume saved as PDF: {output_path}[/green]")
    except Exception as e:
        console.print(f"[yellow]PDF generation failed: {e}. Falling back to TXT.[/yellow]")
        filename_txt = filename.replace(".pdf", ".txt")
        output_path = Path(output_dir) / filename_txt
        output_path.write_text(tailored_text, encoding="utf-8")
        console.print(f"[green]Tailored resume saved as TXT: {output_path}[/green]")

    return str(output_path)


def generate_cover_letter(
    base_resume_text: str,
    job_title: str,
    company: str,
    job_description: str,
) -> str:
    """Generate a tailored cover letter using Claude."""
    console.print(f"\n[cyan]Generating cover letter for {company}...[/cyan]")

    prompt = f"""Write a compelling, concise cover letter (3 paragraphs max) for this job application.

JOB: {job_title} at {company}
JOB DESCRIPTION: {job_description[:2000]}
RESUME CONTEXT: {base_resume_text[:2000]}

Style: Professional, confident, specific. Mention 2-3 concrete achievements.
Do NOT use generic phrases like "I am excited" or "I believe I am a great fit".
Focus on value delivered, not enthusiasm."""

    return llm_client.complete(prompt, max_tokens=800)
