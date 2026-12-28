from __future__ import annotations

import asyncio
import json
import logging
import math
import shutil
import textwrap
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.story_studio.services.voice_service import generate_narration
from app.story_studio.services.image_generation_service import (
    ImageGenerationError, build_shot_prompt, generate_shot_image,
)

logger = logging.getLogger(__name__)

# Only one diffusion inference may use the GPU at a time.
_IMAGE_GENERATION_LOCK = asyncio.Lock()


class AnimaticError(RuntimeError):
    """Raised when a Story Studio animatic cannot be rendered."""


_PALETTE = ("101b32", "18233b", "20243b", "172b38", "28233b")


def _root() -> Path:
    configured = Path(get_settings().story_studio_voice_output_dir).expanduser()
    root = (configured if configured.is_absolute() else Path.cwd() / configured).resolve()
    root = root / "animatics"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root


def _job_dir(job_id: str) -> Path:
    if len(job_id) != 32 or any(ch not in "0123456789abcdef" for ch in job_id):
        raise AnimaticError("Invalid animatic job identifier.")
    path = (_root() / job_id).resolve()
    if not path.is_relative_to(_root()):
        raise AnimaticError("Invalid animatic job path.")
    return path


def _write_status(job_dir: Path, **values: Any) -> None:
    status_path = job_dir / "status.json"
    previous: dict[str, Any] = {}
    if status_path.is_file():
        try:
            previous = json.loads(status_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    previous.update(values)
    previous["updated_at"] = datetime.now(timezone.utc).isoformat()
    temporary = status_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(previous, ensure_ascii=False), encoding="utf-8")
    temporary.replace(status_path)


def create_animatic_job(package: dict[str, Any]) -> str:
    title = str(package.get("title") or "Untitled story").strip()
    narration = str(package.get("narration_text") or "").strip()
    scenes = package.get("scenes")
    if not narration:
        raise AnimaticError("The generated story has no narration text.")
    if not isinstance(scenes, list) or not scenes:
        raise AnimaticError("The generated story has no storyboard scenes.")

    shot_count = sum(
        len(scene.get("shots", []))
        for scene in scenes
        if isinstance(scene, dict) and isinstance(scene.get("shots"), list)
    )
    if not 1 <= shot_count <= 120:
        raise AnimaticError("Animatics require between 1 and 120 storyboard shots.")

    job_id = uuid.uuid4().hex
    job_dir = _job_dir(job_id)
    job_dir.mkdir(mode=0o700, parents=True)
    (job_dir / "package.json").write_text(
        json.dumps(package, ensure_ascii=False), encoding="utf-8"
    )
    _write_status(
        job_dir,
        id=job_id,
        title=title,
        status="queued",
        stage="queued",
        shot_count=shot_count,
        video_url=f"/pwa/story-studio/animatics/{job_id}/video",
        error=None,
    )
    return job_id


def get_animatic_status(job_id: str) -> dict[str, Any] | None:
    job_dir = _job_dir(job_id)
    path = job_dir / "status.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def get_animatic_video(job_id: str) -> Path | None:
    path = _job_dir(job_id) / "animatic.mp4"
    return path if path.is_file() and path.stat().st_size > 0 else None


def get_animatic_shot_image(job_id: str, shot_number: int) -> Path | None:
    if shot_number < 1 or shot_number > 120:
        raise AnimaticError("Invalid shot number.")
    path = _job_dir(job_id) / f"shot_{shot_number:03d}" / "scene.png"
    return path if path.is_file() and path.stat().st_size > 0 else None


def _wrap(value: str, width: int) -> str:
    return "\n".join(textwrap.wrap(" ".join(str(value).split()), width=width) or [""])


