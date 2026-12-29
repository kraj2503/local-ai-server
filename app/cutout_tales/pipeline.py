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
from app.cutout_tales.script_parser import ScriptError, parse_script, story_json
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


TEMPLATES = {"vault": "The Vault (hand-crafted reel)"}


def create_job(settings: Settings, title: str, script: str, *, speed: float, use_llm: bool, music: str, orientation: str, template: str | None = None, ending: str = "none") -> dict[str, Any]:
    if template is not None and template not in TEMPLATES:
        raise CutoutError("Unknown template.")
    if template == "vault":  # fixed, hand-crafted shots; the story file is the script
        script = (settings.cutout_tales_tool_dir / "examples" / "vault_story.json").read_text()
        lines, cast = [], {}
        orientation, music, speed, use_llm = "vertical", "suspense", 1.0, False
        title = title.strip() or TEMPLATES["vault"]
    else:
        if len(script) > settings.cutout_tales_max_script_chars:
            raise CutoutError(f"The script is longer than {settings.cutout_tales_max_script_chars} characters.")
        try:
            lines, cast = parse_script(script)
        except ScriptError as exc:
            raise CutoutError(str(exc)) from exc
    job_id = uuid.uuid4().hex
    directory = job_dir(settings, job_id)
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "script.txt").write_text(script.strip() + "\n")
    job = {
        "id": job_id, "title": title.strip()[:120] or "Untitled", "status": "queued", "stage": "queued", "progress": 0,
        "error": None, "planner": None, "created_at": _now(), "updated_at": _now(), "lines": len(lines), "template": template,
        "speed": speed, "use_llm": use_llm, "music": music, "orientation": orientation, "ending": ending, "duration": None,
        "speakers": ([{"name": n.title(), "voice": v["voice"], "character": None} for n, v in json.loads(script)["cast"].items()] if template == "vault"
                     else [{"name": c["name"], "voice": c["voice"], "character": c["char"]} for c in cast.values()]),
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
        probe = subprocess.run([str(py), "-c", "import cairo, numpy, PIL, kokoro_onnx, soundfile"], capture_output=True, text=True)
        if probe.returncode != 0:
            problems.append("Renderer or voice libraries missing in the tool virtualenv (pycairo, numpy, pillow, kokoro-onnx, soundfile).")
    if shutil.which("ffmpeg") is None:
        problems.append("ffmpeg is not installed.")
    kokoro = settings.cutout_tales_kokoro_dir
    if not (kokoro / "kokoro-v1.0.onnx").is_file() or not (kokoro / "voices-v1.0.bin").is_file():
        problems.append(f"Kokoro model files not found in {kokoro}.")
    root = settings.cutout_tales_output_dir
    ancestor = next((p for p in (root, *root.parents) if p.exists()), None)
    if ancestor is None or not os.access(ancestor, os.W_OK):
        problems.append(f"Cannot write to the output location: {root}")
    return {"ready": not problems, "problems": problems, "llm_model": settings.cutout_tales_llm_model}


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


async def _run_vault(settings: Settings, job: dict[str, Any]) -> None:
    """The hand-crafted reel: fixed shots (examples/reel_maya.py) over a four-voice cast and a suspense bed with a door creak."""
    directory = job_dir(settings, job["id"])
    py, tools = str(tool_python(settings)), settings.cutout_tales_tool_dir
    env = {"TIMING": str(directory / "timing.json"), "WORDS": str(directory / "words.json")}
    await _stage(settings, job, "voices and timing", 8)
    shutil.copy(tools / "examples" / "vault_story.json", directory / "story.json")
    await _run(settings, job, [py, str(tools / "scripts" / "voice_cast.py"), "story.json"],
               extra_env={"KOKORO_DIR": str(settings.cutout_tales_kokoro_dir), "WHISPER_MODEL": settings.cutout_tales_whisper_model})
    timing = json.loads((directory / "timing.json").read_text())[0]
    words = json.loads((directory / "words.json").read_text())
    duration = timing[-1]["t1"]
    job.update(duration=round(duration, 1), planner="hand-crafted")
    creak = next((w["t0"] for w in words if w["w"].lower().startswith("creaked")), timing[-2]["t0"])
    await _stage(settings, job, "music and cues", 25)
    await _run(settings, job, [py, str(tools / "scripts" / "music_bed.py"), "--duration", f"{duration:.2f}", "--out", "bed.wav", "--cues", "cues.wav",
                               "--heart", f"{timing[6]['t0']:.2f}", "--creak", f"{creak:.2f}", "--riser", f"{timing[9]['t0'] - 2.2:.2f}", "--drop", f"{timing[9]['t0']:.2f}"])
    reel = str(tools / "examples" / "reel_maya.py")
    await _stage(settings, job, "preview", 32)
    await _run(settings, job, [py, reel, "qc"], extra_env=env)
    if (directory / "reel_qc.jpg").is_file():
        (directory / "reel_qc.jpg").rename(directory / "qc1.jpg")
        job["has_preview"] = True
        _write_job(settings, job)
    await _stage(settings, job, "rendering video", 38)
    await _run(settings, job, [py, reel, "full"], extra_env=env)
    await _stage(settings, job, "sound and mix", 88)
    await _run(settings, job, [py, str(tools / "scripts" / "sfx.py"), reel], extra_env=env)
    await _run(settings, job, ["ffmpeg", "-y", "-v", "error", "-i", "sfx.wav", "-i", "cues.wav", "-filter_complex", "amix=inputs=2:normalize=0", "sfx_all.wav"])
    await _run(settings, job, [py, str(tools / "scripts" / "mix.py"), "reel_video.mp4", "final.mp4", "--voice", "voice.wav", "--sfx", "sfx_all.wav", "--music", "bed.wav", "--music-db", "-11"])
    (directory / "reel_video.mp4").unlink(missing_ok=True)
    job.update(status="succeeded", stage="done", progress=100, error=None, has_video=True)
    _write_job(settings, job)


async def _run_stages(settings: Settings, job: dict[str, Any]) -> None:
    if job.get("template") == "vault":
        return await _run_vault(settings, job)
    directory = job_dir(settings, job["id"])
    py, tools = str(tool_python(settings)), settings.cutout_tales_tool_dir
    lines, cast = parse_script((directory / "script.txt").read_text())

    await _stage(settings, job, "voices and timing", 8)
    (directory / "story.json").write_text(json.dumps(story_json(lines, cast, job["speed"]), indent=1))
    await _run(settings, job, [py, str(tools / "scripts" / "voice_cast.py"), "story.json"],
               extra_env={"KOKORO_DIR": str(settings.cutout_tales_kokoro_dir), "WHISPER_MODEL": settings.cutout_tales_whisper_model})
    timing_path = directory / "timing.json"
    if not timing_path.is_file() or not (directory / "voice.wav").is_file():
        raise CutoutError("The voice step produced no audio.")
    timing = json.loads(timing_path.read_text())
    duration = timing[0][-1]["t1"]
    job["duration"] = round(duration, 1)

    await _stage(settings, job, "planning shots", 30)
    spec, planner = await build_spec(timing, job["title"], cast, _llm(settings) if job["use_llm"] else None,
                                    orientation=job["orientation"], ending=job.get("ending", "none"))
    (directory / "spec.json").write_text(json.dumps(spec, indent=2))
    job["planner"] = planner

    env = {"SPEC": str(directory / "spec.json"), "TIMING": str(timing_path), "WORDS": str(directory / "words.json")}
    renderer = str(tools / "scripts" / "spec_explainer.py")
    await _stage(settings, job, "preview", 40)
    await _run(settings, job, [py, renderer, "1", "qc"], extra_env=env)
    if (directory / "qc1.jpg").is_file():
        job["has_preview"] = True
        _write_job(settings, job)

    await _stage(settings, job, "rendering video", 45)
    await _run(settings, job, [py, renderer, "1", "full"], extra_env=env)

    await _stage(settings, job, "sound and mix", 88)
    await _run(settings, job, [py, str(tools / "scripts" / "sfx.py"), renderer], extra_env=env)
    mix = [py, str(tools / "scripts" / "mix.py"), "part1_video.mp4", "final.mp4", "--voice", "voice.wav", "--sfx", "sfx.wav"]
    if job["music"] != "none":
        bed = [py, str(tools / "scripts" / "music_bed.py"), "--duration", f"{duration:.2f}", "--out", "bed.wav", "--cues", "cues.wav", "--mood", job["music"]]
        if job["music"] == "suspense":
            last = timing[0][-1]["t0"]
            bed += ["--heart", f"{duration * 0.6:.2f}", "--riser", f"{max(0.0, last - 2.2):.2f}", "--drop", f"{last:.2f}"]
        await _run(settings, job, bed)
        await _run(settings, job, ["ffmpeg", "-y", "-v", "error", "-i", "sfx.wav", "-i", "cues.wav", "-filter_complex", "amix=inputs=2:normalize=0", "sfx_all.wav"])
        mix[mix.index("sfx.wav")] = "sfx_all.wav"
        mix += ["--music", "bed.wav", "--music-db", "-11" if job["music"] == "suspense" else "-14"]
    await _run(settings, job, mix)
    (directory / "part1_video.mp4").unlink(missing_ok=True)

    job.update(status="succeeded", stage="done", progress=100, error=None, has_video=True)
    _write_job(settings, job)
