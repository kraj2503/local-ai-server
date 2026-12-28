import pytest
from pydantic import ValidationError
from app.story_studio.services.generation_service import StoryPackage, _extract_json


def valid_package():
    return {
        "title": "The Mysterious Portal",
        "logline": "A curious boy discovers a portal beneath an old tree.",
        "synopsis": "A curious boy finds a hidden portal and must decide whether to enter.",
        "story_text": "A curious boy explores the garden. Beneath an old tree he discovers a glowing portal. He gathers courage, steps through, and finds a strange new world waiting.",
        "narration_text": "One quiet evening, a curious boy found something extraordinary beneath an old tree.",
        "characters": [{"name": "Hero", "description": "A curious young adventurer."}],
        "scenes": [{"scene_number": 1, "location": "Garden", "time_of_day": "Evening", "mood": "Mysterious", "scene_purpose": "Discover the portal.", "shots": [{"shot_number": 1, "duration_seconds": 6, "framing": "Wide shot", "camera_motion": "Slow push in", "visual_action": "A glowing portal appears beneath the tree.", "character_action": "Hero approaches cautiously.", "narration": "Something strange shimmered beneath the tree.", "dialogue": "What is that?", "sound_design": "Soft magical hum."}]}],
    }


def test_extracts_json_from_markdown_fence():
    assert _extract_json('```json\n{"title": "Test"}\n```') == {"title": "Test"}


def test_rejects_non_object_response():
    with pytest.raises(ValueError):
        _extract_json("No JSON was generated")


def test_story_package_schema_accepts_complete_package():
    package = StoryPackage.model_validate(valid_package())
    assert package.scenes[0].shots[0].duration_seconds == 6


def test_story_package_schema_rejects_missing_shot_actions():
    payload = valid_package()
    del payload["scenes"][0]["shots"][0]["visual_action"]
    with pytest.raises(ValidationError):
        StoryPackage.model_validate(payload)


def test_staged_generation_checkpoints_and_resumes():
    import asyncio
    import json
    from app.story_studio.services.generation_service import StoryStudioGenerationService

    class FakeProvider:
        def __init__(self):
            self.calls = []

        async def generate(self, messages, **kwargs):
            prompt = messages[-1].content
            self.calls.append(prompt)
            if "Create the story foundation" in prompt:
                return json.dumps({
                    "title": "Portal",
                    "logline": "A curious boy discovers a hidden portal.",
                    "synopsis": "A curious boy discovers a hidden portal and chooses to explore it.",
                    "story_text": "A curious boy explores his garden and discovers a glowing portal beneath an old tree. He hesitates, gathers courage, and steps into a strange new world where a small light welcomes him.",
                    "narration_text": "One evening, a curious boy discovered a glowing portal beneath an old tree.",
                    "characters": [{"name": "Hero", "description": "A curious young adventurer."}],
                })
            marker = "storyboard scene "
            scene_number = int(prompt.split(marker, 1)[1].split(" ", 1)[0])
            return json.dumps({
                "scene_number": scene_number,
                "location": f"Garden {scene_number}",
                "time_of_day": "Evening",
                "mood": "Mysterious",
                "scene_purpose": "Move the hero toward the portal.",
                "shots": [{
                    "shot_number": 1,
                    "duration_seconds": 6,
                    "framing": "Wide shot",
                    "camera_motion": "Slow push in",
                    "visual_action": "A glowing portal appears beneath the old tree.",
                    "character_action": "Hero approaches cautiously.",
                    "narration": "A strange light appeared beneath the tree.",
                    "dialogue": "What is that?",
                    "sound_design": "A soft magical hum.",
                }],
            })

    async def run():
        service = StoryStudioGenerationService(None)
        fake = FakeProvider()
        service.provider = fake
        saved = []

        async def checkpoint(data, stage):
            saved.append((data, stage))

        request = {
            "brief": "A boy discovers a mysterious portal in his garden.",
            "target_duration_seconds": 45,
            "aspect_ratio": "9:16",
            "visual_style": "stylized 3D animation",
        }
        package = await service._generate_package(request, {}, checkpoint)
        assert len(package.scenes) == 2
        assert saved[-1][1] == "package_complete"
        calls_before = len(fake.calls)
        resumed = await service._generate_package(request, saved[-2][0], checkpoint)
        assert resumed.title == package.title
        assert len(fake.calls) == calls_before

    asyncio.run(run())


