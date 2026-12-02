# Project Review Findings — ببین‌چی

## Resolution status (2026-12-02)

**Every finding in this file is resolved.** The review below was written on 2026-10-13 as a read-only audit; it closed nothing and authorised nothing. On 2026-12-02 the user delegated all remaining decisions to the agent, and `PROJECT_SPEC.md` §16 now closes the 23 V1-blocking OPENs (C-457–C-511) and restates the three deferred ones (C-509). This file is kept for its evidence trail: each finding now carries a **Resolution** line naming the decision that answered it, and §F-11 is marked as the superseded proposal map.

| Finding | Was | Resolved by |
|---|---|---|
| F-01 chronology | caveat blocked reliance on Nov/Dec rows | C-502 — project date 2026-12-02; rows are past; count difference explained |
| F-02 stale survey wording | survey contradicted C-051 | C-506 — survey marked historical |
| F-03 "open" wording | could mask settled decisions | §16 replaces ambiguous status text; register annotated |
| F-04 film-only fallback | crosswalk note narrower than C-063/C-068 | C-506 — reworded to every title |
| F-05 infinite-scroll contract | UI ahead of API | C-480/C-481 (recommendations), C-500 (comments) |
| F-06 security/privacy design | controls not complete | C-458–C-461, C-497–C-499, §16.9 |
| F-07 accessibility acceptance | criteria open | C-483 — ten testable criteria with measured colours |
| F-08 proposals vs. spec | version/overlay drift | C-503, C-504 |
| F-09 combined runtime, backup | feasibility unvalidated | C-462–C-465 define supervisor, probes, manifest restore; **still needs the runtime test named in C-508** |
| F-10 source terms | binding, not waived | unchanged and restated in §16.6/§16.16 |
| F-11 per-OPEN proposals | 26 non-approved proposals | superseded by §16 (all 23 blockers closed) |

**What is still not proven.** Documentation and computed contrast ratios are not a running system. C-508 lists the ten artefacts that must exist before anyone may call V1 done; the supervisor, the combined image, the restore path, and every model number remain unverified until those tests run.

## Review scope and limits

Reviewed:

- `PROJECT_SPEC.md`, including Sections 1–14 and confirmed decisions C-001–C-362 in the initial review; follow-ups checked C-363–C-456, the open-decision register, and source-term/access consistency across the spec and `AGENTS.md`.
- `AGENTS.md`, `GENRE_V1_TAXONOMY.md`, `GENRE_TAXONOMY_SURVEY.md`, and `AGE_RATING_CROSSWALK_PROPOSAL.md`.
- Both university proposal documents: `پیشنهاد_موضوع_سامانه_توصیه‌گر_بازنگری‌شده.docx` and `پیشنهاد_موضوع_سامانه_توصیه‌گر_دانشگاهی_نسخه_نهایی.docx`.
- Project-installed review, security, UI/UX, accessibility, performance, observability, and specification skills.

There is no V1 application source, dependency manifest/lockfile, Compose configuration, or frontend scaffold in the workspace. This is therefore a requirements/documentation and design-risk review—not a code, runtime, dependency-audit, or test-suite sign-off.

This report records the original design review and subsequent documentation follow-ups. **Its findings are resolved as of 2026-12-02; see the resolution table at the top of this file.** The latest targeted documentation review checked DarKoob custom-image configuration and operator visibility, Docker’s multi-process wrapper guidance, Neo4j Community backup/restore behavior, Hamravesh’s GitLab Runner/CI documentation, Playwright browser/webServer/APIRequestContext documentation, and Node/TypeScript test-tool compatibility. C-456 now defers Hamravesh deployment and remote CI to post-V1; the documentation still does not establish future provider/Runner compatibility. Local combined-image process supervision and backup/restore implementation also remain unvalidated.

## Overall assessment

The product scope is well specified, but the latest runtime architecture remains a direction to validate rather than technical sign-off. A targeted documentation review confirms DarKoob support for custom Docker-image apps, command/arguments, declared ports, environment variables, and probes; it does not establish direct Compose support or the combined Django/Neo4j topology. DarKoob's documented pod-YAML inspection includes environment values, and the reviewed docs do not establish a protected runtime-secret reference. C-392’s hosted bootstrap environment-variable condition—trusted-operator-only access to settings and Pod YAML, with no logging—remains unverified and is deferred until any post-V1 Hamravesh deployment under OPEN-028. Docker's wrapper-script example is explicitly naive. C-393 originally required service availability during export/import; C-434 supersedes that availability rule by permitting a planned maintenance window, making Community dump/load policy-compatible. C-435 resolves the DBMS-metadata scope by excluding Neo4j DBMS users, roles, and credentials from the app-data archive and re-establishing them from restricted deployment configuration after restore. Hosted access controls remain unverified for post-V1; the local app backup/restore operational workflow remains unvalidated. These are documentation findings, not runtime proof. C-389’s diskless/data-loss choice applies only to a possible future hosted demo under OPEN-028, not the local Compose volumes; export is full-scope, plain/un-encrypted, and admin-controlled. Account deletion, restore, and consent boundaries must remain intact. General-public production and production persistence remain unapproved.

**Superseded 2026-12-02:** the project is now **design-ready for V1 implementation** — every V1-blocking OPEN is resolved in `PROJECT_SPEC.md` §16 (C-457–C-511), and the only remaining gate is the user's approval of `طرح_نهایی_V1_فارسی_برای_تأیید.md`. What was true at review time (and is why this sentence was written) still holds for the artefacts: no application source, dependency lockfile, Compose configuration, or runtime validation existed then, and none exists now. Readiness to implement is not evidence that anything works; C-508 lists what must be demonstrated. Original text follows for provenance: *the project was not ready for V1 coding or scaffolding at review time.* C-456 supersedes the earlier hosted-target requirement: V1 is now local-only through Docker Compose and local runs. All Hamravesh hosting/deployment, DarKoob/provider validation, remote CI/Runner, registry/image promotion, hosted URL, and cloud-secret/persistence wiring are deferred post-V1 under OPEN-028; these are no longer V1 blockers. The register now has 26 OPEN headings: 23 V1-blocking and 3 explicitly deferred (OPEN-001, OPEN-005, OPEN-028); OPEN-006 remains closed by C-448. OPEN-002 still blocks V1 for exact non-test source decomposition, frontend TypeScript configuration, model-fixture details, and post-scaffold local readiness/port/cleanup validation. OPEN-004 still blocks local runtime supervision and backup/restore validation. C-450–C-455 test-design choices remain selected; C-456 does not waive source terms, privacy, local authentication/consent, or security requirements. No code, dependencies, manifests, lockfiles, or scaffold were created or installed in this follow-up.

## Findings

### F-01 — Decision chronology needs reconciliation; dated-row and decision-ID counts are not one-to-one

**Severity: Medium — traceability; the count comparison is understood, but chronology is not verified.**

**Current-date caveat (2026-10-13; superseded 2026-12-02 by C-502 — see the Resolution line at the end of this finding):** The project files contain decision-log and follow-up dates after 2026-10-13, including dates labeled 2026-11-17, 2026-11-29, 2026-11-30, and 2026-12-01. Those dates are in the future relative to this review and cannot be validated here. This supersedes the earlier statement that chronology had been reconciled. Do not infer user approval from a future-dated row, silently re-date it, or treat this review as authority to change it. The task-provided baseline for this follow-up remains: local-only Docker Compose V1, OPEN-028 deferred, 26 active OPEN headings (23 V1 blockers and three deferred), and OPEN-006 closed by C-448. This review preserves that baseline without changing decision-log content; the chronology itself still needs confirmation.

The workspace's prior structural scan reported C-001–C-456 as unique/sequential, 448 dated-log rows, and 26 active OPEN headings. The eight-row difference is a count comparison, not a one-to-one mapping and not evidence of missing decisions. Structural uniqueness and the supplied OPEN count do not validate the dates or authorization of individual future-dated rows.

