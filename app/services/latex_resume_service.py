from __future__ import annotations

import hashlib
import logging
import math
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from app.core.config import get_settings
from app.services.ats_check import KeywordScorer, coverage, parse_check
from app.services.docx_resume_service import EntryMeta, EntryTitle, render_docx, validate_docx

logger = logging.getLogger(__name__)


# Bump whenever generated output changes so cached artefacts are not reused.
GENERATOR_VERSION = 3


class ResumeGenerationError(RuntimeError):
    """The verified profile could not be rendered into a validated one-page PDF."""


@dataclass(frozen=True)
class ResumeArtifact:
    latex_path: Path
    pdf_path: Path
    pdf_sha256: str
    page_count: int
    ats_validation: dict[str, Any]
    docx_path: Path | None = None
    keyword_coverage: dict[str, Any] = field(default_factory=dict)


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
        # Glyphs missing from Latin Modern would otherwise be silently dropped (e.g. "~10" -> "10").
        "\u223c": r"\textasciitilde{}",
        "\u2248": r"\textasciitilde{}",
        "\u00a0": " ",
        "\u2009": " ",
        "\u202f": " ",
        "\u2212": "-",
        "\u2011": "-",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(char, char) for char in text)



PAPERS = {
    "a4": {"latex": "a4paper", "width_pt": 595.2756, "height_pt": 841.8898, "label": "A4 portrait", "height_in": 11.69},
    "letter": {"latex": "letterpaper", "width_pt": 612.0, "height_pt": 792.0, "label": "US Letter portrait", "height_in": 11.0},
}
_US_STATES = (
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD "
    "TN TX UT VT VA WA WV WI WY DC ON BC AB QC NS NB MB SK NL PE"
).split()
_NORTH_AMERICA = re.compile(r"\b(united states|usa|u\.s\.a?\.?|canada)\b", re.IGNORECASE)
_STATE_SUFFIX = re.compile(r"(?:,\s*|\s)(" + "|".join(_US_STATES) + r")\b(?:\s*\d{5})?\s*(?:\(.*\))?$")

# Layouts tried in order; text stays verbatim and omitted facts are disclosed.
LAYOUTS = [
    ("10pt", False, {"max_bullets": 4, "max_skills": 60}),
    ("9.5pt", False, {"max_bullets": 4, "max_skills": 60}),
    ("9.5pt", True, {"max_bullets": 4, "max_skills": 60}),
    ("9.5pt", True, {"max_bullets": 3, "max_skills": 60}),
    ("9pt", True, {"max_bullets": 3, "max_skills": 60}),
    ("9pt", True, {"max_bullets": 2, "max_skills": 60}),
    ("9pt", True, {"max_bullets": 2, "max_skills": 45, "drop_summary": True}),
]
_layout_hint = 0  # layout that fit the previous job; guides the first attempt for borderline content


def _setting(name: str, default: Any) -> Any:
    return getattr(get_settings(), name, default)


def choose_paper(job: dict[str, Any], preference: str | None = None) -> str:
    preference = (preference or _setting("resume_paper_size", "auto")).lower()
    if preference in PAPERS:
        return preference
    location = str(job.get("location") or "")
    if _NORTH_AMERICA.search(location) or _STATE_SUFFIX.search(location.strip()):
        return "letter"
    return "a4"


def _tokens(value: str) -> set[str]:
    return {
        token.casefold()
        for token in re.findall(r"[A-Za-z][A-Za-z0-9+#.]{1,}", value or "")
        if token.casefold() not in {"and", "the", "with", "from", "for", "you", "your", "this", "that"}
    }


def _date_label(value: Any, date_format: str = "mon_yyyy") -> str:
    if not value:
        return ""
    parsed: date | datetime | None = None
    if isinstance(value, (date, datetime)):
        parsed = value
    elif isinstance(value, str):
        # Pydantic JSON snapshots store dates as ISO strings. Render month/year only;
        # the underlying source fact is unchanged.
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed = date.fromisoformat(value)
            except ValueError:
                return value
    else:
        return str(value)
    return parsed.strftime("%m/%Y" if date_format == "mm/yyyy" else "%b %Y")


