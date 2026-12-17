from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from app.core.config import get_settings


class ResumeGenerationError(RuntimeError):
    """The verified profile could not be rendered into a validated A4 PDF."""


@dataclass(frozen=True)
class ResumeArtifact:
    latex_path: Path
    pdf_path: Path
    pdf_sha256: str
    page_count: int
    ats_validation: dict[str, Any]


def latex_escape(value: Any) -> str:
    """Escape user-owned text for LaTeX without changing its wording."""
    text = str(value or "")
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(char, char) for char in text)


def _tokens(value: str) -> set[str]:
    return {
        token.casefold()
        for token in re.findall(r"[A-Za-z][A-Za-z0-9+#.]{1,}", value or "")
        if token.casefold() not in {"and", "the", "with", "from", "for", "you", "your", "this", "that"}
    }


def _date_label(value: Any) -> str:
    if not value:
        return ""
    if isinstance(value, (date, datetime)):
        return value.strftime("%b %Y")
    if isinstance(value, str):
        # Pydantic JSON snapshots store dates as ISO strings. Render a readable
        # month/year without changing the underlying source fact.
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.strftime("%b %Y")
        except ValueError:
            try:
                return date.fromisoformat(value).strftime("%b %Y")
            except ValueError:
                return value
    return str(value)


def _period(item: dict[str, Any]) -> str:
    start = _date_label(item.get("start_date"))
    end = "Present" if item.get("is_current") else _date_label(item.get("end_date"))
    if start and end:
        return f"{start} – {end}"
    return start or end


def _relevance(text: str, job_tokens: set[str]) -> int:
    own = _tokens(text)
    return len(own & job_tokens)


