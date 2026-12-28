# Story Studio — Project Notes and Engineering Handoff

**Last updated:** 2026-12-28  
**Status:** Active prototype / experimental pipeline  
**Backend repository:** https://github.com/kraj2503/local-ai-server  
**Separate local workspace:** `~/homeai-story-studio` on the Dell Ubuntu host

This document consolidates the Story Studio goals, known backend structure, experimental local Blender/image-generation environment, measured test results, limitations, and recommended engineering sequence. It distinguishes confirmed repository code from separate local scripts and future plans.

## 1. Product goal

Create story-aware cinematic shorts targeting:
- 45–60 seconds, 1080×1920 vertical, 24 fps.
- Roughly 12–18 shots, paced to the story.
- Reusable environments and a consistent Hero Boy character.
- Motivated camera coverage, spatial blocking, real prop interaction, and continuity.
- Narration synchronized to the edit, with pauses and ambience.
- Visual effects that support story beats.
- Quality checks for pacing, framing, continuity, audio, and render integrity.

The goal is not a slideshow with slow zooms. The system should make directorial choices: hook, setup, escalation, climax, payoff; varied shot sizes and angles; motivated movement; readable actions; and a compelling opening.

## 2. Intended director architecture

- **Story/pacing director:** structure each short around hook, setup, escalation, climax, and payoff. Shot duration and intensity follow the beat.
- **Shot planner:** choose establishing/wide, tracking, medium, close-up, extreme close-up, POV/OTS, low angle, overhead, insert, and reaction coverage. Avoid consecutive repeated compositions without a narrative reason.
- **Camera director:** use explicit targets and motivated movement; maintain screen direction and geography; respect the 180-degree rule unless deliberately crossed; compose for 9:16.
- **Character blocking and interaction:** define root positions/facing; combine in-place cycles with root motion; use dedicated hand/prop contact points; coordinate body movement with moving props; use IK and pole targets; avoid impossible reaches.
- **Continuity manager:** track character position/facing, prop state, environment, lighting, screen direction, and action state across shots.
- **Future audience feedback:** aggregated, authorized retention analytics may inform pacing later. This is not implemented.

## 3. Backend code in this repository

Known Story Studio paths:
- `app/api/routes/story_studio.py`
- `app/api/routes/story_studio_animatic.py`
- `app/db/models/story_studio.py`
- `app/db/models/story_studio_run.py`
- `app/schemas/story_studio.py`
- `app/schemas/story_studio_generation.py`
- `app/story_studio/services/generation_service.py`
- `app/story_studio/services/animatic_service.py`
- `app/story_studio/services/voice_service.py`
- `app/story_studio/services/image_generation_service.py`
- `web/app.js`, `web/index.html`, `web/styles.css`

Tests discussed:
- `tests/test_story_studio_generation.py`
- `tests/story_studio/test_animatic_service.py`

Story generation uses Ollama through the provider/service layer. Story packages include story, scene, and shot-planning data. A performance improvement reduced repeated full-package generation, compacted prompts, preserved checkpoints, and added timing logs.

Episode/run persistence exists. Episode animatic linkage was added using migration `6e2f9a1c4b70_add_story_studio_episode_animatic.py`, down revision `5d9a2c7e41f0`; it was reported applied with Alembic head `6e2f9a1c4b70`. Historical reported test results: 13 tests passed for generation work and 18 tests passed after persistence/UI work. These are prior session results, not a claim that current main has just been re-tested.

### Animatic limitation

The existing animatic path has used static images with FFmpeg zoom/pan and fades. This is an animatic, not actual character animation.

A reported 60-second output had about 36.3 seconds of narration followed by about 23.7 seconds of silence because a single narration file was padded to video duration. Improve this with shot/beat-level narration segments, explicit timing, per-segment synthesis, separate ambience/effects tracks, and automated silence/duration checks. Do not stretch speech unnaturally to fill the timeline.

## 4. Separate local Blender workspace — not confirmed committed

The following files were described under `~/homeai-story-studio` on the Dell. They are **not confirmed present in this Git repository**:
- `scenes/hero_boy_studio_v5.blend`
- `scripts/story_studio_scene_builder.py`
- `scripts/story_studio_character_blocking.py`
- `scripts/story_studio_blender_render.py`
- `scripts/test_story_studio_character_reach.py`
- `scripts/test_story_studio_observatory_door.py`
- `scripts/test_story_studio_observatory_reach.py`