def test_quality_gate_flags_incomplete_storyboard_and_runtime():
    from app.story_studio.services.generation_service import StoryStudioGenerationService

    service = StoryStudioGenerationService(None)
    package = StoryPackage.model_validate(valid_package())
    issues = service._deterministic_quality_issues(
        package,
        {
            "target_duration_seconds": 45,
        },
    )
    assert any("scenes" in issue for issue in issues)
    assert any("shots" in issue for issue in issues)
    assert any("durations total" in issue for issue in issues)


def test_quality_gate_accepts_structurally_complete_short_package():
    from app.story_studio.services.generation_service import StoryStudioGenerationService

    payload = valid_package()
    payload["story_text"] = " ".join(["A complete story develops and resolves the mystery."] * 12)
    payload["narration_text"] = " ".join(["The hero discovers the mystery and finds the courage to resolve it."] * 3)
    payload["characters"] = [{
        "name": "Hero",
        "visual_description": "A young curious adventurer with a blue jacket and bright expressive eyes.",
        "personality": "Brave and thoughtful",
        "role": "Discovers and resolves the mystery",
    }]
    payload["scenes"][0]["shots"] = [
        {
            "shot_number": 1, "duration_seconds": 7.5, "framing": "Wide shot",
            "camera_motion": "Slow push in", "visual_action": "The hero discovers a glowing portal.",
            "character_action": "The hero approaches the portal cautiously.",
            "narration": "A strange light appeared in the garden.", "dialogue": "What is that?",
            "sound_design": "A soft magical hum.",
        },
        {
            "shot_number": 2, "duration_seconds": 7.5, "framing": "Medium shot",
            "camera_motion": "Gentle dolly forward", "visual_action": "The portal opens and reveals a safe new world.",
            "character_action": "The hero steps through with confidence.",
            "narration": "The hero stepped forward into a new beginning.", "dialogue": "Here I go!",
            "sound_design": "A warm rising shimmer.",
        },
    ]
    package = StoryPackage.model_validate(payload)
    service = StoryStudioGenerationService(None)
    assert service._deterministic_quality_issues(package, {"target_duration_seconds": 15}) == []


def test_duration_profile_scales_story_and_scene_targets():
    from app.story_studio.services.generation_service import StoryStudioGenerationService

    service = StoryStudioGenerationService(None)
    short = service._duration_profile(15)
    long = service._duration_profile(60)
    assert short["scene_count"] == 1
    assert long["scene_count"] == 2
    assert short["narration_max_words"] < long["narration_max_words"]
    assert short["story_max_words"] < long["story_max_words"]


def test_quality_gate_flags_overlong_narration_and_missing_character_action():
    from app.story_studio.services.generation_service import StoryStudioGenerationService

    payload = valid_package()
    payload["story_text"] = " ".join(["A mystery unfolds and reaches a meaningful payoff."] * 12)
    payload["narration_text"] = " ".join(["The hero discovers a mystery and slowly understands the strange signal."] * 8)
    payload["characters"] = [{
        "name": "Hero",
        "visual_description": "A young curious adventurer with a blue jacket, sturdy boots, expressive eyes and a distinctive silhouette.",
        "personality": "Curious and brave",
        "role": "Discovers the portal",
    }]
    payload["scenes"][0]["shots"] = [
        {
            "shot_number": 1, "duration_seconds": 7.5, "framing": "Wide shot",
            "camera_motion": "Slow push in", "visual_action": "A glowing portal opens in the garden.",
            "character_action": "The figure remains visible near the portal.", "narration": "",
            "dialogue": "", "sound_design": "A low hum.",
        },
        {
            "shot_number": 2, "duration_seconds": 7.5, "framing": "Medium shot",
            "camera_motion": "Gentle dolly forward", "visual_action": "The portal pulses and fades.",
            "character_action": "The figure stays in place.", "narration": "",
            "dialogue": "", "sound_design": "A soft shimmer.",
        },
    ]
    service = StoryStudioGenerationService(None)
    issues = service._deterministic_quality_issues(
        StoryPackage.model_validate(payload), {"target_duration_seconds": 15}
    )
    assert any("Narration has" in issue for issue in issues)
    assert any("Hero has no explicit animatable action" in issue for issue in issues)