def build_resume_sections(profile: dict[str, Any], job: dict[str, Any]) -> tuple[list[tuple[str, list[str]]], list[str]]:
    """Build content only from verified fields; ranking never writes or paraphrases claims."""
    personal = profile.get("personal") or {}
    job_context = " ".join(str(job.get(key) or "") for key in ("title", "description"))
    job_context += " " + " ".join(str(x) for x in (job.get("required_skills") or []))
    job_tokens = _tokens(job_context)
    sections: list[tuple[str, list[str]]] = []
    omitted: list[str] = []

    name = str(personal.get("full_name") or "").strip()
    headline = str(profile.get("professional_headline") or "").strip()
    if not name:
        raise ResumeGenerationError("Add your full name to the verified career profile before generating resumes.")

    contact = [str(personal.get(key) or "").strip() for key in ("email", "phone", "current_location")]
    links = [str(personal.get(key) or "").strip() for key in ("linkedin_url", "github_url", "portfolio_url")]
    contact_line = "  |  ".join(value for value in contact + links if value)
    sections.append(("_header", [name, headline, contact_line]))

    summary = str(profile.get("professional_summary") or "").strip()
    if summary:
        sections.append(("Professional Summary", [summary]))

    # Keep both explicitly listed skills and technologies recorded against real
    # experience/projects. This mirrors the existing matcher's evidence sources.
    skills: list[str] = []
    seen_skills: set[str] = set()
    for value in (profile.get("skills") or []):
        candidate = str(value).strip()
        if candidate and candidate.casefold() not in seen_skills:
            skills.append(candidate)
            seen_skills.add(candidate.casefold())
    for section_name in ("work_experience", "internships", "projects"):
        for entry in (profile.get(section_name) or []):
            if not isinstance(entry, dict):
                continue
            for value in (entry.get("technologies") or []):
                candidate = str(value).strip()
                if candidate and candidate.casefold() not in seen_skills:
                    skills.append(candidate)
                    seen_skills.add(candidate.casefold())
    # Skills are selected and ordered by overlap; the source wording is unchanged.
    skills = sorted(enumerate(skills), key=lambda pair: (-_relevance(pair[1], job_tokens), pair[0]))
    selected_skills = [skill for _, skill in skills]

    def build_experience(label: str, source_key: str, limit: int | None = None) -> None:
        entries = list(profile.get(source_key) or [])
        ranked = []
        for index, entry in enumerate(entries):
            entry = entry if isinstance(entry, dict) else {}
            evidence = " ".join([
                str(entry.get("title") or ""), str(entry.get("company") or ""),
                str(entry.get("summary") or ""), " ".join(str(x) for x in (entry.get("achievements") or [])),
                " ".join(str(x) for x in (entry.get("technologies") or [])),
            ])
            ranked.append((-_relevance(evidence, job_tokens), index, entry))
        ranked.sort(key=lambda row: (row[0], row[1]))
        lines: list[str] = []
        for rank, (_, index, entry) in enumerate(ranked):
            if limit is not None and rank >= limit:
                omitted.append(f"{label}: {entry.get('title') or entry.get('name') or 'entry'}")
                continue
            primary_title = str(entry.get("title") or entry.get("name") or "").strip()
            company_or_role = str(entry.get("company") or "").strip()
            project_role = str(entry.get("role") or "").strip()
            if label == "Projects" and project_role:
                primary_title = " — ".join(part for part in (primary_title, project_role) if part)
            title_company = " — ".join(part for part in (primary_title, company_or_role) if part)
            institution = str(entry.get("institution") or "").strip()
            if institution:
                title_company = " — ".join(part for part in (title_company, institution) if part)
            if title_company:
                lines.append(title_company)
            meta = " | ".join(part for part in (str(entry.get("location") or "").strip(), _period(entry)) if part)
            if meta:
                lines.append(meta)

            summary_text = str(entry.get("summary") or entry.get("description") or "").strip()
            evidence_source = entry.get("outcomes") if label == "Projects" else entry.get("achievements")
            evidence_items = [str(x).strip() for x in (evidence_source or []) if str(x).strip()]
            if summary_text and summary_text not in evidence_items:
                evidence_items.insert(0, summary_text)
            # Keep source wording verbatim. Rank evidence, never generate or inflate it.
            evidence_items = sorted(enumerate(evidence_items), key=lambda pair: (-_relevance(pair[1], job_tokens), pair[0]))
            for _, evidence in evidence_items:
                lines.append(evidence)
            technologies = [str(x).strip() for x in (entry.get("technologies") or []) if str(x).strip()]
            if technologies:
                lines.append("Technologies: " + ", ".join(technologies))
            project_url = str(entry.get("url") or "").strip() if label == "Projects" else ""
            if project_url:
                lines.append("Project URL: " + project_url)
        if lines:
            sections.append((label, lines))

    # Work experience has priority over projects and internships.
    build_experience("Experience", "work_experience")
    build_experience("Projects", "projects")
    build_experience("Internships", "internships")
    if selected_skills:
        sections.append(("Skills", ["  |  ".join(selected_skills)]))

    education_lines: list[str] = []
    for entry in profile.get("education") or []:
        entry = entry if isinstance(entry, dict) else {}
        institution = str(entry.get("institution") or "").strip()
        degree = " — ".join(part for part in (str(entry.get("degree") or "").strip(), str(entry.get("field_of_study") or "").strip()) if part)
        label = " — ".join(part for part in (degree, institution) if part)
        if label:
            education_lines.append(label)
        education_meta = " | ".join(part for part in (
            str(entry.get("location") or "").strip(),
            " – ".join(part for part in (_date_label(entry.get("start_date")), _date_label(entry.get("end_date"))) if part),
        ) if part)
        if education_meta:
            education_lines.append(education_meta)
        grade = str(entry.get("grade") or "").strip()
        if grade:
            education_lines.append(grade)
        education_description = str(entry.get("description") or "").strip()
        if education_description:
            education_lines.append(education_description)
    if education_lines:
        sections.append(("Education", education_lines))

    certifications = []
    for entry in profile.get("certifications") or []:
        entry = entry if isinstance(entry, dict) else {}
        label = " — ".join(part for part in (str(entry.get("name") or "").strip(), str(entry.get("issuer") or "").strip()) if part)
        date_label = _date_label(entry.get("issue_date"))
        expiry_label = _date_label(entry.get("expiry_date"))
        period = " – ".join(part for part in (date_label, expiry_label) if part)
        credential_id = str(entry.get("credential_id") or "").strip()
        credential_url = str(entry.get("credential_url") or "").strip()
        suffix = " | ".join(part for part in (period, f"ID: {credential_id}" if credential_id else "", credential_url) if part)
        if label:
            certifications.append(" — ".join(part for part in (label, suffix) if part))
    if certifications:
        sections.append(("Certifications", certifications))

    languages = [str(x).strip() for x in (profile.get("languages") or []) if str(x).strip()]
    if languages:
        sections.append(("Languages", [", ".join(languages)]))

    source_text = str(profile.get("master_resume_text") or "").strip()
    if source_text:
        existing_exact = {
            line.strip().casefold()
            for _, lines in sections
            for line in lines
            if line.strip()
        }
        additional = []
        for paragraph in re.split(r"\n\s*\n", source_text):
            paragraph = paragraph.strip()
            if paragraph and paragraph.casefold() not in existing_exact:
                additional.append(paragraph)
        if additional:
            sections.append(("Additional Verified Details", additional))

    if len(sections) <= 1:
        raise ResumeGenerationError("The verified profile does not contain enough structured experience, skills or education to create a resume. Add the missing facts; Home AI will not invent them.")
    return sections, omitted