Do not assume these files are synchronized with Git until copied, reviewed, and committed. Avoid blindly committing the whole workspace: it may contain large models, weights, renders, caches, and machine-specific files.

### Blender scene and rig

- Blender 5.0.1; scene `hero_boy_studio_v5.blend`.
- EEVEE; original scene 1024×1024 at 24 fps.
- Camera `V5_Camera`; armature `Armature`.
- Rig bones use Mixamo names such as `mixamorig:Hips`, `mixamorig:Spine`, `mixamorig:RightArm`, `mixamorig:RightForeArm`, `mixamorig:RightHand`, and corresponding left/leg bones.
- Character initially faces negative Y.
- Available actions reported: cheer, dance, death, fall, idle, jump, punch, run, walk, wave.
- Walk is in-place; root motion/blocking is needed for world travel.

### Procedural environment builder

The local `story_studio_scene_builder.py` was described as supporting forest, village/town, castle/palace, ruins/temple/observatory presets; ground/path, trees, houses, columns, lighting, and per-scene collections named like `HomeAI_Environment_Scene_###`.

The observatory builder creates a hinge Empty, door mesh/panels, and handle. Semantic metadata includes `homeai_interaction_kind = "hinged_door"` and `homeai_interaction_target = "observatory_door"`. A cylinder/cone naming bug was fixed by naming the created object before assigning its material.

### Character blocking / interaction helper

The local `story_studio_character_blocking.py` was described as providing:
- An Empty root control parented to the armature while preserving its world matrix.
- Start/end root position and yaw keyframes.
- Scoped interaction target lookup by exact object name or semantic ID.
- Open/close/activate/deactivate/rotate prop animation.
- Hand IK reach with an optional target parented to a moving prop.
- Optional IK pole target.

The default hand bone was corrected to `mixamorig:RightHand`.

**Known caveat:** reach influence was originally keyed from 0 at `start`, to full influence at `contact`, then linearly back to 0 at `end`. A proposed `hold_end` extension was discussed but is not confirmed applied or tested.

### Blender render director

The local `story_studio_blender_render.py` was described as supporting a global shot timeline, NLA action strips, per-shot environment selection, character blocking, object interactions, IK reach, camera target objects/coordinates, framing presets, basic camera motion, and per-shot rendering.

Manifest fields described include top-level scene, resolution, fps, output root, and shots; per-shot fields include scene ID, location, time of day, mood, character action, blocking, interaction, character reach, camera target, framing, camera motion, lens/distance, and duration. The manifest contract needs to be checked into the repository and validated with a schema.

## 5. Observatory door experiment — measured results

The test environment used scene ID 992 and location preset `ancient observatory`.

Initial measured positions:
- Armature: `(0, 0, 0)`.
- Handle origin: approximately `(1.42, 5.285, 1.42)`.
- Hinge origin: approximately `(-1.78, 5.42, 1.42)`.
- Character root after blocking: `(1.338, 5.235, 0)`.
- Character yaw: 180 degrees.

The original armature was more than five metres from the handle. Blocking brought the hand close enough to establish initial IK contact.

The diagnostic first measured the hand bone matrix origin, then was corrected to report evaluated hand head and tail in world coordinates. The hand tail is a better rough grasp proxy for this rig, but production should use explicit palm/grip and prop contact locators.

### 75-degree opening test

| Frame | IK influence | Hand-tail to target |
|---:|---:|---:|
| 1 | 0.00 | 1.0434 m |
| 12 | 1.00 | 0.0835 m |
| 24 | 0.74 | 0.8129 m |
| 36 | 0.26 | 2.7798 m |
| 48 | 0.00 | 4.2419 m |

### 25-degree opening test

| Frame | IK influence | Hand-tail to target |
|---:|---:|---:|
| 1 | 0.00 | 1.0434 m |
| 12 | 1.00 | 0.0835 m |
| 24 | 0.84 | 0.2202 m |
| 36 | 0.50 | 0.8270 m |
| 48 | 0.16 | 1.5079 m |

The 25-degree swing improved the result but did not maintain contact. The handle moves with the door and travels away from the stationary character. A structurally parented IK target does not guarantee a physically plausible reach.

The last confirmed diagnostic showed IK chain count 3, stretch disabled, use tail enabled, 500 iterations, and **no pole target**. A later proposal to add a pole target and hold IK through the door swing was not confirmed as applied or tested.

**Conclusion:** structural checks passed (IK constraint exists, target is parented to handle, target follows handle, hinge animation is created), but the complete interaction has not passed a physical/visual contact test. A more plausible action is approach → reach → grip/turn → pull door a small amount while moving the character body/root → release → step through. Design the interaction as one coordinated movement.