def test_scene_schema_validation_retries_with_field_feedback():
    import asyncio
    import json
    from app.story_studio.services.generation_service import StoryStudioGenerationService

    class FakeProvider:
        def __init__(self):
            self.scene_prompts = []

        async def generate(self, messages, **kwargs):
            prompt = messages[-1].content
            if "Create the story foundation" in prompt:
                return json.dumps({
                    "title": "The Quiet Signal",
                    "logline": "A young explorer follows a signal through a quiet garden.",
                    "synopsis": "A young explorer follows a mysterious signal and discovers a new friend.",
                    "story_text": (
                        "A young explorer hears a quiet signal beneath an old tree. "
                        "Following its gentle rhythm, the explorer discovers a tiny light "
                        "that has lost its way. Together they find the path home."
                    ),
                    "narration_text": (
                        "A young explorer heard a quiet signal beneath an old tree "
                        "and followed it toward a tiny lost light."
                    ),
                    "characters": [{"name": "Hero", "description": "A curious young explorer."}],
                })

            self.scene_prompts.append(prompt)
            scene = {
                "scene_number": 1,
                "location": "Garden",
                "time_of_day": "Evening",
                "mood": "Gentle mystery",
                "scene_purpose": "The hero follows the signal.",
                "shots": [{
                    "shot_number": 1,
                    "duration_seconds": 0 if len(self.scene_prompts) == 1 else 7.5,
                    "framing": "Wide shot",
                    "camera_motion": "Slow push in",
                    "visual_action": "A small light flickers beneath the old tree.",
                    "character_action": "Hero approaches the light carefully.",
                    "narration": "A signal glimmered beneath the tree.",
                    "dialogue": "",
                    "sound_design": "A quiet bell-like tone.",
                }, {
                    "shot_number": 2,
                    "duration_seconds": 7.5,
                    "framing": "Medium shot",
                    "camera_motion": "Gentle tracking move",
                    "visual_action": "The light rises and floats toward the path.",
                    "character_action": "Hero reaches out and follows the floating light.",
                    "narration": "The explorer followed its glow.",
                    "dialogue": "",
                    "sound_design": "A soft rising shimmer.",
                }],
            }
            return json.dumps(scene)

    async def run():
        service = StoryStudioGenerationService(None)
        fake = FakeProvider()
        service.provider = fake

        async def checkpoint(data, stage):
            return None

        package = await service._generate_package(
            {
                "brief": "A young explorer follows a mysterious signal.",
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "visual_style": "stylized 3D animation",
            },
            {},
            checkpoint,
        )
        assert len(package.scenes) == 1
        assert len(fake.scene_prompts) == 2
        assert "SCHEMA VALIDATION FAILURE" in fake.scene_prompts[1]
        assert "greater than 0" in fake.scene_prompts[1]
        assert package.scenes[0].shots[0].duration_seconds == 7.5

    asyncio.run(run())