def _period(item: dict[str, Any], date_format: str = "mon_yyyy") -> str:
    start = _date_label(item.get("start_date"), date_format)
    end = "Present" if item.get("is_current") else _date_label(item.get("end_date"), date_format)
    if start and end:
        return f"{start} - {end}"
    return start or end


def _relevance(text: str, job_tokens: set[str]) -> int:
    return len(_tokens(text) & job_tokens)


def _join(parts, sep: str) -> str:
    return sep.join(str(p).strip() for p in parts if str(p or "").strip())


def _display_url(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", url.strip()).rstrip("/")


def _pick_variant(base: str, variants: list[Any], scorer: KeywordScorer) -> str:
    """Choose among user-approved verbatim texts by keyword score; the base text wins ties."""
    candidates = [base] if base else []
    for variant in variants or []:
        text = str(variant.get("text") if isinstance(variant, dict) else "").strip()
        if text and text not in candidates:
            candidates.append(text)
    if not candidates:
        return ""
    return max(candidates, key=lambda text: (scorer.score(text), text == base))


@dataclass
class ResumeContent:
    sections: list[tuple[str, list[str]]]
    omitted: list[str]
    scorer: KeywordScorer
    paper: str = "a4"
    entries: list[tuple[str, str, str]] = field(default_factory=list)  # (title, where, dates) for parse checks


def build_resume_content(
    profile: dict[str, Any],
    job: dict[str, Any],
    *,
    boost: set[str] | None = None,
    date_format: str | None = None,
    max_bullets: int = 4,
    max_skills: int = 60,
    drop_summary: bool = False,
) -> ResumeContent:
    """Build content only from verified fields; ranking never writes or paraphrases claims."""
    date_format = date_format or _setting("resume_date_format", "mm/yyyy")
    personal = profile.get("personal") or {}
    scorer = KeywordScorer(profile, job, boost or ())
    rank = scorer.score
    sections: list[tuple[str, list[str]]] = []
    omitted: list[str] = []
    entries_for_check: list[tuple[str, str, str]] = []

    name = str(personal.get("full_name") or "").strip()
    if not name:
        raise ResumeGenerationError("Add your full name to the verified career profile before generating resumes.")
    headline = _pick_variant(
        str(profile.get("professional_headline") or "").strip(), profile.get("headline_variants") or [], scorer
    )

    contact = [str(personal.get(key) or "").strip() for key in ("email", "phone", "current_location")]
    link_values = [str(personal.get(key) or "").strip() for key in ("linkedin_url", "github_url", "portfolio_url")]
    link_values = [v for v in link_values if v]
    contact_line = "  |  ".join([v for v in contact if v] + [_display_url(v) for v in link_values])
    # Display text drops the scheme to save width; the PDF link keeps the full target.
    link_map = "\n".join(f"{_display_url(v)}\t{v}" for v in link_values)
    sections.append(("_header", [name, headline, contact_line, link_map]))

    summary = _pick_variant(
        str(profile.get("professional_summary") or "").strip(), profile.get("summary_variants") or [], scorer
    )
    if summary and not drop_summary:
        sections.append(("Summary", [summary]))
    elif summary:
        omitted.append(f"Summary: {summary[:100]}")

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
    # Skills are selected and ordered by weighted JD relevance; the wording is unchanged
    # except exact synonyms of a required JD term, e.g. "AWS (Amazon Web Services)".
    ordered_skills = sorted(enumerate(skills), key=lambda pair: (-rank(pair[1]), pair[0]))
    selected_skills = [scorer.alias_surface(skill) for _, skill in ordered_skills[:max_skills]]
    omitted.extend(f"Skill: {skill}" for _, skill in ordered_skills[max_skills:])
    skill_lines: list[str] = []
    groups = [g for g in (profile.get("skill_groups") or []) if isinstance(g, dict) and g.get("items")]
    if groups:
        # Keep the candidate's own grouping and wording; order groups and items by JD relevance.
        scored = []
        for position, group in enumerate(groups):
            items = [str(i).strip() for i in group["items"] if str(i).strip()]
            ranked_items = sorted(enumerate(items), key=lambda pair: (-rank(pair[1]), pair[0]))
            scored.append((-max((rank(i) for i in items), default=0), position, str(group.get("label") or "").strip(), ranked_items))
        scored.sort(key=lambda row: (row[0], row[1]))
        budget = max_skills
        for _, _, label, ranked_items in scored:
            kept = [scorer.alias_surface(item) for _, item in ranked_items[:max(budget, 0)]]
            omitted.extend(f"Skill: {item}" for _, item in ranked_items[max(budget, 0):])
            budget -= len(kept)
            if kept:
                skill_lines.append(f"{label}: " + ", ".join(kept) if label else ", ".join(kept))
    elif selected_skills:
        skill_lines = ["  |  ".join(selected_skills)]

    def _recency(entry: dict[str, Any]) -> str:
        if entry.get("is_current"):
            return "9999-12-31"
        return str(entry.get("end_date") or entry.get("start_date") or "")

    def build_entries(label: str, source_key: str, limit: int | None = None, chronological: bool = False) -> list[str]:
        entries = list(profile.get(source_key) or [])
        ranked = []
        for index, entry in enumerate(entries):
            entry = entry if isinstance(entry, dict) else {}
            evidence = " ".join([
                str(entry.get("title") or ""), str(entry.get("company") or ""),
                str(entry.get("summary") or ""), " ".join(str(x) for x in (entry.get("achievements") or [])),
                " ".join(str(x) for x in (entry.get("technologies") or [])),
            ])
            ranked.append((-rank(evidence), index, entry))
        ranked.sort(key=lambda row: (row[0], row[1]))
        lines: list[str] = []
        kept = ranked if limit is None else ranked[:limit]
        for _, _, dropped in (ranked[limit:] if limit is not None else []):
            omitted.append(f"{label}: {dropped.get('title') or dropped.get('name') or 'entry'}")
        if chronological:
            # Humans and ATS parsers expect reverse-chronological work history.
            kept = sorted(kept, key=lambda row: _recency(row[2]), reverse=True)
        for _, index, entry in kept:
            title = str(entry.get("title") or entry.get("name") or "").strip()
            company = str(entry.get("company") or "").strip()
            project_role = str(entry.get("role") or "").strip()
            if label == "Projects" and project_role:
                title = _join((title, project_role), " - ")
            where = _join((company, str(entry.get("location") or "").strip()), " | ")
            period = _period(entry, date_format)
            if title:
                lines.append(EntryTitle(title))
            meta = _join((where, period), " | ")
            if meta:
                lines.append(EntryMeta(meta))
            if title:
                entries_for_check.append((title, where, period))

            summary_text = str(entry.get("summary") or entry.get("description") or "").strip()
            evidence_source = entry.get("outcomes") if label == "Projects" else entry.get("achievements")
            evidence_items = [str(x).strip() for x in (evidence_source or []) if str(x).strip()]
            if summary_text and summary_text not in evidence_items:
                evidence_items.insert(0, summary_text)
            original_order = {t: i for i, t in enumerate(evidence_items)}
            # Keep source wording verbatim. Rank evidence, never generate or inflate it.
            evidence_items = [t for _, t in sorted(enumerate(evidence_items), key=lambda pair: (-rank(pair[1]), pair[0]))]
            chosen = evidence_items[:max_bullets]
            # Keep the candidate's own bullet order for the lines that survive.
            lines.extend(sorted(chosen, key=lambda t: original_order.get(t, 0)) if original_order else chosen)
            omitted.extend(f"{label} evidence: {t[:100]}" for t in evidence_items[max_bullets:])
            technologies = [str(x).strip() for x in (entry.get("technologies") or []) if str(x).strip()]
            if technologies:
                shown = technologies[:10]  # the candidate's own order
                tech_line = "Technologies: " + ", ".join(shown)
                if label == "Projects":
                    # Sits under the title, as on the source resume, not as a bullet.
                    position_after_title = max(i for i, l in enumerate(lines) if isinstance(l, EntryTitle)) + 1 if any(isinstance(l, EntryTitle) for l in lines) else len(lines)
                    lines.insert(position_after_title, EntryMeta(tech_line))
                else:
                    lines.append(tech_line)
                omitted.extend(f"Technology: {x}" for x in technologies[10:])
            project_url = str(entry.get("url") or "").strip() if label == "Projects" else ""
            if project_url:
                lines.append("Project URL: " + _display_url(project_url))
        return lines

    # Work experience has priority; internships share the standard "Experience" heading.
    experience_lines = build_entries("Experience", "work_experience", limit=5, chronological=True)
    experience_lines += build_entries("Internships", "internships", limit=1, chronological=True)
    if experience_lines:
        sections.append(("Experience", experience_lines))
    project_lines = build_entries("Projects", "projects", limit=3)
    if project_lines:
        sections.append(("Projects", project_lines))
    if skill_lines:
        sections.append(("Skills", skill_lines))

    education_lines: list[str] = []
    for entry in profile.get("education") or []:
        entry = entry if isinstance(entry, dict) else {}
        institution = str(entry.get("institution") or "").strip()
        degree = _join((str(entry.get("degree") or ""), str(entry.get("field_of_study") or "")), ", ")
        heading = degree or institution
        if heading:
            education_lines.append(EntryTitle(heading))
        dates = _join((_date_label(entry.get("start_date"), date_format), _date_label(entry.get("end_date"), date_format)), " - ")
        where = _join((institution if degree else "", str(entry.get("location") or "")), " | ")
        grade = str(entry.get("grade") or "").strip()
        if grade and not re.search(r"[A-Za-z]", grade):
            grade = f"Grade: {grade}"
        meta = _join((where, dates, grade), " | ")
        if meta:
            education_lines.append(EntryMeta(meta))
        if heading:
            entries_for_check.append((heading, where, dates))
        education_description = str(entry.get("description") or "").strip()
        if education_description:
            education_lines.append(education_description)
    if education_lines:
        sections.append(("Education", education_lines))

    certifications = []
    for entry in profile.get("certifications") or []:
        entry = entry if isinstance(entry, dict) else {}
        label = _join((str(entry.get("name") or ""), str(entry.get("issuer") or "")), " - ")
        period = _join((_date_label(entry.get("issue_date"), date_format), _date_label(entry.get("expiry_date"), date_format)), " - ")
        credential_id = str(entry.get("credential_id") or "").strip()
        credential_url = str(entry.get("credential_url") or "").strip()
        suffix = _join((period, f"ID: {credential_id}" if credential_id else "", _display_url(credential_url) if credential_url else ""), " | ")
        if label:
            certifications.append(_join((label, suffix), " | "))
    if certifications:
        sections.append(("Certifications", ["; ".join(certifications[:8])]))
        omitted.extend(f"Certification: {x}" for x in certifications[8:])

    languages = [str(x).strip() for x in (profile.get("languages") or []) if str(x).strip()]
    if languages:
        sections.append(("Languages", [", ".join(languages)]))

    if len(sections) <= 1:
        raise ResumeGenerationError("The verified profile does not contain enough structured experience, skills or education to create a resume. Add the missing facts; Home AI will not invent them.")
    return ResumeContent(sections, omitted, scorer, choose_paper(job), entries_for_check)


def build_resume_sections(profile: dict[str, Any], job: dict[str, Any]) -> tuple[list[tuple[str, list[str]]], list[str]]:
    content = build_resume_content(profile, job)
    return content.sections, content.omitted


def _section_text(sections: list[tuple[str, list[str]]]) -> str:
    return "\n".join(line for title, lines in sections if title != "_header" for line in lines) + "\n" + "\n".join(
        line for title, lines in sections if title == "_header" for line in lines[:3]
    )


def _pdf_safe(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9 .,'-]", "", value or "").strip()


def _href_escape(url: str) -> str | None:
    if any(ch in url for ch in "{}\\ \n\t"):
        return None
    return url.replace("%", r"\%").replace("#", r"\#")


def render_latex(
    sections: list[tuple[str, list[str]]],
    *,
    font_size: str = "10pt",
    compact: bool = False,
    paper: str = "a4",
    metadata: dict[str, str] | None = None,
) -> str:
    if font_size not in {"10pt", "9.5pt", "9pt"}:
        raise ValueError("Unsupported resume font size.")
    paper_key = paper if paper in PAPERS else "a4"
    paper_option = PAPERS[paper_key]["latex"]
    top = "0.45in" if compact else "0.55in"
    bottom = "0.45in" if compact else "0.55in"
    gap = "2pt" if compact else "4pt"  # space above each entry title
    chunks = [
        r"\documentclass[10pt," + paper_option + r"]{article}",
        r"\usepackage[" + paper_option + r",left=0.58in,right=0.58in,top=" + top + r",bottom=" + bottom + r"]{geometry}",
        r"\usepackage{fontspec}",
        r"\defaultfontfeatures{Ligatures=NoCommon}",
        r"\setmainfont{Latin Modern Roman}",
        r"\usepackage{enumitem}",
        r"\usepackage[hidelinks]{hyperref}",
        r"\usepackage{microtype}",
        r"\usepackage{titlesec}",
        r"\setlength{\parindent}{0pt}",
        r"\setlength{\parskip}{0pt}",
        r"\titleformat{\section}{\large\bfseries}{}{0em}{}[\titlerule]",
        r"\titlespacing*{\section}{0pt}{5pt}{2pt}" if compact else r"\titlespacing*{\section}{0pt}{7pt}{3pt}",
        r"\setlist[itemize]{leftmargin=1.1em,nosep,topsep=1pt,partopsep=0pt,parsep=0pt}",
        r"\pagestyle{empty}",
    ]
    if metadata:
        pairs = ",".join(
            f"{key}={{{_pdf_safe(value)}}}" for key, value in metadata.items() if _pdf_safe(value)
        )
        if pairs:
            chunks.append(r"\hypersetup{" + pairs + "}")
    chunks.append(r"\begin{document}")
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
                targets = dict(row.split("\t", 1) for row in (lines[3].split("\n") if len(lines) > 3 and lines[3] else []))
                parts = []
                for part in lines[2].split("  |  "):
                    target = _href_escape(targets.get(part, "")) if part in targets else None
                    parts.append(r"\href{" + target + "}{" + latex_escape(part) + "}" if target else latex_escape(part))
                chunks.append(r"{\small " + "  |  ".join(parts) + r"}\\")
            continue
        chunks.append(r"\section*{" + latex_escape(title) + r"}")
        if title in {"Skills", "Languages", "Summary", "Certifications"}:
            chunks.append("\\\\\n".join(latex_escape(line) for line in lines))
            continue
        open_list = False
        first_in_section = True
        for position, line in enumerate(lines):
            if isinstance(line, (EntryTitle, EntryMeta)):
                following = lines[position + 1] if position + 1 < len(lines) else None
                if open_list:
                    chunks.append(r"\end{itemize}")
                    open_list = False
                text = latex_escape(line)
                if isinstance(line, EntryTitle):
                    end = r"\\[0pt]" if isinstance(following, EntryMeta) else r"\par\nobreak"
                    chunks.append(r"\vspace{" + (r"0pt" if first_in_section else gap) + r"}\textbf{" + text + r"}" + end)
                else:
                    chunks.append(text + r"\par\nobreak")
                first_in_section = False
                continue
            if not open_list:
                chunks.append(r"\begin{itemize}")
                open_list = True
            chunks.append(r"\item " + latex_escape(line))
        if open_list:
            chunks.append(r"\end{itemize}")
    chunks.append(r"\end{document}")
    return "\n".join(chunks) + "\n"


def estimate_height_pt(sections: list[tuple[str, list[str]]], font_size: str, compact: bool) -> float:
    """Rough rendered height used only to skip layouts that obviously overflow."""
    size = float(font_size.removesuffix("pt"))
    line_pt = {"10pt": 12.0, "9.5pt": 11.0, "9pt": 10.5}[font_size]
    gap = 2.0 if compact else 4.0
    chars = 106 * 10.0 / size
    total = 46.0
    for title, lines in sections:
        if title == "_header":
            continue
        total += (25.0 if compact else 28.0)
        for line in lines:
            width = chars - (0 if isinstance(line, (EntryTitle, EntryMeta)) or title in {"Skills", "Languages", "Summary", "Certifications"} else 3)
            total += max(1, math.ceil(len(line) / width)) * line_pt + (0 if isinstance(line, EntryTitle) else gap * 0.5)
    return total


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


def _extract_text(pdf_path: Path) -> tuple[str, str]:
    """Return (text, extractor) as an ATS-style parser would see it."""
    poppler = shutil.which("pdftotext")
    if poppler:
        try:
            result = subprocess.run(
                [poppler, "-enc", "UTF-8", str(pdf_path), "-"],
                capture_output=True, text=True, timeout=20, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ResumeGenerationError("Poppler PDF text validation could not complete.") from exc
        if result.returncode != 0:
            raise ResumeGenerationError("Poppler could not extract selectable text from the generated PDF.")
        return result.stdout, "pdftotext"
    reader = PdfReader(str(pdf_path), strict=True)
    return "\n".join(page.extract_text() or "" for page in reader.pages), "pypdf"


def _check_pdf(pdf_path: Path, paper: str) -> tuple[int, str, str, float, float]:
    reader = PdfReader(str(pdf_path), strict=True)
    page_count = len(reader.pages)
    if page_count != 1:
        return page_count, "", "", 0.0, 0.0
    spec = PAPERS[paper]
    media = reader.pages[0].mediabox
    width, height = float(media.width), float(media.height)
    if abs(width - spec["width_pt"]) > 1.5 or abs(height - spec["height_pt"]) > 1.5:
        raise ResumeGenerationError(f"Generated PDF page dimensions are not {spec['label']}.")
    text, extractor = _extract_text(pdf_path)
    if len(text.strip()) < 80:
        raise ResumeGenerationError("Generated PDF has an insufficient selectable text layer.")
    return page_count, text, extractor, width, height


def generate_one_page_resume(profile: dict[str, Any], job: dict[str, Any], output_dir: Path) -> ResumeArtifact:
    global _layout_hint
    started = time.monotonic()
    settings = get_settings()
    engine = shutil.which(settings.resume_latex_engine)
    if not engine:
        raise ResumeGenerationError(f"LaTeX engine '{settings.resume_latex_engine}' is not installed. Install LuaLaTeX and retry.")
    base = build_resume_content(profile, job, **LAYOUTS[0][2])
    paper = base.paper
    # If backed JD keywords were pushed out by selection limits, boost them in every layout.
    first = coverage(_section_text(base.sections), base.scorer.keywords, profile)
    boost = {k.canonical for k in base.scorer.keywords if k.label in set(first.missing_backed)}
    cache: dict[int, ResumeContent] = {}

    def content_for(index: int) -> ResumeContent:
        if index not in cache:
            cache[index] = build_resume_content(profile, job, boost=boost, **LAYOUTS[index][2])
        return cache[index]

    personal = profile.get("personal") or {}
    name = str(personal.get("full_name") or "").strip()
    email = str(personal.get("email") or "").strip()
    phone = str(personal.get("phone") or "").strip()
    metadata = {"pdftitle": f"{name} - Resume", "pdfauthor": name, "pdfsubject": str(job.get("title") or "")}

    output_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    for directory in (output_dir, *list(output_dir.parents)[:2]):
        try:
            directory.chmod(0o700)
        except OSError:
            pass

    # Skip layouts that clearly cannot fit (estimate), start from the previous job's layout
    # only when this content is borderline for the larger one.
    start = 0
    for index, (size, compact, _) in enumerate(LAYOUTS):
        usable = (PAPERS[paper]["height_in"] - (0.9 if compact else 1.1)) * 72
        estimate = estimate_height_pt(content_for(index).sections, size, compact)
        if estimate > usable * 1.6:
            start = index + 1
        elif estimate > usable * 0.95 and index < _layout_hint:
            start = index + 1
        else:
            break
    start = min(start, len(LAYOUTS) - 1)

    last_issue = ""
    chosen_omitted: list[str] = []
    compiles = 0
    with tempfile.TemporaryDirectory(prefix="latex-build-", dir=str(output_dir)) as temp:
        build_dir = Path(temp)
        chosen_pdf: Path | None = None
        chosen_tex: Path | None = None
        selected_layout = None
        chosen_sections = base.sections
        content = base
        for index in range(start, len(LAYOUTS)):
            size, compact, _ = LAYOUTS[index]
            candidate = content_for(index)
            candidate_sections, candidate_omitted = candidate.sections, candidate.omitted
            tex = render_latex(candidate_sections, font_size=size, compact=compact, paper=paper, metadata=metadata)
            tex_path = build_dir / "resume.tex"
            tex_path.write_text(tex, encoding="utf-8")
            try:
                compiles += 1
                pdf_path, _ = _compile_once(engine, tex_path, settings.resume_latex_timeout_seconds)
                page_count, _, _, _, _ = _check_pdf(pdf_path, paper)
                if page_count == 1:
                    chosen_pdf, chosen_tex, selected_layout = pdf_path, tex_path, (size, compact)
                    chosen_omitted, chosen_sections, content = candidate_omitted, candidate_sections, candidate
                    _layout_hint = index
                    break
                last_issue = f"Layout {size} produced {page_count} pages."
            except ResumeGenerationError as exc:
                last_issue = str(exc)
                if "insufficient selectable text" in last_issue or index == len(LAYOUTS) - 1:
                    raise
        if chosen_pdf is None or chosen_tex is None or selected_layout is None:
            raise ResumeGenerationError(last_issue or f"Could not fit resume on exactly one {PAPERS[paper]['label']} page without going below 9pt.")
        final_tex = output_dir / "resume.tex"
        final_pdf = output_dir / "resume.pdf"
        final_tex.write_bytes(chosen_tex.read_bytes())
        final_pdf.write_bytes(chosen_pdf.read_bytes())

    def discard() -> None:
        final_pdf.unlink(missing_ok=True)
        final_tex.unlink(missing_ok=True)

    try:
        final_tex.chmod(0o600)
        final_pdf.chmod(0o600)
    except OSError:
        pass
    try:
        page_count, text, text_extractor, page_width_pt, page_height_pt = _check_pdf(final_pdf, paper)
    except ResumeGenerationError:
        discard()
        raise
    pdf_size = final_pdf.stat().st_size
    if page_count != 1 or not name or name.casefold() not in text.casefold():
        discard()
        raise ResumeGenerationError("Generated PDF failed page-count or candidate-name text-layer validation.")
    if email and email.casefold() not in text.casefold():
        discard()
        raise ResumeGenerationError("Generated PDF text extraction did not preserve the profile email address.")
    if pdf_size > 2_400_000:
        discard()
        raise ResumeGenerationError("Generated PDF exceeds the 2.4 MB target used to stay below Greenhouse's documented 2.5 MB parse limit.")

    headings = [title for title, _ in chosen_sections if title != "_header"]
    check = parse_check(
        text, name=name, email=email, phone=phone, headings=headings,
        entries=content.entries,
        expects_bullets=any(
            not isinstance(line, (EntryTitle, EntryMeta)) for title, lines in chosen_sections
            if title not in {"_header", "Skills", "Languages", "Summary", "Certifications"} for line in lines
        ),
    )
    if not check["passed"]:
        discard()
        raise ResumeGenerationError("ATS parse check failed: " + "; ".join(check["failures"]))

    keyword_result = coverage(text, content.scorer.keywords, profile).as_dict()
    digest = hashlib.sha256(final_pdf.read_bytes()).hexdigest()

    # DOCX twin from the same sections. A DOCX problem never blocks the PDF.
    docx_path: Path | None = output_dir / "resume.docx"
    docx_validation: dict[str, Any]
    try:
        render_docx(chosen_sections, docx_path, paper=paper, title=metadata["pdftitle"], author=name, subject=metadata["pdfsubject"])
        docx_validation = validate_docx(docx_path, name=name, email=email, headings=headings)
        if not docx_validation["passed"]:
            raise ResumeGenerationError("; ".join(docx_validation["failures"]))
        try:
            docx_path.chmod(0o600)
        except OSError:
            pass
    except Exception as exc:  # noqa: BLE001 - PDF is still valid
        logger.warning("DOCX twin skipped: %s", exc)
        if docx_path is not None:
            docx_path.unlink(missing_ok=True)
        docx_path = None
        docx_validation = {"passed": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}

    validation = {
        "page_count": page_count,
        "paper": PAPERS[paper]["label"],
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
        "parse_check": check,
        "docx_validation": docx_validation,
        "compile_count": compiles,
        "duration_seconds": round(time.monotonic() - started, 2),
        "layout_note": "ATS-readability checks passed (one page, single column, text-selectable). ATS parsing varies by vendor; no universal pass is guaranteed.",
    }
    logger.info("Resume generated: %d compile(s), %.1fs, layout %s", compiles, validation["duration_seconds"], selected_layout[0])
    return ResumeArtifact(final_tex, final_pdf, digest, page_count, validation, docx_path, keyword_result)
