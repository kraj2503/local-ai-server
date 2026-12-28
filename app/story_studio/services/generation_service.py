from __future__ import annotations

import json
import logging
import math
import re
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable
from uuid import UUID

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

from app.core.config import get_settings
from app.db.models.story_studio import StoryStudioEpisode
from app.db.models.story_studio_run import StoryStudioRun
from app.providers.ollama import OllamaProvider

logger = logging.getLogger(__name__)


class ShotPlan(BaseModel):
    shot_number: int = Field(ge=1, le=100)
    duration_seconds: float = Field(gt=0, le=30)
    framing: str = Field(min_length=2, max_length=120)
    camera_motion: str = Field(min_length=2, max_length=160)
    visual_action: str = Field(min_length=5, max_length=1200)
    character_action: str = Field(min_length=2, max_length=500)
    narration: str = Field(default="", max_length=1500)
    dialogue: str = Field(default="", max_length=1000)
    sound_design: str = Field(default="", max_length=500)


class ScenePlan(BaseModel):
    scene_number: int = Field(ge=1, le=30)
    location: str = Field(min_length=2, max_length=200)
    time_of_day: str = Field(default="unspecified", max_length=80)
    mood: str = Field(min_length=2, max_length=120)
    scene_purpose: str = Field(min_length=5, max_length=600)
    shots: list[ShotPlan] = Field(min_length=1, max_length=12)


