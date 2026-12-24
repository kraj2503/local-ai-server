from pathlib import Path
from types import SimpleNamespace

import asyncio
import pytest

from app.story_studio.services import voice_service


def test_rubberband_filter_uses_three_semitones_and_1_1_speed():
    value = voice_service._rubberband_filter(3.0, 1.1)
    assert value == "rubberband=pitch=1.189207:tempo=1.100000"


def test_rubberband_filter_supports_neutral_settings():
    assert voice_service._rubberband_filter(0.0, 1.0) == (
        "rubberband=pitch=1.000000:tempo=1.000000"
    )


def test_resolve_executable_rejects_missing_absolute_path(tmp_path):
    with pytest.raises(voice_service.VoiceGenerationError):
        voice_service._resolve_executable(tmp_path / "missing-binary")


def test_storage_root_is_created_and_private(tmp_path, monkeypatch):
    output = tmp_path / "generated"
    monkeypatch.setattr(
        voice_service,
        "get_settings",
        lambda: SimpleNamespace(story_studio_voice_output_dir=output),
    )

    root = voice_service._storage_root()

    assert root == output.resolve()
    assert root.is_dir()
    assert root.stat().st_mode & 0o777 == 0o700


def test_generate_narration_runs_piper_then_ffmpeg(tmp_path, monkeypatch):
    piper = tmp_path / "piper"
    ffmpeg = tmp_path / "ffmpeg"
    model = tmp_path / "voice.onnx"
    piper.touch()
    ffmpeg.touch()
    model.touch()
    piper.chmod(0o755)
    ffmpeg.chmod(0o755)

    output = tmp_path / "generated"
    settings = SimpleNamespace(
        story_studio_piper_executable=piper,
        story_studio_voice_model=model,
        story_studio_ffmpeg_binary=str(ffmpeg),
        story_studio_voice_output_dir=output,
        story_studio_voice_timeout_seconds=120,
        story_studio_voice_pitch_semitones=3.0,
        story_studio_voice_speed=1.1,
    )
    monkeypatch.setattr(voice_service, "get_settings", lambda: settings)

    calls = []

    async def fake_run(command, *, input_bytes, timeout):
        calls.append((command, input_bytes, timeout))
        if command[0] == str(piper):
            target = Path(command[command.index("--output-file") + 1])
        else:
            target = Path(command[-1])
        target.write_bytes(b"fake wav data")

    monkeypatch.setattr(voice_service, "_run_process", fake_run)

    result = asyncio.run(voice_service.generate_narration("  Hello, Hero!  "))

    assert len(calls) == 2
    assert calls[0][1] == b"Hello, Hero!"
    assert calls[0][2] == 120
    assert calls[1][1] is None
    assert "rubberband=pitch=1.189207:tempo=1.100000" in calls[1][0]
    assert result.raw_audio_path.is_file()
    assert result.audio_path.is_file()
    assert result.pitch_semitones == 3.0
    assert result.speed == 1.1
    assert result.raw_audio_path.parent == output
    assert result.audio_path.parent == output


def test_generate_narration_rejects_empty_text():
    with pytest.raises(ValueError, match="cannot be empty"):
        asyncio.run(voice_service.generate_narration("   "))


def test_generate_narration_cleans_up_when_ffmpeg_fails(tmp_path, monkeypatch):
    piper = tmp_path / "piper"
    ffmpeg = tmp_path / "ffmpeg"
    model = tmp_path / "voice.onnx"
    for path in (piper, ffmpeg, model):
        path.touch()
    piper.chmod(0o755)
    ffmpeg.chmod(0o755)

    settings = SimpleNamespace(
        story_studio_piper_executable=piper,
        story_studio_voice_model=model,
        story_studio_ffmpeg_binary=str(ffmpeg),
        story_studio_voice_output_dir=tmp_path / "generated",
        story_studio_voice_timeout_seconds=120,
        story_studio_voice_pitch_semitones=3.0,
        story_studio_voice_speed=1.1,
    )
    monkeypatch.setattr(voice_service, "get_settings", lambda: settings)

    async def fake_run(command, *, input_bytes, timeout):
        if command[0] == str(piper):
            target = Path(command[command.index("--output-file") + 1])
            target.write_bytes(b"fake wav data")
        else:
            raise voice_service.VoiceGenerationError("simulated FFmpeg failure")

    monkeypatch.setattr(voice_service, "_run_process", fake_run)

    with pytest.raises(voice_service.VoiceGenerationError, match="simulated"):
        asyncio.run(voice_service.generate_narration("Hello"))

    assert list((tmp_path / "generated").iterdir()) == []