def test_targeted_text_repair_preserves_storyboard_and_repairs_only_text():
    import asyncio
    import json
    from app.story_studio.services.generation_service import StoryStudioGenerationService

    class FakeProvider:
        def __init__(self):
            self.prompts = []

        async def generate(self, messages, **kwargs):
            prompt = messages[-1].content
            self.prompts.append(prompt)
            if '"story_text"' in prompt and "Repair only the story_text field" in prompt:
                return json.dumps({"story_text": " ".join(
                    ["Kael studies the strange signal and discovers its hidden meaning."]
                    * 30
                )})
            if "Repair only the narration_text field" in prompt:
                return json.dumps({"narration_text": " ".join(
                    ["Across the silent mountain, Kael follows the distant signal."]
                    * 18
                )})
            raise AssertionError("Unexpected generation request")

    async def run():
        service = StoryStudioGenerationService(None)
        fake = FakeProvider()
        service.provider = fake
        payload = valid_package()
        payload["story_text"] = "Kael watches the distant observatory signal and wonders what it means. " * 3
        payload["narration_text"] = "Kael follows the strange signal across the silent mountain."
        payload["characters"] = [{
            "name": "Hero",
            "description": "A curious young adventurer with a blue jacket, expressive eyes, sturdy boots and a distinctive silhouette.",
        }]
        package = StoryPackage.model_validate(payload)
        original_scenes = [scene.model_dump(mode="json") for scene in package.scenes]
        saved = []

        async def checkpoint(data, stage):
            saved.append((data, stage))

        repaired = await service._repair_text_content(
            package,
            {"target_duration_seconds": 60},
            checkpoint,
        )
        profile = service._duration_profile(60)
        assert profile["story_min_words"] <= len(repaired.story_text.split()) <= profile["story_max_words"]
        assert profile["narration_min_words"] <= len(repaired.narration_text.split()) <= profile["narration_max_words"]
        assert [scene.model_dump(mode="json") for scene in repaired.scenes] == original_scenes
        assert repaired.characters == package.characters
        assert len(fake.prompts) == 2
        assert saved[-1][1] == "text_content_repaired"
        assert all("Storyboard context:" not in prompt for prompt in fake.prompts)

    asyncio.run(run())


def test_targeted_narration_repair_trims_overlong_final_response():
    import asyncio
    import json
    from app.story_studio.services.generation_service import StoryStudioGenerationService

    class FakeProvider:
        def __init__(self):
            self.prompts = []

        async def generate(self, messages, **kwargs):
            prompt = messages[-1].content
            self.prompts.append(prompt)

            if "Repair only the narration_text field" in prompt:
                return json.dumps({
                    "narration_text": " ".join(
                        ["Elara follows the distant signal through the silent observatory."]
                        * 40
                    )
                })

            raise AssertionError("Unexpected generation request")

    async def run():
        service = StoryStudioGenerationService(None)
        fake = FakeProvider()
        service.provider = fake

        payload = valid_package()
        payload["story_text"] = (
            "Elara searches the abandoned observatory and discovers a mysterious portal. "
            * 35
        )
        payload["narration_text"] = (
            "Elara begins her search through the silent observatory."
        )
        package = StoryPackage.model_validate(payload)

        original_scenes = [
            scene.model_dump(mode="json") for scene in package.scenes
        ]
        original_characters = package.characters

        repaired = await service._repair_text_content(
            package,
            {"target_duration_seconds": 60},
        )

        profile = service._duration_profile(60)
        narration_words = len(repaired.narration_text.split())

        assert profile["narration_min_words"] <= narration_words
        assert narration_words <= profile["narration_max_words"]
        assert [scene.model_dump(mode="json") for scene in repaired.scenes] == original_scenes
        assert repaired.characters == original_characters
        assert len(fake.prompts) == 3

    asyncio.run(run())


def test_quality_review_uses_compact_storyboard_payload():
    import asyncio
    import json
    from app.story_studio.services.generation_service import StoryStudioGenerationService

    class FakeProvider:
        def __init__(self):
            self.prompt = ""
            self.kwargs = {}

        async def generate(self, messages, **kwargs):
            self.prompt = messages[-1].content
            self.kwargs = kwargs
            return json.dumps({"passed": True, "score": 92, "issues": []})

    async def run():
        service = StoryStudioGenerationService(None)
        fake = FakeProvider()
        service.provider = fake
        package = StoryPackage.model_validate(valid_package())
        review = await service._review_package(
            package, {"target_duration_seconds": 15}
        )
        assert review.passed is True
        assert fake.kwargs["num_predict"] == 1024
        assert "visual_action" in fake.prompt
        assert "character_action" in fake.prompt
        assert "camera_motion" not in fake.prompt
        assert "sound_design" not in fake.prompt
        assert "dialogue" not in fake.prompt

    asyncio.run(run())