def render_latex(sections: list[tuple[str, list[str]]], *, font_size: str = "10pt", compact: bool = False) -> str:
    if font_size != "10pt":
        raise ValueError("Unsupported resume font size.")
    top = "0.45in" if compact else "0.55in"
    bottom = "0.45in" if compact else "0.55in"
    gap = "2pt" if compact else "4pt"
    chunks = [
        r"\documentclass[10pt,a4paper]{article}",
        r"\usepackage[a4paper,left=0.58in,right=0.58in,top=" + top + r",bottom=" + bottom + r"]{geometry}",
        r"\usepackage{fontspec}",
        r"\defaultfontfeatures{Ligatures=NoCommon}",
        r"\setmainfont{Latin Modern Roman}",
        r"\usepackage{enumitem}",
        r"\usepackage[hidelinks]{hyperref}",
        r"\usepackage{microtype}",
        r"\usepackage{titlesec}",
        r"\setlength{\parindent}{0pt}",
        r"\setlength{\parskip}{" + gap + r"}",
        r"\titleformat{\section}{\large\bfseries}{}{0em}{}[\titlerule]",
        r"\titlespacing*{\section}{0pt}{5pt}{2pt}" if compact else r"\titlespacing*{\section}{0pt}{7pt}{3pt}",
        r"\setlist[itemize]{leftmargin=1.1em,nosep,topsep=1pt,partopsep=0pt}",
        r"\pagestyle{empty}",
        r"\begin{document}",
    ]
    if font_size != "10pt":
        baseline = "11pt" if font_size == "9.5pt" else "10.5pt"
        chunks.append(r"\fontsize{" + font_size + r"}{" + baseline + r"}\selectfont")
    for title, lines in sections:
        if title == "_header":
            if not lines:
                continue
            chunks.append(r"{\LARGE\textbf{" + latex_escape(lines[0]) + r"}}\\[-1pt]")
            if len(lines) > 1 and lines[1]:
                chunks.append(r"{\normalsize " + latex_escape(lines[1]) + r"}\\")
            if len(lines) > 2 and lines[2]:
                chunks.append(r"{\small " + latex_escape(lines[2]) + r"}\\")
            continue
        chunks.append(r"\section*{" + latex_escape(title) + r"}")
        if title in {"Skills", "Languages", "Professional Summary"}:
            chunks.append(latex_escape("\n".join(lines)))
        else:
            chunks.append(r"\begin{itemize}")
            for line in lines:
                chunks.append(r"\item " + latex_escape(line))
            chunks.append(r"\end{itemize}")
    chunks.append(r"\end{document}")
    return "\n".join(chunks) + "\n"


