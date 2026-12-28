from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from pathlib import Path
from typing import Any

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class ImageGenerationError(RuntimeError):
    """Raised when the local Stable Diffusion service cannot generate an image."""


def _character_context(characters: Any) -> str:
    if not isinstance(characters, list):
        return ""
    descriptions: list[str] = []
    for character in characters[:12]:
        if not isinstance(character, dict):
            continue
        name = str(character.get("name") or "").strip()
        details = " ".join(
            str(character.get(key) or "").strip()
            for key in ("description", "appearance", "visual_description", "physical_description")
        )
        details = " ".join(details.split())
        if name and details:
            descriptions.append(f"{name}: {details[:500]}")
    return "Character reference: " + "; ".join(descriptions) if descriptions else ""


def build_shot_prompt(package: dict[str, Any], row: dict[str, Any]) -> str:
    settings = get_settings()
    parts = [
        "Create one polished cinematic film still for a storyboard shot.",
        f"Story: {str(package.get('title') or 'Untitled story')[:200]}.",
        f"Location: {row.get('location', 'story location')}.",
        f"Framing: {row.get('framing', 'cinematic composition')}.",
        f"Visible action: {row.get('visual_action', '')}.",
        f"Character action: {row.get('character_action', '')}.",
        f"Time and mood: {row.get('time_of_day', 'unspecified')}; {row.get('mood', '')}.",
        f"Visual direction: {str(package.get('visual_style') or settings.story_studio_default_visual_style)[:300]}.",
        _character_context(package.get("characters")),
        "Single coherent image, clear subject silhouette, intentional composition, detailed environment, cinematic lighting, professional production concept art.",
        "No lettering, captions, subtitles, watermarks, logos, panels, collage, storyboard borders, or UI.",
    ]
    return " ".join(part for part in parts if part).strip()


async def generate_shot_image(
    prompt: str,
    destination: Path,
    *,
    progress_callback=None,
) -> Path:
    settings = get_settings()
    base_url = str(settings.story_studio_image_base_url).rstrip("/")
    timeout_seconds = int(settings.story_studio_image_timeout_seconds)
    headers = {}
    if settings.story_studio_image_api_key:
        headers["Authorization"] = f"Bearer {settings.story_studio_image_api_key.get_secret_value()}"

    async with httpx.AsyncClient(
        base_url=base_url,
        timeout=httpx.Timeout(30.0, read=timeout_seconds),
        headers=headers,
    ) as client:
        try:
            response = await client.post(
                "/sdcpp/v1/img_gen",
                json={
                    "prompt": prompt,
                    # Keep diffusion within the RX 5600M VRAM budget.
                    # FFmpeg scales/crops to the requested final aspect ratio.
                    "width": 512,
                    "height": 512,
                    "batch_count": 1,
                    "output_format": "png",
                    "sample_params": {
                        "sample_steps": min(15, max(1, int(settings.story_studio_image_steps))),
                        "sample_method": str(settings.story_studio_image_sampler),
                    },
                },
            )
            response.raise_for_status()
            job = response.json()
            job_id = str(job.get("id") or "")
            if not job_id:
                raise ImageGenerationError("Image engine did not return a generation job ID.")
        except (httpx.HTTPError, ValueError) as exc:
            raise ImageGenerationError(f"Could not submit image-generation request: {exc}") from exc

        deadline = asyncio.get_running_loop().time() + timeout_seconds
        while True:
            if asyncio.get_running_loop().time() >= deadline:
                raise ImageGenerationError(f"Image generation timed out after {timeout_seconds}s.")
            await asyncio.sleep(2)
            try:
                poll = await client.get(f"/sdcpp/v1/jobs/{job_id}")
                poll.raise_for_status()
                state = poll.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise ImageGenerationError(f"Could not poll image-generation job: {exc}") from exc

            status = state.get("status")
            if progress_callback:
                progress_callback(state)
            if status == "completed":
                break
            if status in {"failed", "cancelled", "error"}:
                raise ImageGenerationError(str(state.get("error") or f"Image job ended with status {status}.")[:1500])

        images = (state.get("result") or {}).get("images") or []
        if not images or not isinstance(images[0], dict):
            raise ImageGenerationError("Image engine completed without returning an image.")
        encoded = images[0].get("b64_json")
        if not isinstance(encoded, str) or not encoded:
            raise ImageGenerationError("Image engine returned an empty image payload.")
        try:
            image_bytes = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ImageGenerationError("Image engine returned invalid base64 image data.") from exc
        if not image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ImageGenerationError("Image engine output is not a valid PNG.")
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = destination.with_suffix(destination.suffix + ".tmp")
        temporary.write_bytes(image_bytes)
        temporary.replace(destination)
        try:
            destination.chmod(0o600)
        except OSError:
            pass
        return destination