def _font_path() -> str:
    candidates = (
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
        Path("/usr/share/fonts/truetype/freefont/FreeSans.ttf"),
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    raise AnimaticError("No supported TrueType font found. Install fonts-dejavu-core.")


def _filter_path(path: Path | str) -> str:
    return str(path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _shot_rows(package: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for scene_index, scene in enumerate(package.get("scenes", []), start=1):
        if not isinstance(scene, dict):
            continue
        for shot in scene.get("shots", []):
            if not isinstance(shot, dict):
                continue
            raw_duration = shot.get("duration_seconds", 4)
            duration = float(4 if raw_duration is None else raw_duration)
            if not math.isfinite(duration) or duration <= 0 or duration > 30:
                raise AnimaticError("Every shot duration must be between 0 and 30 seconds.")
            rows.append({
                "scene": scene_index,
                "scene_number": scene.get("scene_number", scene_index),
                "location": str(scene.get("location") or "Story scene"),
                "time_of_day": str(scene.get("time_of_day") or "unspecified"),
                "mood": str(scene.get("mood") or ""),
                "shot_number": shot.get("shot_number", len(rows) + 1),
                "duration": duration,
                "framing": str(shot.get("framing") or "Cinematic shot"),
                "camera_motion": str(shot.get("camera_motion") or ""),
                "visual_action": str(shot.get("visual_action") or ""),
                "character_action": str(shot.get("character_action") or ""),
            })
    if not rows:
        raise AnimaticError("No valid storyboard shots were found.")
    if len(rows) > 120:
        raise AnimaticError("Animatics are limited to 120 shots per render.")
    return rows


async def _run(command: list[str], timeout: int) -> None:
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise AnimaticError(f"Could not start {Path(command[0]).name}: {exc}") from exc
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError as exc:
        process.kill()
        await process.communicate()
        raise AnimaticError(f"{Path(command[0]).name} timed out after {timeout}s.") from exc
    if process.returncode != 0:
        detail = (stderr or b"").decode("utf-8", errors="replace")[-2500:]
        raise AnimaticError(f"{Path(command[0]).name} failed: {detail or 'no diagnostic output'}")


async def _render_blender_shots(
    *, job_dir: Path, rows: list[dict[str, Any]], width: int, height: int, settings: Any
) -> list[Path]:
    """Render real frame sequences from the configured Blender character scene."""
    blender = Path(settings.story_studio_blender_executable).expanduser()
    scene = Path(settings.story_studio_blender_scene).expanduser()
    script = Path(settings.story_studio_blender_script).expanduser()
    if not blender.is_file():
        raise AnimaticError(f"Blender executable not found: {blender}")
    if not scene.is_file():
        raise AnimaticError(f"Blender scene not found: {scene}")
    if not script.is_absolute():
        script = Path.cwd() / script
    if not script.is_file():
        raise AnimaticError(f"Blender render script not found: {script}")

    manifest = job_dir / "blender_manifest.json"
    output_root = job_dir / "blender_frames"
    payload = {
        "scene": str(scene), "output_root": str(output_root),
        "resolution": [width, height], "fps": 24,
        "shots": [
            {
                "index": i, "duration": row["duration"],
                "character_action": row["character_action"],
                "camera_motion": row["camera_motion"],
                "framing": row["framing"],
            } for i, row in enumerate(rows, start=1)
        ],
    }
    manifest.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    await _run([
        str(blender), "--background", str(scene), "--python", str(script), "--", str(manifest)
    ], timeout=int(settings.story_studio_blender_timeout_seconds))

    sequences: list[Path] = []
    for i in range(1, len(rows) + 1):
        sequence = output_root / f"shot_{i:03d}" / "frame_"
        first = sequence.parent / "frame_000001.png"
        if not first.is_file():
            raise AnimaticError(f"Blender did not render frames for shot {i}.")
        sequences.append(sequence)
    return sequences


async def render_animatic(job_id: str) -> None:
    job_dir = _job_dir(job_id)
    try:
        package = json.loads((job_dir / "package.json").read_text(encoding="utf-8"))
        settings = get_settings()
        ffmpeg = shutil.which(str(settings.story_studio_ffmpeg_binary))
        if not ffmpeg and Path(str(settings.story_studio_ffmpeg_binary)).is_file():
            ffmpeg = str(Path(str(settings.story_studio_ffmpeg_binary)).resolve())
        if not ffmpeg:
            raise AnimaticError(f"FFmpeg executable not found: {settings.story_studio_ffmpeg_binary}")

        rows = _shot_rows(package)
        ratio = str(package.get("aspect_ratio") or "9:16")
        width, height = {"9:16": (720, 1280), "16:9": (1280, 720), "1:1": (960, 960)}.get(ratio, (720, 1280))
        total_duration = sum(row["duration"] for row in rows)
        if total_duration > 600:
            raise AnimaticError("Animatic storyboard duration cannot exceed 600 seconds.")
        _write_status(
            job_dir, status="running", stage="generating_images", shot_count=len(rows),
            progress=0, completed_shots=0, image_count=0,
        )

        segments: list[Path] = []
        image_paths: list[Path] = []
        blender_sequences: list[Path] = []
        if bool(settings.story_studio_blender_enabled):
            _write_status(job_dir, stage="blender_animation", progress=5, detail="Rendering character animation in Blender")
            blender_sequences = await _render_blender_shots(
                job_dir=job_dir, rows=rows, width=width, height=height, settings=settings
            )
            _write_status(job_dir, stage="blender_animation", progress=65, completed_shots=len(rows))
        else:
            for index, row in enumerate(rows, start=1):
                shot_dir = job_dir / f"shot_{index:03d}"
                shot_dir.mkdir(mode=0o700)
                image_path = shot_dir / "scene.png"
                prompt = build_shot_prompt(package, row)
                _write_status(
                    job_dir, stage="generating_images", current_shot=index,
                    progress=round((index - 1) / len(rows) * 65),
                    detail=f"Generating image for shot {index} of {len(rows)}",
                )
                try:
                    async with _IMAGE_GENERATION_LOCK:
                        await generate_shot_image(prompt, image_path)
                except ImageGenerationError as exc:
                    raise AnimaticError(f"Image generation failed for shot {index}: {exc}") from exc
                image_paths.append(image_path)
                _write_status(
                    job_dir, stage="rendering_shots", progress=round(index / len(rows) * 65),
                    completed_images=index, image_count=len(image_paths),
                )

        _write_status(
            job_dir, stage="rendering_video", progress=68,
            shot_images=[f"/pwa/story-studio/animatics/{job_id}/shots/{i}" for i in range(1, len(rows) + 1)],
        )
        for index, row in enumerate(rows, start=1):
            shot_dir = job_dir / f"shot_{index:03d}"
            duration = row["duration"]
            fade = min(0.4, duration / 4)
            frames = max(1, round(duration * 24))
            segment = shot_dir / "segment.mp4"
            if blender_sequences:
                await _run([
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-framerate", "24", "-start_number", "1",
                    "-i", str(blender_sequences[index - 1]) + "%06d.png",
                    "-frames:v", str(frames), "-vf",
                    f"fade=t=in:st=0:d={fade:.3f},fade=t=out:st={max(0, duration-fade):.3f}:d={fade:.3f}",
                    "-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22",
                    "-pix_fmt", "yuv420p", "-r", "24", str(segment),
                ], timeout=max(120, int(duration * 20)))
            else:
                image_path = image_paths[index - 1]
                vf = (
                    f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                    f"crop={width}:{height},"
                    f"zoompan=z='min(zoom+0.0007,1.07)':"
                    f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                    f"d={frames}:s={width}x{height}:fps=24,"
                    f"fade=t=in:st=0:d={fade:.3f},"
                    f"fade=t=out:st={max(0, duration-fade):.3f}:d={fade:.3f}"
                )
                await _run([
                    ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-loop", "1", "-framerate", "24", "-i", str(image_path),
                    "-vf", vf, "-t", f"{duration:.3f}", "-an",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22",
                    "-pix_fmt", "yuv420p", "-r", "24", str(segment),
                ], timeout=max(90, int(duration * 12)))
            segments.append(segment)
            _write_status(
                job_dir, stage="rendering_video", progress=round(68 + index / len(rows) * 12),
                completed_shots=index,
            )

        _write_status(
            job_dir, stage="rendering_video", progress=68,
            shot_images=[f"/pwa/story-studio/animatics/{job_id}/shots/{i}" for i in range(1, len(image_paths) + 1)],
        )
        for index, (row, image_path) in enumerate(zip(rows, image_paths), start=1):
            shot_dir = job_dir / f"shot_{index:03d}"
            duration = row["duration"]
            fade = min(0.4, duration / 4)
            frames = max(1, round(duration * 24))
            segment = shot_dir / "segment.mp4"
            vf = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},"
                f"zoompan=z='min(zoom+0.0007,1.07)':"
                f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={frames}:s={width}x{height}:fps=24,"
                f"fade=t=in:st=0:d={fade:.3f},"
                f"fade=t=out:st={max(0, duration-fade):.3f}:d={fade:.3f}"
            )
            await _run([
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-loop", "1", "-framerate", "24", "-i", str(image_path),
                "-vf", vf, "-t", f"{duration:.3f}", "-an",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22",
                "-pix_fmt", "yuv420p", "-r", "24", str(segment),
            ], timeout=max(90, int(duration * 12)))
            segments.append(segment)
            _write_status(
                job_dir, stage="rendering_video", progress=round(68 + index / len(rows) * 12),
                completed_shots=index,
            )

        concat_file.write_text(
            "".join(f"file '{str(path).replace(chr(39), chr(39)+chr(92)+chr(39)+chr(39))}'\n" for path in segments),
            encoding="utf-8",
        )
        silent_video = job_dir / "silent.mp4"
        await _run([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(concat_file),
            "-c", "copy", "-movflags", "+faststart", str(silent_video),
        ], timeout=max(120, int(total_duration * 5)))

        narration = await generate_narration(str(package["narration_text"]))
        _write_status(job_dir, stage="mixing_audio", progress=85, narration_duration_seconds=None)
        output = job_dir / "animatic.mp4"
        await _run([
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(silent_video), "-i", str(narration.audio_path),
            "-filter_complex", f"[1:a]apad,atrim=duration={total_duration:.3f}[audio]",
            "-map", "0:v:0", "-map", "[audio]", "-c:v", "copy",
            "-c:a", "aac", "-b:a", "160k", "-t", f"{total_duration:.3f}",
            "-movflags", "+faststart", str(output),
        ], timeout=max(120, int(total_duration * 8)))
        if not output.is_file() or output.stat().st_size < 1024:
            raise AnimaticError("FFmpeg did not produce a valid MP4 file.")
        try:
            output.chmod(0o600)
        except OSError:
            pass
        _write_status(
            job_dir, status="succeeded", stage="completed", progress=100,
            shot_images=[f"/pwa/story-studio/animatics/{job_id}/shots/{i}" for i in range(1, len(image_paths) + 1)],
            video_url=f"/pwa/story-studio/animatics/{job_id}/video",
            file_size_bytes=output.stat().st_size,
            duration_seconds=round(total_duration, 2), error=None,
        )
    except Exception as exc:
        logger.exception("Story Studio animatic %s failed", job_id)
        _write_status(job_dir, status="failed", stage="failed", error=str(exc)[:3000])