## 6. Dell image-generation environment

Reported machine:
- Ubuntu 26.04.1 LTS.
- AMD Radeon RX 5600M / Navi 10 discrete GPU, 6 GB VRAM.
- Integrated Renoir/Vega GPU.
- 14 GB system RAM; Vulkan available.
- About 57 GB disk free at one reported point; free space changes and must be checked before large downloads.

### stable-diffusion.cpp

Local clone reported at `~/homeai-story-studio/image-engine/src/stable-diffusion.cpp`. It was built with Vulkan and CUDA/HIP disabled:

```bash
cmake -B build -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DSD_VULKAN=ON \
  -DSD_CUDA=OFF \
  -DSD_HIPBLAS=OFF
cmake --build build --config Release -j2
```

Binaries: `build/bin/sd-cli`, `build/bin/sd-server`.

A manual SD 1.5 512×512 generation at 15 steps was reported successful in roughly 28–30 seconds using CPU text encoder/VAE and Vulkan diffusion. Checkpoint: `v1-5-pruned-emaonly.safetensors`. Do not commit model weights.

A systemd service `local-ai-story-image.service` was reported running the SD server on localhost port 8368. Endpoints described: `POST /sdcpp/v1/img_gen`, `GET /sdcpp/v1/jobs/{id}`, and a job-cancellation endpoint. Verify the actual service/API before relying on them.

### ROCm

ROCm was attempted, but `rocminfo` and a HIP device-count test reportedly segfaulted. Vulkan worked. Do not assume ROCm/PyTorch ROCm is usable without fresh testing.

## 7. Ollama

Ollama was available on the Dell at `http://127.0.0.1:11434`; one configured model was `qwen3.5:4b`. A post-reboot benchmark reported approximately 46 generated tokens/s and 131.5 prompt-evaluation tokens/s. These are historical, load-dependent measurements.

## 8. Known limitations

1. Static-image animatics are not final character animation.
2. Narration timing needs segmentation and synchronization; padding a short narration with silence creates dead air.
3. In-place walk cycles need root motion or blocking.
4. Observatory reach is structurally connected but does not maintain contact through the tested door swing.
5. Latest confirmed diagnostic has no IK pole target.
6. Bone endpoints approximate a grip; explicit hand and prop contact locators are needed.
7. Door angle, hinge axis, handle transform, approach direction, root path, and camera geography must be designed together.
8. The standalone Blender scripts/assets are not confirmed committed here.
9. Model weights, generated media, `.blend` files, caches, and machine-specific service files should not be added indiscriminately.
10. Never commit credentials, databases, personal career data, or private application data.

## 9. Recommended next steps

### P0 — reproducible interaction test
- Bring Blender scripts into Git as one reviewed, coherent source set.
- Create a reproducible test scene from the rig and observatory preset.
- Add explicit root approach and pull movement.
- Add dedicated palm/grip and handle contact locators.
- Verify target local transform relative to the handle.
- Add a pole target and inspect elbow behavior.
- Animate grip/turn/pull with a small opening angle and coordinated body movement.
- Release before step-through.
- Render a low-resolution preview and inspect actual frames.

### P1 — reusable cinematic director
- Define and validate a shot-manifest schema.
- Separate story beats, shot selection, blocking, camera, interaction, and continuity.
- Add coverage/repetition checks and vertical composition checks.
- Support preview renders and resumable shot rendering.

### P2 — audio/picture synchronization
- Store narration segments with explicit timing.
- Synthesize per-segment dialogue.
- Mix dialogue, ambience, and effects independently.
- Validate total duration and silence distribution.

### P3 — application integration
- Persist render jobs and artifact paths.
- Expose progress, cancellation, retry, and resume.
- Attach generated previews/renders to episodes.
- Preserve storyboard and job state across reloads.

### P4 — quality/iteration
- Add continuity, contact, framing, and render validation.
- Use human review of preview renders.
- Consider aggregated audience-retention feedback only later.

## 10. Git and asset policy

Commit source code, tests, small configuration examples, schemas, and documentation. Do not commit `.env`, tokens, passwords, private certificates, databases or personal data, model checkpoints, rendered videos, image batches, caches, temporary frames, or large Blender scenes unless deliberately managed with Git LFS and licensing/size reviewed.

Before importing the separate local workspace, inspect its contents and licensing. Commit only reviewed source/tests and an asset setup guide; use Git LFS or an artifact store for approved large assets.