def _compile_once(engine: str, tex_path: Path, timeout: int) -> tuple[Path, str]:
    workdir = tex_path.parent
    command = [
        engine, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error",
        "-no-shell-escape", f"-output-directory={workdir}", str(tex_path),
    ]
    try:
        result = subprocess.run(command, cwd=workdir, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ResumeGenerationError(f"LaTeX compilation exceeded {timeout} seconds.") from exc
    except OSError as exc:
        raise ResumeGenerationError(f"Could not launch LaTeX engine: {exc}") from exc
    pdf_path = workdir / f"{tex_path.stem}.pdf"
    if result.returncode != 0 or not pdf_path.is_file():
        detail = (result.stdout + "\n" + result.stderr)[-2500:]
        raise ResumeGenerationError("LaTeX compilation failed. " + detail)
    return pdf_path, result.stdout[-1000:]


def _compact_sections(
    sections: list[tuple[str, list[str]]],
    omitted: list[str],
    *,
    max_skills: int = 22,
    drop_summary: bool = False,
) -> tuple[list[tuple[str, list[str]]], list[str]]:
    compacted: list[tuple[str, list[str]]] = []
    all_omitted = list(omitted)
    for title, lines in sections:
        values = list(lines)
        if title == "Professional Summary" and drop_summary:
            all_omitted.extend(f"Summary: {line[:100]}" for line in values)
            continue
        if title == "Skills" and values:
            # Skills are stored as one exact delimiter-separated field in the rendered section.
            candidates = [part.strip() for part in values[0].split("  |  ") if part.strip()]
            if len(candidates) > max_skills:
                all_omitted.extend(f"Skill: {part}" for part in candidates[max_skills:])
                values = ["  |  ".join(candidates[:max_skills])]
        # Do not truncate multi-line experience/project records mid-entry.
        # Selection limits are applied per complete profile entry in build_resume_sections.
        if values:
            compacted.append((title, values))
    return compacted, all_omitted


def generate_multi_page_resume(profile: dict[str, Any], job: dict[str, Any], output_dir: Path) -> ResumeArtifact:
    settings = get_settings()
    engine = shutil.which(settings.resume_latex_engine)
    if not engine:
        raise ResumeGenerationError(f"LaTeX engine '{settings.resume_latex_engine}' is not installed. Install LuaLaTeX and retry.")
    sections, original_omitted = build_resume_sections(profile, job)
    output_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    for directory in (output_dir, *list(output_dir.parents)[:2]):
        try:
            directory.chmod(0o700)
        except OSError:
            pass

    # Escalate compression only as needed. Text remains verbatim; omitted facts are disclosed.
    attempts = [("10pt", False, {})]
    last_issue = ""
    chosen_omitted: list[str] = []
    with tempfile.TemporaryDirectory(prefix="latex-build-", dir=str(output_dir)) as temp:
        build_dir = Path(temp)
        chosen_pdf: Path | None = None
        chosen_tex: Path | None = None
        selected_layout = None
        for index, (size, compact, trim_options) in enumerate(attempts):
            candidate_sections, candidate_omitted = _compact_sections(sections, original_omitted, **trim_options)
            tex = render_latex(candidate_sections, font_size=size, compact=compact)
            tex_path = build_dir / "resume.tex"
            tex_path.write_text(tex, encoding="utf-8")
            try:
                pdf_path, _ = _compile_once(engine, tex_path, settings.resume_latex_timeout_seconds)
                reader = PdfReader(str(pdf_path), strict=True)
                page_count = len(reader.pages)
                if page_count >= 1:
                    expected_a4_width_pt = 595.2756
                    expected_a4_height_pt = 841.8898
                    for page in reader.pages:
                        media = page.mediabox
                        if abs(float(media.width) - expected_a4_width_pt) > 1.5 or abs(float(media.height) - expected_a4_height_pt) > 1.5:
                            raise ResumeGenerationError("Generated PDF page dimensions are not A4 portrait.")
                    page_width_pt = float(reader.pages[0].mediabox.width)
                    page_height_pt = float(reader.pages[0].mediabox.height)
                    extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
                    if len(extracted.strip()) < 80:
                        raise ResumeGenerationError("Generated PDF has an insufficient selectable text layer.")
                    poppler = shutil.which("pdftotext")
                    if poppler:
                        try:
                            text_result = subprocess.run(
                                [poppler, "-enc", "UTF-8", str(pdf_path), "-"],
                                capture_output=True, text=True, timeout=20, check=False,
                            )
                        except (OSError, subprocess.TimeoutExpired) as exc:
                            raise ResumeGenerationError("Poppler PDF text validation could not complete.") from exc
                        if text_result.returncode != 0:
                            raise ResumeGenerationError("Poppler could not extract selectable text from the generated PDF.")
                        extracted = text_result.stdout
                    selected_text_extractor = "pdftotext" if poppler else "pypdf"
                    if len(extracted.strip()) < 80:
                        raise ResumeGenerationError("Generated PDF has an insufficient ATS-readable text layer.")
                    chosen_pdf, chosen_tex, selected_layout = pdf_path, tex_path, (size, compact)
                    chosen_omitted = candidate_omitted
                    break
                last_issue = f"Layout {size} produced {page_count} pages."
            except ResumeGenerationError as exc:
                last_issue = str(exc)
                if "insufficient selectable text" in last_issue:
                    raise
                if index == len(attempts) - 1:
                    raise
        if chosen_pdf is None or chosen_tex is None or selected_layout is None:
            raise ResumeGenerationError(last_issue or "Could not compile a valid A4 PDF.")
        final_tex = output_dir / "resume.tex"
        final_pdf = output_dir / "resume.pdf"
        final_tex.write_bytes(chosen_tex.read_bytes())
        final_pdf.write_bytes(chosen_pdf.read_bytes())

    try:
        final_tex.chmod(0o600)
        final_pdf.chmod(0o600)
    except OSError:
        pass
    reader = PdfReader(str(final_pdf), strict=True)
    page_count = len(reader.pages)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    text_extractor = "pypdf"
    poppler = shutil.which("pdftotext")
    if poppler:
        text_result = subprocess.run(
            [poppler, "-enc", "UTF-8", str(final_pdf), "-"],
            capture_output=True, text=True, timeout=20, check=False,
        )
        if text_result.returncode != 0:
            final_pdf.unlink(missing_ok=True)
            final_tex.unlink(missing_ok=True)
            raise ResumeGenerationError("Final ATS text extraction check failed.")
        text = text_result.stdout
        text_extractor = "pdftotext"
    name = str((profile.get("personal") or {}).get("full_name") or "").strip()
    email = str((profile.get("personal") or {}).get("email") or "").strip()
    pdf_size = final_pdf.stat().st_size
    final_media = reader.pages[0].mediabox if page_count >= 1 else None
    page_width_pt = float(final_media.width) if final_media is not None else 0.0
    page_height_pt = float(final_media.height) if final_media is not None else 0.0
    is_a4_portrait = (
        page_count >= 1
        and abs(page_width_pt - 595.2756) <= 1.5
        and abs(page_height_pt - 841.8898) <= 1.5
    )
    if page_count < 1 or not is_a4_portrait or not name or name.casefold() not in text.casefold():
        final_pdf.unlink(missing_ok=True)
        final_tex.unlink(missing_ok=True)
        raise ResumeGenerationError("Generated PDF failed page-count or candidate-name text-layer validation.")
    if email and email.casefold() not in text.casefold():
        final_pdf.unlink(missing_ok=True)
        final_tex.unlink(missing_ok=True)
        raise ResumeGenerationError("Generated PDF text extraction did not preserve the profile email address.")
    if pdf_size > 2_400_000:
        final_pdf.unlink(missing_ok=True)
        final_tex.unlink(missing_ok=True)
        raise ResumeGenerationError("Generated PDF exceeds the 2.4 MB target used to stay below Greenhouse's documented 2.5 MB parse limit.")
    digest = hashlib.sha256(final_pdf.read_bytes()).hexdigest()
    validation = {
        "page_count": page_count,
        "paper": "A4 portrait",
        "page_width_pt": round(page_width_pt, 2),
        "page_height_pt": round(page_height_pt, 2),
        "engine": Path(engine).name,
        "font_size": selected_layout[0],
        "single_column": True,
        "selectable_text": True,
        "text_extractor": text_extractor,
        "pdf_size_bytes": pdf_size,
        "candidate_name_extracted": True,
        "contact_email_extracted": bool(email),
        "contains_tables": False,
        "contains_images": False,
        "omitted_evidence_count": len(chosen_omitted),
        "omitted_evidence_preview": chosen_omitted[:12],
        "layout_note": "A multi-page-capable, single-column, text-selectable layout. All verified source facts are retained; ATS parsing varies by vendor.",
    }
    return ResumeArtifact(final_tex, final_pdf, digest, page_count, validation)


# Backward-compatible alias for existing V1 callers.
def generate_one_page_resume(profile: dict[str, Any], job: dict[str, Any], output_dir: Path) -> ResumeArtifact:
    return generate_multi_page_resume(profile, job, output_dir)