**Action:** Before relying on any decision whose recorded date is later than 2026-10-13, ask the user to reconcile its date and approval provenance. Do not silently rewrite history or add decision rows. Preserve the user-provided local-only V1 / post-V1 OPEN-028 boundary and all source-term, privacy, authentication/consent, and local-security constraints.

**Resolution (C-502).** The project date is 2026-12-02. `PROJECT_SPEC.md` §13 rows through 2026-12-01 are past and are treated as recorded user decisions. The 448-row / 456-ID difference is a row-granularity artefact (several rows record more than one decision) and is not evidence of missing approvals. No date was rewritten and no row deleted. The caveat is closed; `AGENTS.md` §8 now carries the corrected baseline instead of the caveat.

### F-02 — The genre survey contains superseded “still to decide” wording

**Severity: Medium — risk of agents following stale guidance.**

`GENRE_TAXONOMY_SURVEY.md:139,160,167` says no subgenre is approved, asks to decide which broad labels/subgenres to keep, and describes the V1 vocabulary as small. This conflicts with C-051 and `GENRE_V1_TAXONOMY.md`, which approve 18 shared broad genres and the controlled V1 subgenre bank. The survey’s opening correctly identifies itself as a research inventory, but its later instructions were not updated after C-051.

**Action:** if the survey is retained, mark the relevant passages as historical research notes or align them with C-051. Do not change the approved taxonomy itself.

**Resolution (C-506).** `GENRE_TAXONOMY_SURVEY.md` now opens with a status block marking it *historical research notes, superseded by C-051*; its later "still to decide" passages are non-normative by construction. The approved taxonomy is untouched.

### F-03 — Several “open” statements could obscure decisions already recorded

**Severity: Medium — avoid re-opening settled requirements or coding against stale status text.**

**Follow-up status (2026-11-17):** The previously noted wording has been narrowed in the canonical spec. C-098/C-099 and C-186–C-190 are distinguished from genuinely open local retention/privacy details and post-V1 general-public revocation policy. C-179–C-181 record the selected application image, separate LightFM builder stage, wheel installation, and builder-only `build-essential`; exact commands, paths, remaining OS/runtime libraries, and SPA build/copy/fallback details remain open. API wording now distinguishes additional routes/contracts from the C-137 baseline and later selected routes. C-230 now names approval by an authorized application administrator, Operator, or Moderator, consistent with C-209/C-245.

These remaining implementation details are still open by design; the risk was ambiguous wording, not missing user approval. C-379 selects hosted personalized recommendations for authenticated, opted-in users under C-032/C-120/C-377/C-378; source terms remain applicable, and that feature choice alone did not approve every derived output. C-448 later selects all existing source families only within their terms and without separate permission; any use not permitted must be omitted or restricted.

**Action:** maintain the confirmed/open distinction in future edits; do not change the underlying approvals or fill in remaining details by assumption.

**Resolution.** `PROJECT_SPEC.md` §14 is now marked historical and every entry carries a **Resolution** tag; §16 states the requirement once, in one voice, per area. Where the spec and §16 differ in emphasis, §16 governs. No approval was changed by the rewording.

### F-04 — The age-crosswalk note narrows a per-title fallback rule to films

**Severity: Medium — cross-document scope ambiguity.**

`AGE_RATING_CROSSWALK_PROPOSAL.md:10` describes the fallback flag for a record “of each film” receiving band-only 12+. C-063/C-068 describe the fallback at title/per-title level, not only film level. The mapping table itself is film-focused, but the broader project age-suitability rules do not state that fallback applies only to films.

**Action:** confirm the intended media scope and make the note consistent with C-063/C-068. Do not change the approved fallback value or model-input rule.

**Resolution (C-506).** The crosswalk note now reads "each title (film, series, or animation)"; the mapping table keeps its film scope as the table's own scope. The fallback value and the band-only model input are unchanged.

### F-05 — Infinite-scroll UI decisions are ahead of the API/data contract

**Severity: High — implementation dependency remains open.**

The UI requires recommendation batches of 10 and comment batches of 10, including retries and end-of-list states. C-137 includes `GET /api/recommendations/`, but its continuation/cursor/offset contract, stable ordering, API-level exhaustion signal, and replenishment semantics have not been approved; the second-stage pool and replenishment remain open under OPEN-016. C-322 sets the recommendation end-of-list UI notice, but not the response contract that tells the client no more results are available. The initial route baseline has no comment routes, and OPEN-027 still leaves their API contracts open. C-351 orders comments by recent submission/resubmission but leaves tie-breaking open.

**Action:** before implementing either infinite-scroll flow, close the corresponding API pagination/continuation contract and stable-ordering details, including duplicate/skip behavior and failure/loading states. Do not reuse the title-list page-number rules unless separately approved; C-140 limits those rules to `GET /api/titles/`.

**Resolution.** Recommendations: C-480/C-481 fix an immutable per-snapshot list, an opaque `snapshot+offset` cursor, a deterministic `p, stage1_rank, title_id` order, `has_more` as the exhaustion signal, 410 on expiry, and a 400 for a malformed cursor — so no batch can duplicate or skip. Comments: C-500 fixes `created_at DESC, id DESC` ordering, the same cursor contract, and the 10-per-batch size. Both are specified without reusing C-140's page-number rules.

### F-06 — Security and privacy controls are not yet a complete implementation design

**Severity: High — design gate for sensitive V1 features; no code vulnerability was assessed.**

The spec already has strong controls: same-origin session auth plus CSRF, consent-gated event collection, scoped role permissions, explicit account deletion, strict comment rules, and constrained photo uploads. However, the security checklist’s design-level gates are not all settled in the project spec, including:

- A threat model covering the browser/API boundary, uploaded photos and comments, management actions, the persistent photo volume, the SQLite/Neo4j boundary, and external metadata/build-source retrieval.
- Session-cookie attributes/lifetime and transport/security configuration for the local V1 target and, separately, any future internet-reachable hosted endpoint (post-V1 under C-456/OPEN-028); response security headers; authentication/register/admin abuse controls; and secret handling for bootstrap/runtime configuration. C-392 permits a runtime environment variable only for a future hosted bootstrap after trusted-operator-only access to DarKoob settings and pod-YAML values is verified; this post-V1 check remains open. The docs do not establish a protected Secret reference, and the documented pod inspection includes environment values. If the future hosted endpoint is pursued, C-378 makes link sharing sufficient and does not technically limit access to professors/friends; threat modeling must assume anyone with its URL can reach it while preserving the approved authentication/consent gates.
- The exact authorized photo-serving/removal path and response behavior for owner-only access plus management inspection. C-198 explicitly excludes image decoding/re-encoding, so its signature/type/extension checks are **not** a full structural-safety or metadata-removal guarantee; this is an approved constraint with residual risk, not an implementation defect.
- The anonymization method and retained-record scope for account deletion (C-175/C-176/C-194), and audit-log purge/deletion handling (C-282/OPEN-026/OPEN-027). These affect potentially identifying ratings, review/comment history, and moderation metadata.

**Action:** close the relevant OPEN-002/003/004/026/027 security, privacy, backup, and hosting details before implementing affected paths. Verify C-392 access controls and bootstrap-secret lifecycle before any post-V1 hosted deployment; these are not V1-local gates. C-435 settles the DBMS-credential archive scope; define and validate the C-434 maintenance-window export/import path, including the integrity-check mechanism, staging, and service recovery. Do not add packages or broaden controls without approval.

**Resolution.** §16.9 fixes the session/CSRF/CSP/header configuration (C-458), the profile and photo access paths with `nosniff` and per-response CSP (C-459), the deletion sequence with a random-key placeholder and a written C-176 assessment (C-460), the retention schedule (C-461), the role→action matrix (C-497), the audit schemas including deletion-safe handling (C-498), and the bootstrap flow (C-499). The residual risks are named, not hidden: uploaded bytes are not decoded (C-198 forbids it), and host/volume copies are outside application control.

### F-07 — General accessibility acceptance criteria and measured quality targets remain open

**Severity: Medium — UI acceptance risk.**

