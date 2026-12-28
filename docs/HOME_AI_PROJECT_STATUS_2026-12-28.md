# Home AI / Local AI Server --- Project Status, Accomplishments, Roadmap

> **Status snapshot:** 28 December 2026\
> **Repository discussed in project history:**
> [kraj2503/local-ai-server](https://github.com/kraj2503/local-ai-server)\
> **Primary working directory mentioned in terminal sessions:**
> `~/Desktop/local-ai-server`\
> **Document purpose:** Consolidate the project history, known
> implementation state, accomplishments, unresolved work, and intended
> direction into one durable project handover.

------------------------------------------------------------------------

## 1. Executive summary

The project is a self-hosted **Home AI / Local AI Server** intended to
become a private, extensible personal AI platform running on the user's
own hardware. The work has moved beyond a simple chat wrapper: the
project has accumulated a FastAPI service, local model integration, a
browser UI, persistent data, job-discovery and career-assistant
workflows, smart-home device integration, and a Story
Studio/video-generation area.

The main product areas evidenced in the project conversations are:

1.  **Core Home AI server** --- FastAPI application, local inference
    integration, web UI, persistent database, and system service
    management.
2.  **Chat / local inference** --- Ollama integration, with `qwen3.5:4b`
    configured in at least one environment.
3.  **Job Assistant** --- career profile as a source of truth, job
    discovery, listing persistence, deduplication/scoring, matching,
    recruiter contacts, and execution/run tracking.
4.  **Inbox** --- a first-class navigation area in the UI; the exact
    current feature completeness needs a code review.
5.  **Smart Home** --- Tuya account/cloud onboarding investigation and
    LAN device discovery/control work.
6.  **Story Studio** --- local video/story generation requirements and
    service structure were being developed; the latest visible project
    conversation references generation service and Ollama provider
    files.
7.  **Operations and security** --- systemd service, Tailscale remote
    access, secret rotation and Git-history cleanup, and repository
    hygiene.

**Overall assessment:** there is clear evidence of a functioning server
process and meaningful feature implementation. The next phase should be
a disciplined repository audit, security closure, end-to-end
verification of each feature, and a single prioritized roadmap. Several
topics were discussed or patched in prior sessions, but the available
conversation summaries do not prove that every proposed patch was
merged, deployed, or tested successfully.

------------------------------------------------------------------------

## 2. Evidence and confidence model

This document intentionally distinguishes four kinds of statements:

-   **Chat-confirmed:** directly visible in the retained project
    conversation history, including commands, outputs, file names, or UI
    excerpts.
-   **Reported implementation:** discussed as existing or shown in a UI,
    but no complete current source snapshot is available here.
-   **Planned / unresolved:** explicitly requested, proposed, or left
    for a later step.
-   **Needs verification:** cannot be established from the retained
    conversation or a live repository inspection.

### GitHub verification limitation

The repository URL discussed in prior sessions is
`https://github.com/kraj2503/local-ai-server/`. In this session, the
linked GitHub account returned no accessible repositories for owner
`kraj2503`; direct repository access also failed, and a public search
did not surface the requested repository. This may mean the repository
is private, the connected GitHub account lacks access, or the repository
has moved/changed visibility.

Consequently:

-   No claim is made that this document reflects the current contents of
    `main`.
-   No current commit SHA, branch head, release, PR status, or CI status
    could be verified.
-   No files were changed in GitHub as part of preparing this report.
-   A fresh local checkout or corrected GitHub authorization is required
    to reconcile this history with the actual source tree.

This is important: the project history contains implementation details,
but those details should not be mistaken for a verified audit of the
current remote branch.

------------------------------------------------------------------------

## 3. Product vision and intended architecture

### 3.1 Product direction

Build a private, self-hosted personal AI server that can:

-   Run local language models without depending on a hosted AI provider
    for ordinary operation.
-   Expose a browser-based interface for chat and specialized workflows.
-   Persist user-owned data and application state in a local database.
-   Connect to other devices and services on the home network.
-   Provide focused assistants rather than forcing every task into one
    generic chat interface.
-   Support remote access through a private network overlay such as
    Tailscale.
-   Grow modularly, so job discovery, smart-home control, and
    media/story generation can evolve independently.

### 3.2 Known technology and runtime elements

  ---------------------------------------------------------------------------
  Area                    Evidence from project       Confidence
                          history                     
  ----------------------- --------------------------- -----------------------
  Backend                 FastAPI / Uvicorn service;  Chat-confirmed
                          `app/` package              

  Local model runtime     Ollama at                   Chat-confirmed
                          `http://127.0.0.1:11434` in 
                          one environment             

  Configured model        `qwen3.5:4b` in one         Chat-confirmed
                          environment                 

  Database                SQLite-backed application   Chat-confirmed
                          tables; migrations under    
                          `migrations/versions`       

  Frontend                `web/` directory,           Chat-confirmed
                          `web/app.js`,               
                          `web/index.html`            

  Service manager         systemd unit                Chat-confirmed
                          `local-ai-server.service`   

  Remote access           Tailscale setup and adding  Chat-confirmed
                          another Mac were discussed  

  Smart-home              Tuya cloud onboarding plus  Chat-confirmed
                          LAN discovery               

  Story Studio            `app/story_studio/` and     Chat-confirmed
                          provider/service modules    

  Job Assistant           `app/job_assistant/` and    Chat-confirmed
                          multiple job-related        
                          database tables             
  ---------------------------------------------------------------------------

The exact Python, JavaScript, framework, database, migration, and
deployment versions should be captured from the current checkout during
the next audit.

------------------------------------------------------------------------

## 4. Accomplishments and implementation history

### 4.1 Core server and service operation

**Accomplishments evidenced in the conversations**

-   A systemd service named `local-ai-server.service` was installed and
    used to run the application.

-   A terminal check returned:

    ``` text
    local-ai-server.service loaded active running Local AI Server - FastAPI
    ```

-   The service was restarted/managed through systemd during
    troubleshooting.

-   The project has a recognizable application layout with `app/`,
    `web/`, and `migrations/` directories.

-   The service was treated as a persistent server rather than a one-off
    development process.

**Current status**

-   The service was confirmed active in a prior session, not rechecked
    on 28 December 2026.
-   Runtime health, boot persistence, log cleanliness, and current
    process configuration need a fresh check.
-   The host-specific service file, environment file path, working
    directory, and restart policy should be documented in deployment
    documentation.

**Recommended verification commands**

``` bash
systemctl status local-ai-server.service --no-pager
systemctl is-enabled local-ai-server.service
journalctl -u local-ai-server.service -n 200 --no-pager
```

### 4.2 Local inference / Ollama

**Accomplishments and findings**

-   Ollama was configured at `http://127.0.0.1:11434`.

-   The configured model shown by the application settings was
    `qwen3.5:4b`.

-   A generation test failed with a connection error:

    ``` text
    URL: http://127.0.0.1:11434
    Model: qwen3.5:4b
    ERROR: LLMGenerationError('Ollama generation failed')
    CAUSE: ConnectError('All connection attempts failed')
    ```

-   The failure was identified as a connection/reachability problem
    rather than evidence that the model name or prompt was invalid.

-   The user proposed testing from a Dell machine to avoid confusion
    about which host was running Ollama.

**Current status**

-   Model configuration is known from one environment.
-   Successful inference from the currently deployed server is **not**
    established by the retained evidence.
-   The host running Ollama and the host running FastAPI must be made
    explicit. If they differ, `127.0.0.1` is incorrect from the FastAPI
    host and must be replaced with a reachable host address or
    private-network DNS name.
-   The service account's environment must be checked independently from
    an interactive shell.

**Next verification**

``` bash
curl -sS http://127.0.0.1:11434/api/tags
```

Run this on the same machine/container/network namespace as the FastAPI
process. Then test the configured model using the application's own
provider path. Record model availability, timeout behavior, and a
successful end-to-end generation result.

### 4.3 Web UI and navigation

A retained UI excerpt shows a Home AI interface with:

-   Home AI branding and a personal-server indicator.
-   Connection status.
-   Navigation entries for **Chat**, **Jobs**, and **Inbox**.
-   A disconnect action.
-   A Job Assistant page with a **Career profile** section.
-   A **Job openings** section described as profile-driven discovery.
-   Copy indicating that listings are fetched from public sources,
    deduplicated, and scored.

Files referenced during UI work include:

-   `web/app.js`
-   `web/index.html`

**Accomplishments evidenced**

-   A multi-section web UI exists.
-   The Jobs area is not merely a placeholder in the design: the UI
    excerpt exposes career-profile and job-opening concepts.
-   UI pagination work was attempted, and patch application failures
    were diagnosed against locally changed files.

**Important patch history**

A patch named `HomeAI_Job_UI_Pagination.patch` did not apply cleanly.
The reported failures were:

``` text
error: patch failed: web/app.js:896
error: patch failed: web/index.html:445
```

A current-files ZIP (`HomeAI_UI_Current_Files.zip`) was then supplied
for reconciliation. This establishes that the patch was incompatible
with the exact local file state at that point; it does not establish
that pagination was subsequently implemented or merged.

**Current status**

-   UI structure is evidenced.
-   Pagination implementation and current behavior need source-level
    verification.
-   Inbox behavior and the exact completeness of Chat/Jobs/Inbox need a
    route-by-route and interaction-by-interaction audit.
-   UI API error handling, loading states, empty states, pagination
    boundaries, and mobile responsiveness should be tested.

### 4.4 Job Assistant

This is one of the most developed feature areas in the retained history.

#### Career profile as source of truth

The UI explicitly describes a career profile as information maintained
once and reused for job matching and tailored resumes. A retained
excerpt showed:

-   `JOB ASSISTANT · SOURCE OF TRUTH`
-   `Career profile`
-   `Revision 1`
-   A description that Home AI uses the profile for job matching and
    tailored resumes.

This indicates an intended canonical profile rather than repeatedly
collecting career information for each job.

#### Job discovery and matching

The UI text and database inspection indicate work on:

-   Public-source job discovery.
-   Job listing persistence.
-   Deduplication.
-   Relevance scoring.
-   Profile-driven job matching.
-   Discovery-run tracking.
-   Job execution tracking.
-   Recruiter contact storage.

A database inspection returned these job-related tables:

``` text
job_company_sources
job_discovery_runs
job_executions
job_listings
job_matches
job_recruiter_contacts
scheduled_jobs
```

This is strong evidence that the data model has been laid out for a
multi-stage job workflow.

#### Accomplishments

-   Career profile concept and UI established.
-   Job openings UI established.
-   Job-related schema/tables created or present in the inspected
    database.
-   Discovery runs and scheduled jobs have dedicated persistence
    structures.
-   Listings and matches are separate concepts, allowing raw discovery
    results to be distinguished from profile-specific relevance.
-   Recruiter contacts have a dedicated table.
-   The project has discussed job discovery architecture and inspected
    the corresponding package and configuration.
-   A pagination patch was attempted, although clean application was not
    confirmed.

#### Current status and gaps

The database table names alone do not prove every workflow is fully
operational. The following must be tested:

1.  Career profile create, edit, revision, and retrieval.
2.  Source configuration and per-source enable/disable behavior.
3.  Discovery execution and error reporting.
4.  Listing normalization and canonical URL handling.
5.  Deduplication across repeated runs and multiple sources.
6.  Relevance scoring and explanation of scores.
7.  Match persistence and re-scoring after profile changes.
8.  Recruiter contact extraction, validation, and provenance.
9.  Scheduled execution, locking, retry, and failure recovery.
10. UI pagination, filtering, sorting, and empty states.
11. Resume tailoring, if implemented, including safeguards against
    inventing user credentials.

#### Previously identified source reliability concern

A prior request asked for a database of sites that returned HTTP 401 or
403 so that blocked sources could be tracked rather than repeatedly
treated as ordinary successful sources. A patch was requested to add
this behavior and then re-check all changes.

**Status:** the requirement is evidenced; successful implementation and
current schema are not verified. It should be treated as an open
acceptance item until the code and database are checked.

### 4.5 Smart Home / Tuya integration

The smart-home work focused on getting Tuya devices discoverable and
controllable without depending entirely on a fragile cloud-login flow.

#### Tuya cloud onboarding investigation

The conversation history records the following troubleshooting sequence:

-   Tuya account authorization was attempted.
-   The user created a product/project with India selected.
-   Cloud development was enabled and authorization was completed.
-   The Tuya app offered account authorization / OAuth 2.0 options.
-   A QR code appeared, but scanning it with the Tuya mobile app
    resulted in expiry or no visible state change in the Home AI app.
-   The user asked to investigate the correct flow and noted that the
    expected cloud-development options were not visible in the mobile
    app.
-   The user confirmed that the app had a scanner.

**Conclusion:** the cloud authorization path was investigated but the
retained history does not establish a successful end-to-end account
link. Do not mark Tuya cloud login as complete without retesting.

#### LAN discovery and device identity

A later troubleshooting session focused on patching the local discovery
path. The inspected code areas included:

-   `app/db/models/smart_home_device.py`
-   `app/smart_home/tuya_lan.py`
-   Migration files under `migrations/versions`

The grep checks specifically looked for:

-   `mac_address`
-   `last_ip`
-   `last_mac`
-   `_ip_for_mac`
-   `_neighbor_table`
-   `discover_device`

This indicates work to correlate devices by MAC address and resolve
their current IP from the local neighbor/ARP table, rather than relying
only on stale IP addresses.

**Accomplishments evidenced**

-   Smart-home device persistence exists.
-   A Tuya LAN discovery module exists.
-   Device identity and IP/MAC correlation were being addressed.
-   A focused patch-first approach was requested rather than broad
    unrelated changes.

**Current status**

-   The exact final patch contents and test results are not in the
    retained history.
-   The cloud QR authorization flow remains unverified.
-   LAN discovery, IP refresh, MAC matching, device control, and state
    polling need end-to-end tests.

**Recommended acceptance tests**

1.  Discover a device on the same LAN.
2.  Persist its stable identity (especially MAC, where available).
3.  Change its DHCP lease/IP and confirm rediscovery updates the IP
    without creating a duplicate.
4.  Restart the server and confirm the device record remains usable.
5.  Send a read-only status request.
6.  Execute a safe on/off command against a test device.
7.  Confirm errors are visible and do not silently mark a device as
    online.
8.  Verify behavior when the device is offline or the neighbor table has
    no entry.

### 4.6 Story Studio / local media generation

The latest retained project conversation is titled **Local Video
Generation Specs** (24 December 2026). A command in that conversation
added ignore rules for Story Studio temporary and generated output. The
command also referenced these source paths:

-   `app/providers/ollama.py`
-   `app/story_studio/services/generation_service.py`
-   `web/`

The ignore rules added were:

``` gitignore
# Home AI / Story Studio temporary files
*.bak
*.bak-*
*.orig
*.before-*
*.pre_quality
__pycache__/
*.py[cod]

# Generated Story Studio output
story-studio-output/
story_studio_output/
```

**Accomplishments evidenced**

-   A Story Studio package exists under `app/story_studio/`.
-   A generation service module exists.
-   An Ollama provider module exists.
-   Story Studio temporary files and generated output were explicitly
    considered in repository hygiene.
-   Local video-generation specifications were being discussed.

**Current status**

The retained excerpt does not include the complete video-generation
specification, implementation plan, test results, or actual output
pipeline. Therefore the following remain to be audited rather than
assumed complete:

-   Story/project data model.
-   Prompt and script generation.
-   Scene/shot planning.
-   Image generation or image sourcing.
-   Video generation backend and model requirements.
-   Audio, narration, subtitles, and synchronization.
-   Job queue, progress reporting, cancellation, and retries.
-   Storage layout, output manifests, and cleanup.
-   Hardware/VRAM/RAM requirements and quality presets.
-   Provider timeouts and graceful failure when Ollama or a media
    backend is unavailable.
-   UI workflow from prompt to completed output.

The `.gitignore` changes are a confirmed repository-hygiene action; they
are not evidence that the generation pipeline itself is complete.

### 4.7 Site/source reliability and HTTP 401/403 tracking

A prior codebase-inspection session requested a patch that would create
a database file/table for sites returning 401 or 403 responses. The
intent was to persist blocked-source outcomes so discovery could learn
which sites are inaccessible and avoid repeatedly treating them as
ordinary failures.

**Desired behavior to formalize**

-   Record source URL/domain, HTTP status, timestamp, request context,
    and failure classification.
-   Distinguish authentication-required (401), forbidden/blocked (403),
    rate-limited (429), transient server failures (5xx), and network
    errors.
-   Avoid storing secrets, cookies, or authorization headers.
-   Use retry/backoff policies appropriate to the failure class.
-   Surface source health in the Jobs UI or source-management view.
-   Allow manual re-enable/recheck after a source's access changes.

**Status:** requested and patch work discussed; final merge and behavior
need verification.

### 4.8 Security and repository hygiene

A previous session explicitly requested:

-   Rotate all passwords/secrets.
-   Remove `.env` from Git history.

These are security-critical tasks. The retained history records the
request, not a verified completion report.

The 24 December 2026 command appended ignore patterns for:

-   Backup files (`*.bak`, `*.orig`, and related suffixes).
-   Python bytecode and `__pycache__`.
-   Story Studio generated output directories.

It then ran `git check-ignore` against sample paths and `web`. The
command is visible, but the output is not retained in the current
project summary, so the success of every ignore check is not
independently confirmed.

**Security closure checklist**

-   [ ] Identify all tracked `.env` files and files containing secrets.
-   [ ] Rotate every credential that was ever committed or exposed.
-   [ ] Rewrite Git history to remove secret-bearing files and blobs.
-   [ ] Force-push the cleaned history only after coordinating all
    clones.
-   [ ] Verify old credentials are revoked, not merely replaced locally.
-   [ ] Audit GitHub Actions secrets, deployment secrets, and local
    service environment files.
-   [ ] Confirm `.env`, database files, logs, generated media, and local
    model files are ignored as appropriate.
-   [ ] Check the repository for API keys, passwords, tokens, cookies,
    and private URLs.
-   [ ] Ensure logs and error messages redact credentials.
-   [ ] Document safe backup and restore procedures for the database and
    user data.

**Important:** removing `.env` from the latest commit is not sufficient
if the secret remains in earlier Git objects. History cleanup and
credential rotation are separate required operations.

### 4.9 Remote access / Tailscale

The project history includes setup work for Tailscale and a request for
commands to connect another Mac to the same private network.

**Accomplishments evidenced**

-   Tailscale was part of the intended remote-access setup.
-   A second Mac onboarding workflow was requested.
-   The goal was to reach the Home AI server securely from another
    personal device.

**Current status**

The retained context does not include the final device-join output or a
successful remote HTTP request. The setup should be verified rather than
assumed.

**Recommended verification**

-   Confirm the server and second Mac are logged into the intended
    tailnet.
-   Confirm the server's Tailscale IP or MagicDNS name.
-   Confirm the FastAPI bind address and firewall permit access from the
    tailnet.
-   Test the health endpoint from the second Mac.
-   Keep the service off the public internet unless a separate,
    deliberate reverse-proxy/security design is implemented.
-   Require authentication for any non-loopback exposure.

------------------------------------------------------------------------

## 5. Known database model / schema inventory

The following table names were explicitly returned by a database
inspection in the project history:

  ------------------------------------------------------------------------------
  Table                      Likely responsibility based Evidence
                             on name                     
  -------------------------- --------------------------- -----------------------
  `job_company_sources`      Configured company/source   Table name observed
                             discovery targets           

  `job_discovery_runs`       Discovery run history and   Table name observed
                             status                      

  `job_executions`           Executed job                Table name observed
                             workflows/tasks             

  `job_listings`             Normalized job listing      Table name observed
                             records                     

  `job_matches`              Career-profile-to-listing   Table name observed
                             match results               

  `job_recruiter_contacts`   Recruiter/contact details   Table name observed

  `scheduled_jobs`           Scheduled/background job    Table name observed
                             definitions                 
  ------------------------------------------------------------------------------

These responsibilities are inferred from names and surrounding UI
context. Exact columns, indexes, foreign keys, migration history, and
data integrity constraints must be checked against the current models
and database.

Other database areas referenced by conversation include smart-home
device persistence and migration files, but the complete table inventory
was not retained.

------------------------------------------------------------------------

## 6. Timeline of major work

  -----------------------------------------------------------------------
  Date / period           Workstream              What the history
                                                  records
  ----------------------- ----------------------- -----------------------
  9 Nov 2026              Core server / LangGraph Work on building the
                                                  LangGraph server and
                                                  local assistant
                                                  architecture.

  12 Nov 2026             Host setup / service    Linux desktop/power
                          operation               configuration and
                                                  managing the app as a
                                                  systemd service.

  12 Nov 2026             Remote access           Tailscale setup;
                                                  commands requested to
                                                  connect another Mac.

  5 Dec 2026              Codebase inspection     Inspected job assistant
                                                  modules, configuration,
                                                  database tables, and UI
                                                  state.

  5 Dec 2026              Job UI                  Career profile, job
                                                  openings,
                                                  source-of-truth profile
                                                  design, and pagination
                                                  patch attempt.

  5 Dec 2026              Repository/security     Asked to rotate
                                                  credentials and remove
                                                  `.env` from Git
                                                  history.

  6 Dec 2026              Source reliability      Requested persistent
                                                  tracking for sites
                                                  returning 401/403 and a
                                                  patch review.

  6 Dec 2026              Smart Home              Focused Tuya LAN patch
                                                  investigation using
                                                  device MAC/IP and
                                                  neighbor-table logic.

  6 Dec 2026              Local inference         Ollama connection
                                                  failure observed; Dell
                                                  host proposed for a
                                                  clean test.

  11 Dec 2026             Project status          Asked for a
                                                  consolidated account of
                                                  plan, completed work,
                                                  and next steps.

  24 Dec 2026             Story Studio            Local video-generation
                                                  specifications; ignore
                                                  rules added for
                                                  backups, Python cache,
                                                  and generated Story
                                                  Studio output.

  28 Dec 2026             Project documentation   Requested a complete
                                                  status,
                                                  accomplishments, tasks,
                                                  and plans document
                                                  cross-checked against
                                                  GitHub.
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 7. Current status by workstream

  --------------------------------------------------------------------------------
  Workstream              Current evidence-based     Main next action
                          status                     
  ----------------------- -------------------------- -----------------------------
  Core FastAPI service    Previously observed active Recheck health, logs, boot
                          under systemd              enablement, and deployment
                                                     config

  Ollama integration      URL/model configured;      Verify correct host and
                          connection failure         successful generation from
                          observed in one test       service context

  Web UI                  Chat, Jobs, Inbox          Audit current routes, API
                          navigation and Jobs UI     calls, pagination,
                          evidenced                  loading/error states

  Career profile          Source-of-truth design and Verify CRUD, revisions,
                          UI evidenced               validation, and persistence

  Job discovery           Tables and UI concepts     Run end-to-end discovery and
                          evidenced                  verify
                                                     normalization/deduplication

  Job matching            `job_matches` table and    Verify scoring, explanations,
                          profile-driven UI          re-scoring, and filters
                          evidenced                  

  Recruiter contacts      Dedicated table evidenced  Verify extraction,
                                                     validation, provenance, and
                                                     UI

  Scheduled jobs          `scheduled_jobs` table     Verify scheduler lifecycle,
                          evidenced                  locking, retries, and
                                                     observability

  401/403 source tracking Requirement and patch      Verify schema, persistence,
                          request evidenced          classification, and source
                                                     health UI

  Tuya cloud auth         QR/OAuth troubleshooting   Re-run onboarding with
                          documented                 correct
                                                     region/account/project
                                                     configuration

  Tuya LAN discovery      MAC/IP/neighbor-table code Verify rediscovery, stable
                          areas inspected            identity, and safe device
                                                     control

  Story Studio            Package/service/provider   Complete spec-to-code audit
                          paths evidenced            and test an actual generation

  Tailscale               Setup and second-Mac       Verify connectivity from
                          onboarding discussed       second Mac to health/API
                                                     endpoint

  Security                Rotation and Git-history   Treat as high-priority until
                          cleanup requested          independently verified

  Repository hygiene      `.gitignore` additions     Verify ignore results and
                          issued                     tracked-file status

  GitHub `main` audit     Not completed; repo        Restore access or provide a
                          inaccessible to connected  fresh local checkout
                          account in this session    
  --------------------------------------------------------------------------------

------------------------------------------------------------------------

## 8. Prioritized roadmap

### P0 --- Security and source-of-truth integrity

These should precede feature expansion.

1.  Restore GitHub access or obtain a clean local checkout of the
    intended repository.
2.  Record the current branch, commit SHA, working-tree status, and
    remotes.
3.  Audit for secrets and tracked environment files.
4.  Rotate exposed credentials and revoke old credentials.
5.  Remove secret-bearing content from Git history.
6.  Verify `.gitignore` and ensure local data, generated output,
    databases, logs, and secrets are not committed.
7.  Back up the database and user-owned files before risky migrations or
    history rewrites.

**Exit criteria:** no known live secrets in repository history; old
credentials revoked; clean and documented repository baseline.

### P1 --- Establish a reproducible healthy server baseline

1.  Verify the systemd service and its environment.
2.  Verify FastAPI health and readiness endpoints.
3.  Verify Ollama is reachable from the actual service runtime.
4.  Verify the configured model exists and can complete a representative
    request.
5.  Confirm service restart and reboot behavior.
6.  Confirm Tailscale access from the second Mac.
7.  Document ports, bind addresses, environment variables, logs, and
    backup locations.

**Exit criteria:** a repeatable deployment check proves the server is
healthy and remote access is private and authenticated.

### P2 --- Finish and validate Job Assistant

1.  Audit career-profile models, API routes, migrations, and UI.
2.  Test profile CRUD and revision behavior.
3.  Audit every discovery source and its failure classification.
4.  Verify listing normalization, canonicalization, and deduplication.
5.  Verify profile-driven scoring and match explanations.
6.  Implement or complete persistent 401/403 source health tracking.
7.  Verify recruiter contact extraction and provenance.
8.  Verify scheduled discovery, retries, locking, and failure recovery.
9.  Finish pagination and test large result sets.
10. Verify resume tailoring uses only facts present in the career
    profile and never fabricates credentials or experience.

**Exit criteria:** a full discovery run produces traceable listings,
stable deduplication, explainable matches, and reliable UI presentation.

### P3 --- Complete Smart Home

1.  Decide whether Tuya cloud auth, LAN-only control, or a hybrid is the
    supported product path.
2.  Re-test account authorization with the correct Tuya region and
    project configuration.
3.  Stabilize LAN discovery around device identity rather than transient
    IP alone.
4.  Add tests for IP changes, offline devices, duplicate discovery, and
    server restart.
5.  Verify read-only status retrieval before enabling control actions.
6.  Add safe command execution, timeout handling, and clear error
    reporting.
7.  Document supported device types and known limitations.

**Exit criteria:** a test device is consistently discovered, identified,
queried, and controlled after network and service restarts.

### P4 --- Complete Story Studio specification and pipeline

1.  Recover the full local video-generation requirements from the 24
    December conversation.
2.  Map each requirement to a module, API, data model, provider, and UI
    state.
3.  Define supported generation backends and hardware constraints.
4.  Implement the pipeline in observable stages: brief → script/story →
    scenes → assets → video → audio/subtitles → final render.
5.  Persist generation jobs, progress, artifacts, and failure reasons.
6.  Add cancellation, retries, timeouts, and cleanup.
7.  Keep temporary files and generated output out of Git.
8.  Run a small end-to-end test before attempting long or
    high-resolution jobs.

**Exit criteria:** one complete project can be generated, resumed or
diagnosed after failure, and retrieved from a documented output
location.

### P5 --- Product quality and maintainability

1.  Add automated tests around critical services and API routes.
2.  Add migration smoke tests and database backup/restore tests.
3.  Add structured logging with secret redaction.
4.  Add health/readiness checks for dependencies.
5.  Standardize error envelopes and frontend error handling.
6.  Add consistent pagination/filtering patterns.
7.  Document configuration and first-run setup.
8.  Add a release checklist and deployment rollback procedure.
9.  Review dependency pinning and update policy.
10. Add a concise architecture diagram and module ownership map.

------------------------------------------------------------------------

## 9. Recommended repository audit checklist

Once GitHub access or a fresh checkout is available, perform this audit
before making more patches.

### Git baseline

``` bash
cd ~/Desktop/local-ai-server

git status --short --branch
git remote -v
git branch --show-current
git rev-parse HEAD
git log -1 --date=iso --format='%H%n%ad%n%s'
git diff --stat
```

### Repository structure

``` bash
find app -maxdepth 4 -type f | sort
find web -maxdepth 3 -type f | sort
find migrations -maxdepth 3 -type f | sort
find tests -maxdepth 4 -type f | sort 2>/dev/null
```

### Key module discovery

``` bash
find app -maxdepth 4 -type f \
  | grep -Ei 'job|career|recruit|smart|tuya|story|provider|generation|scheduler|ollama'
```

### Database inventory

Use the actual configured database path; do not assume a filename.

``` bash
# Example once the correct DB path is known:
sqlite3 /path/to/application.db '.tables'
sqlite3 /path/to/application.db '.schema'
```

### Secret and ignore audit

``` bash
git ls-files | grep -E '(^|/)\.env($|\.)|\.pem$|\.key$'
git check-ignore -v \
  app/providers/ollama.py.bak \
  app/story_studio/services/generation_service.py.pre_quality \
  story-studio-output/example.mp4

git status --short
```

Use a dedicated secret scanner and review its findings. Do not print
secret values into chat or logs.

### Test and runtime audit

``` bash
# Adapt to the project's actual test and dependency tooling:
pytest -q
systemctl status local-ai-server.service --no-pager
journalctl -u local-ai-server.service -n 200 --no-pager
```

The audit should also inspect configuration defaults, migrations, API
routes, frontend API contracts, scheduler startup/shutdown, and provider
timeout/error behavior.

------------------------------------------------------------------------

## 10. Decisions that should be made explicitly

The following decisions are either not settled in the retained history
or need to be written down so future implementation does not drift.

1.  **Canonical runtime host:** Which machine is the production Home AI
    server, and which machine runs Ollama? Is inference local to the API
    host or remote over the LAN?
2.  **Model policy:** Which model is the default for chat, job matching,
    resume tailoring, and Story Studio? Are separate models/providers
    allowed per workload?
3.  **Remote access boundary:** Is Tailscale the only supported remote
    path, or is LAN access also supported? What authentication is
    mandatory?
4.  **Job discovery policy:** Which sources are supported, how often are
    they polled, and how are 401/403/429 outcomes handled?
5.  **Career profile governance:** Which fields are user-verified, how
    are revisions tracked, and what is the rule for generated resume
    content?
6.  **Tuya integration strategy:** Is cloud authorization required, or
    should LAN discovery/control be the primary supported path?
7.  **Story Studio scope:** Which stages are expected to run locally,
    which models are supported, and what output quality/runtime targets
    are realistic on available hardware?
8.  **Data retention:** How long are job listings, run histories,
    generated media, logs, and source-failure records retained?
9.  **Backup and recovery:** What is backed up, where is it stored, and
    how is restore tested?
10. **Release discipline:** What constitutes a finished feature---unit
    tests, integration test, UI verification, migration test, and
    documented rollback?

------------------------------------------------------------------------

## 11. Risks and dependencies

  -----------------------------------------------------------------------
  Risk                    Why it matters          Mitigation
  ----------------------- ----------------------- -----------------------
  GitHub access           Current source cannot   Restore connector
  unavailable             be reconciled with      access or provide a
                          project history         clean checkout

  Secrets may exist in    Revoking only current   Rotate and rewrite
  Git history             `.env` values may leave history; verify with
                          credentials exposed     secret scanning

  Ollama host ambiguity   `127.0.0.1` may point   Document topology and
                          to the wrong machine    test from service
                                                  runtime

  Feature status inferred A table does not prove  Require end-to-end
  from schema             a complete workflow     acceptance tests

  Tuya QR flow unreliable Cloud onboarding may    Decide supported
                          block device setup      cloud/LAN path and test
                                                  it

  Source blocking/rate    Job discovery can       Persist classified
  limits                  repeatedly fail or      source health and
                          pollute results         backoff

  Story Studio resource   Video pipelines can     Define hardware
  usage                   consume substantial     profiles, queue limits,
                          RAM/VRAM/disk           and cleanup

  Patch drift             Patches previously      Patch against exact
                          failed against changed  current files and run
                          UI files                `git apply --check`
                                                  plus tests

  Data loss during        Local DB and Git        Back up first and
  migrations/history      changes may be          document rollback
  rewrites                difficult to recover    
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 12. Operating commands and known environment references

These are references from the project history, not guarantees that the
current machine still uses identical settings.

### Service

``` bash
systemctl status local-ai-server.service --no-pager
sudo systemctl restart local-ai-server.service
journalctl -u local-ai-server.service -f
```

### Ollama

``` bash
curl -sS http://127.0.0.1:11434/api/tags
```

Configured model observed in one environment: `qwen3.5:4b`.

### Project directory

``` bash
cd ~/Desktop/local-ai-server
```

### Tailscale

The project has used Tailscale for private remote connectivity. Use the
installed Tailscale CLI to inspect status and the device's tailnet IP;
do not expose the server publicly just to make a second device connect.

------------------------------------------------------------------------

## 13. Definition of done for the overall project

The Home AI platform should not be considered production-ready until all
of the following are true:

-   [ ] A clean, accessible repository baseline and current commit are
    documented.
-   [ ] Secrets have been rotated and removed from Git history.
-   [ ] The server starts reliably through systemd and survives reboot.
-   [ ] Health/readiness checks report dependency state accurately.
-   [ ] Local inference succeeds from the actual application service.
-   [ ] Chat UI works with clear loading, error, and disconnected
    states.
-   [ ] Job profile CRUD and revision history work.
-   [ ] Job discovery, deduplication, scoring, and scheduling work
    end-to-end.
-   [ ] Source failures (401/403/429/5xx/network) are classified and
    persisted safely.
-   [ ] Job results are paginated and traceable to their sources.
-   [ ] Resume tailoring is grounded strictly in verified profile data.
-   [ ] Smart-home discovery survives IP changes and server restarts.
-   [ ] Tuya authorization/control path is documented and tested.
-   [ ] Story Studio can complete at least one end-to-end generation
    workflow.
-   [ ] Generated media, temporary files, databases, and secrets are
    handled by explicit storage/backup policies.
-   [ ] Tailscale access works from the second Mac without public
    exposure.
-   [ ] Critical tests, migration checks, backup/restore, and rollback
    procedures are documented.

------------------------------------------------------------------------

## 14. Immediate next actions

The recommended order for the next working session is:

1.  **Restore source visibility:** provide a current checkout or fix
    GitHub access for `kraj2503/local-ai-server`.
2.  **Capture the baseline:** branch, commit, working tree, directory
    tree, dependencies, migrations, tests, and current DB schema.
3.  **Close security first:** inspect tracked secrets, rotate
    credentials, and remove sensitive history.
4.  **Prove runtime health:** verify systemd, FastAPI, Ollama, and
    Tailscale from the actual hosts.
5.  **Audit Jobs:** compare the career profile, discovery, matching,
    scheduler, source-health, and pagination implementation against the
    acceptance list.
6.  **Audit Tuya:** inspect the current patch and run LAN discovery
    tests before revisiting cloud onboarding.
7.  **Recover Story Studio requirements:** turn the complete
    video-generation specification into a staged implementation plan and
    test one small generation.
8.  **Update this document from source:** replace every "needs
    verification" item with a file path, test result, commit, or
    explicitly open issue.

------------------------------------------------------------------------

## 15. Source notes

This report was assembled from the retained Home AI project
conversations, including sessions dated 9 November, 12 November, 5--6
December, 11 December, and 24 December 2026, plus the current request on
28 December 2026.

The GitHub repository named in the project history could not be accessed
through the connected GitHub account or direct repository retrieval
during this session. Therefore this report is a **conversation-grounded
project handover with an explicit repository-verification gap**, not a
claim of a completed live code audit.

**Recommended filename:** `HOME_AI_PROJECT_STATUS_2026-12-28.md`
