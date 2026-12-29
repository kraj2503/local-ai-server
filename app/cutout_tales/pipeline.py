"""Cutout Tales job runner: script -> narration -> timing -> shot spec -> render -> mixed MP4.

Jobs live on disk (<output_dir>/<job_id>/job.json plus artefacts), so no database migration is needed. One job renders
at a time (the host also runs the live service), at low CPU priority. The renderer is the standalone
tools/growkaz_cutout pipeline, executed with its own virtualenv.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.core.config import Settings
from app.cutout_tales.spec_builder import build_spec

logger = logging.getLogger(__name__)

JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_RUN_LOCK = asyncio.Lock()
_ACTIVE: set[str] = set()


class CutoutError(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def tool_python(settings: Settings) -> Path:
    return settings.cutout_tales_python or settings.cutout_tales_tool_dir / ".venv" / "bin" / "python"


def job_dir(settings: Settings, job_id: str) -> Path:
    if not JOB_ID_RE.match(job_id):
        raise CutoutError("Invalid job id.")
    return settings.cutout_tales_output_dir / job_id


def read_job(settings: Settings, job_id: str) -> dict[str, Any]:
    path = job_dir(settings, job_id) / "job.json"
    try:
        job = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise CutoutError("Cutout Tales job not found.") from exc
    if job.get("status") in {"queued", "running"} and job_id not in _ACTIVE:
        job.update(status="failed", error="Interrupted (the server restarted while this job was running).")
    return job


def _write_job(settings: Settings, job: dict[str, Any]) -> None:
    job["updated_at"] = _now()
    path = job_dir(settings, job["id"]) / "job.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(job, indent=2))
    tmp.replace(path)


def list_jobs(settings: Settings) -> list[dict[str, Any]]:
    root = settings.cutout_tales_output_dir
    if not root.is_dir():
        return []
    jobs = []
    for child in root.iterdir():
        if JOB_ID_RE.match(child.name):
            try:
                jobs.append(read_job(settings, child.name))
            except CutoutError:
                continue
    return sorted(jobs, key=lambda j: j.get("created_at", ""), reverse=True)


def artefact(settings: Settings, job_id: str, name: str) -> Path | None:
    path = job_dir(settings, job_id) / name
    return path if path.is_file() else None


def delete_job(settings: Settings, job_id: str) -> None:
    read_job(settings, job_id)
    if job_id in _ACTIVE:
        raise CutoutError("This job is still running.")
    shutil.rmtree(job_dir(settings, job_id), ignore_errors=True)


def split_paragraphs(script: str, max_sentences: int = 12) -> list[str]:
    """Blank-line paragraphs; a long paragraph is split so each narration part stays short."""
    paragraphs: list[str] = []
    for block in re.split(r"\n\s*\n", script.strip()):
        text = " ".join(block.split())
        if not text:
            continue
        sentences = re.split(r"(?<=[.?!”\"])\s+", text)
        if len(sentences) <= max_sentences:
            paragraphs.append(text)
            continue
        chunks = -(-len(sentences) // max_sentences)
        size = -(-len(sentences) // chunks)
        paragraphs += [" ".join(sentences[i : i + size]) for i in range(0, len(sentences), size)]
    return paragraphs


def create_job(settings: Settings, title: str, script: str, *, speed: float, use_llm: bool, use_music: bool) -> dict[str, Any]:
    paragraphs = split_paragraphs(script)
    if not paragraphs:
        raise CutoutError("The script is empty.")
    if len(script) > settings.cutout_tales_max_script_chars:
        raise CutoutError(f"The script is longer than {settings.cutout_tales_max_script_chars} characters.")
    job_id = uuid.uuid4().hex
    directory = job_dir(settings, job_id)
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "script.txt").write_text("\n\n".join(paragraphs) + "\n")
    job = {
        "id": job_id, "title": title.strip()[:120] or "Untitled", "status": "queued", "stage": "queued", "progress": 0,
        "error": None, "planner": None, "created_at": _now(), "updated_at": _now(), "parts": len(paragraphs),
        "speed": speed, "use_llm": use_llm, "use_music": use_music, "duration": None,
        "has_video": False, "has_preview": False,
    }
    _write_job(settings, job)
    return job


def readiness(settings: Settings) -> dict[str, Any]:
    """Cheap checks the UI shows so a missing dependency is a message, not a failed job."""
    problems: list[str] = []
    py = tool_python(settings)
    if not py.is_file():
        problems.append(f"Renderer virtualenv missing: {py}. See tools/growkaz_cutout/README.md.")
    else:
        probe = subprocess.run([str(py), "-c", "import cairo, numpy, PIL"], capture_output=True, text=True)
        if probe.returncode != 0:
            problems.append("Renderer libraries missing (pycairo, numpy, pillow) in the tool virtualenv.")
    if shutil.which("ffmpeg") is None:
        problems.append("ffmpeg is not installed.")
    if settings.cutout_tales_voice_engine == "piper":
        if not settings.story_studio_piper_executable.is_file() or not settings.story_studio_voice_model.is_file():
            problems.append("Piper narration is not available (check the Story Studio voice settings).")
    elif not settings.cutout_tales_kokoro_dir or not settings.cutout_tales_kokoro_dir.is_dir():
        problems.append("Kokoro model directory is not configured.")
    if not settings.cutout_tales_output_dir.parent.exists():
        problems.append(f"Output location does not exist: {settings.cutout_tales_output_dir.parent}")
    return {"ready": not problems, "problems": problems, "voice_engine": settings.cutout_tales_voice_engine,
            "llm_model": settings.cutout_tales_llm_model, "music": bool(settings.cutout_tales_music_path)}


async def _run(settings: Settings, job: dict[str, Any], argv: list[str], *, extra_env: dict[str, str] | None = None) -> str:
    directory = job_dir(settings, job["id"])
    env = dict(os.environ, GROWKAZ_JOBS=str(max(1, (os.cpu_count() or 2) // 2)), **(extra_env or {}))
    proc = await asyncio.create_subprocess_exec(
        *argv, cwd=directory, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        preexec_fn=lambda: os.nice(10),
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=settings.cutout_tales_stage_timeout_seconds)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise CutoutError(f"Stage '{job['stage']}' timed out.") from None
    text = out.decode(errors="replace")
    (directory / "log.txt").open("a").write(f"\n$ {' '.join(argv)}\n{text}")
    if proc.returncode != 0:
        tail = " ".join(text.strip().splitlines()[-3:])[:400]
        raise CutoutError(f"Stage '{job['stage']}' failed: {tail}")
    return text


def _llm(settings: Settings):
    async def call(prompt: str) -> str:
        async with httpx.AsyncClient(timeout=300) as client:
            response = await client.post(
                f"{settings.ollama_base_url}/api/chat",
                json={
                    "model": settings.cutout_tales_llm_model, "stream": False, "format": "json", "think": False,
                    "messages": [{"role": "user", "content": prompt}],
                    "options": {"temperature": 0.4, "num_ctx": 8192, "num_predict": 4000},
                },
            )
            response.raise_for_status()
            return response.json()["message"]["content"]
    return call


async def run_job(settings: Settings, job_id: str) -> None:
    _ACTIVE.add(job_id)
    try:
        async with _RUN_LOCK:
            job = read_job(settings, job_id)
            try:
                await _run_stages(settings, job)
            except Exception as exc:  # noqa: BLE001 - record any failure on the job
                logger.exception("Cutout Tales job %s failed", job_id)
                job.update(status="failed", error=str(exc)[:500])
                _write_job(settings, job)
    finally:
        _ACTIVE.discard(job_id)


async def _stage(settings: Settings, job: dict[str, Any], stage: str, progress: int) -> None:
    job.update(status="running", stage=stage, progress=progress)
    _write_job(settings, job)


async def _run_stages(settings: Settings, job: dict[str, Any]) -> None:
    directory = job_dir(settings, job["id"])
    py, tools = str(tool_python(settings)), settings.cutout_tales_tool_dir
    paragraphs = (directory / "script.txt").read_text().strip().split("\n\n")
    n = len(paragraphs)

    await _stage(settings, job, "narration", 5)
    if settings.cutout_tales_voice_engine == "piper":
        await _run(settings, job, [py, str(tools / "scripts" / "voice_piper.py"), "script.txt",
                                   "--piper", str(settings.story_studio_piper_executable),
                                   "--model", str(settings.story_studio_voice_model), "--speed", str(job["speed"])])
    else:
        await _run(settings, job, [py, str(tools / "scripts" / "voice.py"), "script.txt",
                                   "--voice", settings.cutout_tales_kokoro_voice, "--speed", str(job["speed"])],
                   extra_env={"KOKORO_DIR": str(settings.cutout_tales_kokoro_dir)})
    wavs = [f"voice/part{i}.wav" for i in range(1, n + 1)]

    await _stage(settings, job, "timing", 22)
    (directory / "align_script.txt").write_text("\n".join(paragraphs) + "\n")  # align.py wants one paragraph per line
    await _run(settings, job, [py, str(tools / "scripts" / "align.py"), "align_script.txt", *wavs])
    timing_path = directory / "timing.json"
    if not timing_path.is_file():
        raise CutoutError("Timing step produced no timing.json.")
    timing = json.loads(timing_path.read_text())

    await _stage(settings, job, "planning shots", 32)
    spec, planner = await build_spec(timing, job["title"], _llm(settings) if job["use_llm"] else None)
    (directory / "spec.json").write_text(json.dumps(spec, indent=2))
    job["planner"] = planner
    job["duration"] = round(sum(part[-1]["t1"] for part in timing), 1)

    env = {"SPEC": str(directory / "spec.json"), "TIMING": str(timing_path)}
    renderer = str(tools / "scripts" / "spec_explainer.py")
    await _stage(settings, job, "preview", 40)
    await _run(settings, job, [py, renderer, "1", "qc"], extra_env=env)
    if (directory / "qc1.jpg").is_file():
        job["has_preview"] = True
        _write_job(settings, job)

    for i in range(1, n + 1):
        await _stage(settings, job, f"rendering part {i} of {n}", 45 + int(40 * (i - 1) / n))
        await _run(settings, job, [py, renderer, str(i), "full"], extra_env=env)

    await _stage(settings, job, "sound and mix", 88)
    await _run(settings, job, [py, str(tools / "scripts" / "sfx.py"), renderer], extra_env=env)
    parts_video = [f"part{i}_video.mp4" for i in range(1, n + 1)]
    (directory / "video_list.txt").write_text("".join(f"file '{p}'\n" for p in parts_video))
    (directory / "voice_list.txt").write_text("".join(f"file '{w}'\n" for w in wavs))
    await _run(settings, job, ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", "video_list.txt", "-c", "copy", "video_all.mp4"])
    await _run(settings, job, ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", "voice_list.txt", "-c", "copy", "voice_all.wav"])
    mix = [py, str(tools / "scripts" / "mix.py"), "video_all.mp4", "final.mp4", "--voice", "voice_all.wav", "--sfx", "sfx.wav"]
    if job["use_music"] and settings.cutout_tales_music_path and settings.cutout_tales_music_path.is_file():
        mix += ["--music", str(settings.cutout_tales_music_path)]
    await _run(settings, job, mix)
    for temp in parts_video + ["video_all.mp4", "voice_all.wav"]:
        (directory / temp).unlink(missing_ok=True)

    job.update(status="succeeded", stage="done", progress=100, error=None, has_video=True)
    _write_job(settings, job)