C-333 specifies focus containment/restoration for the recommendation modal and C-335/C-341 specify accessible names. Broader keyboard, screen-reader, responsive/RTL, form-error, live-region, reduced-motion, and contrast acceptance criteria remain open. C-081’s `#CA8A04` badge color is approximately 2.94:1 against pure white; C-082/C-083 already defer the final contrast check until the neutral fill is chosen, so it is not yet possible to sign off that combination. Infinite-scroll loading/error announcements and focus behavior when preview content is replaced by full details also remain unspecified.

Evaluation metrics, data splits, baselines, user-study scope, and quantitative success thresholds remain OPEN-018. C-316 is a functional end-to-end acceptance scenario, not evidence of recommendation quality. No UI or model performance could be measured because no implementation exists.

**Action:** preserve the explicit modal decisions, then define and test the wider accessibility and evaluation criteria before claiming UI or model quality.

**Resolution (C-483).** Ten measurable criteria — keyboard order, visible and unobscured focus, five measured colour pairs (17.85/10.35/6.7/5.3/6.49:1), 24 px targets, bound labels and error summary, live regions for infinite scroll, modal focus trap/restore, 200% zoom reflow, and `lang`/`dir` — each with the test that verifies it. The age badge moved from `#CA8A04` (2.94:1, failed) to `#A16207` on `#F3F4F6` (4.47:1) with `#78350F` text (8.15:1).

### F-08 — University proposals are high-level summaries, not aligned implementation specifications

**Severity: Medium — confirm intended use before defense-document updates.**

Both proposal documents describe the LightFM → customized LightGCN approach, Python, Neo4j Community, and voluntary cross-media interactions. The final university version additionally names React, TypeScript, Vite, and Tailwind; the revised proposal does not specify the frontend. Neither extracted proposal text covers several now-approved implementation/privacy decisions, including Django/DRF, SQLite, same-origin session/CSRF auth, the local V1 target and the originally planned internet-reachable Hamravesh test/presentation target (now deferred post-V1 under C-456/OPEN-028), consent/deletion, profile photos, or comment moderation.

This may be acceptable for the proposal’s intended level of detail; it is a consistency question, not an instruction to rewrite the university form. `PROJECT_SPEC.md` §11 and `AGENTS.md` §5 require preserving the approved form’s exact fields unless the user explicitly authorizes changes.

**Resolution (C-503, C-504).** The cascade is the single design; "weighted fusion" is only the evaluation comparison. The PDF is the submitted artefact, `..._نسخه_نهایی.docx` the editable source, `..._بازنگری‌شده.docx` an earlier revision, and PDF/DOCX must be regenerated together. The stale PDF `/Subject` metadata sentence is corrected. Form fields and order are untouched.

### F-09 — Documentation confirms platform primitives, not combined-runtime or backup feasibility

**Severity: High — V1 local-runtime/recovery validation; remote deployment is post-V1.**