class StoryPackage(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    logline: str = Field(min_length=10, max_length=500)
    synopsis: str = Field(min_length=30, max_length=5000)
    story_text: str = Field(min_length=100, max_length=30000)
    narration_text: str = Field(min_length=30, max_length=15000)
    characters: list[dict[str, Any]] = Field(min_length=1, max_length=12)
    scenes: list[ScenePlan] = Field(min_length=1, max_length=20)


class StoryFoundation(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    logline: str = Field(min_length=10, max_length=500)
    synopsis: str = Field(min_length=30, max_length=5000)
    story_text: str = Field(min_length=100, max_length=30000)
    narration_text: str = Field(min_length=30, max_length=15000)
    characters: list[dict[str, Any]] = Field(min_length=1, max_length=12)


class StoryQualityReview(BaseModel):
    passed: bool
    score: int = Field(default=0, ge=0, le=100)
    issues: list[str] = Field(default_factory=list, max_length=12)


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Model response did not contain a JSON object.")
    value = json.loads(cleaned[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("Model response must be a JSON object.")
    return value


CheckpointWriter = Callable[[dict[str, Any], str], Awaitable[None]]


class StoryStudioGenerationService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self.session_factory = session_factory
        self.settings = get_settings()
        self.provider = OllamaProvider(self.settings)

    async def execute(self, run_id: UUID) -> str:
        async with self.session_factory() as session:
            run = await session.get(StoryStudioRun, run_id)
            if run is None:
                raise RuntimeError("Story Studio run no longer exists.")
            if run.status in {"cancelled", "succeeded", "awaiting_review"}:
                return f"Run already {run.status}."
            run.status = "running"
            run.started_at = run.started_at or datetime.now(timezone.utc)
            run.attempt_count += 1
            request_data = dict(run.request)
            checkpoint = dict(run.output) if run.output else {}
            run.current_stage = "resuming_generation" if checkpoint else "generating_foundation"
            await session.commit()

        async def save_checkpoint(data: dict[str, Any], stage: str) -> None:
            async with self.session_factory() as session:
                current = await session.get(StoryStudioRun, run_id)
                if current is None:
                    raise RuntimeError("Story Studio run disappeared during generation.")
                if current.status == "cancelled":
                    raise RuntimeError("Story Studio run was cancelled.")
                current.output = data
                current.current_stage = stage
                await session.commit()

        try:
            try:
                package = StoryPackage.model_validate(checkpoint)
            except (ValidationError, TypeError):
                package = await self._generate_package(
                    request_data, checkpoint, save_checkpoint
                )

            # Run deterministic checks first. Only text-length defects have a
            # targeted repair path; never regenerate an entire package for a
            # subjective review rejection.
            issues = self._deterministic_quality_issues(package, request_data)
            text_length_issues = [
                issue for issue in issues
                if issue.startswith((
                    "Story text has ", "Narration has ",
                    "Narration plus dialogue has ",
                ))
            ]
            if text_length_issues:
                package = await self._repair_text_content(
                    package, request_data, save_checkpoint
                )
                issues = self._deterministic_quality_issues(package, request_data)

            if issues:
                raise RuntimeError(
                    "Story package failed deterministic quality checks; completed "
                    "generation checkpoints were preserved: " + " | ".join(issues[:12])
                )

            review = await self._review_package(package, request_data)
            if not review.passed or review.score < 80:
                review_issues = review.issues or [
                    f"Creative quality score was {review.score}/100; minimum is 80."
                ]
                raise RuntimeError(
                    "Story package needs creative review; generation checkpoints were "
                    "preserved and the package was not regenerated: "
                    + " | ".join(review_issues[:12])
                )

            async with self.session_factory() as session:
                run = await session.get(StoryStudioRun, run_id)
                if run is None:
                    raise RuntimeError("Story Studio run disappeared during generation.")
                if run.status == "cancelled":
                    return "Run cancelled before output checkpoint."
                run.output = package.model_dump(mode="json")
                run.current_stage = "quality_gate_passed"
                run.error = None
                await session.commit()

                # Assisted mode never overwrites the current episode. Automated mode
                # persists the completed, validated draft only after all stages pass.
                if run.mode == "automated":
                    episode = await session.get(StoryStudioEpisode, run.episode_id)
                    if episode is None:
                        raise RuntimeError("Target episode no longer exists.")
                    episode.title = package.title
                    episode.synopsis = package.synopsis
                    episode.story_text = package.story_text
                    episode.narration_text = package.narration_text
                    episode.status = "scripted"
                    run.status = "succeeded"
                    run.current_stage = "scripted"
                    run.finished_at = datetime.now(timezone.utc)
                else:
                    run.status = "awaiting_review"
                    run.current_stage = "awaiting_review"
                await session.commit()
            return f"Story package generated; run {run_id} is {run.status}."
        except Exception as exc:
            logger.exception("Story Studio generation run %s failed", run_id)
            async with self.session_factory() as session:
                run = await session.get(StoryStudioRun, run_id)
                if run is not None and run.status != "cancelled":
                    run.status = "failed"
                    run.current_stage = "failed"
                    run.error = str(exc)[:4000]
                    run.finished_at = datetime.now(timezone.utc)
                    await session.commit()
            raise

    async def _generate_json(
        self,
        prompt: str,
        *,
        stage: str,
        num_predict: int,
        expected: str,
    ) -> dict[str, Any]:
        model = self.settings.default_model
        last_error: Exception | None = None
        for attempt in range(1, 4):
            retry_note = (
                "" if last_error is None else
                f"\nPrevious attempt failed: {str(last_error)[:1200]}. Return a complete corrected JSON object."
            )
            started_at = time.perf_counter()
            try:
                raw = await self.provider.generate(
                    [
                        SystemMessage(
                            content=(
                                "You are a professional animation writer and storyboard supervisor. "
                                "Return one complete valid JSON object only. No markdown, no commentary. "
                                "Keep the response concise enough to finish within the output limit."
                            )
                        ),
                        HumanMessage(content=prompt + retry_note),
                    ],
                    model=model,
                    temperature=0.3,
                    # Disable Qwen reasoning for bounded JSON production; reserve the output
                    # budget for the actual artifact rather than a reasoning trace.
                    reasoning=False,
                    num_predict=num_predict,
                )
                elapsed = time.perf_counter() - started_at
                logger.info(
                    "Story Studio %s completed in %.1fs (prompt_chars=%s, output_chars=%s, attempt=%s/3)",
                    stage, elapsed, len(prompt), len(raw), attempt,
                )
                value = _extract_json(raw)
                if expected not in value and expected != "object":
                    raise ValueError(f"JSON response is missing required key '{expected}'.")
                return value
            except Exception as exc:
                last_error = exc
                elapsed = time.perf_counter() - started_at
                logger.warning(
                    "Story Studio %s generation attempt %s/3 failed after %.1fs: %s",
                    stage,
                    attempt,
                    elapsed,
                    str(exc)[:500],
                )
        raise RuntimeError(
            f"Story Studio {stage} generation failed after 3 attempts: {last_error}"
        ) from last_error

    @staticmethod
    def _duration_profile(duration_seconds: int) -> dict[str, int]:
        """Runtime-specific narrative and production targets."""
        duration = max(15, min(600, int(duration_seconds)))
        return {
            "scene_count": min(20, max(1, math.ceil(duration / 30))),
            "minimum_shots": max(2, math.ceil(duration / 8)),
            "story_min_words": max(60, math.ceil(duration * 3)),
            "story_max_words": max(130, math.ceil(duration * 7)),
            "narration_min_words": max(30, math.ceil(duration * 1.5)),
            "narration_max_words": max(42, math.floor(duration * 2.8)),
            "combined_spoken_max_words": max(45, math.floor(duration * 3.2)),
        }

    def _deterministic_quality_issues(
        self, package: StoryPackage, request_data: dict[str, Any]
    ) -> list[str]:
        duration = max(15, int(request_data["target_duration_seconds"]))
        profile = self._duration_profile(duration)
        expected_scenes = profile["scene_count"]
        total_shots = sum(len(scene.shots) for scene in package.scenes)
        expected_shots = profile["minimum_shots"]
        planned_duration = sum(
            shot.duration_seconds for scene in package.scenes for shot in scene.shots
        )
        issues: list[str] = []
        if len(package.scenes) < expected_scenes:
            issues.append(
                f"Storyboard has {len(package.scenes)} scenes; at least {expected_scenes} are required for {duration} seconds."
            )
        if total_shots < expected_shots:
            issues.append(
                f"Storyboard has {total_shots} shots; at least {expected_shots} are required for {duration} seconds."
            )
        if abs(planned_duration - duration) > max(3.0, duration * 0.15):
            issues.append(
                f"Shot durations total {planned_duration:.1f} seconds, not close enough to the {duration}-second target."
            )

        story_words = len(package.story_text.split())
        if story_words < profile["story_min_words"] or story_words > profile["story_max_words"]:
            issues.append(
                f"Story text has {story_words} words; target {profile['story_min_words']}-"
                f"{profile['story_max_words']} words for {duration} seconds."
            )
        narration_words = len(package.narration_text.split())
        if narration_words < profile["narration_min_words"] or narration_words > profile["narration_max_words"]:
            issues.append(
                f"Narration has {narration_words} words; target "
                f"{profile['narration_min_words']}-{profile['narration_max_words']} words "
                f"for {duration} seconds."
            )
        dialogue_words = sum(
            len(shot.dialogue.split()) for scene in package.scenes for shot in scene.shots
        )
        if narration_words + dialogue_words > profile["combined_spoken_max_words"]:
            issues.append(
                f"Narration plus dialogue has {narration_words + dialogue_words} words; "
                f"maximum is {profile['combined_spoken_max_words']} for {duration} seconds."
            )

        names: list[str] = []
        for index, character in enumerate(package.characters, start=1):
            name = str(character.get("name", "")).strip()
            if name:
                names.append(name)
            descriptive = " ".join(
                str(value) for key, value in character.items()
                if any(token in key.lower() for token in (
                    "description", "appearance", "visual", "personality",
                    "role", "clothing", "proportion", "silhouette"
                ))
            )
            if len(descriptive.split()) < 12:
                issues.append(
                    f"Character {name or index} needs a production reference covering "
                    "appearance, clothing, personality and story role."
                )

        action_text = " ".join(
            shot.character_action for scene in package.scenes for shot in scene.shots
        ).casefold()
        for name in names:
            if name.casefold() not in action_text:
                issues.append(
                    f"Character {name} has no explicit animatable action in any shot."
                )
        for scene in package.scenes:
            for shot in scene.shots:
                if len(shot.character_action.split()) < 4:
                    issues.append(
                        f"Scene {scene.scene_number}, shot {shot.shot_number} needs a "
                        "specific character movement or reaction."
                    )
        return list(dict.fromkeys(issues))


    async def _repair_text_content(
        self,
        package: StoryPackage,
        request_data: dict[str, Any],
        save_checkpoint: CheckpointWriter | None = None,
    ) -> StoryPackage:
        """Repair only story/narration text; preserve storyboard and character data."""
        profile = self._duration_profile(int(request_data["target_duration_seconds"]))
        dialogue_words = sum(
            len(shot.dialogue.split())
            for scene in package.scenes
            for shot in scene.shots
        )
        narration_max = min(
            profile["narration_max_words"],
            profile["combined_spoken_max_words"] - dialogue_words,
        )
        if narration_max < profile["narration_min_words"]:
            raise RuntimeError(
                "Cannot meet the narration minimum without exceeding the combined "
                f"spoken-word budget: narration minimum is "
                f"{profile['narration_min_words']} words, but only {narration_max} "
                f"words remain after {dialogue_words} dialogue words."
            )

        values = {
            "story_text": package.story_text,
            "narration_text": package.narration_text,
        }
        targets = {
            "story_text": (
                profile["story_min_words"],
                profile["story_max_words"],
            ),
            "narration_text": (
                profile["narration_min_words"],
                narration_max,
            ),
        }

        for field_name in ("story_text", "narration_text"):
            minimum, maximum = targets[field_name]
            current_words = len(values[field_name].split())
            if minimum <= current_words <= maximum:
                continue

            last_count = current_words
            feedback = ""
            for attempt in range(1, 4):
                prompt = (
                    "You are a professional animation screenwriter. Repair only the "
                    f"{field_name} field. Return one JSON object with exactly this key: "
                    f'"{field_name}". Do not return scenes, shots, characters, title, '
                    "synopsis, or any other fields. Preserve the established plot, "
                    "character motivations, events, and ending. Do not add new plot "
                    "events that contradict the supplied material. "
                    f"The field must contain between {minimum} and {maximum} words, "
                    "inclusive. Count whitespace-separated words carefully. "
                    "Do not include a word-count label.\n\n"
                    f"Field to repair: {field_name}\n"
                    f"Current text ({current_words} words):\n{values[field_name]}\n\n"
                    f"Title: {package.title}\nLogline: {package.logline}\n"
                    f"Synopsis: {package.synopsis}\n"
                    f"Character names: {', '.join(str(c.get('name', '')) for c in package.characters if c.get('name'))}"
                    + feedback
                )
                data = await self._generate_json(
                    prompt,
                    stage=f"targeted {field_name} repair",
                    num_predict=4096,
                    expected=field_name,
                )
                candidate = data.get(field_name)
                if not isinstance(candidate, str):
                    raise RuntimeError(
                        f"Targeted repair returned no text for {field_name}."
                    )
                last_count = len(candidate.split())
                if minimum <= last_count <= maximum:
                    values[field_name] = candidate.strip()
                    break
                feedback = (
                    f"\n\nPREVIOUS REPAIR REJECTED: your response had {last_count} "
                    f"words. The required inclusive range is {minimum}-{maximum}. "
                    "Regenerate this field only and meet the range exactly."
                )
                logger.warning(
                    "Story Studio targeted %s repair attempt %s/3 produced %s words; "
                    "required %s-%s",
                    field_name,
                    attempt,
                    last_count,
                    minimum,
                    maximum,
                )
            else:
                # If the model repeatedly returns overlong text, retain its
                # final response and shorten it deterministically. Prefer
                # complete sentences; fall back to a word boundary only
                # when sentence trimming would violate the minimum.
                if last_count > maximum and isinstance(candidate, str):
                    import re

                    sentences = re.split(r"(?<=[.!?])\\s+", candidate.strip())
                    kept = []
                    kept_count = 0

                    for sentence in sentences:
                        sentence = sentence.strip()
                        if not sentence:
                            continue
                        sentence_count = len(sentence.split())
                        if kept_count + sentence_count > maximum:
                            break
                        kept.append(sentence)
                        kept_count += sentence_count

                    trimmed = " ".join(kept).strip()

                    if len(trimmed.split()) < minimum:
                        trimmed = " ".join(candidate.split()[:maximum])

                    trimmed_count = len(trimmed.split())

                    if minimum <= trimmed_count <= maximum:
                        values[field_name] = trimmed
                        logger.warning(
                            "Story Studio trimmed overlong %s response from %s "
                            "to %s words after 3 repair attempts.",
                            field_name,
                            last_count,
                            trimmed_count,
                        )
                    else:
                        raise RuntimeError(
                            f"Targeted {field_name} repair failed after 3 attempts: "
                            f"received {last_count} words; required {minimum}-{maximum}; "
                            f"trimmed result had {trimmed_count} words."
                        )
                else:
                    raise RuntimeError(
                        f"Targeted {field_name} repair failed after 3 attempts: "
                        f"received {last_count} words; required {minimum}-{maximum}."
                    )

        repaired_data = package.model_dump(mode="python")
        repaired_data["story_text"] = values["story_text"]
        repaired_data["narration_text"] = values["narration_text"]
        repaired = StoryPackage.model_validate(repaired_data)
        # Recheck the combined spoken budget after changing narration.
        repaired_spoken = len(repaired.narration_text.split()) + dialogue_words
        if repaired_spoken > profile["combined_spoken_max_words"]:
            raise RuntimeError(
                f"Targeted narration repair uses {repaired_spoken} combined spoken "
                f"words; maximum is {profile['combined_spoken_max_words']}."
            )
        if save_checkpoint:
            await save_checkpoint(
                repaired.model_dump(mode="json"),
                "text_content_repaired",
            )
        return repaired

    async def _review_package(
        self, package: StoryPackage, request_data: dict[str, Any]
    ) -> StoryQualityReview:
        # Send only information needed for a creative review. Full shot metadata,
        # repeated narration/dialogue and sound-design fields add substantial
        # prompt-prefill cost without improving this review.
        review_payload = {
            "title": package.title,
            "logline": package.logline,
            "synopsis": package.synopsis,
            "story_text": package.story_text,
            "characters": package.characters,
            "scenes": [
                {
                    "scene_number": scene.scene_number,
                    "location": scene.location,
                    "purpose": scene.scene_purpose,
                    "shots": [
                        {
                            "visual_action": shot.visual_action,
                            "character_action": shot.character_action,
                        }
                        for shot in scene.shots
                    ],
                }
                for scene in package.scenes
            ],
        }
        prompt = (
            "Act as an animation story editor. Evaluate narrative coherence and payoff, "
            "story/scene consistency, stable character identities, visual storytelling, "
            "continuity, and whether actions are understandable and animatable. "
            "Do not count words, scenes or shots; deterministic code checks those. "
            "Do not reject intentional open endings with a clear thematic payoff, "
            "and do not invent stylistic preferences as defects. Score 0-100. "
            "Return JSON only: {\"passed\": boolean, \"score\": integer, "
            "\"issues\": [short actionable creative issues]}. Set passed true only "
            "when score is at least 80 and no material creative or production gap remains.\n\n"
            f"Target runtime: {request_data['target_duration_seconds']} seconds\n"
            f"Review material: {json.dumps(review_payload, ensure_ascii=False)}"
        )
        data = await self._generate_json(
            prompt, stage="quality review", num_predict=1024, expected="issues"
        )
        return StoryQualityReview.model_validate(data)

    async def _generate_package(
        self,
        request_data: dict[str, Any],
        checkpoint: dict[str, Any] | None = None,
        save_checkpoint: CheckpointWriter | None = None,
    ) -> StoryPackage:
        """Generate a package in small validated stages with durable DB checkpoints."""
        saved = dict(checkpoint or {})
        generation = dict(saved.get("_generation_checkpoint") or {})
        foundation_data = generation.get("foundation")
        foundation = None
        if foundation_data:
            try:
                foundation = StoryFoundation.model_validate(foundation_data)
            except (ValidationError, TypeError, ValueError) as exc:
                logger.warning(
                    "Ignoring invalid Story Studio foundation checkpoint: %s",
                    str(exc)[:1000],
                )
        if foundation is None:
            profile = self._duration_profile(int(request_data["target_duration_seconds"]))
            foundation_prompt = (
                "Create the story foundation for a production-ready animated short. "
                "Return JSON keys title, logline, synopsis, story_text, narration_text, characters. "
                "Write a coherent beginning, development, climax/payoff and ending appropriate to "
                "the requested runtime. An intentional open ending is allowed when it has a clear "
                "emotional or thematic payoff. Characters must have stable names and reference "
                "descriptions covering appearance, clothing, proportions/silhouette, personality "
                "and story role. "
                f"Keep story_text between {profile['story_min_words']} and "
                f"{profile['story_max_words']} words. Keep narration_text between "
                f"{profile['narration_min_words']} and {profile['narration_max_words']} "
                "speakable words. Do not include scenes or shots.\n\n"
                f"Creative brief: {request_data['brief']}\n"
                f"Target duration: {request_data['target_duration_seconds']} seconds\n"
                f"Aspect ratio: {request_data['aspect_ratio']}\n"
                f"Visual style: {request_data['visual_style']}\n"
                + (
                    "\nQUALITY REPAIR REQUIREMENTS (must fix all):\n- "
                    + "\n- ".join(request_data.get("_quality_feedback", []))
                    if request_data.get("_quality_feedback") else ""
                )
            )
            data = await self._generate_json(
                foundation_prompt,
                stage="story foundation",
                num_predict=4096,
                expected="story_text",
            )
            foundation = StoryFoundation.model_validate(data)
            generation["foundation"] = foundation.model_dump(mode="json")
            if save_checkpoint:
                await save_checkpoint({"_generation_checkpoint": generation}, "foundation_complete")

        scenes_data = list(generation.get("scenes") or [])
        scenes_by_number: dict[int, ScenePlan] = {}
        for item in scenes_data:
            try:
                scene = ScenePlan.model_validate(item)
                scenes_by_number[scene.scene_number] = scene
            except (ValidationError, TypeError, ValueError, KeyError) as exc:
                logger.warning(
                    "Ignoring invalid Story Studio scene checkpoint: %s",
                    str(exc)[:1000],
                )
        duration = int(request_data["target_duration_seconds"])
        scene_count = self._duration_profile(duration)["scene_count"]
        scene_duration = duration / scene_count
        previous_summary = "No previous scene; establish the story world clearly."

        for scene_number in range(1, scene_count + 1):
            if scene_number in scenes_by_number:
                existing = scenes_by_number[scene_number]
                previous_summary = (
                    f"Scene {existing.scene_number}: {existing.location}; "
                    f"purpose: {existing.scene_purpose}; final action: "
                    f"{existing.shots[-1].visual_action}"
                )
                continue

            scene_prompt = (
                f"Create storyboard scene {scene_number} of {scene_count} for this animated short. "
                "Return one JSON object with keys scene_number, location, time_of_day, mood, "
                "scene_purpose, shots. Use the number of shots needed to cover the scene clearly, normally 2-4. Each shot must contain shot_number, "
                "duration_seconds, framing, camera_motion, visual_action, character_action, "
                "narration, dialogue, sound_design. Make actions concrete and animatable. "
                "Keep character appearance and motivations consistent. Every named character "
                "appearing in this scene must have a specific physically animatable movement or "
                "reaction in character_action; name the character and describe the movement. "
                "Avoid vague actions such as 'looks on' or 'is present'. Do not introduce unsupported "
                "rig or camera capabilities. Shot durations within this scene should sum to about "
                f"{scene_duration:.1f} seconds.\n\n"
                f"Title: {foundation.title}\nLogline: {foundation.logline}\n"
                f"Synopsis: {foundation.synopsis}\nCharacters: "
                f"{json.dumps(foundation.characters, ensure_ascii=False)}\n"
                f"Creative brief: {request_data['brief']}\n"
                f"Aspect ratio: {request_data['aspect_ratio']}\n"
                f"Visual style: {request_data['visual_style']}\n"
                f"Previous scene continuity: {previous_summary}\n"
                f"This scene's narrative function: advance the story naturally toward its ending. "
                "Use sequential shot_number values starting at 1."
                + (
                    "\nQUALITY REPAIR REQUIREMENTS (must fix all):\n- "
                    + "\n- ".join(request_data.get("_quality_feedback", []))
                    if request_data.get("_quality_feedback") else ""
                )
            )
            scene: ScenePlan | None = None
            validation_feedback = ""
            last_validation_error: ValidationError | None = None
            for scene_attempt in range(1, 4):
                attempt_prompt = scene_prompt + validation_feedback
                data = await self._generate_json(
                    attempt_prompt,
                    stage=f"scene {scene_number}",
                    num_predict=3072,
                    expected="shots",
                )
                data["scene_number"] = scene_number
                try:
                    scene = ScenePlan.model_validate(data)
                    break
                except ValidationError as exc:
                    last_validation_error = exc
                    validation_feedback = (
                        "\n\nSCHEMA VALIDATION FAILURE — regenerate this scene. "
                        f"Attempt {scene_attempt}/3. Correct every listed field error; "
                        "all shot duration_seconds values must be greater than 0 and no "
                        "greater than 30. Do not reuse invalid values. Errors:\n"
                        + str(exc)[:2500]
                    )
                    logger.warning(
                        "Story Studio scene %s schema validation failed on attempt %s/3: %s",
                        scene_number,
                        scene_attempt,
                        str(exc)[:1000],
                    )
            if scene is None:
                raise RuntimeError(
                    f"Scene {scene_number} failed schema validation after 3 generation "
                    f"attempts: {last_validation_error}"
                ) from last_validation_error
            scenes_by_number[scene_number] = scene
            generation["scenes"] = [
                scenes_by_number[index].model_dump(mode="json")
                for index in sorted(scenes_by_number)
            ]
            if save_checkpoint:
                await save_checkpoint(
                    {"_generation_checkpoint": generation},
                    f"scene_{scene_number}_complete",
                )
            previous_summary = (
                f"Scene {scene.scene_number}: {scene.location}; "
                f"purpose: {scene.scene_purpose}; final action: {scene.shots[-1].visual_action}"
            )

        scenes = [scenes_by_number[index] for index in sorted(scenes_by_number)]
        narration_from_shots = " ".join(
            shot.narration.strip()
            for scene in scenes
            for shot in scene.shots
            if shot.narration.strip()
        ).strip()
        narration = foundation.narration_text.strip()
        if len(narration) < 30 and len(narration_from_shots) >= 30:
            narration = narration_from_shots

        package_data = foundation.model_dump(mode="json")
        package_data["scenes"] = [scene.model_dump(mode="json") for scene in scenes]
        package_data["narration_text"] = narration
        package = StoryPackage.model_validate(package_data)
        if save_checkpoint:
            await save_checkpoint(package.model_dump(mode="json"), "package_complete")
        return package
