from __future__ import annotations

import asyncio
import math
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.core.config import get_settings


class VoiceGenerationError(RuntimeError):
    """Raised when Piper or FFmpeg cannot generate narration."""


@dataclass(frozen=True)
class VoiceGenerationResult:
    raw_audio_path: Path
    audio_path: Path
    pitch_semitones: float
    speed: float


def _resolve_executable(value: str | Path) -> str:
    candidate = str(value)
    if "/" in candidate:
        path = Path(candidate).expanduser()
        if not path.is_file() or not os.access(path, os.X_OK):
            raise VoiceGenerationError(
                f"Required executable is missing or not executable: {path}"
            )
        return str(path.resolve())

    resolved = shutil.which(candidate)
    if not resolved:
        raise VoiceGenerationError(f"Executable not found on PATH: {candidate}")
    return resolved


def _storage_root() -> Path:
    configured = Path(get_settings().story_studio_voice_output_dir).expanduser()
    root = configured if configured.is_absolute() else Path.cwd() / configured
    root = root.resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root


def _rubberband_filter(pitch_semitones: float, speed: float) -> str:
    pitch_ratio = math.pow(2.0, pitch_semitones / 12.0)
    return f"rubberband=pitch={pitch_ratio:.6f}:tempo={speed:.6f}"


async def _run_process(
    command: list[str],
    *,
    input_bytes: bytes | None,
    timeout: int,
) -> None:
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE if input_bytes is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise VoiceGenerationError(
            f"Could not start {Path(command[0]).name}: {exc}"
        ) from exc

    try:
        _, stderr = await asyncio.wait_for(
            process.communicate(input=input_bytes),
            timeout=timeout,
        )
    except asyncio.TimeoutError as exc:
        process.kill()
        await process.communicate()
        raise VoiceGenerationError(
            f"{Path(command[0]).name} exceeded the {timeout}-second timeout."
        ) from exc

    if process.returncode != 0:
        detail = (stderr or b"").decode("utf-8", errors="replace").strip()
        detail = detail[-2000:] if detail else "No diagnostic output."
        raise VoiceGenerationError(
            f"{Path(command[0]).name} failed (exit {process.returncode}): {detail}"
        )


async def generate_narration(text: str) -> VoiceGenerationResult:
    """Generate Piper narration and apply the configured pitch and tempo."""
    narration = text.strip()
    if not narration:
        raise ValueError("Narration text cannot be empty.")
    if len(narration) > 20_000:
        raise ValueError("Narration text cannot exceed 20,000 characters.")

    settings = get_settings()
    model = Path(settings.story_studio_voice_model).expanduser().resolve()
    if not model.is_file():
        raise VoiceGenerationError(f"Piper voice model not found: {model}")

    piper = _resolve_executable(settings.story_studio_piper_executable)
    ffmpeg = _resolve_executable(settings.story_studio_ffmpeg_binary)
    root = _storage_root()

    job_id = uuid.uuid4().hex
    raw_path = root / f"{job_id}_piper.wav"
    final_path = root / f"{job_id}_narration.wav"
    timeout = settings.story_studio_voice_timeout_seconds
    pitch = settings.story_studio_voice_pitch_semitones
    speed = settings.story_studio_voice_speed

    try:
        await _run_process(
            [piper, "--model", str(model), "--output-file", str(raw_path)],
            input_bytes=narration.encode("utf-8"),
            timeout=timeout,
        )
        if not raw_path.is_file() or raw_path.stat().st_size == 0:
            raise VoiceGenerationError("Piper completed without producing a WAV file.")

        await _run_process(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel", "error",
                "-i", str(raw_path),
                "-af", _rubberband_filter(pitch, speed),
                "-c:a", "pcm_s16le",
                str(final_path),
            ],
            input_bytes=None,
            timeout=timeout,
        )
        if not final_path.is_file() or final_path.stat().st_size == 0:
            raise VoiceGenerationError("FFmpeg completed without producing a WAV file.")

        for path in (raw_path, final_path):
            try:
                path.chmod(0o600)
            except OSError:
                pass

        return VoiceGenerationResult(
            raw_audio_path=raw_path,
            audio_path=final_path,
            pitch_semitones=pitch,
            speed=speed,
        )
    except Exception:
        raw_path.unlink(missing_ok=True)
        final_path.unlink(missing_ok=True)
        raise