- DarKoob documents running a custom Docker image and configuring command/arguments, ports, runtime environment variables, and readiness/liveness probes. It does not establish that this combined Django/Neo4j image is compatible, that Docker Compose is run directly on DarKoob, or that required resources and shutdown behavior are adequate. Sources: [DarKoob image settings](https://docs.hamravesh.com/products/darkube/create/docker-image/settings/general/), [ports](https://docs.hamravesh.com/products/darkube/create/docker-image/settings/ports/), [environment variables](https://docs.hamravesh.com/products/darkube/create/docker-image/settings/envs/), [Custom Config](https://docs.hamravesh.com/products/darkube/create/docker-image/settings/custom-config/).
- DarKoob documents `kubectl get pod POD_NAME -o yaml` as showing pod configuration including environment-variable values, and `kubectl logs` as showing stdout/stderr. The user accepts a runtime environment variable only if settings and pod-YAML inspection are restricted to trusted operators (C-392); this access control remains unverified and is deferred until any post-V1 deployment is pursued. Do not use the bootstrap variable until then; never log the credential. Source: [DarKoob kubectl guidance](https://docs.hamravesh.com/products/darkube/general-features/kubectl/).
- Hamravesh’s official Runner docs describe general CI job execution and its CI guide documents generic GitLab `image`/script primitives, but they do not establish the Runner executor, isolated Docker/Compose daemon, apt/root privileges, or package/browser-download egress. C-452 forbids privileged DinD and a shared host Docker socket; C-456 moves all Hamravesh Runner/remote CI capability verification and execution to post-V1 under OPEN-028. Do not claim provider support; this is no longer a V1 blocker. The generic Hamgit Docker guide is not evidence of Hamravesh support. Sources: [Hamravesh Runner](https://docs.hamravesh.com/products/gitlab-runner), [Hamravesh CI guide](https://docs.hamravesh.com/guides/gitlab-ci), [general GitLab Docker guidance](https://hamgit.ir/help/ci/docker/using_docker_build/).
- Docker documents wrapper scripts as one way to run several processes, but its example is explicitly naive. It does not prove the project’s combined processes will correctly forward signals, stop/reap children, wait for Neo4j readiness, or fail/restart together without a new dependency. Source: [Docker: run multiple processes in a container](https://docs.docker.com/engine/containers/multi-service_container/).
- Neo4j 5.x Community’s documented `neo4j-admin database dump`/`load` path is offline-only; `dump` excludes DBMS users/roles metadata. The documented online-backup command is Enterprise-only. C-393 originally required the service stay online throughout manual export/import; C-434 supersedes that availability requirement by permitting a planned maintenance window. C-435 confirms that Neo4j DBMS users, roles, and credentials are excluded from the application-data archive and must be re-established after restore by a trusted operator from restricted deployment configuration. C-436 restricts restore/import execution to the application-administrator role; this permission choice does not prove the panel enforces it. C-437 requires rejecting an incomplete/corrupt full archive before any write; the integrity-check mechanism and its enforcement also need implementation testing. C-438 sets one-hour retention on ephemeral server storage, not persistent retention; verify expiry cleanup and earlier loss on restart/redeployment. C-439 requires 90-day audit expiry; verify storage/persistence and purge behavior. Neo4j graph data and application accounts remain in the archive. This resolves the scope choice, not its operational validation: C-392 access/no-logging controls are a post-V1 hosted-deployment gate; validate the local offline workflow, integrity-check implementation, staging, and service recovery. Sources: [offline backup](https://neo4j.com/docs/operations-manual/5/backup-restore/offline-backup/), [online backup](https://neo4j.com/docs/operations-manual/5/backup-restore/online-backup/), [restore](https://neo4j.com/docs/operations-manual/5/backup-restore/restore-dump/).

**Action:** keep OPEN-004/026 gates open. C-435 excludes DBMS users/roles/credentials from the app-data archive, C-436 restricts restore execution to the application-administrator role, C-437 prohibits partial restore of an incomplete/corrupt archive, and C-438 sets one-hour ephemeral server retention without persistent disk or automatic backups. Verify C-392’s trusted-operator-only, no-logging controls with Hamravesh before any post-V1 hosted deployment. Define and validate the C-434-compatible local maintenance-window backup/restore procedure, including the integrity-check mechanism, staging/cleanup, audit storage/purge behavior, and service recovery, before implementing backup/restore. No Compose-on-DarKoob claim or implementation is authorized by these documentation findings.

**Resolution (C-462–C-465).** The supervisor contract (bounded readiness, per-child process groups, ordered shutdown with grace, non-zero exit on either child's death), the resource envelope, the two probes, and the offline archive/restore path (manifest with per-entry SHA-256, fail-closed validation, staging in `/var/lib/bbchi/archives`, 1 h TTL, identity-collision rules, service-recovery check) are specified. **Feasibility is still unproven**: C-508 requires the actual Compose run, the signal/restart test, and a corrupted-manifest rejection test before the claim is made.

### F-10 — OPEN-006 source policy (closed by C-448; published terms remain binding)

- GroupLens’s official MovieLens 25M README allows research subject to its conditions, requires acknowledgement in resulting publications, prohibits redistribution without separate permission, and requires permission for commercial or revenue-bearing use: https://files.grouplens.org/datasets/movielens/ml-25m-README.html.
- Wikidata’s structured data is CC0; text in other namespaces has separate terms. Attribution is not required for CC0 structured data but is appreciated: https://www.wikidata.org/wiki/Wikidata:Licensing and https://www.wikidata.org/wiki/Wikidata:Data_access.
- TVmaze’s official API page licenses API data under CC BY-SA and requires attribution and ShareAlike compliance: https://www.tvmaze.com/api.
- OMDb’s official API page states that content is licensed under CC BY-NC 4.0: https://www.omdbapi.com/. Its official terms page additionally describes personal/non-commercial use and restrictions on copying, indexing, commercial use, and derivative works: https://www.omdbapi.com/legal.htm. Its API-key page advertises a free-key limit of 1,000 requests per day: https://www.omdbapi.com/apikey.aspx. Use only its official access path, obey applicable current terms/quota, keep the key server-side, and never log or expose a key-bearing request URL.

**User decision C-448:** Use all source families already identified in OPEN-006—MovieLens 25M, structured Wikidata, TVmaze, and OMDb—for relevant V1 fields according to their published rules, without seeking separate permissions. The user’s stated rationale is that this is an experimental academic project; it is recorded as the user’s position, not an independent legal conclusion. C-448 closes OPEN-006 as a source-family/permission-planning blocker, not as legal clearance and not as a waiver. Preserve the MovieLens research/acknowledgement, no-raw-redistribution, and non-commercial/revenue-use limits; Wikidata CC0 scope; TVmaze attribution/ShareAlike; OMDb’s applicable CC BY-NC/personal/non-commercial, no-indexing/copy/derivative, API-key and quota restrictions; and the C-165/C-167 year rules. If a specific use, storage, transformation, output, or distribution is not permitted without separate permission, omit or restrict it rather than requesting that permission. No source family outside this existing set is approved. C-448 does not establish that serving a particular MovieLens-derived result on a future link-shared hosted endpoint, if pursued after V1 under C-456/OPEN-028, is permitted.

The earlier assistant recommendation to limit V1 to MovieLens/Wikidata and exclude TVmaze/OMDb was not adopted; C-448 supersedes it. Exact item/person matching, source-to-field mappings, matched-catalog coverage, source-version/retrieval provenance, and the enrichment workflow remain open under OPEN-007/021/024. Technical guidance: record source IDs/URLs, retrieval time or version, raw value, match evidence, and attribution/license metadata in the review output; implement required attribution/ShareAlike notices for relevant TVmaze-derived material; do not assume attribution alone makes a use permissible; and sanitize OMDb key-bearing URLs from logs. These are implementation safeguards, not a waiver or legal opinion.

**Resolution.** No change to the terms and no waiver. §16.6, §16.16 and the AGENTS.md guard restate them: MovieLens aggregate-only with no raw redistribution, Wikidata CC0 structured data only, TVmaze attribution/ShareAlike with `Anime` as provenance only, OMDb optional and key-safe with no bulk archival.

### F-11 — One-to-one map of every active OPEN to evidence, an engineering proposal, and its approval gate **(SUPERSEDED — see `PROJECT_SPEC.md` §16)**

**Severity: High — V1 design-readiness work; this finding is a proposal map, not a closure decision.**

> **Superseded 2026-12-02.** All 23 V1-blocking OPENs mapped below are now closed by C-457–C-511 in `PROJECT_SPEC.md` §16, and the three deferred items stay deferred under C-509. Every "PROPOSAL — NOT APPROVED" below is retained only as the evidence trail for the decision that replaced it. Do not implement from this section.

**Authority and limits.** The task baseline and current `PROJECT_SPEC.md` register contain 26 active OPEN headings: 23 V1 blockers and three deferred items (OPEN-001, OPEN-005, OPEN-028); OPEN-006 is treated as closed by C-448 per the supplied project baseline. This pass closes none of them, adds no C-decision, and authorizes no implementation. `PROJECT_SPEC.md` §14 remains the canonical question/status record; `AGENTS.md` §8 is the one-row-per-OPEN implementation guard; this section records evidence, a non-binding engineering proposal, and the approval/validation needed. All words marked **PROPOSAL — NOT APPROVED** remain non-normative until the user explicitly approves them. Any academic rubric, study, or evaluation requirement also needs the supervisor/instructor's confirmation where applicable.

**Research limits.** The web review was targeted at official documentation, primary papers, and examples from maintained research toolkits. It is not a search of the whole internet and does not establish community consensus. A library manual establishes the library's documented behavior; a paper's result does not transfer automatically to this project's data; neither is user, supervisor, legal, privacy, or runtime approval. No project code, real dataset, or local Docker runtime was tested. Current-date/decision-log caveat F-01 applies; this review does not use research or future-dated rows to manufacture approvals.

#### Traceability index

| OPEN | Current status | Canonical spec location | Agent guard | Detailed review row |
|---|---|---|---|---|
| OPEN-001 | Deferred post-V1 | §14, OPEN-001 | §8, OPEN-001 | F-11.001 |
| OPEN-002 | V1 blocker | §14, OPEN-002; §§8.3–8.4 | §8, OPEN-002 | F-11.002 |
| OPEN-003 | V1 blocker | §14, OPEN-003; §§2.1, 5, 7–8 | §8, OPEN-003 | F-11.003 |
| OPEN-004 | V1 blocker | §14, OPEN-004; §§7–8, 10 | §8, OPEN-004 | F-11.004 |
| OPEN-005 | Deferred post-V1 | §14, OPEN-005; §§3, 7, 10 | §8, OPEN-005 | F-11.005 |
| OPEN-007 | V1 blocker | §14, OPEN-007; §§4.2–4.3, 5.3 | §8, OPEN-007 | F-11.007 |
| OPEN-008 | V1 blocker | §14, OPEN-008; §§4.1–4.2 | §8, OPEN-008 | F-11.008 |
| OPEN-009 | V1 blocker | §14, OPEN-009; §§4.1–4.2; taxonomy file | §8, OPEN-009 | F-11.009 |
| OPEN-010 | V1 blocker | §14, OPEN-010; §§4.1–4.2, 6 | §8, OPEN-010 | F-11.010 |
| OPEN-011 | V1 blocker | §14, OPEN-011; §§2.1, 5 | §8, OPEN-011 | F-11.011 |
| OPEN-012 | V1 blocker | §14, OPEN-012; §§5.2, 6 | §8, OPEN-012 | F-11.012 |
| OPEN-013 | V1 blocker | §14, OPEN-013; §§5.2, 7 | §8, OPEN-013 | F-11.013 |
| OPEN-014 | V1 blocker | §14, OPEN-014; §§5.2, 6.1, 9 | §8, OPEN-014 | F-11.014 |
| OPEN-015 | V1 blocker | §14, OPEN-015; §6.2 | §8, OPEN-015 | F-11.015 |
| OPEN-016 | V1 blocker | §14, OPEN-016; §§6.3, 8 | §8, OPEN-016 | F-11.016 |
| OPEN-017 | V1 blocker | §14, OPEN-017; §8 | §8, OPEN-017 | F-11.017 |
| OPEN-018 | V1 blocker | §14, OPEN-018; §9 | §8, OPEN-018 | F-11.018 |
| OPEN-019 | V1 blocker | §14, OPEN-019; §11 | §8, OPEN-019 | F-11.019 |
| OPEN-020 | V1 blocker | §14, OPEN-020; §10 | §8, OPEN-020 | F-11.020 |
| OPEN-021 | V1 blocker | §14, OPEN-021; §4.3 | §8, OPEN-021 | F-11.021 |
| OPEN-022 | V1 blocker | §14, OPEN-022; §§4.2, 6 | §8, OPEN-022 | F-11.022 |
| OPEN-023 | V1 blocker | §14, OPEN-023; §§4.1–4.2 | §8, OPEN-023 | F-11.023 |
| OPEN-024 | V1 blocker | §14, OPEN-024; §§4.1–4.2, 5.3, 6 | §8, OPEN-024 | F-11.024 |
| OPEN-026 | V1 blocker | §14, OPEN-026; §§2.1, 5, 7–8 | §8, OPEN-026 | F-11.026 |
| OPEN-027 | V1 blocker | §14, OPEN-027; §§2.1, 5, 7–8 | §8, OPEN-027 | F-11.027 |
| OPEN-028 | Deferred post-V1 | §14, OPEN-028; §§3, 8, 10 | §8, OPEN-028 | F-11.028 |

#### F-11.001 — OPEN-001: name/brand availability (deferred)

**Evidence:** The spec limits `ببین‌چی` to a local V1 working name and does not clear a public brand, domain, trademark, or release. This is already marked post-V1.

**PROPOSAL — NOT APPROVED:** Keep the working name only in local project materials. Do not perform external branding work or imply legal clearance during V1.

**Approval/gate:** No V1 decision is needed. Before any public branding or release, the user must authorize and complete a separate name/domain/trademark review.

#### F-11.002 — OPEN-002: exact source tree, TypeScript configuration, fixtures, and local test readiness

**Evidence:** The spec already records the project/app directories, separate `tests/api/` and `tests/web/`, selected test tools, two E2E paths, isolated per-run Compose test data, and local browser policy. It still leaves exact non-test files, TypeScript settings, model fixtures, and validation of readiness/port/cleanup open. Compose supports dependency health conditions, but that is not proof of this combined image's readiness: [2](https://docs.docker.com/compose/how-tos/startup-order/).

**PROPOSAL — NOT APPROVED:** Freeze a file-level tree inside the already approved paths; add a strict, no-emit React/TypeScript config using only the already selected frontend packages; keep API and browser/component tests in their selected directories; make ML fixtures small, synthetic, deterministic, and derived from the final OPEN-014/015/016 schemas. Keep the disposable E2E lifecycle in its selected runner, with bounded readiness, a private test port, fresh temporary data, and guaranteed teardown. Treat this separately from the application-image supervisor in OPEN-004. Do not add a runner, HTTP client, or other package.

**Approval/gate:** User approval is required for the exact tree/configuration and fixture contract. The selected Django/Node/Playwright commands and local Compose lifecycle must then be executed on the resulting scaffold; documentary review alone cannot close the readiness/cleanup check.

#### F-11.003 — OPEN-003: account, consent, profile, privacy, deletion, and anonymization

**Evidence:** The spec already sets local opt-in, catalog-only browsing for users who decline, account deletion, a narrow profile, and limits on photo access; it leaves record-level retention, anonymization, deletion errors, and some access details open. ICO data-minimisation guidance is a risk-design reference, not a legal conclusion for this project: [3](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/childrens-information/childrens-code-guidance-and-resources/age-appropriate-design-a-code-of-practice-for-online-services/8-data-minimisation/).

**PROPOSAL — NOT APPROVED:** Before implementation, create one lifecycle/access matrix for account identifiers, profile fields/photos, consent, ratings, behavioral events, comments, moderation metadata, backups, and logs. For every row state purpose, allowed roles, retention, deletion/purge, backup behavior, and whether the data can re-identify a person. Preserve the account-deletion and consent-history rules currently recorded in the spec, but do not assume retained behavioral/history rows are anonymous. Any post-deletion comment/attribution retention must be explicitly confirmed; if retained, use the narrowest generic label only after the re-identification test passes. If the documented risk assessment cannot show retained history to be sufficiently non-identifying, delete it rather than inventing a weaker anonymization method. Keep the signup consent prompt distinct from a full privacy notice.

**Approval/gate:** The user must approve the retained-record scope, anonymization test, photo-access path, and deletion/error behavior. The supervisor/institution must approve any human-subject study or collection beyond the already specified product behavior. No legal-compliance claim is authorized.

#### F-11.004 — OPEN-004: local runtime supervision and backup/restore operations

**Evidence:** V1 is local Docker Compose; the combined Django/built-frontend/Neo4j runtime is a selected direction but is not validated. Docker recommends one service per container and labels its multi-process wrapper example naive; Compose health ordering does not solve in-container signal/reaping behavior. Neo4j Community dump/load is offline and separates graph data from DBMS security metadata. Sources: [1](https://docs.docker.com/engine/containers/multi-service_container/), [2](https://docs.docker.com/compose/how-tos/startup-order/), [1](https://neo4j.com/docs/operations-manual/5/backup-restore/offline-backup/), and [2](https://neo4j.com/docs/operations-manual/current/docker/dump-load/).

**PROPOSAL — NOT APPROVED:** Keep the already selected local combined image, but require a small, dependency-free PID-1/supervisor design: start Neo4j, wait for a bounded readiness check, start Django, forward termination signals, reap both children, and fail the container if either essential process exits. Bind the local UI/API only as required for the local user; test startup, shutdown, crash, port conflict, persistence, and restart on the target Docker Compose host. For restore, define a maintenance-window runbook, a complete manifest/integrity check before any write, safe staging and cleanup, explicit collision/merge rules for every included dataset, and a recovery test; fail closed when any rule is missing. Keep DBMS credentials outside the application archive and have a trusted operator re-establish them as the existing spec requires. Do not add automatic backup or hosted behavior.

**Approval/gate:** The user must approve the local operations and restore/merge rules. Close only after end-to-end tests on the actual local Compose setup demonstrate signal handling, readiness, archive rejection before writes, successful restore, cleanup, and service recovery. This proposal does not establish Hamravesh compatibility.

#### F-11.005 — OPEN-005: production/long-term persistence (deferred)

**Evidence:** SQLite is the specified local account/consent/session store; production persistence and managed hosting remain outside V1.

**PROPOSAL — NOT APPROVED:** Make no production database, persistence, or retention selection in V1. Keep local persistence separate from temporary E2E data and do not confuse the local Compose volume with a hosted-storage decision.

**Approval/gate:** Deferred. Any production persistence decision requires a new post-V1 scope and explicit user approval.

#### F-11.007 — OPEN-007: content/person identity and cross-source matching

**Evidence:** The spec selects a project-internal content ID and source-qualified external aliases, and the release-year workflow permits exact-ID use while sending title/year search matches to human review. Entity-resolution literature warns against treating weak title matches as identity; W3C PROV-O provides a standard vocabulary for source, activity, and derivation provenance: [2](https://arxiv.org/abs/2008.04443v2), [1](https://www.w3.org/TR/prov-o/).

**PROPOSAL — NOT APPROVED:** Keep canonical internal IDs independent of providers. Accept an external alias automatically only for an exact, source-qualified identifier with compatible entity type and no conflicting evidence; never auto-merge on title/year or person-name similarity. Put uncertain, duplicate, missing-ID, and conflicting records in a human-review queue. Record source ID, source/version or retrieval time, raw value, match method/evidence, reviewer, and decision for every accepted alias.

**Approval/gate:** The user must approve the automation boundary, entity types, and any confidence/exception rules. A match threshold must be measured on a labeled sample, not borrowed from another project. Source terms remain binding.

#### F-11.008 — OPEN-008: source type mapping and animation subtype

**Evidence:** Film, series, and animation are separate top-level categories; full works/titles are recommendation items; seasons and episodes are structural metadata. Exact source-label mappings and the two animation subtype labels remain open.

**PROPOSAL — NOT APPROVED:** Maintain a versioned mapping table from each permitted source's native type to the three confirmed top-level categories. Keep unmapped values explicit for review rather than guessing. Add the already-required animation subtype only when the source/evidence distinguishes an animated feature from an animated series/show; do not treat animation as a cross-cutting medium or make seasons/episodes separate recommendation items.

**Approval/gate:** The user must approve the exact subtype names and mapping table. Any borderline or novel source label needs manual review until approved.

#### F-11.009 — OPEN-009: genre mapping, intensity, confidence, annotation, and coverage

**Evidence:** The 18 broad genres and controlled subgenre bank are approved in `GENRE_V1_TAXONOMY.md`; mappings, per-title assignment, optional facets, intensity anchors 1–9, storage, and coverage criteria are still open. MovieLens Tag Genome is an example of community-derived continuous tag relevance, not approval of this project's genres or annotation rules: Tag Genome paper [2](https://files.grouplens.org/papers/tag_genome.pdf). Annotation-agreement measures depend on label scale and hierarchy; there is no context-free pass value: [2](https://aclanthology.org/J08-4004/).

**PROPOSAL — NOT APPROVED:** Publish a codebook with inclusion/exclusion examples for each approved label; keep core genres distinct from optional discovery facets; store each label with its own intensity, confidence, evidence/source, and unknown state. Preserve the confirmed meaning of 0, 10, and blank; define 1–9 with anchored examples, not assumed equal-interval semantics. Do not automatically roll subgenres into parent scores. Pilot a double-annotated sample, report raw per-label agreement and an agreement coefficient suited to the final nominal/ordinal/hierarchical scale, and report coverage by category. Keep optional facets inactive until specifically selected.

**Approval/gate:** The user must approve label mappings, annotation rules, optional facets, aggregation, and V1 coverage criteria. The supervisor must approve the study method and any agreement/coverage target; none is adopted from the literature by default.

#### F-11.010 — OPEN-010: mood/atmosphere vocabulary and encoding

**Evidence:** Mood is a separate confirmed feature family with a per-label 0–10 intensity and confidence; the vocabulary, 1–9 meanings, compound preferences, UI, storage, and model encoding remain open. LightFM represents entities through explicit feature matrices; it does not supply this project's vocabulary: [1](https://making.lyst.com/lightfm/docs/lightfm.html).

**PROPOSAL — NOT APPROVED:** Select a short controlled mood vocabulary only after the user reviews definitions and examples. Keep each mood label separate from genre and content advisory, preserve blank as unknown rather than zero, and store intensity plus annotator confidence per label. Represent compound tastes such as “sad romance” as combinations of independently approved mood/genre features, not a new combined label unless the user approves one. Validate model encoding as a feature ablation rather than treating a hand-selected encoding as proven.

**Approval/gate:** User approval is required for the initial label list, anchors, UI, and representation of compound preferences. Supervisor approval is needed if mood annotation is a research variable or graded outcome.

#### F-11.011 — OPEN-011: rating anchors 1–9 and missing values

**Evidence:** The rating endpoints are fixed: 0 is strongest dislike, 10 is strongest like, and higher values mean more liking. Intermediate semantics and missing-value representation remain open; MovieLens uses its own 0.5–5.0 scale.

**PROPOSAL — NOT APPROVED:** Keep the user-facing rating as one ordered 0–10 scale, define 1–9 using short, testable verbal anchors and examples, and store no response as null/unknown rather than zero. Preserve raw external ratings separately from any derived mapping; do not silently rescale or threshold MovieLens data.

**Approval/gate:** The user must approve the nine intermediate anchors and UI wording. The supervisor must approve any transformation used in experiments.

#### F-11.012 — OPEN-012: event names, payloads, and model translation

**Evidence:** The event directions and initial weights are already approved in the spec; OPEN-012 concerns exact enum/payload names and translating signals to model objectives. LightFM documents different semantics for signed logistic interactions versus positive-only BPR/WARP and treats sample weights separately: [1](https://making.lyst.com/lightfm/docs/lightfm.html).

**PROPOSAL — NOT APPROVED:** Define one canonical event dictionary and schema without changing any approved direction or weight. Store the observed event as data; derive the model-specific training view later from the approved weight table. Do not put computed weights on graph nodes, do not create new event meanings, and do not infer dislike from an event that was never recorded. Keep recommendation exposure (weight 0.0) out of the training target unless a separately approved objective says otherwise.

**Approval/gate:** User approval is required for enum names, payload fields, and any event-to-label/loss mapping. Validate that every approved event has a deliberate mapping or an explicit “not used for this model” outcome.

#### F-11.013 — OPEN-013: exposure IDs, positions, time, and graph links

**Evidence:** The project already requires unique exposure IDs and list positions for shown recommendations, links explicit skips to their exposure, and records event time to the user's local minute with the applicable UTC offset. Exact identifier format, position indexing, and graph linkage remain open. PROV-O illustrates keeping entities, activities, and times linked rather than flattening away origin: [1](https://www.w3.org/TR/prov-o/).

**PROPOSAL — NOT APPROVED:** Give each displayed recommendation batch a unique opaque exposure ID; record a position for every item; have each skip refer to the exact exposed item and batch. Use an ISO-8601 minute-precision timestamp with an explicit UTC offset, retaining the offset and never adding seconds or milliseconds. Choose and document one position convention (proposed zero-based internally); use one canonical relationship direction in the graph.

**Approval/gate:** The user must approve ID format, zero- vs one-based position, timestamp representation, and graph direction before schema implementation.

#### F-11.014 — OPEN-014: LightFM features, labels, loss, sampling, and validation

**Evidence:** Feature families are selected, but matrices, missing values, loss, sampling, and rating transformation are open. Official LightFM documentation says logistic is for explicit positive and negative interactions, while BPR/WARP use positive observations and sampled negatives; WARP targets top-ranked positives, and sample weights are not supported for WARP-kOS. The LightFM test suite contains an explicit duplicate-COO regression test, so duplicate handling should be specified and tested rather than left accidental; it does not make aggregation a library requirement: [1](https://making.lyst.com/lightfm/docs/lightfm.html), [1](https://github.com/lyst/lightfm/blob/master/tests/test_api.py).

**PROPOSAL — NOT APPROVED:** Preserve raw events and source ratings, then build a deterministic, versioned sparse training view. Aggregate duplicate user-item-event coordinates before constructing COO matrices; keep missing feedback distinct from explicit negative feedback. Compare logistic only where reliable explicit positive and negative labels exist, and compare BPR/WARP for positive-only ranking; do not treat the losses as interchangeable. Define feature normalization, missing-value and cold-start behavior explicitly, set a fixed seed/run manifest, and compare on the same approved temporal split and candidate set. Keep MovieLens 0.5–5.0 values source-preserving until any conversion/threshold is approved.

**Approval/gate:** The user must approve the positive/negative transformation, loss candidates/final loss, weighting and feature encoding. The supervisor must approve experiment comparisons and thresholds. Run matrix invariants and a reproducible training smoke test only after the schema and data rights are resolved.

#### F-11.015 — OPEN-015: customized heterogeneous LightGCN-based model

**Evidence:** The selected stage is a customized heterogeneous LightGCN-based model, but the original LightGCN paper propagates embeddings on a user–item interaction graph; it does not itself define this project's multi-relation/content graph. Published multi-relational recommenders add explicit relation-aware design, which is a separate model choice: [4](https://arxiv.org/pdf/2002.02126v4), [1](https://cdn.aaai.org/ojs/16515/16515-13-20009-1-2-20210518.pdf).

**PROPOSAL — NOT APPROVED:** First freeze the allowed node and edge schema from OPEN-007–014. Implement a simple user–item LightGCN baseline and a separately named relation-aware variant whose propagation, normalization, relation weights, losses, negative sampling, dimensions, and layer combination are specified explicitly. Use only approved content relations; compare the heterogeneous extension with ablations against the same split, candidates, and seeds. Do not claim vanilla LightGCN automatically handles genre, people, age, mood, or advisory edges.

**Approval/gate:** The user and supervisor must approve the final graph, model family, and comparison plan. Resource feasibility and model quality cannot be confirmed without a local prototype after all V1 blockers close.

#### F-11.016 — OPEN-016: cascade candidate/score contract and recommendation continuation

**Evidence:** The LightFM → customized graph-model cascade and ten-item UI batches are selected, but candidate-pool size, score/feature contract, stable ordering, exhaustion, and replenishment are not. Offline evaluation literature shows candidate construction and sampled evaluation can change metric values and model ordering: [2](https://dl.acm.org/doi/10.1145/3705328.3748086), [3](https://dl.acm.org/doi/full/10.1145/3629171).

**PROPOSAL — NOT APPROVED:** Treat the cascade as a two-stage retrieval/rerank contract: Stage 1 emits unique canonical item IDs with raw score and rank; Stage 2 may reorder only that candidate set in V1, returning its score plus model/version metadata internally. Select the reserve-pool size through validation, not guesswork. For the API, return fixed-size batches with an opaque continuation cursor tied to a stable recommendation snapshot/version, deterministic tie-break, and explicit exhaustion signal; deduplicate across batches. Do not reuse title-list page-number semantics. The exact score transform and no-candidate fallback need separate choices.

**Approval/gate:** User approval is required for candidate size policy, score/feature contract, fallback behavior, and cursor semantics. The supervisor must approve the experimental candidate protocol. The proposal does not change the approved UI batch size.

#### F-11.017 — OPEN-017: screens, flows, explanations, and UI states

**Evidence:** Many recommendation/modal/comment details and consent branches are already in the spec; remaining work is the unspecific screens, controls, text, error/loading states, accessibility details, and pagination dependencies. F-05 records that both recommendation and comment infinite scroll need stable API continuation contracts first.

**PROPOSAL — NOT APPROVED:** Produce a screen/flow/state table before UI implementation. For every approved flow specify loading, empty, error, retry, exhausted, and signed-out states; focus order and visible focus; accessible names; and the content shown when metadata is missing. Preserve the fixed approved copy and opt-in rules. Keep infinite scroll, but propose an explicit keyboard-operable “load more” fallback so users can continue without relying on scroll detection; do not add new recommendation controls or explanations until separately approved.

**Approval/gate:** User approval is required for added controls, text, explanation content, and screen scope. Agree on a measurable accessibility test target with the user/supervisor; do not claim accessibility based only on visual inspection. Close API-dependent states with OPEN-016/027.

#### F-11.018 — OPEN-018: offline/online evaluation and success criteria

**Evidence:** The functional end-to-end scenario is not a model-quality result. Published work shows global time splitting and target selection can affect leakage and rankings; sampled candidate sets are not automatically comparable to full-catalog evaluation. NIST AI RMF calls for realistic, documented test sets and metrics but supplies no universal pass threshold. Sources: [3](https://dl.acm.org/doi/full/10.1145/3569930), [1](https://dl.acm.org/doi/10.1145/3705328.3748164), [2](https://dl.acm.org/doi/10.1145/3705328.3748086), [1](https://recbole.io/docs/user_guide/config/evaluation_settings.html), [1](https://lenskit.org/stable/guide/splitting.html), [1](https://nvlpubs.nist.gov/nistpubs/ai/nist.ai.100-1.pdf).

**PROPOSAL — NOT APPROVED:** Use a global chronological train/validation/test design; calculate popularity and item availability from data available at each prediction time; keep the test period untouched during tuning. Prefer full-catalog ranking when feasible; if sampling is necessary, predeclare the sampling rule, reuse the exact same candidate set across all models, and report it beside every metric. Use Recall@10 and NDCG@10 as candidate primary ranking metrics because the initial UI batch is ten; report catalog coverage and at least one simple popularity baseline, plus LightFM-only and cascade results. Report seeds, data version, split dates, candidate count, filtering, metrics, and uncertainty intervals. Keep offline ranking quality separate from a user study. No universal “good score” was found or adopted.

**Approval/gate:** The user and supervisor must approve the dataset, split, candidates, baselines, metrics, whether a user study is in scope, and numeric success thresholds. Human-subject work needs the institution's required approval and participant consent. Do not claim success until the agreed thresholds are written into the spec.

#### F-11.019 — OPEN-019: university rubric and defense deliverables

**Evidence:** The two supplied proposals are high-level descriptions, not implementation specifications; the existing agent rules protect the approved proposal form's fields and wording. No public source can establish the user's course rubric.

**PROPOSAL — NOT APPROVED:** Request the current template/rubric from the supervisor before drafting deliverables. Prepare a requirements-to-evidence table covering architecture, schema/data dictionary, source terms/provenance, reproducible local setup, tests, model protocol/results, limitations, and defense slides/report; keep that as a separate technical supplement unless the user approves edits to a university form.

**Approval/gate:** User and supervisor confirm the required document list, rubric, and any proposal-form changes. Do not edit either supplied DOCX as part of this review.

#### F-11.020 — OPEN-020: phase schedule within the 2–4 month project window

**Evidence:** The approved project window is 2–4 months; available hours, academic milestones, dataset readiness, and supervisor feedback time are not documented.

**PROPOSAL — NOT APPROVED:** Use a conditional 12–16 week plan: weeks 1–2, close design/rubric/data gates (no code); weeks 3–4, validate the local runtime and establish data/provenance/test foundations **only after every V1 blocker has been closed**; weeks 5–8, catalog/accounts/interactions and baseline models; weeks 9–11, cascade/API/UI/moderation integration; weeks 12–14, evaluation, security/recovery tests, and fixes; weeks 15–16, report/defense and contingency. If approvals or data checks slip, move dates rather than waive the no-coding gate. A shorter 8–10 week plan is plausible only if scope, data, rubric, and supervision are already settled.

**Approval/gate:** User and supervisor approve the schedule against actual weekly availability and institutional deadlines; this estimate is not a commitment.

#### F-11.021 — OPEN-021: local enrichment script and field-level provenance

**Evidence:** The script is explicitly V1-blocking, while the source families were selected by C-448 only within their published rules. W3C PROV-O supports recording source entities, retrieval/processing activities, agents, and derivations: [1](https://www.w3.org/TR/prov-o/). GroupLens prohibits raw MovieLens redistribution and restricts commercial/revenue use; TVmaze requires attribution/ShareAlike; Wikidata structured data is CC0; OMDb terms restrict use, indexing, copying, and derivative works. Official terms: [1](https://files.grouplens.org/datasets/movielens/ml-25m-README.html), [3](https://www.tvmaze.com/api), [1](https://www.wikidata.org/wiki/Wikidata:Licensing), [1](https://www.omdbapi.com/legal.htm).

**PROPOSAL — NOT APPROVED:** Make enrichment a local, deterministic, dry-run/suggestion process against a frozen input catalog; do not write directly to canonical records. Emit a separate review artifact with canonical ID, proposed field/value, source/qualified ID, source version or retrieval time, match evidence, license/attribution notes, and reviewer outcome. Auto-suggest exact IDs only; send fuzzy/title/person matches to manual review. Preserve source-native value and provenance, and never overwrite an existing verified value without an explicit review decision. For each field, check the source's current terms before fetching, caching, transforming, displaying, or distributing; omit/restrict a field if the exact use is not permitted. Attribution alone is not permission.

**Approval/gate:** User approval is required for input catalog, fields, coverage/completeness rules, review schema, and accepted match methods. The user/supervisor must review current source terms for the actual use before import. C-448 does not itself authorize a prohibited use or a new source.

#### F-11.022 — OPEN-022: adaptations and spin-offs

**Evidence:** Each adaptation/spin-off remains a distinct content item and may appear in similar-content results; relationship evidence, display order, and use in personalized ranking remain open. No universal recommendation rule establishes whether a franchise relation implies user preference.

**PROPOSAL — NOT APPROVED:** Use explicit, typed, directed relationships such as “adaptation of” and “spin-off of” with a source/evidence record and verification status. Show verified relations in a separate similar-works area; do not feed them into the personalized cascade in V1 until a separate ablation demonstrates value and the user approves it. Shared franchise/name alone should not create a verified edge.

**Approval/gate:** User approval is required for exact relation labels, verification evidence, display, and whether the edges are excluded from or included in the main ranker.

#### F-11.023 — OPEN-023: content-advisory categories, severity, annotation, and use

**Evidence:** The spec only confirms advisories as separate from genre and mood, and examples in the taxonomy file are illustrative. It does not approve a category list, severity scale, absent/unknown semantics, or model use.

**PROPOSAL — NOT APPROVED:** Draft a controlled advisory codebook with a small set of clearly defined categories and separately represent “present,” “assessed absent,” and “unknown/not assessed.” Store source/annotation provenance and confidence separately from severity. Treat advisories as display/filter information first; do not feed them to either model in V1 unless the user approves a specific, validated encoding. Never convert a missing advisory into a claim of safety or absence.

**Approval/gate:** User approval is required for categories, severity semantics, display/filter behavior, and model use; supervisor or relevant subject-matter review is recommended for annotation rules and any study threshold. No category examples are promoted to decisions here.

#### F-11.024 — OPEN-024: age-rating source version, per-title record, rights, and UI/model detail

**Evidence:** The internal mapping values, five mapping authorities, 0+/6+/12+/16+/18+ bands, numeric-age semantics, and provisional 12+ fallback rules are already specified. Actual ingestion still depends on current source/version and rights checks; broader record fields, new labels, neutral badge fill/contrast, icon styling, and feature encoding remain open. C-448's source-family selection is not legal clearance. Official source terms are recorded in F-10; currentness/provenance principles are supported by [1](https://www.w3.org/TR/prov-o/).

**PROPOSAL — NOT APPROVED:** Keep each source-native rating with authority, region, media scope, source version/effective date, retrieval time, raw label, mapped numeric age/band, and the existing `age_rating_is_fallback` flag. Quarantine new or incomparable labels for review rather than guessing; use the approved internal fallback only as specified and never describe it as source-issued. Prototype the neutral badge and warning icon, then test contrast and visible size before selecting exact styling. Preserve the already specified model rule for fallback values; do not pass the fallback flag or invent a new encoding.

**Approval/gate:** User approval is required for any new schema fields, handling of new labels, neutral fill/icon styling, and model encoding beyond existing rules. Before actual ingestion or redistribution, verify the current terms/version for that exact use; do not assert that attribution alone clears rights.

#### F-11.026 — OPEN-026: management roles, account/admin flows, and backup controls

**Evidence:** Some account, age-visibility, bootstrap, throttling, and restore rules are recorded; other role permissions, page/API fields, profile access, search, deletion/anonymization, and audit handling remain open. OWASP ASVS v5 is a test-design reference for authentication, session management, access control, validation, and logging; it does not certify this project: [3](https://raw.githubusercontent.com/OWASP/ASVS/v5.0.0/5.0/OWASP_Application_Security_Verification_Standard_5.0.0_en.pdf).

**PROPOSAL — NOT APPROVED:** Create a role/action matrix for administrator, operator, moderator, and account owner; default-deny every unlisted action. Link each UI action to an API permission and an allow/deny test. Keep the currently recorded restore authorization and exact-age access rules unchanged while their date/approval provenance is reconciled under F-01; they are not a basis for adding other role permissions. Avoid storing extra personal data in audit records. Document local bootstrap rerun/credential handling, account deletion and retained-history risk, rate-limits, and audit expiry alongside each flow. Do not infer a privilege from the role names.

**Approval/gate:** User approval is required for the remaining role matrix, management fields/routes, profile access, admin bootstrap, and deletion behavior. Then validate every permission at both API and UI levels; review against ASVS as a checklist, not a compliance claim. Backup/restore mechanics remain tied to OPEN-004.

#### F-11.027 — OPEN-027: comment schema/API, moderation lifecycle, pagination, and retention

**Evidence:** The spec already sets consent/authorship, pending review, approved/rejected visibility, permitted role actions, text limits, user deletion, moderation rules, and comment batches of ten. OPEN-027 still leaves exact fields/routes/payloads/status transitions, tie-breaking, event precision/purge behavior, manual-edit attribution, and some error/display details open. F-05 identifies the dependency on a stable pagination contract. ASVS is a security-test reference for authorization and input handling, not a substitute for a product moderation policy: [3](https://raw.githubusercontent.com/OWASP/ASVS/v5.0.0/5.0/OWASP_Application_Security_Verification_Standard_5.0.0_en.pdf).

**PROPOSAL — NOT APPROVED:** Specify a minimal state machine consistent with the existing rules: submission → pending; authorized decision → approved or rejected; author edit/resubmission returns to pending; author deletion or authorized removal hides and physically deletes the active body; retain only permitted moderation-event metadata, never old text or unapproved comment text. Define the exact comment record, title/account links, routes, per-role authorization, response/error schema, and stable order (proposed newest submission/resubmission first, then a deterministic comment-ID tie-break). Use a cursor/has-more contract for ten-item batches; keep pending content visible only to its author and approved content only to the already approved audience. Do not invent new content prohibitions or change the approved moderation criteria.

**Approval/gate:** User approval is required for schema, routes, tie-break, exact status/display copy, manual-edit attribution, and retention/purge behavior. Implement only after OPEN-026 role checks and OPEN-003 deletion/privacy boundaries are aligned; test every transition and visibility branch.

#### F-11.028 — OPEN-028: hosted target, Hamravesh, and remote CI (deferred)

**Evidence:** The current V1 boundary is local Docker Compose. Prior documentation review found provider docs for custom images and generic Runner jobs but no proof of Compose support, the required combined runtime, isolated Compose/Playwright execution, protected secrets, or the required access controls. Docker/Compose documentation is not Hamravesh compatibility evidence.

**PROPOSAL — NOT APPROVED:** Do no Hamravesh, public URL, hosted persistence, registry, cloud-secret, remote Runner, or remote CI work in V1. After V1, conduct a separate provider-specific proof of concept for the combined image, secret visibility, access controls, persistence, and safe CI isolation; preserve all user authentication/consent and source-term gates.

**Approval/gate:** Deferred. The user must reopen and approve a post-V1 hosting scope; provider and security claims need direct validation at that time. No provider support is implied by this plan.

**Disposition:** *At review time* all 26 OPEN statuses were unchanged by F-11, and none of its proposals were decision-log rows, implementation instructions, or legal findings; no source code, scaffold, dependency, or runtime configuration was created in that review. **Since 2026-12-02 this disposition is superseded:** the 23 V1-blocking entries are closed by C-457–C-511 in `PROJECT_SPEC.md` §16, the three deferred entries remain deferred under C-509, and the design (still no code) is implementation-ready pending the user's approval of `طرح_نهایی_V1_فارسی_برای_تأیید.md`.

**Resolution.** Superseded. All 23 V1-blocking OPENs are closed in `PROJECT_SPEC.md` §16; the three deferred items remain deferred under C-509. The proposals below are retained as the evidence trail that led to those decisions, not as pending approvals.


## Documentation and project hygiene notes

- `AGE_RATING_CROSSWALK_PROPOSAL.md` is written in Persian while the canonical agent/spec documentation is specified as English. The university DOCX files are separate academic documents; no translation or proposal-form edit was made.
- Current post-update measurements: `PROJECT_SPEC.md` is 1,318 lines / 711,901 characters; `AGENTS.md` is 120 lines / 119,545 characters. Both contain extensive repeated decision summaries, a plausible contributor to stale wording; consider a later, approved structure cleanup that preserves the canonical source-of-truth rule.
- Project skills are installed at project scope: 47 skill directories match 47 lock records, including both TDD sources without overwriting either. Seven shared Addy reference documents were added under `.agents/references/`; all 19 checked cross-skill links to those shared references now resolve.

## Change boundary

- No V1 source code, scaffold, Compose file, package manifest, dependency lockfile, or UI prototype was created, and no dependency was installed.
- This follow-up synchronized documentation only. Assistant-selected C-450–C-455 and user-confirmed C-456 were added to `PROJECT_SPEC.md`, summarized in `AGENTS.md`, and recorded here, dated 2026-10-13. C-450–C-455 define local E2E lifecycle/data isolation, local browser and TSX/DOM testing, path-specific consent coverage, and a future exact-image promotion policy. C-456 supersedes the hosted-target V1 requirement: keep V1 local with Docker Compose and defer Hamravesh hosting, remote CI/Runner, registry, URL, secrets, and deployment to OPEN-028 after V1. OPEN-002/004 remain V1 blockers for local source/config/test and runtime/recovery details; Runner support is no longer a V1 blocker. No implementation, dependency installation, manifest/lockfile, or scaffold was created. Existing source-term, privacy, authentication/consent, and local security requirements remain unchanged.
- The earlier review and follow-up decisions C-363–C-449 remain recorded in the canonical spec; C-448 is source-family/permission planning subject to terms, not legal clearance. Prior findings on deployment, backup/restore, and source constraints remain in force. No university proposal was edited.
- Project-support additions remain the seven shared skill-reference files under `.agents/references/` and this review report.
