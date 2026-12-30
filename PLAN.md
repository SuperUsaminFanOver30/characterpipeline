# Character Pipeline — Optimisation, Refactoring & Concurrency Plan

**Scope:** `tools/character_pipeline/` (current working tree, including uncommitted and untracked files)  
**Companion tool:** Cross-cutting workspace/shared-project integration points with `tools/unity_avatar_setup` are included where relevant. See `tools/unity_avatar_setup/PLAN.md` for that package's internal C# optimisation plan.  
**Status of this document:** Living roadmap with implementation status tracked below (originally analysis-only).

## Implementation status

- **`P0-1` — implemented and committed (`e4da394`):** stage 08 and `validate_only` read `ctx.stage_dir(...)`; provenance reads `cache_dir`; curated reports materialized before `output_manifest`; `run_manifest.json` and `.tmp` excluded from self-hashing. Covered by 3 non-mocked regression tests in `tests/test_workspace_layout.py`.
- **`P1-1` — implemented and committed (`7fa4ada`):** stage 01, init extraction selection, transient init work dirs, fresh `add` init work dirs, and export rollback backups now live on stage/work/cache/target filesystems instead of default `/tmp` tmpfs. Covered by `tests/test_temp_placement.py` (5 tests) and verified on real btrfs source bundles (hardlinks, no tmpfs usage).
- **Real-data `P1-2` reference baseline — measured on `7fa4ada` (Abe Nana Usamin The Secret, `character_neutral_v1`, BASE_DISABLED, n=5 warm / n=5 cold, btrfs):** cold `add --export-to` wall median **39.128s** (IQR 39.124–39.225s); `_prepare_work` median **38.435s** (stages: 01 **2.198s**, 02 **14.669s**, 03 **11.152s**, 04 **3.141s**, 05 **1.065s**, 06 **6.176s**); candidate build **0.107s**, export validation **0.546s**; peak process-tree RSS median **~700 MB**. Warm work-cache `add --overwrite` wall median **0.777s** (`_prepare_work` **0.030s**, export validation **0.546s**), peak RSS median **~73 MB**. Raw data and reproducible harness: `temp/p12_baseline/baseline_results.json`, `temp/p12_baseline/BASELINE_SUMMARY.md`, `temp/p12_baseline/bench_add.py` (in gitignored `temp/`). Non-FBX exports byte-identical across all runs; `.fbx` volatile per cold run as documented.
- **`P1-2` Sub-slice 3A — implemented and committed (`441c4b6`):** candidate `_prepare_work` now runs stages 01–05 only via `CANDIDATE_WORK_STAGES`; `stages_cache.json` records `schema_version=2`, `work_profile='candidate_assets'`, and the stage list, and all of those participate in `_work_cache_key` so old 6-stage/unprofiled caches cannot hit. `runner.STAGE_ORDER` remains unchanged (01–08) for full `run`. Real-data benchmark with the same harness and config: cold `add --export-to` wall median **32.873s** (IQR 32.860–32.914s) vs **39.128s** baseline (**−6.254s, −16.0%**); `_prepare_work` **32.177s** vs **38.435s**; cold stage medians: 01 2.201s, 02 14.610s, 03 11.166s, 04 3.117s, 05 1.078s (no 06); cold peak process-tree RSS median **~405 MB** vs **~700 MB**; warm wall **0.781s** (unchanged, warm already reuses work cache). Non-FBX export digest matches baseline (`51ccde256c5e...`), FBX semantic material-slot metadata matches baseline; raw data `temp/p12_baseline/p12a_results.json` (gitignored). Covered by 3 deterministic tests in `tests/test_workspace_layout.py` (`CandidateWorkProfileTests`); full suite **149 tests OK**.
- **`P1-2` Sub-slice 3B — implemented and committed (`6b93944`):** `StageContext` now carries an explicit `work_profile` (`full` default for `run_pipeline`; `candidate_assets` passed by `_prepare_work`). In `candidate_assets`, stages 01/02 extract and `jsonDump` character bundles only, retain shader bundle counts/file inventory from directory listing, and skip shared-shader inspector/extraction and AssetStudio `jsonDump` work; full profile behavior is unchanged. Real-data benchmark with the same harness/config: cold `add --export-to` wall median **23.381s** (IQR 23.365–23.405s) vs **32.873s** 3A and **39.128s** baseline (**−9.492s / −28.9%** vs 3A; **−15.746s / −40.2%** vs baseline); `_prepare_work` **22.674s**; cold stage medians: 01 **1.199s** (vs 2.201s 3A), 02 **6.120s** (vs 14.610s), 03 11.178s, 04 3.089s, 05 1.062s; cold peak RSS **~408 MB**; warm wall **0.793s**. Last cold candidate work cache is **37 MB** with 2 stage-01 subprocesses (character only), 11 stage-02 AssetStudio dumps (character only), no `extracted/shaders` or `dumps/shaders` (historical shared-shader dumps: 230 files / 57,009,434 bytes); non-FBX digest matches baseline (`51ccde256c5e...`), FBX semantic material-slot metadata matches baseline; raw data `temp/p12_baseline/p12b_results.json` (gitignored). Covered by 4 new deterministic tests in `tests/test_workspace_layout.py`; full suite **152 tests OK**. `P1-2` complete.
- **`P1-3` — implemented and committed (`0f44143`):** fresh `add` now runs one canonical source snapshot pass via `init_config(..., work_layout='stage_cache')` into a staging dir under the work/cache filesystem (canonical stage 01 extracted + stage 02 character dumps + stage-01 inspector reports/logs), derives and verifies the draft directly against that snapshot, obtains `clip_names` from report `provenance_sources` (no full JSON rescan), and promotes the snapshot into the final candidate work cache only after blockers/approvals/confirmation pass. `source_snapshot.json` records schema/profile/source-root/bundle hashes; `_prepare_work` recognizes a matching snapshot and stages 01/02 reuse it without inspector or AssetStudio subprocesses, while stages 03–05 run normally. Standalone `init_config` default layout/behavior remains unchanged. Fresh `add --export-to` real-data benchmark (same config, n=3, disposable btrfs scratch): wall median **25.212s** (IQR 25.212–25.290s) vs **31.975s** baseline (**−6.763s / −21.2%**); `_prepare_work` **15.595s** vs **22.724s**; `init_config` **8.887s** vs **8.406s** (now includes the inspector extract/inspect pass); stage 01 **0.033s**, stage 02 **0.145s**, stages 03/04/05 unchanged; command counts **jsonDump 22→11**, **inspector extract 2→1**, inspector inspect 1→1. Generated approved config SHA-256 identical to baseline, non-FBX export digest identical, FBX semantic metadata identical; existing approved config unchanged; reused-config cold benchmark remains **23.357s** with unchanged digest/semantic output. Covered by 4 deterministic tests in `tests/test_source_snapshot.py`; full suite **156 tests OK**. Raw data/harness: `temp/p12_baseline/fresh_baseline_results.json`, `temp/p12_baseline/p13_results.json`, `temp/p12_baseline/bench_fresh_add.py` (gitignored).
- **`P1-4` — implemented and committed (`96e5497`):** removed mutable `source_geom.DUMP_ROOT`/`UNWRAP_ROOT` globals; added explicit `SourceContext(dump_root, bundle_root)` plus task-scoped `BundleIndex` (caches loaded bundle `records`/`by_type`, counts loads, supports `register_bundle`, `release`, `clear`, context-manager cleanup) and explicit-context `load_bundle`/`decode_mesh_raw` wrappers. `source_anim` TOS/rest helpers now accept `context`, `index`, or preloaded `bundle` with thin compatibility wrappers (`bundle_avatar_tos_from_bundle`, `source_rest_for_bundle_from_bundle`, `collect_avatar_tos`). `derive_draft_from_dumps`, `verify_draft_independent`, and stage 05 use task-scoped contexts/indexes; verifier registers its own independently scanned raw records so it adds zero bundle loads; stage 05 releases raw/index data after extracting clip metadata. Measured on the Aiko fixture/real benchmark: derive `load_bundle` calls **15→11** (each expected bundle once), verifier **4→0**, stage 05 **10→3** (body + two clip-bearing heads; previously head bundles loaded 4–5 times each). Stage 05 cold median **1.062s→0.471s** (−55.6%) on reused `add`; reused cold wall **23.357s→22.793s**; fresh `add` wall **25.212s→23.778s** (init 8.887s→8.151s, `_prepare_work` 15.595s→14.920s, stage 05 1.056s→0.462s); cold peak RSS ~402–406 MB, warm ~0.795s. Generated config SHA-256, non-FBX export digest, FBX semantic metadata, exported file count, and existing approved config all unchanged; parallel-context isolation verified across threads. Covered by 5 deterministic tests in `tests/test_source_context.py`; full suite **161 tests OK**. Raw data: `temp/p12_baseline/p14_results.json`, `temp/p12_baseline/p14_reused_results.json` (gitignored).
- **`P1-5` — implemented and committed (`6b8713e`):** `source_geom.parse_unityfs_header` now reads only a 512-byte header from the file handle; `decode_mesh_raw`/`decode_blend_weights` use `seek(base)+read(size)` for the declared vertex block instead of reading the entire `.unity3d`; added narrow `decode_blend_weights` and `index_stats` helpers (index buffer parsed once, no retained triangle lists) and refactored `_mesh_stats` to decode only blend weights + index stats. `verify_draft_independent` now streams raw JSON bundle-by-bundle (only one bundle's raw dicts retained at a time), groups clips once by stem, computes raw geometry/bones/renderer summaries during the scan, registers compact records into its own `BundleIndex`, and preserves all 13 independent check names/details. Isolated Aiko verifier measurement (5 runs): wall median **0.517s→0.330s** (−36.2%), process peak RSS **60.4→49.5 MB** (−10.9 MB), tracemalloc peak **32.94→16.53 MB** (−49.8%), derive+verify **1.101s→0.756s** (−31.3%). Fresh-add n=3 benchmark: wall median 24.014s (within noise vs 23.778s P1-4; init 8.133s, stage timings 01 0.032/02 0.144/03 11.24/04 3.25/05 0.468s), generated config SHA-256, non-FBX export digest, and FBX semantic metadata identical to baseline/P1-4. Covered by 3 targeted mesh-I/O tests in `tests/test_mesh_io.py` and a streaming raw index/TOS/JSON tamper test in `tests/test_init_config.py`; full suite **165 tests OK**. Raw data: `temp/p12_baseline/p15_results.json` (gitignored).
- **`P1-6` — implemented and committed (`07da486`):** added `fingerprint.py` with metadata-keyed `ToolHashCache` (`st_dev/st_ino/st_size/st_mtime_ns` + cached dotnet version), `SourceManifest` (hashes imported source bundles + shared shader bundles; tracks ignored-bundle presence separately without hashing ignored content), and tool identities (AssetStudio executable+all sibling DLL/native files, dotnet executable+version, primary Blender only — unused `blender_secondary` removed from fingerprints, inspector code hash, geometry Blender templates, shader templates, C# templates). `runner.compute_fingerprint` accepts a shared `SourceManifest`; `run_pipeline` computes one manifest per command; `_work_cache_key` now includes manifest + tool identities (schema v3). Warm `compute_fingerprint` dropped **1.037s→0.051s** (−95%); warm add `_prepare_work` key/hit cost moved **0.031s→0.054s** (now tool-hash aware), warm add wall ~0.795→0.815s. `_prepare_work` now stores per-stage keys and required artifact lists in `stages_cache.json`; fast cache hit requires matching marker key, every `status.json` `status == 'PASSED'`, and marker-listed artifacts present; partial reuse runs only invalidated stages. Deterministic invalidation tests prove: shader template change reruns only stage 04; animation config reruns only stage 05; AssetStudio DLL change reruns 02/03/04; primary Blender change reruns only 03; missing artifact/failed status reruns only owning stage. Fresh-add n=3 median **24.181s** (init 7.989s; stage 01/02/03/04/05 = 0.033/0.147/11.149/3.123/0.466s), reused cold n=2 median **23.291s**, warm n=3 **0.815s**; generated config SHA-256, non-FBX digest, FBX semantic metadata, and existing approved config identical; cold RSS ~405 MB, warm ~75 MB. Covered by 5 new tests in `tests/test_cache_keys.py` plus updated fake-stage tests; full suite **170 tests OK**. Raw data: `temp/p12_baseline/p16_results.json`, `temp/p12_baseline/p16_reused_results.json` (gitignored).
- **`P1-8` — implemented and committed (`24af868`):** added `blender_import_combine.py` orchestrator and refactored `blender_combined_import.py` (`run_import`) and `combine_character.py` (`run_combine`) into callables so stage 03 runs import+combine in **one Blender process per variant** while preserving `import_<variant>.blend/.json`, combined blend/FBX, reports and fresh-process roundtrip validation; geometry fingerprint now includes the orchestrator. Optimized `combine_character.py` snapshot hashing with `struct` binary buffers and single-pass `collections.Counter` material-index counts; `build_prototype.py` removed per-action `reset_pose`, uses bulk `keyframe_points.add(2)` constant curves, caches preview materials by source/texture triplet, removes redundant pose update in `set_action`, and streams blend SHA256 reads. Measured on Abe Nana (reused baseline assets): stage 03 median **11.152s→8.704s** (−2.448s / −22.0%) and subprocesses **5→4** for HQ-only (import+combine merged; roundtrip remains separate); fresh-add n=3 wall median **24.181s→21.666s** (−2.515s / −10.4%; stage 03 **11.149s→8.607s**); stage 06 median **6.184s→6.082s** (−0.102s; ~3.5s of stage 06 is EEVEE preview rendering, which dominates the loop savings). Semantic parity verified: stage 03 geometry/armature/skinning/fbx/import/combine/roundtrip reports equal except volatile paths/hashes/sizes; stage 06 report equal including all pose signatures, mesh metrics and pose validation; fresh generated config SHA-256, non-FBX digest, FBX semantic metadata, and existing approved config identical. Covered by 3 contract/syntax tests in `tests/test_blender_optimizations.py`; full suite **173 tests OK**. Raw data: `temp/p12_baseline/p18_blender_results.json`, `temp/p12_baseline/p18_results.json` (gitignored).
- **`P1-7` — implemented and committed (`17019b2`):** added `locking.py` with persistent external advisory lock files under `<workspace>/locks/<sha256(resolved_target)>.lock` (`fcntl.flock`, non-blocking default with bounded-timeout support, pid/host/operation metadata; files never unlinked) plus `target_state_digest` for optimistic precompute change detection. Shared project mutations (`shared-init`, `shared-sync`, `shared-remove`, `shared-upgrade apply/rollback`) acquire the target lock; `shared-sync` builds its candidate/cache outside the lock, then under lock re-checks `Temp/UnityLockfile`, re-runs drift checks, compares the target state digest (raising `TARGET_CHANGED_DURING_PRECOMPUTE` on concurrent change), commits with existing backup/validation/rollback semantics and releases in `finally`. Export `add` computes candidate/cache outside the lock, then under lock re-checks Unity lockfile, detects target changes since precompute, re-inspects shader conflicts, and performs backup/write/validation/rollback while locked. Busy locks surface as `PROJECT_BUSY` blockers/details with clear `project busy` errors. Covered by 5 deterministic tests in `tests/test_locking.py` (cross-process exclusion/persistent lock file, stale lock reuse, shared precompute-change abort, busy shared remove, export busy/precompute-change); full suite **178 tests OK**.
- **`P1-9` — implemented and measured:** added explicit `STAGE_DEPENDENCIES` graph to `runner.py` and optional `--scheduler=linear|dag` / `--workers N` CLI and `run_pipeline` arguments (`linear` remains default; DAG workers default to 2, validated ≥1). The DAG scheduler runs independent branches concurrently (`01→{02,03}`, `02→{04,05}`, `{03,04,05}→{06,07}`, `{06,07}→08`), keeps `STAGE_ORDER` for manifest ordering, marks only unready dependents `BLOCKED` on failure while continuing independent branches, writes per-stage `status.json` (`PASSED`/`FAILED`/`BLOCKED`), supports partial-failure `--resume` of remaining stages, and retains `--from/--to` semantics with `requested_status` computed over the requested stage slice (`NOT_RUN` before slice, `BLOCKED` after slice). Benchmarked on single timed cold runs on disposable btrfs scratch (n=1 evidence, `temp/p12_baseline/p19_results.json`, `bench_scheduler.py`, gitignored): HQ_ONLY (Riina approved hq-only) linear **35.158s** / dag w1 **35.084s** / dag w2 **25.965s** (−26.1%) / dag w3 **26.828s**; Base+HQ (temporary config copied from `m14_base_enabled.json` with real Aiko source root because repo approved configs enable HQ only) linear **46.057s** / dag w1 **45.347s** / dag w2 **28.396s** (−38.4%) / dag w3 **28.649s**. All runs `PASSED` with equal output file sets (251 HQ_ONLY / 279 Base+HQ files) and semantic parity after masking volatile Blender/FBX binary hashes/sizes and workspace/temp paths; `workers=3` did not beat `workers=2`, so default remains `linear` with `--scheduler=dag --workers=2` documented as the measured configuration. Covered by 4 deterministic tests in `tests/test_dag_scheduler.py` (parallel branch/barrier dependency ordering, failure isolation, partial DAG resume, slice/requested-status and CLI defaults); full suite **182 tests OK**.
- **`P2-1` — implemented and committed (`b86997c`):** subprocess and atomic-write hygiene. `util.run_command` now captures stdout/stderr into disk spool files (on the log-path filesystem), bounds returned `stdout`/`stderr` tails to 64 KiB, scans the full streams for `[Warning|Error|Fatal]` lines, runs POSIX children with `start_new_session=True`, kills the whole process group on timeout, and writes the log in `finally` even on timeout/spawn failure with `EXIT_CODE`, `TIMED_OUT`, and `DURATION_SECONDS` telemetry (logs remain excluded from deterministic manifests). `extract_warning_lines` preserves warning/error detection for analysis/config-generation while callers using mocked results retain stdout/stderr fallback behavior. Atomic writes now use unique same-directory temp names + `os.replace` with cleanup on failure (`write_json`, new `write_bytes_atomic`; `shared_project._atomic_write_bytes`, `m15_add._save_json_atomic`, and config-validation temp files updated, removing fixed `.tmp` races). Stage failures write full Python tracebacks to `logs/<stage>/traceback.log` for both linear/DAG runner execution and candidate `_prepare_work` stages, while JSON status/report files remain deterministic and traceback-free; successful reruns clear stale tracebacks. Covered by 6 deterministic tests in `tests/test_p2_1_hygiene.py` (concurrent `write_json` race/no leftover temp files, failed-replace cleanup, bounded tails + full log + warning scanning + new session, timeout process-group/grandchild kill + log-on-timeout, warning fallback, stage traceback placement/cleanup); full suite **188 tests OK**.
- **`P2-2` — implemented:** stage 02 now parses each dump once, collecting classifications/names and the first `m_Dependencies` bundle manifest in a single pass (no second `rglob`/JSON parse pass; report schema unchanged). Stage 04 pre-indexes each bundle's material dumps once (`_index_material_dumps`, parsing only matched material files and caching each parsed path across duplicate plans), pre-indexes exported PNGs by PathID, reads only 24-byte PNG headers for validation, hashes each exported PNG once and reuses its size/SHA for final texture assets, hoists texture/name/GUID/blocked-material/material-slot lookup maps, and passes pre-sanitized values to `_make_material_yaml` so `sanitize_material_saved_properties` runs once per material. `shader_registry` now caches parsed registry JSON and builtin shader-line sets keyed by registry-file signature and accepts a precomputed blocked-material map in `validate_no_blocked_materials`. Microbenchmark on real Aiko fixture dumps (10 material plans across 4 bundles, 5 reps): material dump index median **32.1ms→13.7ms** with identical returned paths/data; HQ_ONLY full-pipeline smoke run passed all 8 stages with 251 output files. Covered by 6 deterministic tests in `tests/test_p2_2_indexing.py` (single-scan/parse material index, PNG PathID index, pre-sanitized YAML parity without re-sanitization, registry/builtin cache reuse, blocked-map reuse, single-pass stage 02 classification/dependency collection); full suite **194 tests OK**.
- **`P2-3` — implemented:** added cached `ForbiddenTokenMatcher` in `util.py`: one combined escaped-token regex locates candidate occurrences, a token trie inspects all tokens starting at each candidate position, and exact boundary verification preserves current numeric ASCII `[0-9A-Za-z_.]` and Unicode `isalnum/islower/isupper` CamelCase semantics (including overlapping/prefix tokens and duplicate tokens). Stage 08 validation now builds one sorted asset-file snapshot and one cached text pass shared by forbidden-token path/content scans, absolute-path checks, provenance asset counting and validator presence checks; shared-project per-costume validation reuses compiled matchers for path/content scans. Differential matcher benchmark on the 156-file / 367 KB Abe generated-project text corpus (3 reps, tokens absent except one present): 50 tokens **6.91ms→0.28ms**, 200 tokens **26.59ms→0.34ms**, 1,000 tokens **130.06ms→0.29ms**, with old/new hit counts equal; raw data `temp/p12_baseline/p23_matcher_results.json` (gitignored). Covered by 5 deterministic tests in `tests/test_p2_3_forbidden_tokens.py` (3,000+ ASCII/Unicode boundary cases, 700+ multi-token exhaustive strings + duplicates, overlapping-token trie verification, matcher cache identity, validator snapshot single-read assertion); existing validation positive/negative regression tests remain green; full suite **199 tests OK**.
- **`P2-8` — implemented:** `validate_config` now rejects invalid `animation.head_bundles` early: must be a list of exactly 2 distinct non-empty bundle stems, and each stem must exist in `source.expected_bundles` (prevents late `IndexError`/silent two-only comparison). External-root policy explicitly supports repository-relative **or absolute external directory paths** for `source.source_root` and `source.shared_shader_root` while rejecting `..` path components and validating both directories exist up front; generated drafts with resolved absolute external paths now pass validation instead of becoming self-invalidating. Covered by 3 deterministic tests in `tests/test_p2_8_early_validation.py` (head-bundle cardinality/duplicates/unknown stems; external absolute root acceptance plus traversal/missing-root negatives; derive→validate→load→independent-verify from external source/shared dirs); full suite **202 tests OK**.
- **`P2-4` — implemented:** added `ProjectSnapshot` (single sorted walk excluding `UNITY_IGNORED_DIRS`, lazy cached SHA256/text/GUID) and threaded it through drift checks, collision registry/preflight, GUID uniqueness, Resources keys, manifest/migration reads, shared validation payload/layout/per-costume checks, `shared_remove`, and `shared_upgrade` (fresh snapshot per operation; global drift/hash checks remain mandatory). Candidate construction now streams large binaries (textures/FBX/animations) and generated texts to an external workspace-cache staging directory while computing SHA256, retains zero payload bytes in the `files` dict in staged mode, commits via streaming atomic copies, preserves debug scenes, and cleans staging on success/failure/plan. Optional per-costume semantic-validation memoization is implemented with keys `(costume_manifest_sha, shared_payload_digest, effective_config_hash, validator_code_version)`, atomic cache file load/save, and cached per-costume issues; it is **opt-in** (`use_validation_cache=True` / `validation_cache_path`) because OQ-5 is not yet approved, so `shared_sync`, `shared_validate`, and `shared_upgrade` remain full-uncached by default and global drift still catches non-target mutations even when cache is enabled. Benchmarks on fixture-backed subsets (`temp/p12_baseline/p24_results.json`, `bench_p24.py`, gitignored; N=1..5 because fixtures provide 5 unique costumes, N=16/32 synthetic projects not available): uncached vs cache-hit medians N=1 **0.135→0.073s**, N=2 **0.236→0.125s**, N=3 **0.367→0.182s**, N=4 **0.741→0.230s**, N=5 **0.893→0.295s** (~3x faster warm validation; full global drift preserved); staged candidate on Riina HQ_ONLY retains **0** payload bytes vs **7.9 MB** in-memory and cuts tracemalloc peak **8.42MB→2.50MB** (wall **0.164→0.208s** staging overhead). Covered by 6 deterministic tests in `tests/test_p2_4_snapshot.py` (snapshot filtering/lazy caching/single hash; staged vs in-memory candidate equality and zero `content`; staging cleanup success/failure; cache hit report equality + no config reload; non-target mutation still fails drift with cache; cache key component coverage); full suite **208 tests OK**.
- **`P2-10` — implemented:** export candidate building (`m15_assets.build_export_candidate`) now supports streaming staging to a workspace-cache directory while computing SHA256 and retaining no payload bytes in staged `files`; `_execute_export` stages the actual candidate, rescans the staged manifest (paths/GUIDs/duplicates), and runs full collision/parent-path preflight under the target lock before backing up or deleting the existing costume folder; faults raise `PATH_COLLISION`/`GUID_COLLISION`/`DUPLICATE_CANDIDATE_GUID` with the target untouched, and commit streams staged files via atomic copies with staging cleanup. Removed the unreachable `shared_id` config override path (`shared_costume_id` always derives from slugs; schema continues rejecting unknown override keys). Legacy migration lookup now searches repository and workspace `history/` archive roots plus legacy `M*_AUTOMATION/` roots and records explicit `legacy_project_status`, search roots, mapping status, and unavailable reason when no historical project/metas exist. Archived historical `m8_validate_delivery.py`/`migrate_to_workspace.py` unchanged under `scripts/archive/` with a provenance note; added read-only `scripts/validate_workspace.py` validating workspace configs, shared project, and export project (exit 0 only when all discovered artifacts pass/ready) and updated README layout, shared_id/legacy/external-root docs, and removed the broken M8 script command. Covered by 5 deterministic tests in `tests/test_p2_10_preflight_legacy_docs.py` (staged export candidate parity/no-content; path+GUID actual-candidate preflight blocks before delete and cleans staging; shared_id schema/derivation; archive lookup + explicit unavailable migration fields; validate_workspace subprocess smoke + README/archive assertions); full suite **213 tests OK**.
- **`P2-5` — implemented:** consolidated duplicated emitters behind shared modules. New `anim_writer.py` provides explicit `editor_curves_only` (stage 05) and `runtime_float_curves` (M15) modes with byte-identical output to existing fixture `.anim` assets. New `unity_emit.py` centralizes all `.meta` templates/renderers, FBX `.meta` externalObjects rendering, prefab YAML rendering, material GUID remapping, and the parameterized C# controller renderer. The controller templates are now one canonical parameterized source (`templates/cs/controller.cs.tmpl`) with `templates/shared/runtime/CharacterPrototypeController.cs` as a symlink; shared payload and standalone stage 07 render byte-identical outputs (golden SHA256 checked). New `asset_classifier.py` centralizes canonical predicates and preserves the golden stage-02 analysis and detailed source-loader category counts on fixture dumps; `analysis`, `source_geom`, `source_anim`, and verifier predicates use it. Covered by 4 golden/unit tests in `tests/test_p2_5_emit_consolidation.py`; full suite **217 tests OK**.
- **`P2-7` — implemented:** replaced the brittle `stages/unity._hq_only_cs_adjust` string-patch helper with explicit profile tokens/partials in `CharacterMaterialSlotMap.cs.tmpl`, `CharacterSceneBuilder.cs.tmpl`, and `CharacterEditorValidator.cs.tmpl`, resolved by `unity_emit.apply_cs_profile_tokens`, with golden SHA256 proof that both standard and HQ_ONLY rendered C# outputs are byte-identical to before. Added `errors.py` exception hierarchy and `cli_exit_code` mapping (`CliUsageError`/`ConfigValidationError` → 2; `PipelineError` family, `SourceAnalysisError`/`InitConfigError`, `ToolExecutionError`/`ProjectLockError`, `PipelineStageError`, `ValidationFailedError`, `M15Error`, `SharedProjectError` → 1); CLI commands now classify exceptions instead of returning 2 for generic failures, while M15 retains its structured JSON blocker payload and README documents the mapping. Covered by 4 tests in `tests/test_p2_7_templates_errors.py` (6 golden C# hashes + missing-token failure, exception hierarchy/code mapping, CLI config/pipeline/shared/M15/init exit codes); full suite **221 tests OK**.
- **`P3-1` — implemented and committed (`51b57f5`):** removed dead private helpers/branches/locals (`discovery` placeholder `for b in []`/`report_key`, `stages/blender` unused reads and `if False` expression, unused `stages/unity._folder_metas`/`asset_name`, unused `stages/materials` locals/`mat_entries`, unused `stages/animation` `tos`, `m15_assets._rb_meta`/`guaranteed_parent_dirs`/`_copy_with_guid`/`shader_files_candidate` and dead locals, `shared_validation` `if False`/`coupled`, `shared_project` dead `_meta_template_for_rel`/`_all_project_meta_guids`/`_add_file_entry`/no-op collision block, `source_geom` `WORK`/`SCRATCH`, `source_anim` `ROOT`/`WORK`/`SCRATCH`), added deprecation docstrings to retained public compatibility helpers (`source_geom` matrix/shape_key/hierarchy helpers, `source_anim.sha256_text`, `util.resolve_tool_path`/`source_bundle_files`/`tool_versions`), and excluded retained standalone Blender integration utilities (`integration_validator.py`, `material_reconstruction.py`, `rendering.py`) from runtime `pipeline_code_hashes` (one expected cache-key change). Covered by 2 deterministic tests in `tests/test_p3_1_cleanup.py` (removed/deferred helper presence + deprecation docstrings; legacy template exclusion from code hashes); full suite **234 tests OK**.
- **`P3-2` — implemented and committed (`da0574c`):** `cli.py` now imports `config_generator.init_config` lazily inside `cmd_init_config` (and drops the unused top-level `_stage_module` import), while `runner._stage_module` imports only the requested stage module via `importlib.import_module` instead of eagerly importing all eight stage modules. Subprocess warm-bytecode benchmark (`python3 -B -m character_pipeline`, n=25 each, isolated env): `--help` median **124.124 ms → 109.922 ms** (IQR 1.058 → 0.923 ms, **−14.202 ms / −11.4%**); `plan --config <fixture>` median **128.481 ms → 117.434 ms** (IQR 1.294 → 1.305 ms, **−11.047 ms / −8.6%**). Covered by 3 deterministic subprocess/unit tests in `tests/test_p3_2_lazy_imports.py` (CLI import/parser leaves config_generator/stages unloaded; `init-config` loads config_generator on demand; `_stage_module` imports only the requested stage and rejects unknown ids); full suite **237 tests OK**.
- **`P3-3` — implemented:** added `cache_ops.py` and CLI `cache-info` (read-only inventory of workspace cache entries with `apparent_bytes` from `st_size`, `allocated_bytes` from `st_blocks*512`, file counts, per-kind/total summaries; never creates the workspace/cache) and `cache-prune` (dry-run by default; explicit `--apply` required for deletion; mutually exclusive `--dry-run`/`--apply`; optional `--costume`/`--run-id` filters). Prunable entries are recognized work-cache `<costume>/<run_id>` directories/files, leftover staging dirs, `shared_validation/`, and `tool_hash_cache.json`; unknown top-level entries are reported as non-prunable `other` and preserved, deletion is confined to cache-root children, and empty per-costume parent dirs are removed afterwards. No automatic deletion occurs in pipeline runs. Covered by 3 deterministic tests in `tests/test_p3_3_cache_commands.py` (read-only info/size accounting/no workspace creation; default dry-run no deletions, filtered/apply deletion and preservation; mutually exclusive flags); full suite **240 tests OK**. Added cache-maintenance commands to README.
- **`P2-9` — implemented:** Option A packaging contract: moved packaged `defaults.json` and runtime `templates/` to `src/character_pipeline/resources/` (declared in `[tool.setuptools.package-data]`), kept source-checkout compatibility symlinks at `tools/character_pipeline/defaults.json` and `tools/character_pipeline/templates`, and load defaults/templates via `importlib.resources` (`resource_path`, `resource_text`, `resource_bytes`, `templates_root`) with a real-filesystem fallback for zip importers. `util.ROOT` no longer derives from site-packages `parents[4]`: source checkouts keep the repository root, installed packages fall back to the invocation directory; all hardcoded runtime template paths (stages 03/06/07, `unity_emit`, `m15_assets`, shared project/validation) use packaged resources, and historical `tools/character_pipeline/templates/...` config paths resolve to packaged templates. Built-in defaults remain overridable by users via partial JSON deep-merged over packaged defaults, with relative/tool executable paths resolved against the override file directory (`tools.assetstudio_executable`, `dotnet_root`, `fbx_zlib_preload`, Unity/shader/C# templates, `blender.primary_executable`/`secondary_executable`): precedence is CLI `--defaults PATH` (or `load_defaults(path)`) > `CHARACTER_PIPELINE_DEFAULTS` env var > `${XDG_CONFIG_HOME:-~/.config}/character_pipeline/defaults.json`; per-config values still override defaults. Added strict integrity handling: corrupt/invalid `Pipeline/costumes/*.json`, `Pipeline/migration/*.json`, and `Pipeline/shared_project.json` raise structured `SharedProjectError` (`CORRUPT_*`/`INVALID_*` + path) instead of silent omission, analysis/verifier JSON parse failures report bundle and file path explicitly, and `source_geom.ref_id` rejects malformed non-numeric values instead of falling back to 0. Covered by 7 deterministic tests in `tests/test_p2_9_packaging_strictness.py` (packaged resource loading, explicit/env/XDG/CLI override precedence + invalid override errors, wheel build/contents/installed-CLI plan with overrides, corrupt/invalid manifest/migration/shared-manifest integrity errors, analysis/verifier parse diagnostics, ref_id type strictness); full suite **232 tests OK**.
- **`P2-6` — implemented and committed in two pure-move commits (`19562ae` config_generator split; shared_project split immediately following):** `config_generator.py` is now a 57-line re-exporting facade over `cg_common.py`, `provenance.py`, `policy_defaults.py`, `source_profiles.py`, `derive_geometry.py`, `derive_materials.py`, `derive_animation.py`, `derive_draft.py`, `prepare_source.py`, `verify_draft.py`, and `init_config.py`, with thin wrappers preserving legacy `run_command`/`_prepare_extraction_and_dumps` patch points; derive draft/report golden hashes for standard and HQ_ONLY fixtures are byte-identical and independent verifier/init behavior is unchanged. `shared_project.py` is now a 137-line re-exporting facade over `shared_common.py`, `shared_manifests.py`, `shared_snapshot.py`, `shared_work_cache.py`, `shared_candidate.py`, `shared_validation.py`, and `shared_transactions.py`, with wrapper/class hooks preserving existing monkeypatch behavior (`write_json`, `sha256_file`, `load_config`, `_prepare_work`, `validate_shared_project`, `_legacy_archive_roots`, `_validator_semantic_cache_version`, and cache-policy constants) and legacy public/private imports. Covered by 4 deterministic tests in `tests/test_p2_6_config_generator_facade.py` and `tests/test_p2_6_shared_project_facade.py` (symbol ownership/export compatibility, golden derive draft/report hashes, facade patch-point hooks); full suite **225 tests OK**.

> **Working-tree baseline warning:** At review time, repository `HEAD` was `b1bb139`, with many uncommitted modifications and deletions, and substantial untracked content (`tests/fixtures/`, shader tests, `defaults.json`, `templates/unity_project/`, `scripts/migrate_to_workspace.py`, and more). Historical milestone folders (`M7_UNITY_INTEGRATION/`, `M8_AUTOMATION/`, `M14_AUTOMATION/`, etc.) are deleted in the worktree. Any implementation or benchmark must snapshot the working tree file-by-file, not rely on the commit hash alone.

> **Verification note:** Unit tests were not executed during analysis because the task was strictly read-only and the tests create temporary directories/files (and some monkeypatch fixture caches). Findings below come from source/AST review, filesystem statistics, artifact timestamps, and read-only Python `-B` micro-measurements. Historical timings/counts are never presented as newly measured benchmarks.

---

## 1. Executive Summary

`character_pipeline` is a stdlib-only Python 3.11+ CLI (running under host Python 3.12.3 at review time) orchestrating external native tools: `unity_bundle_inspector` (stdlib LZ4 wrapper unwrap), AssetStudioModCLI (.NET 10), and Blender 5.3.1 (`4.5.17` configured as secondary). Its strengths — deterministic GUID/hash generation, explicit human approval of inferred bindings, source bundle preservation, strict schema key checks, and rollback on shared/export write failure — should be preserved.

The largest gains come from fixing structural workflow issues rather than micro-tuning Python:

1. **Default workspace `run` fails real stage 08 validation (`P0`).** In workspace mode, stage outputs live under `cache_dir/stages`, while `validation.run` looks under `run_dir/stages`. Reports are only copied after all stages finish, and to `run_dir/reports`, not `run_dir/stages`.
2. **Candidate work (`add`, `shared_sync`) executes unused and duplicated pipelines.** `_prepare_work` runs stages 01–06 even though both candidate builders only read stages 03–05. Stage 02 `jsonDump`s 10 shared-shader bundles whose ~57 MB of JSON is never read by stages 03/04/05. Fresh `add` runs full `init_config` in a temp dir, deletes it, and re-extracts/re-dumps the same source bundles in `_prepare_work`.
3. **Temporary/selection/backup directories land on a 2 GiB RAM-backed `/tmp` tmpfs.** Because `/tmp` and `/workspace` (btrfs) are different filesystems, `prepare_selected_source` hardlinks fail with `EXDEV` and fall back to full copies. Temp extraction/dump/backup data also consumes tmpfs RAM on a 15 GiB host with **0 swap**.
4. **Sequential execution hides a wide real DAG.** Stage 03 needs only stage 01; stages 04 and 05 need only 01+02 / 02 respectively; stage 07 does not need stage 06. Once global mutable path state is removed, substantial independent external work can overlap.
5. **Repeated JSON parsing and coarse hashing are costly and inconsistently keyed.** Stage 05 reloads bundle JSON dumps ~11–12 times. `compute_fingerprint` hashes ~360 MB of Blender executables (including an unused secondary binary) per run, while `_work_cache_key` omits AssetStudio/Blender/inspector binary/code hashes altogether.
6. **Shared-project validation and file scanning scale poorly with installed costume count**, repeating whole-tree walks, file hashes, `.mat` reads, and `load_config` calls.

**Recommended order:** baseline safety & P0 correctness → tmpfs/placement & cache-correctness fixes → sequential algorithmic/source-workflow optimisation → bounded process/DAG concurrency with project locks → final statistical benchmarking and lifecycle policy.

---

## 2. Evidence Base and Existing Environment

### 2.1 Host and filesystem facts (measured read-only at review time)

| Fact | Observed value | Consequence |
|---|---|---|
| CPU cores | `nproc` = **4** | Parallelism beyond ~2–4 external heavy workers will contend; Blender itself also uses internal threads. |
| Memory / swap | **15 GiB** RAM, **0 B swap** | Unbounded concurrent AssetStudio/Blender/Python processes risk OOM; tmpfs files also consume RAM. |
| Root repo filesystem | `/workspace` on **btrfs** (`/dev/sda3`), ~95% used, ~12.5 GB available at review time | Rollback backups and new candidates need free-space headroom; atomic same-fs rename works on btrfs. |
| `/tmp` filesystem | **tmpfs**, size limit **2 GiB**, separate mount from `/workspace` | Cross-device `os.link` always fails (`EXDEV`); default temp dirs write into RAM-backed tmpfs. |
| Blender binaries | `/opt/blender/5.3.1/blender` ~196.8 MB; `/opt/blender/4.5.17/blender` ~163.6 MB | Hashing both binaries per run reads ~360 MB of executable bytes; secondary Blender is never executed by stages. |
| Source bundles | `models/` has 1,181 `.unity3d` files, ~298 MB total, max ~4.5 MB/file | Per-costume bundles are small, so process startup, JSON dump volume, and repeated parsing dominate. |
| Cached work data | `workspace/cache` ~9.3 GiB (`du` per-path usage; btrfs reflinks mean physical unique extents may be lower — verify with `compsize`/`btrfs filesystem du`); ~81 `add_export` work dirs of ~100 MB each | Apparent JSON/dump volume across `workspace/cache`: ~107,504 JSON files totalling ~6.47 GB logical bytes. Cache retention/lifecycle policy is needed. |
| Test fixtures | `tools/character_pipeline/tests/fixtures/` ~396 MB, untracked | Fresh clones lack fixtures unless committed/archived; several test classes call `SkipTest` if fixtures are missing, making green CI hide skipped integration tests. |

### 2.2 Cache composition and observational timing evidence

In a representative cached `add_export` work directory (`abe_nana_154_100125_huff_huff_usamin`):

- Stage 02 `dumps/` size:
  - `character`: **945 JSON files, 8.33 MB**
  - `shaders`: **230 JSON files, 57.01 MB**
  - Total JSON payload: **~65.34 MB across 1,175 files**, of which shader JSON is **~87% of the bytes**.
- Stage 01 extracted bundle output: ~15.9 MB total files; stage 03 ~5.05 MB; stage 04 ~3.97 MB; stage 05 ~8.05 MB; stage 06 ~2.53 MB.

Across **77** cached `add_export` runs with stage 06 `status.json` `PASSED`, intervals between consecutive `status.json` modification times (`t_status[s] - t_status[s-1]`, which include inter-stage Python setup and exclude stage 01) were:

| Interval | Median | P90 | Min | Max |
|---|---:|---:|---:|---:|
| → 02_analysis | 14.816 s | 15.092 s | 13.257 s | 15.313 s |
| → 03_geometry | 10.921 s | 11.075 s | 10.367 s | 11.297 s |
| → 04_materials | 3.256 s | 3.374 s | 1.024 s | 3.586 s |
| → 05_animation | 0.630 s | 0.705 s | 0.594 s | 0.747 s |
| → 06_blender | 6.724 s | 6.869 s | 5.862 s | 7.107 s |

Sum of medians for 02→06: **36.347 s**. These are **observational artifact timestamps**, not controlled benchmarks: machine load and cache state are not recorded in logs, and all 79 inspected cached geometry profiles had active variants `('hq',)` (BASE_DISABLED policy on standard packages: median 5 materials, 116 clip occurrences, 10,447 vertices). Standard Base+HQ and HQ_ONLY need explicit benchmark coverage.

### 2.3 Read-only exploratory micro-measurements (not a benchmark suite)

Run in one Python 3.12.3 process with `-B` and `PYTHONDONTWRITEBYTECODE=1` against existing files (warm page cache for later reads):

- Single `load_bundle(head_base)`: **125.4 ms** (first call); `load_bundle(head_hq)`: **130.1 ms**; later `bundle_avatar_tos` / `source_rest` loads: **82–84 ms** each.
- Executing the redundant sequence of `load_bundle` / TOS / rest calls corresponding to stage 05's load pattern took **~867 ms** *before* any clip decoding, with process peak RSS reaching ~40 MB.
- `load_config` on a legacy fixture config (10 warm runs): median **2.86 ms**.
- `pipeline_code_hashes`: **13 ms** for 81 files (~1.03 MB). Its cost is not hashing time; it is the over-broad cache invalidation scope.
- `compute_fingerprint` on a real cached config: **~1.063 s** single run (23 input hashes; source+shader bundles ~7.24 MB in that config). Hashing `/opt/blender/5.3.1/blender` alone took **0.543 s** and `4.5.17` **0.453 s**.

### 2.4 Test coverage blind spots

Current tree contains 19 top-level `tests/test_*.py` files with ~139 `def test_` methods (MIGRATION_REPORT.md historically reported 107). Key blind spots:

- `test_workspace_layout.py:39-49` mocks `_stage_module` for all stages, so the run/cache directory split is tested only with fake stage functions — never with real `validation.run`.
- `test_regressions.py:81-82` explicitly passes `stage4_dir` and `stage5_dir` to `validate_project`, bypassing `validation.run`'s bad defaults.
- `test_m14_shared_project.py:63-100` and `test_m15_add.py:45-89` monkeypatch `_prepare_work` to reuse existing fixture caches (explicitly ignoring code hash mismatches in M15), and monkeypatch `write_json` to avoid touching fixture stage-08 outputs. Consequently the real work-cache miss/reuse and fresh `add` pipeline paths are largely unexercised end-to-end in unit tests.
- `test_regressions.py:73-74`, `test_m14_shared_project.py:65-66`, and `test_m15_add.py:47-48` skip suites when fixture artifacts are absent.

---

## 3. Architecture and Critical Execution Paths

### 3.1 Module responsibilities

| Module | Size | Responsibility | Main structural issue |
|---|---:|---|---|
| `cli.py` | 332 lines | Argparse commands and exit codes | Top-level `init_config` import for all commands; broad `except Exception` maps many runtime errors to exit 2 (`64-65`, `120-121`). |
| `config.py` / `defaults.json` | 614 lines | Default merge, derived aliases, conflict detection, strict validation | Emits many duplicate alias fields then re-validates equality (`175-428`); `head_bundles` cardinality not checked; `source_root` must be repo-relative (`575-578`). |
| `shader_registry.py` | 235 lines | Shader template set inheritance, source-name coverage, value constraints, blocked materials | `resolve_template_set` re-reads shader headers on every load; `validate_no_blocked_materials` rebuilds `blocked_material_map` on each call. |
| `runner.py` | 198 lines | Fingerprints, resume/overwrite, linear stage loop, report materialization, manifest | Sequential global `blocked` flag; split run/cache validation mismatch; manifest self-hash and coarse fingerprints. |
| `config_generator.py` | 2,295 lines | Bundle rules, extract + `jsonDump`, derive config/provenance, independent verification | `derive_draft_from_dumps` is ~1,136 lines (`689-1824`); mixes source parsing, geometry, materials, animation, policy defaults, provenance, and reporting. |
| `source_geom.py` / `source_anim.py` | 288 / 234 lines | Raw dump JSON loading, UnityFS header/mesh decode, rig/TOS/clip decode | Module globals `DUMP_ROOT`/`UNWRAP_ROOT`; repeated `load_bundle`; full-file reads for tiny byte slices. |
| `stages/*.py` | 95–628 lines each | Eight pipeline stages | `materials.py` (628), `validation.py` (485), `unity.py` (345) contain linear scans and string-replacement logic; `unity.py` patches C# templates via long literal blocks (`_hq_only_cs_adjust`, lines 23–114). |
| `shared_project.py` | 2,123 lines | Shared payload, drift checks, collision registry, work cache, candidate builder, transactional sync/remove/upgrade, full validation | Giant functions: `_build_costume_candidate` (343 lines, `897-1239`), `validate_shared_project` (396 lines, `1518-1913`), `shared_upgrade` (171 lines, `1948-2118`). |
| `m15_add.py` / `m15_assets.py` | 912 / 867 lines | `add` approval flow, preflight, export/shared candidate generation, runtime `.anim` writer, transactional export | Parallel candidate-building logic to `shared_project.py`; two `.anim` writers; byte-blob candidate dicts. |
| `templates/blender/**` | ~2,300 lines | Import, mesh/armature consolidation, prototype build, roundtrip | Active combine uses only `armature_integrator` and `mesh_integrator`; 3 integration modules (~880 lines) unreferenced internally. |
| `scripts/*.py` | 243 / 342 lines | `m8_validate_delivery.py`, `migrate_to_workspace.py` | Both tied to historical/deleted paths; README still recommends `m8_validate_delivery.py`. |

### 3.2 Three overlapping source workflows

1. **Standalone `run` / `batch`:**
   - `01_discovery` runs `unity_bundle_inspector` `inspect` and `extract` for character and shader groups (**4 Python subprocesses**) plus direct source hashing.
   - `02_analysis` runs AssetStudio `jsonDump --load-all` once per bundle — up to **21 sequential AssetStudio processes** (11 character + 10 shader bundles), 19 for HQ-only (`stages/analysis.py:32-68`).
   - `03_geometry` runs AssetStudio `splitObjects` per head/body variant and **3 sequential Blender processes per variant** (import, combine, fresh roundtrip) (`stages/geometry.py:25-68`).
   - `04_materials` exports textures per texture bundle via AssetStudio and writes `.mat` YAML/metas from local shader templates.
   - `05_animation` decodes clips from stage 02 character dumps and writes `.anim` files and `facial_pose_data.json`.
   - `06_blender` runs Blender prototype builder (all actions, representative pose checks, EEVEE previews if enabled).
   - `07_unity` builds a standalone Unity project from stages 03, 04, 05 and local templates.
   - `08_validation` performs regex/YAML text checks and provenance summaries.

2. **`init-config` (`config_generator.init_config`):**
   - Runs `unity_bundle_inspector extract` once, then AssetStudio `jsonDump` for selected imported bundles only (9 or 11 AssetStudio invocations) into `extracted_character/` and `dumps_character/`.
   - Runs `derive_draft_from_dumps` (loading every imported bundle's JSON via `G.load_bundle`).
   - Runs `verify_draft_independent`, re-reading raw dump JSON files and mesh buffers independently.
   - Writes only after validation and verification pass; preserves non-overwrite safety.

3. **`add` (`m15_add.add_costume`):**
   - Reuses saved approved config if present; otherwise runs `init_config` in a temp directory and deletes it after reading draft/report (`m15_add.py:552-594`).
   - Runs preflight (`_preflight_export` or `_preflight_shared`) then either `shared_sync` or `_execute_export`.
   - Both run `_prepare_work`, which executes stages 01–06 again on a cache miss (`shared_project.py:740-766`).

### 3.3 Actual stage dependency graph (evidence from stage reads)

| Stage | Reads from other stages (verified) | External subprocesses | Consumed downstream by |
|---|---|---|---|
| 01 | Source roots | 4 Python inspector CLI calls | 02, 03, 04 (character extraction); 01 report |
| 02 | 01 extracted bundles (character + shaders) | Up to 21 AssetStudio `jsonDump` | Character dumps read by 04 & 05; `analysis.json` itself is write-only internally |
| 03 | **01 only** (no 02 references in `geometry.py`) | Per active variant: 2 AssetStudio `splitObjects` + 3 Blender | 06 (HQ blend) and 07 (FBX + `geometry.json`) |
| 04 | **01 and 02 character dumps** (no 03 references) | AssetStudio texture export per texture bundle | 06 (textures) and 07 |
| 05 | **02 character dumps** (no 03 references) | None (pure Python) | 06 and 07 |
| 06 | 03 HQ blend, 04 textures, 05 JSON | 1 Blender | Only status/report in full run; **not used by 07 or candidate builders** |
| 07 | 03, 04, 05 | None | 08 and run deliverables |
| 08 | Unity project + stage 04/05/06 reports | None | Final status |

---

## 4. Confirmed Problems vs. Potential Improvements

### 4.1 Confirmed correctness, determinism, and resource defects

| ID | Severity | Evidence | Consequence and fix direction |
|---|---|---|---|
| C-01 | **P0** | `StageContext.stage_dir` uses `cache_dir` (`runner.py:20-26`), workspace mode splits dirs (`96-102, 133`), Unity project goes to `run_dir/unity_project` (`stages/unity.py:122`), while `validation.run` calls `validate_project(cfg, ctx.run_dir)` (`stages/validation.py:451`). Default `stage4_dir/stage3_dir/stage5_dir` become `run_dir/stages/...` (`117-119`); missing `s4map` adds mapping error (`162-163`), missing stage05 report makes `rec_ok` false (`363-365`). Provenance uses `ctx.run_dir/stages` (`455-459`). `validate_only` also ignores `ctx.cache_dir` (`479-484`). Reports are materialized only after the loop and to `run_dir/reports` (`runner.py:34-57, 185`). | Default workspace `run` fails stage 08 even when 01–07 pass. Fix `validation.run`/`validate_only` to pass `ctx.stage_dir('04_materials')`, etc., and read stage statuses from `ctx.stage_dir(sid)`; add non-mocked regression test. |
| C-02 | **P1** | `tree_manifest` at `runner.py:176` excludes `'output_manifest.json'`, a filename never written, instead of `'run_manifest.json'`. `_materialize_run_reports` runs at line 185 *after* `tree_manifest` at line 176. | On `--resume`, old `run_manifest.json` hash is embedded inside new manifest; freshly materialized reports are absent from manifest. Exclude `run_manifest.json` and leftover `*.tmp`, and compute inventory after report materialization with an explicitly documented scope. |
| C-03 | **P1** | `runner.py:117-128`: `--resume` resets `start_i` to first non-PASSED stage, silently overriding explicit `--from`. `overwrite` removes only `run_dir` (`115-116`): leaves stale `cache_dir` in workspace mode, deletes upstream stages in explicit-output mode. | Inconsistent reruns/mixed cache files (e.g. stage 05 stale `.anim` files if clip set changes). Define orthogonal semantics; isolate `--from` on explicit-output from deleting prerequisites. |
| C-04 | **P1** | `compute_fingerprint` (`runner.py:59-87`) hashes all `*.unity3d` recursively including ignored bundles, both Blender binaries, and one combined hash of all `src/**/*.py` + all `templates/**`. `_work_cache_key` (`shared_project.py:729-737`) also hashes ignored bundles and all code/templates, but omits AssetStudio binary, Blender binaries/version, and `tools/unity_bundle_inspector` code. Cache hit check (`751-752`) tests only `status.json` file existence, not `status` or output files. | False invalidations on unrelated edits/ignored bundle changes; false cache reuse after Blender or AssetStudio upgrades. Move to per-stage dependency keys and tool hashes. |
| C-05 | **P1** | `prepare_selected_source` tries `os.link` then `copy2` fallback (`util.py:134-158`), but selection `TemporaryDirectory` defaults to `/tmp` (`discovery.py:64`, `config_generator.py:1855`) on a different mount from `/workspace`. Default transient init (`config_generator.py:2230`), first-add temp init (`m15_add.py:554`), and export backup `mkdtemp` (`m15_add.py:794`) also default to `/tmp` tmpfs. | Hardlinks never succeed here; every affected selection copies bundles into RAM. Move temp/staging/backup paths under caller cache/target filesystem and pass `dir=` to all temp constructors. |
| C-06 | **P1** | `m15_add._collect_clip_names_from_dumps` parses every dump JSON just for clip names (`194-206, 568`). Reused config export preflight takes `clip_names` from existing target `.anim` files (`526-529`). `_execute_export` comment says it ensures preflight consistency with actual candidate paths (`785-788`), but it never re-runs candidate path/GUID collision checks — it writes all candidate files after deleting existing folder (`840-845`) under backup rollback only. | Stale/missing preflight collision coverage on reused configs or partial target folders. Preflight actual candidate manifest (built in staging) before touching target. |
| C-07 | **P2** | `head_bundles` validated only as non-empty (`config.py:489`), yet `animation.py:140` indexes `heads[0]`/`heads[1]` and `158-161` compares only those two. `_rel` returns absolute paths outside `ROOT` (`config_generator.py:242-246`) which `validate_config` rejects (`config.py:575-578`). | Late `IndexError` for 1-bundle config or silent incomplete comparison for >2 bundles; `add`/`init-config` on external directories derives an invalid config. Validate length == 2 and allowed stems early; decide external root policy explicitly. |
| C-08 | **P2** | Stage 05 `_author_anim` writes `m_FloatCurves: []` (`stages/animation.py:42`) and curves only into `m_EditorCurves`, then returns `'static_roundtrip_passed': True` (`78-81`) without reading the file back. Validator checks only editor curve path prefixes (`validation.py:356-360`), not generic binding CRC32 hashes or values. M15 separately writes runtime `m_FloatCurves` + editor mirror (`m15_assets.py:269-342`). `shared_sync` toggles via `use_m15_runtime_clips` (`shared_project.py:1004-1024`). | Misleading "roundtrip" label and two divergent `.anim` YAML implementations. Unify code with two explicit byte-preserving profiles; verify CRC/value roundtrip in Python and Unity import separately. Do not change standalone `.anim` format without Unity testing. |
| C-09 | **P1** | Shared project mutations check only `Temp/UnityLockfile` (`assert_not_locked`, `shared_project.py:295-304`). Concurrent `add`/`shared-sync` processes on the same target use fixed staging backup path `Pipeline/staging/backup_sync_<cid>` (`1386`) and concurrently update `shared_project.json` and per-costume manifests. | Data corruption/raced rollback under concurrent invocations. Add cross-process advisory locks outside drift-tracked paths and serialise commits. |
| C-10 | **P1 (planning gate)** | Default workspace is `<repo>/workspace` (`util.py:6-21`), where default `projects/shared_unity_project` does not currently exist (`workspace/projects` contains `round2_shared_project`). Root `projects/shared_unity_project` and `projects/export_project` do exist, and `unity_avatar_setup` configs/tests reference them. Root `configs/`, `runs/`, `cache/` also exist. Root `INDEX.md` and `MIGRATION_REPORT.md` reference `workspace/INDEX.md`, `workspace/runs`, `workspace/manifests`, `workspace/history`, which are currently absent. | Default `add` can create a new shared project under `workspace/projects` while operators intend to update root `projects/shared_unity_project`. Require explicit layout decision before touching defaults or moving files. |
| C-11 | **P2** | `m8_validate_delivery.py` hardcodes deleted `M8_AUTOMATION/` and `M7_UNITY_INTEGRATION/` (`8, 123-185`) and writes `M8_AUTOMATION/validation/determinism_report.json` before failing in `build_comparison` (`196-197`), while README line 231 tells users to run it. `migrate_to_workspace.py` is one-shot and exits if `workspace/` is non-empty (`54-58`). | Broken documented validation command and partial root artifact creation. Archive/replace with workspace-aware script and update README. |
| C-12 | **P2** | Silent swallows: `analysis.py:49, 74` skip unparseable JSON; `_read_manifests`/`_read_migrations` skip corrupt manifests (`shared_project.py:375-378, 389-392`); `_collect_clip_names_from_dumps` (`m15_add.py:201-203`) and verifier (`config_generator.py:1933-36`) skip bad JSON; `source_geom.ref_id` turns bad refs into 0 (`17-20`). Three asset-type implementations: `analysis.classify_dump` (`m_MuscleClip` → clip), `source_geom.asset_type` (`m_Legacy` + `m_UseHighQualityCurve`), and inline verifier key checks (`config_generator.py:1962-73`). | Corrupt manifests/JSON can disappear silently from registries; classifiers disagree. Surface structured parse errors and unify explicit clip/asset predicates. |
| C-13 | **P2** | `shared_costume_id` checks `unity.shared_id` / `names.shared_id` (`shared_project.py:65`), but `UNITY_KEYS` and `NAMES_KEYS` reject those keys (`config.py:14, 37`). `_find_legacy_project` searches only root `M*_AUTOMATION` (`shared_project.py:783-790`), now absent, silently producing empty legacy GUID mappings (`796-805`). | Unreachable override path and silently degraded migration compatibility. Either allow/document keys in schema or remove dead override; point legacy lookup at configured historical archive root or report legacy mapping unavailable explicitly. |
| C-14 | **P2** | `pyproject.toml:11-15` defines a console script and package discovery, but `defaults.json` and `templates/` live outside the package and `util.ROOT = Path(__file__).resolve().parents[4]` (`util.py:5`) assumes source checkout. Installed into site-packages, `ROOT` becomes a venv/prefix directory lacking `tools/character_pipeline/defaults.json` (`config.py:106`). | `pip install` console script fails outside repo checkout. Either package resources with `importlib.resources` or declare source-wrapper-only usage. |

### 4.2 Confirmed performance inefficiencies

1. **Repeated full dump parsing (`source_geom.py:49-62`, `source_anim.py:15-16, 33`, `animation.py:120-150`):**
   - Body rig: 1 load.
   - Each head bundle is loaded by `_rig_for_bundle` (1), `collect_avatar_tos` → `bundle_avatar_tos` (1), explicit loop `bundle_avatar_tos` (1), `source_rest_for_bundle_or_fallback` (1, plus fallback load for clip-only base head), and raw clip loop `G.load_bundle` (1) — roughly **5 loads per head, ~11–12 total per costume**.
2. **Mesh decoding overwork (`source_geom.py:78-179`):**
   - `parse_unityfs_header` executes `Path(path).read_bytes()[:512]` (whole bundle read for 512 bytes).
   - `decode_mesh_raw` reads whole unwrapped bundle into RAM (`125`) then decodes positions, normals, tangents, colors, UV0, weights, indices, triangle lists, sorted triangle tuples, Counter, and hashes (`154-178`).
   - `_mesh_stats` (`config_generator.py:562-592`) uses only `blend_weights` and triangle counts from `idx` computed separately in `_mesh_index_stats` (which already base64-decodes and unpacks indices at `543-559`, then `decode_mesh_raw` does it a second time).
   - Verifier repeats both `_mesh_index_stats` and `decode_mesh_raw` again (`2078, 2084`).
3. **Independent verifier memory and quadratic scans (`config_generator.py:1890-2170`):**
   - Retains every imported bundle's parsed JSON dicts simultaneously in `raw` (`1927-1940`), parsing JSON *before* checking `stem not in allowed_stems`.
   - `head_bundles` comprehension (`2139`) repeatedly scans `raw` with a tautological `any(k[0] == stem for k in raw)` plus another `any(...)`.
   - Per stem, loops `raw.items()` again (`2149`) despite `clips` already collected at line 1973.
   - Calls `collect_avatar_tos` and `source_rest_for_bundle_or_fallback` (`2140, 2148`) which re-read JSON from disk via `load_bundle` while `raw` is already in memory.
4. **Stage 02 two-pass dump parsing (`stages/analysis.py:44-77`):** Parses every JSON to classify, then runs a second `rglob` and JSON parse loop for `m_Dependencies`. Malformed JSON silently skipped.
5. **Stage 04 repeated linear/directory work (`stages/materials.py`):**
   - `_find_material_dump` runs `dump_dir.rglob('*.json')` for every `material_plan` entry (`238-253, 449`).
   - `tex_by_name` rebuilt per material (`487`); `{k: v['guid'] ...}` rebuilt per material (`517`); renderer slots do linear `next(...)` over `mat_assets` (`546`).
   - `sanitize_material_saved_properties(md)` runs at line 471 and again inside `_make_material_yaml` at line 256.
   - `validate_no_blocked_materials` rebuilds blocked map per material (`464`).
   - Texture matching scans `all_files` per planned texture (`399-407`, HQ-only) and globs PNGs per texture again (`422-427`). PNG read in full (`428`), copied, hashed raw earlier (`417`) and hashed at destination (`435`).
6. **Validation and forbidden-token scans:**
   - `validation.py:369-384` runs separate `rglob` passes and calls `contains_forbidden_token` per token per file; `util.py:241-256` repeatedly scans text with `str.find`.
   - `shared_project.py` validates by running `check_project_drift` (hashes all expected files: `486-510`) and then re-hashes shared payload files (`1536-1542`), re-hashes costume files (`1701-1712`), walks `Assets` multiple times for `.meta`/Resources/C# and per-costume files (`594, 611, 630, 1571, 1596, 1716`), reads `.mat` text twice per slot (`1782, 1810`), and calls `load_config(full)` per installed costume (`1858`) — which loads defaults and resolves/reads shader registry templates each time. Full validation runs for all installed costumes on every single `shared_sync` (`1417`), giving O(N²) cumulative work over N additions.
7. **Byte-blob candidates in RAM:**
   - `shared_project._build_costume_candidate` and `m15_assets.build_export_candidate` store every output file's bytes (`files[rel]['content']`) for textures, FBXs, animations, etc. (`shared_project.py:998, 1025, 1103`; `m15_assets.py:545, 555, 560`). In `m15_assets`, FBX is read from disk twice (`524, 526`). These dicts remain alive through writes and validation.
8. **Blender process and Python loop overhead:**
   - Per variant, `geometry.py` saves `import_<variant>.blend` in one Blender process (`blender_combined_import.py:37`) and reloads it in a second Blender process (`geometry.py:52`). FBX files are hashed in geometry (`36`), again in import script (`blender_combined_import.py:20`), and after combine.
   - `build_prototype.py:105-126` calls `reset_pose()` (with `view_layer.update()`) for every one of ~58–63 clips even though fcurve creation does not depend on current pose; `set_action` resets pose (update) then calls `frame_set(1)` and another `view_layer.update()` (`127-133`).
   - Each curve uses repeated `keyframe_points.insert` (`117-125`) rather than bulk `add(2)` + attribute setting.
   - `make_mat` clears and rebuilds node trees per mesh slot rather than per unique preview material (`66-89`).
   - `combine_character.py:44-74, 124-126` builds coordinate/weight Python lists, string-formats every UV pair, JSON-serialises weights and coords to SHA256 them, twice per mesh; material index counts scan polygons once per slot (`65`) instead of one `Counter`.
9. **Coarse work cache reuse invalidation:** `_work_cache_key` includes `_pipeline_code_digest()` which hashes all `.py` under `src` (including `cli.py`, `m15_add.py`, `shared_project.py`) and all files under `templates` (`runner.py:59-65`). Editing an Editor-only C# template or unrelated CLI handler invalidates Blender extraction and geometry stages.

### 4.3 Potential improvements requiring measurement before adoption

- **Single multi-bundle AssetStudio `jsonDump` invocation:** Could avoid 9–21 .NET process startups/JIT cycles. Must first run documented `--help` and test in an isolated benchmark copy whether directory input + `-g container` + `--load-all` preserves per-bundle grouping, `-f assetName_pathID` filenames, and warning attribution without loading all bundles' textures/meshes into excessive RAM. Do not assume undocumented flags.
- **Removing write-only `analysis.json` in standalone runs:** Internally no code reads `analysis.json`, but it is a user-facing report of a full `run`. Preserve in standalone `run`; only omit unneeded shader dumps in private candidate work caches (`_prepare_work`).
- **Replacing stdlib decode with numpy:** Not recommended under current stdlib-only contract (`README.md:3`); targeted stdlib decoding eliminates most waste without a dependency.
- **Automatic background cache deletion:** Never delete work caches automatically during runs; provide explicit dry-run-first reporting and user-triggered pruning.

---

## 5. Performance Optimisation Opportunities

### PERF-01 — Lean candidate work profile (`P1`)
- **Current:** `_prepare_work` always runs stages 01–06 (`shared_project.py:745`). Stages 03/04/05 never read `dumps/shaders` or `extracted/shaders`, and candidate builders never read stage 06 (`shared_project.py:905-907`; `m15_assets.py:393-395`).
- **Proposed:** Add explicit internal `work_profile` (`"full"` default for `run_pipeline`; `"candidate_assets"` for `_prepare_work`). Candidate profile extracts/dumps imported character bundles only (retain shader bundle count from directory listing) and runs stages `{01..05}`. Include `cache_schema_version` and `work_profile` in `stages_cache.json` and cache key.
- **Expected benefit:** Removes observed median ~6.72s stage 06 work plus 10 AssetStudio startups and ~57 MB of shader JSON writes/parses. Estimated 40–60% reduction in uncached candidate stage time (to be measured).
- **Trade-offs:** Lean work cache dirs lack stage 06 previews and `analysis.json` shader summaries. Keep `work_profile="full"` or an explicit debug option for operators wanting them.
- **Complexity:** Low–Medium.
- **Measure:** Uncached `_prepare_work` wall time, AssetStudio command counts in logs, JSON bytes written, candidate output SHA256 parity.

### PERF-02 — Single shared source snapshot for fresh `add` (`P1`)
- **Current:** Fresh `add` runs `init_config` into `/tmp`, deletes it, and re-runs unwrap + `jsonDump` in `_prepare_work` (`m15_add.py:552-594`, `shared_project.py:753-765`), plus scans all JSON for clip names.
- **Proposed:** Unify per-bundle storage layout or pass explicit paths (currently `init_config` uses `extracted_character/<stem>.unity3d` and `dumps_character/<stem>`, whereas stages use `stages/01_discovery/extracted/character/` and `stages/02_analysis/dumps/character/`). For fresh `add`, populate source unwrap/dumps **once** into the target work cache, call `derive_draft_from_dumps` against that snapshot, run remaining geometry/material/animation stages on cache misses, and obtain `clip_names` from `provenance_sources` (`config_generator.py:1396-1399`) or an internal return value — no full JSON rescan.
- **Expected benefit:** Eliminates one complete unwrap + 9–11 `jsonDump` pass and an extra full JSON scan per fresh `add`. Estimated 10–30s cold saving depending on profile (measure).
- **Trade-offs:** Requires versioning work-cache layout; standalone `init_config` transient behavior remains supported.
- **Complexity:** Medium.
- **Measure:** Fresh `add` end-to-end wall time, AssetStudio process counts, identical approved config and export/shared candidate hashes.

### PERF-03 — `BundleIndex` and explicit source context (`P1`)
- **Current:** Mutable globals `G.DUMP_ROOT` and `G.UNWRAP_ROOT` (`source_geom.py:8-9`) and repeated `load_bundle` calls (`animation.py:120-150`; save/restore boilerplate in `config_generator.py:768-780, 868-881, 1368-1416, 2081-2086, 2136-2161`).
- **Proposed:** Introduce explicit `SourceContext(dump_root, bundle_root)` parameters and a task-scoped `BundleIndex` that loads each needed bundle's records/`by_type` once and releases bundle records when no longer needed. Refactor `bundle_avatar_tos`, `source_rest_for_bundle`, and `collect_avatar_tos` to accept preloaded records/context, retaining thin public wrappers if external callers exist.
- **Expected benefit:** Cuts ~11–12 JSON dump loads to ~2–4; eliminates global race state (prerequisite for in-process DAG). Estimated ~0.4–0.7s saved in stage 05 (from exploratory 0.87s redundant load sequence) plus lower allocation churn.
- **Trade-offs:** Retaining multiple bundles in memory at once can raise RSS if lifecycle is not bounded; avoid retaining large base64 strings unnecessarily.
- **Complexity:** Medium.
- **Measure:** Counter wrapper on JSON parses/`load_bundle`, stage 05 wall time and peak RSS, parallel context-isolation test.

### PERF-04 — Targeted mesh I/O and streaming independent verifier (`P1`)
- **Current:** Full-file reads per header/mesh and decoding of unneeded channels/indices (`source_geom.py:79, 123-179`); verifier keeps all JSON dicts in `raw` and performs nested scans and re-loads (`config_generator.py:1927-2149`).
- **Proposed:**
  - Read 512-byte header with file `.read(512)`; read vertex block with `seek(base)` + `read(size)` using existing header math (do not broaden format support).
  - Add narrow `decode_blend_weights` and `index_stats` helpers so `_mesh_stats` decodes only blend-weight channel and computes index stats once.
  - Keep `verify_draft_independent` reading raw JSON/bundles itself (preserve independence from derive-pass objects), but process bundle-by-bundle (or filter stem before `json.loads`), group clips once by stem, and compute verifier TOS/rest via pure functions over the verifier's own raw dicts instead of calling `G.load_bundle`.
- **Expected benefit:** Large peak-RSS reduction and lower decode CPU. Estimated 30–60% faster derive+verify Python section (measure).
- **Trade-offs:** Do not accidentally share pre-filtered derived dicts with the verifier; independence is a safety feature.
- **Complexity:** Medium.
- **Measure:** Peak RSS of isolated verifier subprocess, `tracemalloc` peak (separate non-timing run), verifier wall time, mutation tests corrupting indices/TOS/JSON (`test_init_config.py:227-240`).

### PERF-05 — Fine-grained, tool-aware fingerprints and btrfs-local temp dirs (`P1`)
- **Current:** Coarse global fingerprinting and mismatched `_work_cache_key` (C-04), plus cross-fs hardlink failures (C-05).
- **Proposed:**
  - Allocate selection temp dirs, transient work dirs, and export backups under caller cache or target parent on the **same filesystem** (`dir=...` for `tempfile`, or `<target_parent>/.character-pipeline-staging/<uuid>`). Never place staging/backup dirs inside `Assets/CharacterExports/`, because `validate_exported_project` treats every subdirectory there (except `_Shared`) as a costume (`m15_assets.py:817-823`).
  - Compute a `SourceManifest` of imported bundle hashes once per top-level command and pass it into runner and `_work_cache_key`. Hash only imported bundles for content keys (track ignored bundle presence separately if required). Drop unused `blender_secondary_executable` from fingerprints.
  - Per-stage dependency keys:
    - 01: imported source hashes + `unity_bundle_inspector` source/version hash.
    - 02: stage 01 payloads + AssetStudio binary/DLL identity + dotnet version.
    - 03: stage 01 character payloads + AssetStudio + primary Blender identity + active Blender geometry templates/scripts.
    - 04: stage 02 material dumps + shader templates/registry + texture config.
    - 05: stage 02 character dumps + animation source/config.
    - 07: stages 03/04/05 outputs + active C#/Unity templates.
  - Cache immutable binary SHA256 in a small workspace cache keyed by `(st_dev, st_ino, st_size, st_mtime_ns)`; recompute if metadata changes.
  - Cache hit requires matching marker key, all `status.json` contents `== 'PASSED'`, and required stage output artifacts listed in marker present.
- **Expected benefit:** Cuts warm fingerprint from measured ~1.06s to milliseconds, prevents false cache hits after tool upgrades, and eliminates selection bundle copies. Saves ~0.5–1s per warm run plus avoided full rebuilds on irrelevant template edits.
- **Trade-offs:** Dependency-key mapping needs maintenance tests; stat-keyed binary hash cache is only a lookup cache, not a replacement for integrity checks on change.
- **Complexity:** Medium.
- **Measure:** Warm fingerprint timing; cache invalidation matrix unit tests; inode/link-count assertions on selection bundles.

### PERF-06 — Blender session merge and script hot-loop optimisation (`P1`)
- **Current:** Separate import Blender process then combine process reloading `import_<variant>.blend`; slow keyframe insertion and repeated resets/material rebuilds/snapshot JSON serialization.
- **Proposed:**
  - Refactor `blender_combined_import.py` and `combine_character.py` into callable functions and run them sequentially in **one** Blender process per variant:
    - Keep `read_factory_settings(use_empty=True)` and imports.
    - Still save `import_<variant>.blend` and `import_<variant>.json` with identical fields (`blend_saved` sha/size; after `save_as_mainfile`, `bpy.data.filepath` matches what the second process saw as `source_blend`).
    - Continue combine in memory without reloading `.blend`, then save final blend/export FBX and write identical report schema.
  - Keep `validate_integrated_fbx.py` in a fresh `--factory-startup` process for independent roundtrip validation.
  - In `build_prototype.py`, remove `reset_pose()` from action-creation loop; cache preview material by `(name, diffuse, alpha)`; use bulk `keyframe_points.add(2)` + attribute assignment preserving keyframe `interpolation='CONSTANT'` and curve update semantics; remove duplicate depsgraph updates only after verifying identical evaluated meshes.
  - In `combine_character.py`, hash binary float buffers via `struct`/buffer views instead of JSON lists of strings (preserve deterministic equality fields; confirm whether consumers care about exact digest values vs before/after equality), and count material indices in one `Counter`.
- **Expected benefit:** Removes 1 Blender startup and `.blend` reload per variant (1 for HQ-only, 2 for Base+HQ) and substantial Blender Python overhead. Estimated 2–6s stage 03 and 1–4s stage 06 saving (benchmark).
- **Trade-offs:** Shared in-process state between import and combine; failure timing of report writes must stay compatible. Hash byte values change if digest encoding changes — keep old hash scheme or verify contract.
- **Complexity:** Medium.
- **Measure:** Empty Blender startup baseline; stage 03/06 wall times and subprocess counts; equality of import/combine JSON metrics, mesh checks, bone unions, FBX material lists, action counts, pose signatures, and roundtrip statuses.

### PERF-07 — Shared-project `ProjectSnapshot` and semantic validation caching (`P2`)
- **Current:** Repeated whole-project walks, re-hashing, per-slot `.mat` reads, per-costume `load_config`, and full semantic validation of all costumes on every sync (`shared_project.py:1330, 1417, 1518-1913`).
- **Proposed:**
  - Build one `ProjectSnapshot` per operation from one directory walk (respecting `UNITY_IGNORED_DIRS` and `Pipeline/` exclusions as today): path, stat, parsed `.meta` GUID, and lazily cached SHA256/text per file. Reuse it for drift, GUID uniqueness, Resources keys, collision registry, and forbidden scans.
  - Pre-index material plans and builtin shader line `set`; read each `.mat` once.
  - Keep global drift/hash checks on **every** operation (catches untracked/modified files in non-target costumes), while caching per-costume semantic validation results keyed by `(costume_manifest_sha, shared_payload_digest, config_hash, validator_code_version)`. Require full uncached semantic validation on `shared-upgrade`, shared shader upgrades, and `shared-validate` unless explicitly requested otherwise (subject to policy question OQ-5).
  - Stream candidate assets to a staging directory while computing SHA256 during copy/write, rather than retaining all payload bytes in `files` dicts.
- **Expected benefit:** Reduces repeated file opens/hashes/parses; flattens O(N²) cumulative cost of adding N costumes to a shared project.
- **Trade-offs:** Drift-detection contract risk if caching is too broad; global drift check must never be skipped.
- **Complexity:** Medium–High.
- **Measure:** Sync/validate timing curves at N=1, 4, 8, 16, 32 installed costumes; non-target file mutation negative tests.

### PERF-08 — Optional DAG stage scheduler for standalone runs (`P1` concurrency; Phase 4)
- **Current:** Strict sequential loop with global `blocked` flag (`runner.py:138-164`) and slice-based requested status (`167-168`).
- **Proposed:** After `G` globals are removed and P0 validation fixed, schedule explicit dependencies:
  - `01 -> {02, 03}`
  - `02 -> {04, 05}` (01 already complete)
  - `{03, 04, 05} -> {06, 07}`
  - `{06, 07} -> 08` (preserves stage 06 status for stage 08 summary)
  Keep manifest `stages` sorted by `STAGE_ORDER`. Define `--from`/`--to` as selecting stage IDs in that slice, and compute `requested_status` over that set rather than slicing execution order. Keep `--scheduler=linear` default until proven, then optionally switch.
- **Expected benefit:** Ideal overlap upper bound on historical intervals is up to `min(T02, T03)` (~10.9s on HQ-only sample), plus smaller overlaps of 04/05 and 06/07. Real net gain depends on CPU/disk contention (measure workers 1, 2, 3).
- **Trade-offs:** Independent sibling stages continue producing outputs if another branch fails (changes partial failure semantics vs current all-later-BLOCKED behaviour). Resume tests must cover partial DAG states.
- **Complexity:** Medium–High.
- **Measure:** Workers 1/2/3 wall time, speedup, peak RSS, output parity, failure/resume injection tests.

### PERF-09 — Precompiled token matching and single-pass file scans (`P2`)
- **Current:** Per-token repeated string scanning (`util.py:228-256`) over repeated tree traversals (`validation.py:369-384`; `shared_project.py:1861-1871`).
- **Proposed:** Keep exact boundary semantics (numeric tokens require non-`[0-9A-Za-z_.]` neighbors; alphabetic tokens allow CamelCase lower→Upper transitions). Compile a combined matcher once per token set (explicit ASCII character classes to match current code, not Python Unicode `\w`), and scan each file's text once per validation operation using cached snapshot text. Verify equivalence against current implementation on exhaustive ASCII boundary strings and Unicode samples.
- **Expected benefit:** Lower Python CPU in stage 08 and shared validation, especially with hundreds of forbidden tokens.
- **Trade-offs:** Regex boundary bugs could cause false positives/negatives; differential property tests are mandatory.
- **Complexity:** Low–Medium.
- **Measure:** Old vs new matcher differential tests; stage 08 / `shared-validate` CPU time with 50–1,000 tokens.

### PERF-10 — Subprocess streaming logs, timeout cleanup, and per-destination atomic writes (`P2`)
- **Current:** `util.run_command` captures all stdout/stderr in memory and writes logs only after normal process completion (`util.py:187-202`). On timeout, `TimeoutExpired` escapes without writing the log. Python uses default process group (no `start_new_session`). `write_json` uses fixed `<name>.tmp` (`176`), which races if two writers target the same file.
- **Proposed:** Stream stdout/stderr to log files (retaining bounded tails in memory for `analysis.py:46` warning regex), write logs in `finally` with elapsed duration/timeout flag, run POSIX subprocesses with `start_new_session=True` and kill the process group on timeout. Use unique temp files (`uuid`/pid suffix in same directory) + `os.replace` in `write_json`. Put full Python exception tracebacks in `logs/<stage>/traceback.log` on stage failure (`runner.py:158-164`) — **not** in deterministic JSON reports.
- **Expected benefit:** Bounded memory on chatty subprocesses, no orphaned Blender/AssetStudio children after timeout, diagnosable internal bugs.
- **Trade-offs:** Streaming reader threads/selectors add moderate code complexity; `communicate(timeout=...)` with temp files on disk is simpler and also bounds memory — prefer temp files or log-file descriptors with `communicate`.
- **Complexity:** Low–Medium.
- **Measure:** Timeout test on subprocess that spawns a sleeping grandchild (assert grandchild dead and log written); two-writer atomic write stress test.

---

## 6. Code Clean-up and Maintainability Plan

### 6.1 Behaviour-preserving cleanup (safe, isolated commits)

1. **Remove dead expressions, locals, and private members (zero internal/test callers verified):**
   - `discovery.py:101-103` `for b in []` placeholder `bundles` comprehension (immediately overwritten at line 115).
   - `stages/blender.py:35` `mats_dir = ... if False else None`.
   - `stages/unity.py:13-20` unused `_folder_metas` (folder meta loop duplicated inline at `261-265`); unused `rel` param in `_hq_only_cs_adjust` (`23`).
   - `stages/animation.py:27` unused `_sha_json`; unused `rest` and `logs` params in private `_author_anim` (`29`).
   - `stages/materials.py:445, 534` unused `mat_entries`.
   - `m15_assets.py`: `_rb_meta` (`208`), `guaranteed_parent_dirs` (`212`), `_copy_with_guid` (`216`), `shader_files_candidate` (`658`).
   - `shared_project.py`: `_meta_template_for_rel` (`208`), `_all_project_meta_guids` (`605`), `_add_file_entry` (`769`); dead `if False` expression at `1753`; no-op `pass` block at `675-677`.
   - `source_geom.py`: `SCRATCH`, `WORK` globals if unreferenced externally; `source_anim.py:36, 49` dead local `by_name`; hardcoded `/workspace/OPENCODE_CGSS_PROJECT` in `source_geom.py:5` (derive from `util.ROOT` for portability).
   - **Leave non-underscore public helpers in place (deprecate in docstrings) unless external usage is ruled out:** `source_geom` (`bind_pose_matrices`, `shape_key_summary`, `hierarchy_snapshot`, `inv4`, `mat_to_trs`, `qangle_deg`, `unity_quat_to_blender`), `source_anim` (`sha256_text`, `is_avatar`, `is_controller`), `util` (`resolve_tool_path`, `source_bundle_files`, `tool_versions`).
2. **Legacy Blender templates:** `templates/blender/integration/{integration_validator.py, material_reconstruction.py, rendering.py}` (~880 lines) have zero references anywhere in `tools/character_pipeline`. Confirm external usage. If retained as standalone utilities, move them outside runtime-hashed `templates/` or explicitly exclude non-runtime tooling from `pipeline_code_hashes` (note: moving files changes hash keys and causes one expected cache rebuild).
3. **Naming/report strings:** Typos such as `hips hierarachy resolution` (`shared_project.py` evidence strings; check `HumanoidBoneMapper.cs` separately) change report JSON bytes if edited — leave them alone in cosmetic commits or update golden snapshots intentionally.

### 6.2 Structural refactoring (public façades preserved)

- **Split `config_generator.py` into internal modules while keeping public entry signatures:**
  - `source_profiles.py`: bundle planning/roles/identity (`389-540`).
  - `derive_geometry.py`, `derive_materials.py`, `derive_animation.py`: pure sub-derivations returning typed dataclasses/dicts.
  - `policy_defaults.py`: forbidden-token derivation and proposed human choices.
  - `provenance.py`: `_Provenance` and pointer helpers (`46-337`); cache parent pointers in `_nearest` instead of splitting/re-joining pointers per ancestor (`305-313`).
  - Keep `config_generator.py` as a thin re-exporting façade for tests and external callers.
- **Unify shared and export candidate construction around shared pure primitives:**
  - Extract single FBX `.meta` `externalObjects` builder (currently duplicated in `stages/unity.py:193-203`, `shared_project.py:1095-1105`, `m15_assets.py:515-524`), prefab YAML builder, material GUID remapper, and runtime `.anim` writer.
  - Parameterize `.anim` writer by explicit mode (`editor_curves_only` matching stage 05 bytes; `runtime_float_curves` matching M15 bytes) so both callers share code without silently changing formats.
  - Keep separate layout adapters for `Assets/Characters/<cid>/...` shared layout vs `Assets/CharacterExports/<cid>/...` export layout.
- **Consolidate C# controller templates and meta templates:**
  - `templates/cs/controller.cs.tmpl` and `templates/shared/runtime/CharacterPrototypeController.cs` have ~99.65% text similarity (`difflib` ratio 0.9965) yet are maintained separately. Generate both from one parameterized source during payload build / standalone render, asserting byte-identical output for both modes.
  - Centralize `.meta` YAML formatters in one module preserving exact importer blocks and newline formatting (note current `.anim` metas sometimes use `NativeFormatImporter` vs `DEFAULT_META` — do not "normalize" those without golden byte tests).
- **Unify asset classification:** Single canonical classifier module used by `analysis.classify_dump`, `source_geom.asset_type`, and verifier predicates; keep explicit predicate names if muscle-only static clips differ from generic clips. Add golden classification counts on existing fixture dumps before/after.
- **Split `shared_project.py` behind façade:** Internal modules for manifests/folder metas, snapshot/drift, candidate builder, transactional commit/rollback, and validators; re-export public functions from `shared_project.py`.
- **Replace fragile C# string-patch blocks in `stages/unity.py:_hq_only_cs_adjust` (23–114):** Prefer small dedicated template partials/tokens (e.g. `__BASE_SCENE_METHOD__`, `__VALIDATOR_TEXTURE_RULE__`) over 50-line exact string anchors that break on formatting changes. Keep rendered C# byte-identical for standard profiles and golden-test HQ-only C# output.

### 6.3 Error handling, logging, exit codes, and packaging

- **Exception hierarchy and documented exit codes (`README.md:150` says 0 success, 1 pipeline/validation failure, 2 CLI/config/usage error):**
  - `CliUsageError` / `ConfigValidationError` → 2.
  - `SourceAnalysisError`, `ToolExecutionError`, `PipelineStageError`, `ValidationFailedError`, `M15Error`, `SharedProjectError` → 1 (preserve M15 structured JSON blocker payload).
  - Fix `cli.py:64-65, 120-121` catching generic `Exception` and returning 2.
- **Strictness policy:** Surface unreadable costume manifests (`_read_manifests`/`_read_migrations`) as explicit integrity errors rather than silently omitting ownership records. For analysis/verifier JSON parse errors, report bundle and file path explicitly. Narrow `source_geom.ref_id` fallback from `except Exception: return 0` to valid numeric types (raise on malformed dict values).
- **Determinism rule for telemetry:** Never add timestamps, durations, or RSS numbers into `run_manifest.json` or stage report JSONs — README line 225 and `m8_validate_delivery.py` rely on deterministic non-log files. Write benchmark/telemetry data only to `logs/**/metrics.json` or external benchmark files (`runner.py:176` and `m8_validate_delivery.py:26-28` exclude `logs/`).
- **Packaging contract (C-14):**
  - Preferred if `pip install` is intended: move `defaults.json` and runtime `templates/` under `character_pipeline/resources/`, declare `[tool.setuptools.package-data]`, load via `importlib.resources`, and pass source/shader/workspace roots explicitly. Never derive repo root from site-packages `__file__.parents[4]`.
  - Alternative: declare source-checkout-only support in README/pyproject and remove misleading standalone wheel expectation.

---

## 7. Multi-threading and Concurrency Feasibility

### 7.1 What should and should not be parallelised

| Task | Concurrency model | Why / expected benefit | Safety & synchronisation requirements | Sequential alternative / overhead |
|---|---|---|---|---|
| **AssetStudio `jsonDump` per bundle** | **Process parallelism orchestrated via `ThreadPoolExecutor`** (threads only block on subprocesses; no pickling huge dicts) | Bypasses GIL; bundles write to distinct `outdir`s. Bound workers 1–3 on 4-core/15 GB host. | Unique `outdir`, unique subprocess `cwd`, and per-worker `TMPDIR` on btrfs (AssetStudio may create relative side files). Bounded by peak RSS of `--load-all`. | Start with workers=1 benchmark; use parallel default only where median improves >15% without RSS >80% RAM. |
| **Stage DAG for standalone `run`** | `ThreadPoolExecutor(max_workers=2..3)` for stage orchestration | Overlaps 02 with 03, 04 with 05, and 06 with 07; external processes run while Python waits (GIL released on future waits). | Remove `G.DUMP_ROOT`/`G.UNWRAP_ROOT` globals first. Stages write disjoint `stage_dir` and `logs/<stage>`. Only `write_json` with unique temp names. | Keep `linear` scheduler selectable; test partial failure and resume states. |
| **Blender Base/HQ variants** | Up to **2 separate Blender processes** | Independent variant paths and intermediate outputs. | Set/limit Blender internal threads if supported (verify via `blender --help` `-t` flag) so two Blender processes do not oversubscribe 4 cores. | HQ-only has one variant — zero benefit there. |
| **Pure Python JSON/mesh decode inside one process** | **Keep sequential** after PERF-03/04 | GIL-bound; pickling records to a process pool costs more than decode. | Explicit context objects, no module globals. | Sequential wins. |
| **Concurrent full `run_pipeline` batch configs** | **Process pool or subprocess-per-run** with `max_workers=1..3` | Process isolation avoids module-global and GIL contention. | Enforce distinct resolved `run_dir` and `cache_dir` per job up front (reject duplicate `run_name` collisions). | Do not run multiple `run_pipeline` calls in threads of one process until all module globals are eliminated. |
| **`add` / `shared-*` on same target project** | **Parallel precompute outside lock; single serial commit under exclusive lock** | External CPU-heavy candidate generation overlaps safely; target project commits never race. | Lock file outside drift-tracked tree (see 7.2). Inside lock: re-check `Temp/UnityLockfile`, re-check drift/pre-state, write staged files, validate, rollback on failure, release in `finally`. | Never mutate a shared project from two processes concurrently without locks. |

### 7.2 Lock placement and atomic transaction design

- **Avoid drift from lock files:** `_project_files` ignores only top-level `UNITY_IGNORED_DIRS` and `Pipeline/` (`shared_project.py:327-333`). An untracked lock file at project root is flagged as forbidden drift. Place locks in `<workspace>/locks/<sha256(resolved_target_path)>.lock` **outside** the target project (works for shared, export, and arbitrary user Unity projects).
- **Do not unlink lock files on release:** Unlinking an `flock`-ed file lets another process create a new inode and acquire its lock while a third process still holds the old inode. Keep lock files persistent and use `fcntl.flock(fd, LOCK_EX | LOCK_NB)` (non-blocking with clear "project busy" error, or bounded timeout).
- **Lock ordering:** Never hold target project lock while running 30s external Blender/AssetStudio jobs. Build candidate into staging on same filesystem as target → acquire target lock → re-check Unity lockfile and target drift/pre-state (abort with `TARGET_CHANGED_DURING_PRECOMPUTE` if changed) → write/atomic rename → validate → rollback on failure → release.
- **Same-filesystem staging:** For shared projects, `project/Pipeline/staging/<unique_id>/` is already ignored by `_project_files` and sits on the same filesystem. For export projects, place staging in a sibling outside `target` or under target root **outside** `Assets/CharacterExports/` (not inside `Assets/CharacterExports/`, whose subdirectories are all treated as costumes by `validate_exported_project`).

---

## 8. Benchmarking and Performance Measurement Strategy

### 8.1 Baseline identity and comparability

- Record `HEAD` commit **plus** SHA256 of `git diff --binary`, `git status --porcelain`, and per-file SHA256/size manifest of `tools/character_pipeline` (including untracked files).
- Record host hardware/OS, Python version, `PYTHONHASHSEED`, locale (`LC_ALL`), `TZ`, CPU governor/frequencies if accessible, `/proc/loadavg`, `df` free bytes on `/workspace` and `/tmp`, and SHA256/`--version` of AssetStudio, dotnet, and Blender executables.
- **Baseline labels:**
  - **B0-workspace-broken:** current default workspace mode — record only time-to-failure and failing checks for documentation; never compare a successful optimized wall time against this failing run as a speedup.
  - **B0-colocated:** current `run --output <isolated>` where `cache_dir == run_dir` — full 8-stage functional baseline.
  - **B1-fixed-workspace:** immediately after minimal P0-1/P0-2 correctness fixes, before performance changes — primary performance anchor for workspace runs.

### 8.2 Scenarios and variants

Run on disposable reflink/copies of projects and fresh benchmark workspaces on btrfs with ≥20 GiB free (or clean up between scenarios safely). Never benchmark on real `projects/shared_unity_project`.

Workload profiles to include explicitly:
- **BASE_DISABLED on standard source** (matches the 79 cached profiles observed: HQ active, ~5–7 materials, 116–126 clip occurrences, ~8.8k–12.5k vertices).
- **STANDARD Base+HQ** (both variants enabled).
- **HQ_ONLY** (9 imported bundles, clips-only base head, inferred cheek overrides approved in test fixture).

| Scenario | Workload | Metrics of interest | Scaling axes |
|---|---|---|---|
| S1 CLI/plan | Cold subprocess `plan` and warm `load_config` | Startup latency, config/registry CPU | Cold `.pyc` vs warm; small/large plans |
| S2 `init-config` | Fresh derivation + independent verify into empty work dir | Stage wall times, AssetStudio count, JSON bytes, peak RSS | BASE_DISABLED, Base+HQ, HQ_ONLY |
| S3 `add --export-to` | Fresh config (cold) and approved config reuse with work-cache hit | End-to-end wall time, duplicate pass count, preflight/validation CPU | Overwrite idempotence; cached vs uncached work |
| S4 `add --project` / `shared-sync` | Add N costumes to disposable shared project | Per-add time, validation time, cumulative time, peak RSS | N = 1, 4, 8, 16, 32 |
| S5 Standalone full `run` | All 8 stages (colocated and workspace) | Per-stage times, DAG critical path, throughput | Profiles above; `--from/--to`; `--resume` after injected failure |
| S6 `batch` | 2, 4, 8 distinct configs | Costumes/hour, speedup vs jobs, total RSS/CPU | `--jobs` = 1, 2, 4 |
| S7 Validation & drift | `validate`, `shared-validate` (full vs costume filter), `shared-upgrade --plan/--apply` | Wall time, files opened, bytes hashed | Clean vs 1 modified non-target file vs untracked file |
| S8 Sustained & fault | 20–50 sequential/mixed operations with periodic cache invalidation, timeouts, kill/failure injection | RSS/FD drift, `/tmp` files, physical disk growth, rollback equality, orphan process count | Workers 1 vs 2; failures at each stage/commit step |

For every applicable scenario compare four builds/configurations:
1. **Baseline** (B1-fixed for workspace default runs).
2. **Optimised (sequential)** — algorithmic/indexing/session/cache improvements, concurrency forced to 1 worker.
3. **Concurrent** — baseline algorithms plus DAG/process concurrency and locks.
4. **Combined** — all changes together.

### 8.3 Metrics, environment control, and statistics

- **Metrics:**
  - Wall time per command and per stage (`time.perf_counter_ns` written to `logs/bench/` or external JSON only).
  - External subprocess count, per-subprocess wall time and queue-wait time (distinguish busy compute from scheduler wait).
  - Orchestrator CPU user/sys (`os.times()`), child CPU (`resource.getrusage(resource.RUSAGE_CHILDREN)` deltas; note `ru_maxrss` there is max child, not sum).
  - Process-tree peak RSS sampled via `/proc/<pid>/status` every 50–100 ms by a small stdlib sampler; peak Python heap via `tracemalloc` in separate non-timing runs; FD count from `/proc/self/fd`.
  - Logical and physical I/O from `/proc/self/io` (`rchar`/`wchar`, `read_bytes`/`write_bytes`); JSON files parsed (counter in benchmark wrapper); stage output bytes and file counts.
  - Minimum free disk (`shutil.disk_usage`) and minimum `MemAvailable` (`/proc/meminfo`) during runs; safety abort if free disk < 2 GiB or MemAvailable < 2 GiB (no-swap host).
  - For shared projects with reflinks, measure both apparent sizes and unique physical extents (`compsize` or `btrfs filesystem du` if installed).
- **Cache conditions:** Report separately:
  1. Cold application cache (empty stage/work cache) with warm OS page cache (pre-read input bundles once outside timed region — reproducible and does not require root/drop_caches).
  2. Warm application cache (work-cache hit / all-PASSED resume).
- **Warm-up and repetition:**
  - Warm Python bytecode caches before timed runs (normal `.pyc` generation in benchmark copy); use 2 untimed warm-up runs on a throwaway workspace for AssetStudio/.NET/Blender caches.
  - Macro runs ≥10s: `n >= 7` timed repetitions (increase to 10 if CV > 5%), interleaved A/B/B/A or Latin-square order between variants to cancel thermal drift and filesystem aging.
  - Sub-second microbenchmarks: ≥30 batches of ≥0.5s each, randomised order, fixed input seeds.
  - Test determinism under multiple `PYTHONHASHSEED` values (`0, 1, 42, 12345`), not only fixed seed 0.
- **Statistics:** Report raw per-run samples plus median, IQR (P25/P75), min/max (for n=7; add P90 only at n≥20 or label n=7 quantile method). Compute paired median ratio and 95% bootstrap CI (fixed-seed resampler, 10,000 draws). Treat improvements <3% or within noise as unproven.
- **Concurrency reporting:** For worker counts `w ∈ {1, 2, 4}` (plus `w=3` for mixed AssetStudio loads), report speedup `S(w)=T(1)/T(w)` and efficiency `E(w)=S(w)/w` alongside peak RSS and disk I/O. Retain concurrency as default only if it gives clear benefit (>15% for target batch workflows) with bounded memory and identical outputs.

### 8.4 Correctness gates on every benchmark run

- Expected exit codes and `overall_status`/`requested_status`/check statuses match expected.
- Non-log, non-volatile generated files match SHA256 byte-for-byte (`.mat`, `.meta`, `MaterialSlotMapping.json`, `facial_pose_data.json`, `.anim`, C#, scenes, prefabs, shaders).
- Volatile `.blend`/`.fbx` follow existing policy (`README.md:225-227`): compare mesh vertex/triangle/skinning counts, bone counts/parents, material slot lists, roundtrip statuses, action counts, `pose_signature_sha256`, and displacement metrics — not volatile binary hashes.
- Manifest self-hash exclusion and deterministic manifest behavior verified on `--resume`.
- Fault-injection rollback tests verify byte-identical restoration of pre-operation target files and no leftover `.tmp`/staging directories.
- Record test **skip counts** and fail CI gate if required integration tests skipped due missing fixtures. Commit fixtures or version their archive so a fresh checkout does not silently skip integration suites.

---

## 9. Risk and Compatibility Assessment

| Risk | Likelihood / impact | Mitigation |
|---|---|---|
| Damaging uncommitted user work / untracked fixtures | High / Critical | Never run `git clean`, `git reset --hard`, or bulk moves. Snapshot file manifest before work; implement in isolated branches/worktrees only after confirmation. |
| Default `add` targets wrong project (`workspace/projects` vs root `projects`) | Medium / High | Resolve P0-2 explicitly with user; print resolved project/work/run paths in preflight; keep explicit `--project`/`--workspace` paths working unchanged. |
| ENOSPC or OOM during backup/rollback | Medium / High (disk 95% full, `/tmp` 2 GiB tmpfs, 0 swap) | Same-filesystem staging/backups (P1-1); free-space preflight check (`shutil.disk_usage`) before starting and before rollback; bounded worker counts; stream candidate bytes rather than holding all in RAM. |
| Non-deterministic output bytes after refactor | Medium–High / Medium | Keep all timing/RSS/telemetry in `logs/`; sort manifest lists/dict keys; golden byte tests for all non-volatile formats; test multiple `PYTHONHASHSEED` values. |
| Cache poisoning or false cache hits from new keys | Medium / High | Version cache key schema; include AssetStudio/Blender/inspector identity; verify `PASSED` statuses and expected artifact hashes/existence on hit; invalidation matrix tests. |
| Weakening `verify_draft_independent` | Medium / High | Verifier continues reading raw JSON/bundles directly, not derived config objects; mutation tests corrupting raw facts must still fail. |
| Weakening shared-project drift guarantees | Medium / High | Keep full global hash drift check on every operation; negative tests modify non-target costume files; keep full semantic validation on upgrades and optional `--full` audits. |
| Python thread races | High if unaddressed / High | Remove `G.DUMP_ROOT`/`G.UNWRAP_ROOT` globals before threads; unique temp names in `write_json`; process-level isolation for concurrent full `run_pipeline`. |
| Orphan Blender/AssetStudio processes after timeout | Medium / Medium–High | `start_new_session=True` (POSIX) + process-group termination on timeout, always reap with `wait()`, test with child-spawning dummy script. |
| Cross-platform breakage | Medium / Medium | Primary supported platform is Linux (`LD_PRELOAD`, `fcntl`, `/proc`, reflinks). Wrap POSIX-specific calls; keep `util.ROOT` derivation for checkout and use `importlib.resources` for packaged resources; avoid `/proc`-only features in production logic (benchmark-only sampler is fine). |
| Public CLI/module compatibility | Low–Medium / Medium | Keep existing CLI flags and `run_pipeline`, `load_config`, `init_config`, `derive_draft_from_dumps`, `verify_draft_independent`, `shared_*` function signatures and return keys; refactor behind private helpers/façades. |
| One-time cache invalidation after template/key changes | Expected / Low | Bump cache key schema explicitly and document that the first post-upgrade run is a cold-cache rebuild; never mix stale cache markers with new schema. |

---

## 10. Prioritised Recommendations

Effort/risk are relative planning estimates; measurability column states how the item is proven.

| ID | Priority — Recommendation | Impact | Effort | Risk | Dependencies | Measurability | Justification |
|---|---|---|---|---|---|---|---|
| P0-1 | **P0:** Fix workspace stage validation paths and `output_manifest` self-hash/materialization order; add real non-mocked workspace tests (C-01, C-02) | Restores default `run`/`validate`; deterministic manifests | Low | Low | None | New integration tests pass; manifest hash stable on resume | Default advertised execution path is broken. |
| P0-2 | **P0:** Record dirty-tree baseline manifest and obtain user decision on canonical workspace root (C-10) | Prevents wrong-project writes and non-reproducible baseline | Low | Low (no moves yet) | User decision | Recorded manifest hash; canonical path asserted in tests | Competing root vs `workspace/` state is an operational hazard. |
| P1-1 | **P1:** Move temp, selection, staging, and backup dirs off `/tmp` tmpfs onto target/cache filesystem (C-05, PERF-05) | Restores hardlinks, eliminates tmpfs RAM usage and full selection copies | Low | Low | P0-2 (for default workspace paths) | Hardlink inode equality; zero tmpfs growth during `add`/`run` | Cross-device hardlink fallback happens on every selection; blocks safe concurrency. |
| P1-2 | **P1:** Lean `candidate_assets` work profile omitting unused stage 06 and shader `jsonDump`s (PERF-01) | Removes ~6.72s observed median stage 06 plus 10 AssetStudio processes and ~57 MB JSON writes on cold candidate work | Low–Med | Med | P0-1, P1-1; keep `full` profile | Cold `_prepare_work` wall time, subprocess count, candidate hash parity | Directly targets primary `add` critical path with simple, well-bounded change. |
| P1-3 | **P1:** Share one source snapshot between `init_config` and work stages on fresh `add`; return clip names without JSON rescan (PERF-02) | Eliminates duplicate unwrap + 9–11 `jsonDump` pass per fresh `add` | Medium | Med | P1-1; unified layout/version | `jsonDump` process count cut ~50% on fresh add; wall time | Largest duplicated workflow pass. |
| P1-4 | **P1:** Explicit `SourceContext` + per-task `BundleIndex`, eliminating module globals and repeated `load_bundle` calls (PERF-03) | Removes ~11–12 repeated JSON parses; unblocks thread safety | Medium | Low–Med | None | Parse call counter, stage 05 wall time/RSS, parallel context test | Clear CPU win and prerequisite for DAG concurrency. |
| P1-5 | **P1:** Targeted seek/read mesh decode and streaming, indexed independent verifier (PERF-04) | Large verifier RSS reduction, less CPU and full-file reading | Medium | Medium | P1-4 helpers (verifier still reads raw files) | Peak RSS, verifier wall time, corruption mutation tests | Current verifier holds all bundle JSON in RAM and performs nested scans. |
| P1-6 | **P1:** Per-stage fingerprint/work-cache keys, tool binary hashing, and cache-hit artifact checks (C-04, PERF-05) | Eliminates false cache hits and over-broad rebuilds; cuts ~1s warm hash overhead | Medium | Medium | P1-1 | Warm fingerprint time; invalidation matrix tests | Correctness of caching and speed of every warm run depend on it. |
| P1-7 | **P1:** Cross-process project locks + optimistic precompute → locked drift check → atomic/transactional commit (C-09, Section 7.2) | Prevents concurrent corruption and enables safe overlapping precompute | Medium | Medium | P1-1 (same-fs staging) | Multi-process stress tests on same/different targets | Required before introducing concurrent automation on shared/export targets. |
| P1-8 | **P1:** Blender single-session import+combine (preserving intermediate artifacts/reports) and prototype script loop optimisations (PERF-06) | Cuts per-variant Blender startup/reload and Blender Python loop cost | Medium | Medium | Blender semantic parity tests | Stage 03/06 timings, process counts, semantic report equality | Targets confirmed stage 03 (~10.9s) and stage 06 (~6.7s) costs. |
| P1-9 | **P1:** Optional DAG stage scheduler for standalone `run` (PERF-08) | Overlaps independent stage subprocess chains | Medium–High | Medium | P1-4, P1-6, P0-1 | Workers 1/2/3 benchmark, resume/failure tests, output parity | High potential full-run speedup once globals and locks are fixed. |
| P2-1 | **P2:** Subprocess streaming log files, `finally` logging, process-group timeout kill, unique `write_json` temp names, tracebacks in `logs/` (PERF-10) | Prevents orphan processes, memory spikes, silent tracebacks and temp-write races | Low–Med | Low–Med | None | Timeout grandchild test; log-on-timeout test; atomic write race test | Foundational reliability before running concurrent subprocess pools. |
| P2-2 | **P2:** Material dump/PNG indexing, single-pass analysis and material sanitization, cached blocked/builtin maps (PERF §4.2) | Reduces Python directory scans and repeated parsing in stages 02/04 | Low–Med | Low | None | Stage 02/04 wall times, output hash parity | Straightforward, safe CPU cleanup. |
| P2-3 | **P2:** Precompiled boundary-exact forbidden-token matcher and single snapshot text pass (PERF-09) | Faster stage 08 and shared token checks | Low–Med | Medium (boundary parity) | Differential tests | Old-vs-new exhaustive equivalence tests; validation CPU time | Meaningful CPU gain on large token lists; keep off critical path until tested. |
| P2-4 | **P2:** `ProjectSnapshot` single-walk index, streaming candidate writes, and semantic-validation memoization (PERF-07) | Flattens shared-project O(N²) scaling and lowers candidate RAM | Medium–High | Med–High | P1-7 locks; policy OQ-5 | N=1..32 costume scaling curves; non-target drift mutation tests | High value at scale, but drift contract requires careful proof. |
| P2-5 | **P2:** Consolidate `.anim` writer (mode-preserving), C# controller templates, FBX/prefab YAML emitters, meta templates, and asset classifier (Section 6.2) | Eliminates divergent duplicate implementations | Medium | Low–Med | Golden byte tests | Byte-identical golden tests for both profiles | Reduces ongoing maintenance drift (e.g. 99.65% duplicate controllers). |
| P2-6 | **P2:** Split `config_generator.py` and `shared_project.py` behind public façades (Section 6.2) | Better modularity, testability, code ownership | Medium–High | Medium (diff churn) | Hot-path changes stabilised; separate pure-move commits | Existing imports/tests pass unchanged | Structural cleanup best done without mixing behavior edits. |
| P2-7 | **P2:** Replace literal string-patch HQ-only C# adjustments with template tokens/partials; standardize exceptions and exit codes (Section 6.2/6.3) | Less brittle template generation; matches documented exit codes | Medium | Low–Med | Golden rendered C# tests; exit-code tests | Byte parity of rendered C#; exit code matrix tests | Removes fragile multi-line anchors and inconsistent error codes. |
| P2-8 | **P2:** Early validation of `head_bundles` and external `source_root` policy (C-07) | Clear early errors instead of late crashes/self-invalidating drafts | Low | Low–Med (schema policy) | Decision on external roots | Negative config tests | Cheap robustness improvement. |
| P2-9 | **P2:** Fix packaging contract (`importlib.resources` + package data vs source-wrapper-only declaration) and corrupt-manifest strictness (C-12, C-14) | Reliable install story and explicit corrupt-manifest failures | Medium | Low–Med | Packaging decision | Temp venv wheel install test (if supported); corrupt manifest tests | Prevents broken installed CLI and silent registry omissions. |
| P2-10 | **P2:** Pre-compute actual candidate manifest in staging and run full preflight before target deletion (C-06); archive/replace stale scripts and update README (C-11); handle unreachable `shared_id` and legacy migration path explicitly (C-13) | Real preflight coverage on actual candidate; trustworthy docs/tools | Medium | Low–Med | P1-7 staging, P0-2 layout decision | Fault injection preflight collision tests; README smoke test | Fixes real edge-case safety gaps and broken documented commands. |
| P3-1 | **P3:** Remove dead locals/private helpers/`if False` branches; deprecate unused public helpers; fix `source_geom` hardcoded repo path (Section 6.1) | Readability and path portability | Low | Low | None | Static unused check and existing tests | Pure hygiene in isolated commits. |
| P3-2 | **P3:** Lazy CLI `init_config` import and per-stage lazy imports in `runner._stage_module` (`cli.py:8`, `runner.py:15-18`) | Small CLI startup improvement | Low | Low | None | Subprocess `plan`/`--help` startup time | Cheap, minor; measure before claiming. |
| P3-3 | **P3:** Add explicit `cache-info` and dry-run-first opt-in cache prune command (Section 8.1) | Operational control over multi-GB cache directories | Medium | Low (dry-run) / Medium (actual delete — explicit only) | Cache metadata from P1-6 | `du`/apparent size report tests; dry-run asserts zero deletions | Helps manage the large multi-GB work caches without hidden destructive behavior. |

---

## 11. Phased Implementation Roadmap (Adapted)

### Phase 1 — Baseline, Safety Gates, and Critical Correctness

1. **Freeze baseline metadata (no source moves):** Capture dirty-tree file hashes/diff and tool versions. Ask/obtain user decision on authoritative workspace root (P0-2) and confirm no background `character_pipeline` processes are running during measurements.
2. **Make tests observable and safe:** Run suites in an isolated environment (implementation phase only) and record pass/fail/skip counts. Fix test monkeypatching that writes into fixture work dirs (`test_m14`/`test_m15`) so tests never touch read-only reference fixtures. Ensure fixtures are versioned or generated so required integration tests do not silently skip.
3. **Write failing regression tests first:** P0-1 workspace split `run`/`validate` with real `validation.run` (no stage mocks), `run_manifest` self-exclusion and resume determinism (C-02), temp dir filesystem placement (C-05 unit test mocking `os.link`/`EXDEV` and asserting `dir=` on target fs).
4. **Apply minimal P0 fixes (separate commits):** `validation.run`/`validate_only` pass `ctx.stage_dir(...)` and read stage statuses from `ctx.stage_dir`; `tree_manifest` excludes `run_manifest.json` and temp files and runs after report materialization; fix `init_config` external-source error clarity if needed.
5. **Measure Baseline B0-colocated and B1-fixed-workspace** using Section 8 protocol (with full profiles, BASE_DISABLED and HQ_ONLY). Add stage timing logs exclusively under `logs/`.

**Exit gate:** Real default workspace `run` and `validate` pass on test profiles; manifests deterministic across `--resume` and `PYTHONHASHSEED`; zero unexplained test skips; baseline metrics archived outside deterministic reports.

### Phase 2 — Safe Clean-up and Low-Risk Sequential Improvements

1. **Isolated cosmetic cleanup (P3-1):** Remove dead private helpers/locals and `if False` branches. Leave report strings and public helper names intact.
2. **Filesystem-correct temp/staging (P1-1):** Pass explicit target/cache-filesystem directories to every `TemporaryDirectory`/`NamedTemporaryFile`/`mkdtemp` in production code. Verify hardlinks succeed on `/workspace`.
3. **Subprocess and atomic-write hygiene (P2-1):** Log in `finally`, `start_new_session` + process-group kill on timeout, unique `write_json` temp files, tracebacks to `logs/`.
4. **Low-risk Python indexing (P2-2, P2-3):** Material dump/PNG indices, single-pass stage 02 classification/dependency collection, one material sanitization pass, hoisted lookup dicts, precompiled forbidden-token matcher after exhaustive differential tests.
5. **Early schema validation and preflight accuracy (P2-8, P2-10 partial):** Validate `head_bundles` length, validate external `source_root` up front per chosen policy, and run preflight on the actual staged candidate manifest before target replacement.

**Exit gate:** Deterministic artifact hashes unchanged vs Phase 1 baseline; all mutation/negative tests pass; stage 04/08 micro timings non-regressing. Commit each independent item separately.

### Phase 3 — Confirmed Sequential Performance and Structural Optimisation

1. **Lean candidate work profile and unified source snapshot (P1-2, P1-3):** Version work-cache schema with `work_profile`. Skip stage 06 and shader dumps only in candidate work caches. Unify extraction/dump path contract so fresh `add` extracts/dumps once and derives config directly from that snapshot. Verify candidate byte-hash parity and benchmark cold `add`.
2. **Explicit source contexts and mesh/verifier optimisation (P1-4, P1-5):** Replace `G` globals internally with context objects and per-task `BundleIndex`; implement targeted seek/read and narrow blend-weight decode; rewrite verifier internals to stream/index raw files independently.
3. **Per-stage fingerprints and cache keys (P1-6):** Shared once-per-command source manifest, tool binary hashes, per-stage input keys, cache-hit artifact checks. Add cache invalidation matrix tests.
4. **Blender session and script improvements (P1-8):** Single-session import+combine preserving `import_<variant>.blend` and `import_<variant>.json` schema/hashes; bulk fcurve creation, fewer pose resets, preview material cache, faster snapshot hashing. Keep fresh-process roundtrip.
5. **Locks and shared-project snapshot (P1-7, P2-4 partial):** External workspace lock files and locked drift/pre-state re-check. Introduce `ProjectSnapshot` to remove duplicate walks/hashes while keeping full global drift checks; only enable semantic-validation caching after explicit policy approval (OQ-5) and non-target mutation tests.
6. **Isolated façade-preserving refactors (P2-5, P2-6, P2-7, P2-9, P3-2):** Pure mechanical module splits, `.anim`/controller/meta deduplication (byte-identical in both modes), template tokenization for HQ-only C#, exception/exit-code cleanup, and packaging decision in separate commits so review diffs stay auditable.

**Exit gate:** Each retained optimisation shows paired benchmark improvement outside noise with equal output parity and bounded peak RSS; cold candidate work and fresh `add` meet targets in Section 12 or are documented with measured actuals.

### Phase 4 — Concurrency Improvements (Bounded and Measured)

1. **Entry prerequisites verified:** No `G` globals in stages; unique temp filenames; subprocess process-group cleanup; project locks and same-fs staging proven in stress tests.
2. **Concurrent AssetStudio `jsonDump` pool:** `ThreadPoolExecutor` spawning subprocesses with isolated `cwd`, `outdir`, and btrfs `TMPDIR`. Sweep workers 1, 2, 3 on each profile; sort collected bundle records by stem for deterministic reports. Enable non-1 default only if benchmark proves clear benefit within RSS limits.
3. **DAG stage scheduler (P1-9):** Start behind `--scheduler=dag` (default `linear`) with explicit dependency graph and defined `--from/--to`/`--resume`/`BLOCKED` semantics. Benchmark workers 1, 2, 3 on Base+HQ and HQ-only; promote default only on evidence.
4. **Parallel standalone `batch --jobs N`:** Process-based workers on distinct `(run_dir, cache_dir)` paths with pre-flight duplicate run-dir rejection. Never share a process between concurrent `run_pipeline` calls with mutable module state.
5. **Shared/export concurrency policy:** Allow concurrent candidate precomputation into isolated staging directories only if memory/disk budgets pass; always serialize target commits under the target lock.

**Exit gate:** ≥30-run concurrency stress test with zero flaky failures, no orphan processes, no leaked lock/staging files, outputs identical to sequential runs, and measured throughput/latency gain exceeding sequential.

### Phase 5 — Final Benchmarking, Cache Lifecycle, and Documentation

1. Run full **Baseline vs Optimised Sequential vs Concurrent vs Combined** matrix across profiles, sizes (N=1,4,8,16,32), and worker counts with statistical CIs.
2. Run sustained (20–50 iteration) and fault-injection suites verifying RSS/FD stability, rollback byte equality, and physical disk extent usage.
3. Add non-destructive `cache-info` and opt-in `cache-prune --dry-run` (actual deletion only on explicit command, P3-3).
4. Update active `README.md` (correct workspace defaults, packaging model, cache profiles, worker flags, remove broken `m8_validate_delivery.py` instruction or point to replacement workspace-aware validator) and publish a new benchmark report with measured medians/CIs. Preserve historical milestone reports unchanged.
5. Coordinate external Unity validation with `tools/unity_avatar_setup`: Unity Editor compile/import/validator and visual checks remain `NOT_TESTED` until run on a Unity 2022.3.22f1 host.

---

## 12. Expected Benefits, Success Criteria, and Open Questions

### 12.1 Expected benefits and measurable success criteria (targets, not measured promises)

| Area | Target metric | Acceptance target (validate by benchmark) |
|---|---|---|
| Correctness | Default workspace `run` and `validate` | 100% pass on real stages for standard, BASE_DISABLED, HQ_ONLY; no mocks in regression test |
| Manifest integrity | `run_manifest.output_manifest` | Never contains `run_manifest.json`; byte-identical on no-op `--resume` |
| Temp/resource placement | Hardlinks and tmpfs usage | Hardlink inode match on btrfs selection; zero pipeline temp/backup files written to `/tmp` |
| Warm fingerprint | Time of unchanged-tool fingerprint | Median <0.1s (from ~1.06s exploratory measurement) via cached tool hashes and no secondary Blender hash |
| Fresh `add` source work | AssetStudio `jsonDump` count for imported bundles | ~50% reduction vs baseline fresh `add` (one pass instead of two) |
| Fresh `add` wall time | Cold end-to-end `add` | Target ≥30% median reduction vs B1 baseline |
| Cold candidate work (`_prepare_work`) | Stage wall time | Target ≥40% median reduction on HQ-only profile vs B1 baseline (stage 06 skip alone removes an observed ~6.72s of 36.35s median 02–06 sum) |
| Stage 05 bundle JSON loads | JSON parse / `load_bundle` calls | ≤3 per costume (from ~11–12), stage 05 wall time reduced, byte-identical animation outputs |
| Verifier peak RSS | Isolated verifier process peak RSS | Target ≥40% reduction with all corruption mutation tests passing |
| Blender stages | Stage 03 and stage 06 median wall time | Targets ≥15% (stage 03) and ≥25% (stage 06) reduction |
| Shared-project scaling | Sync time at N=4 → 32 installed costumes | Flatter-than-linear semantic overhead with full global drift preserved; non-target mutation caught 100% |
| Concurrency | `S(w)`/`E(w)` and resource ceilings | Default non-1 workers only where speedup/throughput gain >15% vs best sequential, peak RSS <80% of RAM, and outputs identical |
| Test trustworthiness | CI test skip accounting | Zero unapproved skipped integration tests; fixtures available and verified by hash |

### 12.2 Open questions requiring maintainer input or further investigation

1. **Canonical workspace root:** Should default workspace remain `<repo>/workspace` (and root `projects/`/`configs/` are legacy external state), or should defaults move back to `<repo>`? Why is `workspace/projects` currently only holding `round2_shared_project` while root `projects/` holds `shared_unity_project` and `export_project`? What is the origin/owner of `round2_shared_project`?
2. **External source directories:** Should `init-config`/`add` support costume folders outside repository `ROOT`? If yes, what portable string should `source.source_root` store (e.g. explicit `external_source_roots` allowed root list vs relaxing `config.py:577` to permit absolute paths)? If no, reject early in `init_config` with a clear message before derivation.
3. **Work-cache debug artifacts:** Do operators inspect `06_blender` previews or `analysis.json` inside `add` cache directories? If yes, expose `--full-work-cache` rather than silently omitting them in lean mode.
4. **`import_<variant>.blend` and `blend_saved` fields:** Are they consumed by external tooling? PERF-06 preserves them, but knowing this informs whether future cleanup can drop them.
5. **Shared validation policy on single-costume sync:** README (`README.md:86, 187`) mandates full validation for shared shader upgrades and `shared-upgrade`. Must `shared-sync` also run full per-material semantic validation on all unchanged costumes even after full global hash drift passes, or is semantic memoization on `shared-sync` acceptable (keeping full `shared-validate`)?
6. **Independent verification strictness:** Confirm requirement that `verify_draft_independent` must re-read raw JSON from disk rather than verifying from the derive pass's parsed `bundles` dict. Plan above assumes disk re-read is mandatory (recommended) while removing duplicate in-memory dict retention and redundant reloads within the verifier itself.
7. **External usage of legacy Blender integration modules and non-underscore helpers:** Are `integration_validator.py`, `material_reconstruction.py`, `rendering.py` or unused public helpers imported by scripts outside this repository?
8. **Packaging support:** Is `pip install` into a venv an intended supported workflow (requiring packaged defaults/templates), or is running from a source checkout via wrapper/`PYTHONPATH` the supported contract?
9. **Test fixture distribution:** Should the ~396 MB `tests/fixtures/` be committed, reduced to smaller synthetic bundles, or fetched/generated by a documented script so CI does not silently skip integration tests?
10. **Physical disk space vs reflink accounting:** What are the real unique extents used by `workspace/cache` and root `cache/` (`compsize`/`btrfs filesystem du`)? Needed to set safe cache size quotas without deleting shared extents unnecessarily.
11. **AssetStudio CLI multi-bundle capability and `--load-all` RSS:** What do documented `AssetStudioModCLI --help` options allow for multi-file/directory input, and what is per-process peak RSS? Test in an isolated scratch dir before considering batching 21 `jsonDump` invocations into fewer processes.
12. **Scope approval for `tools/unity_bundle_inspector` changes:** Stage 01 runs inspector `inspect` and `extract` as separate CLI processes, and `core.py` shows `extract_file` calls `_analyze_file` again (`478-484`), repeating hashing/decoding. Optimising inspector CLI/API to combine inspect+extract in one pass touches a third directory outside the two target paths — requires explicit scope approval.

---

# Character Pipeline — Windows UX & Compatibility Plan (Development Agent Brief)

**Repo:** `C:\Users\%USER%\Desktop\New folder\characterpipeline` (commit `9ecc8c5`)  
**Companion evidence:** `C:\Users\%USER%\Desktop\New folder\REPORT.md`  
**Target host tested:** Windows 10 Enterprise LTSC 19044, 2 cores, 8 GB RAM, Python 3.15.3, .NET runtime 10.0.16 (`C:\Program Files\dotnet`), no `python`/`python3`/`dotnet` on `PATH`.  
**Goal:** Make `character_pipeline` installable, runnable, and testable on Windows with the same safety/determinism guarantees as Linux, without breaking Linux/macOS or adding third-party Python runtime dependencies (stdlib only).

---

## 0. Evidence summary (why each item is needed)

| Problem | Evidence from report |
|---|---|
| `locking.py` imports `fcntl` unconditionally | Every `add`/`shared-*` command and `scripts/validate_workspace.py` crashes with `ModuleNotFoundError: ... fcntl` on Windows; 18 test modules fail at import |
| `CharacterPrototypeController.cs` absent from packaged templates | `shared-init` creates 42 payload files, then `shared-validate` fails 1/9 checks: `missing shared CharacterPrototypeController.cs`; packaging tests fail |
| Source-checkout `templates/` link and `tests/fixtures/`, `research/`, `configs/` absent from git | 55 of 75 failing test blocks after shims need missing fixtures/research; tests hardcode `ROOT/tools/character_pipeline/...` |
| Linux-only defaults | Packaged defaults: `python3`, `/usr/lib/dotnet`, `/usr/lib/x86_64-linux-gnu/libz.so.1`, `/opt/blender/5.3.1/blender`; AssetStudio fails with exit `2147516547` (`0x80008083`, ".NET location: Not found") if `dotnet_root` is wrong |
| AssetStudioModCLI v0.20.0 portable needs .NET 10 installed | `AssetStudioModCLI_net10_portable.zip` has no bundled runtime; requires `Microsoft.NETCore.App 10.x` |
| Windows timeout kill does not kill descendants | `util._kill_process_group` only uses `os.killpg` on POSIX; Windows test leaves grandchild alive and two locked `TemporaryFile` spool files in log dir |
| Concurrent `write_json` fails on Windows | `os.replace` under concurrent writers raises `PermissionError: Access is denied` (5 errors in one test) |
| Bash wrapper unusable on Windows | `character_pipeline` starts with `set -euo pipefail`; tests spawning it get `WinError 193 %1 is not a valid Win32 application` |
| UTF-8 BOM rejected | PowerShell 5 `Set-Content -Encoding UTF8` produced BOM; loader raised `Unexpected UTF-8 BOM` |
| No clean error for import failures | CLI imports `m15_add`/`shared_project` outside `try` blocks, producing raw tracebacks instead of the documented JSON/exit-code behavior |
| No real inputs in repo | No costume `.unity3d` bundles and no `configs/*.json`; only stages 01–02 were exercised with a toy config |

Verified working on Windows already (do not regress): CLI `--help`/`--version`/`cache-info`/`cache-prune`/`discover`; bundled inspector; AssetStudioModCLI v0.20.0 (`info`, `jsonDump`, `splitObjects`) with `dotnet_root=C:/Program Files/dotnet`; Blender 5.3.1 importing AssetStudio FBX; `pip install` console script `character_pipeline.exe`; stages 01–02 PASS on toy config.

---

## 1. Workstreams and priority

### P0-1 — Cross-platform project lock (`locking.py`)

**Files:** `src/character_pipeline/locking.py`, `tests/test_locking.py` (and any Windows-specific test module).

**Current:** `import fcntl` at module top; `fcntl.flock(fd, LOCK_EX|LOCK_NB)` / `LOCK_UN`.

**Requirements:**
- Keep existing POSIX behavior byte-for-byte (lock path derivation, persistent lock file, `flock` non-blocking loop, metadata JSON written with pid/host/operation/target/acquired_at, `timeout` retry loop, `ProjectLockError` on busy with holder details, release in `finally`, never unlink lock file).
- Add a small platform abstraction, e.g. `_try_acquire(fd)`, `_release(fd)`, selected at import time:
  - POSIX: existing `fcntl.flock`.
  - Windows: `msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)` after seeking to 0 and ensuring the file has at least 1 byte; map lock-violation `OSError` (winerror 33/36 / EACCES) to the busy path; release with `msvcrt.LK_UNLCK` at offset 0. Do not import `fcntl` on Windows.
  - Optional fallback: if neither available, fail with a clear `ProjectLockError`/runtime message, not a raw traceback.
- Keep `os.open(..., O_RDWR|O_CREAT, 0o644)` compatible on Windows.
- `target_state_digest` unchanged.

**Acceptance tests:**
- On Windows: `shared-init --workspace <ws>` succeeds end-to-end (expected: status PASSED, 42+ payload files once P0-2 fixed).
- Two concurrent `project_lock` acquisitions on same target: second raises `ProjectLockError` (`project busy: ... pid=...`), first release allows re-acquire; lock file persists.
- `python -B -m character_pipeline shared-plan --config ...` no longer crashes with `fcntl` import error.
- Existing POSIX tests remain unchanged/passing.

---

### P0-2 — Restore missing packaged runtime files

**Files:** `src/character_pipeline/resources/templates/shared/runtime/`, `src/character_pipeline/resources/templates/cs/controller.cs.tmpl`, `pyproject.toml`, packaging tests `tests/test_p2_9_packaging_strictness.py`, `tests/test_p2_5_emit_consolidation.py`.

**Requirements:**
- Ensure `resources/templates/shared/runtime/CharacterPrototypeController.cs` exists with the same content as `resources/templates/cs/controller.cs.tmpl` (PLAN.md says it was a symlink; git clone on Windows has no symlink). Prefer a **real committed file** or generate/copy it deterministically at build time; do not rely on symlinks in git for runtime correctness. If keeping `controller.cs.tmpl` as canonical, add a check/test that both stay byte-identical (or generate the `.cs` from `.tmpl` during `shared_template_payload`/build).
- Decide what to do with the legacy `tools/character_pipeline/templates/` convenience path expected by tests/README. Either:
  - update tests/code to use `templates_root()`/`importlib.resources` exclusively (preferred), or
  - ship a real `templates` copy (not a symlink) in the repo/source checkout.
- Confirm wheel contents contain `character_pipeline/resources/templates/shared/runtime/CharacterPrototypeController.cs` and all other runtime templates.
- Run `shared-init` then `shared-validate`: all 9 checks must PASS; `scripts/validate_workspace.py --workspace <ws>` exits 0 for an otherwise empty initialized workspace.

**Acceptance tests:**
- `shared-init` + `shared-validate` PASS (all 9 checks).
- `test_controller_single_source_matches_both_modes_golden_hashes`, `test_defaults_and_runtime_templates_are_loaded_from_package_resources`, wheel-contents test updated/passing.
- No regression in generated GUIDs/hashes (golden C# hashes).

---

### P1-1 — Windows defaults and tool resolution

**Files:** `src/character_pipeline/resources/defaults.json`, `src/character_pipeline/config.py`, `src/character_pipeline/fingerprint.py`, `docs/configuration.md`, `README.md`, optional `examples/windows/`.

**Requirements:**
- Make platform-specific defaults explicit. Two acceptable designs (pick one, document it):
  1. **Platform-aware defaults loader:** on `os.name == 'nt'`, resolve `tools.python` (`python`), `tools.dotnet_root` to `%ProgramFiles%\dotnet`, `tools.assetstudio_executable` to `<root>\tools\AssetStudioModCli\AssetStudioModCLI.exe`, Blender to a discovered path / documented placeholder; skip `fbx_zlib_preload` (POSIX-only; pipeline sets `LD_PRELOAD` only when non-empty on POSIX).
  2. **Keep one neutral defaults file + ship `defaults.windows.example.json`** and improve docs with copy-paste instructions; keep runtime merge logic unchanged.
- Improve `--defaults` error UX: report existing valid keys/paths; resolve relative paths against override file directory (already documented; verify on Windows with forward/back slashes).
- Add `fbx_zlib_preload` handling: only pass `LD_PRELOAD` on POSIX; on Windows omit it or ignore blank values.
- Consider resolving `AssetStudioModCLI` / `blender` with `.exe` suffix when configured without extension on Windows (optional, document behavior).
- Add UTF-8 BOM tolerance (`utf-8-sig`) when reading defaults/config JSON files so PowerShell-created JSON works. Add negative test for invalid JSON still failing clearly.
- Add friendly preflight errors when `assetstudio_executable`, `dotnet_root` (`dotnet.exe`), or Blender executable is missing: show the resolved path and a hint about Windows override JSON / .NET 10 requirement.

**Acceptance tests:**
- Windows: with documented `--defaults examples/windows/defaults.json`, AssetStudio jsonDump + splitObjects + Blender `--version` resolve without editing installed files.
- Unit tests: override precedence still CLI `--defaults` > `CHARACTER_PIPELINE_DEFAULTS` > user config; relative paths resolve from override dir; BOM file accepted; missing tool paths produce actionable errors.
- Linux defaults unchanged.

---

### P1-2 — Windows-friendly config discovery, layout, and bootstrap UX

**Files:** `README.md`, `docs/configuration.md`, `docs/workspace-and-commands.md`, `docs/development.md`, `src/character_pipeline/cli.py`, new `scripts/doctor.py` or CLI `doctor` subcommand, optional `scripts/setup_windows.ps1` / `scripts/character_pipeline.cmd`.

**Requirements:**
- Document a Windows Quickstart with PowerShell:
  - Python 3.11+ 64-bit; `py -3 -m venv .venv`; `.venv\Scripts\Activate.ps1`; `pip install .`; use `character_pipeline.exe` (not `./character_pipeline`, which is bash).
  - Tool layout (`tools\AssetStudioModCli\AssetStudioModCLI.exe`, `tools\blender-5.3.1-windows-x64\blender.exe`, `models\<Character>\<Costume>\*.unity3d`, `shaders\*.unity3d`).
  - .NET 10 runtime requirement (`dotnet --list-runtimes` must show `Microsoft.NETCore.App 10.x`); download link; note portable zip ≠ self-contained.
  - Where to put user defaults on Windows: support/document `%APPDATA%\character_pipeline\defaults.json` or `CHARACTER_PIPELINE_DEFAULTS` (currently default lookup uses `${XDG_CONFIG_HOME:-~/.config}` which is unfamiliar on Windows). Keep existing precedence.
  - Warn about PowerShell 5 UTF-8 BOM (or accept BOM per P1-1) and provide example written via `[IO.File]::WriteAllText(..., UTF8Encoding($false))` or `Set-Content -Encoding utf8NoBOM` in PowerShell 7.
- Add a read-only **`doctor`** command (or script) that checks:
  - Python version, platform;
  - source root & shared shader root exist and contain `.unity3d` files;
  - AssetStudio exe exists & `-h`? (or report resolved path + sha/identity), dotnet root has `dotnet.exe`/`dotnet` and runtime version >= 10, Blender exe exists & version;
  - templates resources present (`CharacterPrototypeController.cs`, registry), config schema validity if `--config` given;
  - output human-readable table + optional `--json`.
- Improve top-level error handling: missing config/tool/source must never emit a raw traceback; unsupported platform/import errors become clean errors with exit codes matching docs (2 for usage/config).
- Provide optional `scripts\setup_windows.ps1` (download AssetStudioModCLI v0.20.0 portable, verify SHA-256, optional Blender link, create venv, install package) or at least copy-paste commands. Keep network optional and non-destructive; never write inside user's existing tools without `-Force`.

---

### P1-3 — Windows subprocess hygiene & file semantics

**Files:** `src/character_pipeline/util.py`, `src/character_pipeline/fingerprint.py`, tests `test_p2_1_hygiene.py`.

**Requirements:**
- Timeout kill must terminate the entire process tree on Windows:
  - Option A: create process with Windows Job Object (`CREATE_SUSPENDED` + `AssignProcessToJobObject` + `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) — requires ctypes/pywin32? stdlib `ctypes` only.
  - Option B: simpler: on timeout run `taskkill /PID <pid> /T /F` (via `subprocess.run` with short timeout, no window), then `proc.kill()`/`wait()`, ensure spool files are closed and removed (may need brief retry until handles released).
  - Ensure `run_command` always closes/removes spool temps in `finally` even on timeout; on Windows deletion may fail while grandchildren hold handles — with proper job/taskkill this is fixed.
- `write_bytes_atomic`: add bounded retry with short backoff for `PermissionError` / `OSError` winerror 5/32 on `os.replace` (Windows sharing violations), while keeping unique temp names, same-dir rename, cleanup on failure, and no change to POSIX behavior.
- Strip ANSI escape sequences from AssetStudio output before warning extraction/log summaries (or set env `NO_COLOR=1`/`TERM=dumb` for AssetStudio if it honors it; strip regex `\x1b\[[0-9;]*[A-Za-z]`). Cap/collapse `\r` progress output so one `[Error]` line does not carry the entire progress stream.
- Keep `subprocess.Popen(start_new_session=(os.name=='posix'))`; for POSIX unchanged.
- Ensure `run_command` returns bounded tails and full log on spawn error/timeout as currently documented.

**Acceptance tests:**
- Windows timeout test: child + grandchild both gone within deadline; only expected log file remains in log directory; `TIMED_OUT: true`, `EXIT_CODE: TIMEOUT` in log.
- Concurrent `write_json` test passes on Windows or is explicitly skipped with documented reason if Windows sharing semantics are accepted (prefer retry fix so it passes).
- `test_png_and_file_hash` test fix (close/delete handle properly) so it passes on Windows.
- Warn-line test updated to be cross-platform (`os.getsid` guarded on Windows or test adapted) and passes.

---

### P2-1 — Test suite portability and CI

**Files:** `tests/**`, `.github/workflows/ci.yml` (new), optional `tests/README.md`.

**Requirements:**
- Replace hardcoded `ROOT = Path(__file__).resolve().parents[3]` + `ROOT / 'tools/character_pipeline/...'` with package-relative resolution (`util.pipeline_source_dir()`, `templates_root()`, `Path(__file__).resolve().parents[1]` for tests dir). Tests must work both when repo is standalone and when nested at `<repo>/tools/character_pipeline`.
- Replace `dir='/tmp/opencode'` with `tempfile.gettempdir()` / `TEMP`-aware helper. If a test needs a deterministic base, create per-test subdir under system temp.
- Replace POSIX-only assumptions:
  - wrapper execution tests: use `sys.executable -m character_pipeline` or `character_pipeline` console script built for platform; if testing bash wrapper, skip on Windows;
  - fake executables on PATH: create `.exe`? For `shutil.which` test on Windows use `fake-assetstudio.cmd`/`PATHEXT` or mock; document;
  - tests invoking `os.getsid`, `kill -9`, shell scripts: guard with `@unittest.skipIf(os.name == 'nt', ...)` or implement Windows variant;
  - path assertions: use `Path(...)`/`os.path.normpath` instead of comparing raw `\` vs `/` strings; snapshot JSON assertions should parse JSON and compare path values rather than substring match on escaped backslashes.
- Fixture/data policy:
  - Either commit minimal fixtures needed for CI (small configs/fixtures/research JSON; no large binaries), or mark fixture-dependent suites with `@unittest.skipUnless(FIXTURES.is_dir(), ...)` consistently so missing data skips cleanly instead of failing/errors. Do not hide failures inside skipped suites silently — print skip summary.
  - `tests/fixtures` currently absent from repo; add a `tests/fixtures/README.md` explaining how to populate, and ensure unit tests that don't need real game data run green from a fresh clone.
- Add GitHub Actions matrix: `ubuntu-latest` (Python 3.11/3.12) + `windows-latest` (Python 3.12/3.15 or available stable), run `unittest discover` with fixture-independent tests; ensure at least hermetic tests pass on Windows.
- Add Windows-specific tests for lock backend, defaults override, BOM/JSON parsing, doctor output, ANSI stripping.

---

### P2-2 — docs/scripts cleanup

- Fix README layout to match actual repo snapshot (standalone checkout vs `<repo>/tools/character_pipeline`); document `pip install .` and console script on Windows.
- Update docs that mention non-existent files (`configs/...`, `templates/` symlinks) or provide those files.
- Ensure `scripts/validate_workspace.py` works on Windows after P0-1 (already imports `shared_project`); add smoke test that runs it with `sys.executable`.

---

## 2. Ready-to-use Windows configs and commands

### 2.1 Recommended directory layout (example)

```text
<repo>\
  characterpipeline\                 # or clone as <repo>\tools\character_pipeline
  tools\
    AssetStudioModCli\
      AssetStudioModCLI.exe
      ... (all files from AssetStudioModCLI_net10_portable.zip)
    blender-5.3.1-windows-x64\
      blender.exe
  models\
    <Character>\
      <Costume>\
        3d_chara_body_<costume>.unity3d
        3d_chara_head_<char>_<costume>.unity3d
        ... (exact 11-bundle standard or 9-bundle HQ-only template)
  shaders\
    *.unity3d                          # 10 shared shader bundles
  examples\windows\
    defaults.windows.json
  workspace\                           # generated, git-ignored
```

### 2.2 Example user defaults override (`examples/windows/defaults.windows.json`)

```json
{
  "source": {
    "shared_shader_root": "C:/Users/<you>/work/<repo>/shaders"
  },
  "tools": {
    "python": "python",
    "assetstudio_executable": "C:/Users/<you>/work/<repo>/tools/AssetStudioModCli/AssetStudioModCLI.exe",
    "dotnet_root": "C:/Program Files/dotnet"
  },
  "blender": {
    "primary_executable": "C:/Users/<you>/work/<repo>/tools/blender-5.3.1-windows-x64/blender.exe",
    "secondary_executable": "C:/Users/<you>/work/<repo>/tools/blender-5.3.1-windows-x64/blender.exe"
  }
}
```

Notes for the implementation/docs:
- Use forward slashes or escaped backslashes in JSON; write file as **UTF-8 without BOM**.
- Add a repo with relative paths if the override file is stored at known place? Remember relative paths inside override resolve against the override file's directory, so relative paths must account for that:
  ```json
  {
    "tools": {
      "assetstudio_executable": "../../tools/AssetStudioModCli/AssetStudioModCLI.exe",
      "dotnet_root": "C:/Program Files/dotnet"
    },
    "blender": { "primary_executable": "../../tools/blender-5.3.1-windows-x64/blender.exe" },
    "source": { "shared_shader_root": "../../shaders" }
  }
  ```
  (Only if the file lives under `<repo>/examples/windows/`; otherwise use absolute paths as above.)
- `dotnet_root` is the directory containing `dotnet.exe` (e.g. `C:/Program Files/dotnet`), **not** the AssetStudioModCli folder. Verify with `"C:/Program Files/dotnet/dotnet.exe" --list-runtimes` → must list `Microsoft.NETCore.App 10.x`.
- `fbx_zlib_preload` is Linux-only; on Windows leave default/unset (recommended code: omit `LD_PRELOAD` on `os.name == 'nt'`).
- Default override lookup to add: `%APPDATA%\character_pipeline\defaults.json` (fallback when `CHARACTER_PIPELINE_DEFAULTS` and `--defaults` not set) — document exact precedence.

PowerShell installation of defaults (UTF-8 no BOM):

```powershell
$dir = Join-Path $env:APPDATA 'character_pipeline'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$json = Get-Content .\examples\windows\defaults.windows.json -Raw
[System.IO.File]::WriteAllText((Join-Path $dir 'defaults.json'), $json, (New-Object System.Text.UTF8Encoding($false)))
```

### 2.3 PowerShell quickstart from a clean Windows machine

```powershell
# 1) Prerequisites: Python 3.11+ 64-bit, .NET 10 runtime, git
python --version
& 'C:\Program Files\dotnet\dotnet.exe' --list-runtimes | Select-String 'Microsoft.NETCore.App 10\.'
git clone <url> C:\work\characterpipeline
Set-Location C:\work\characterpipeline
# 2) Install CLI (provides character_pipeline.exe; the ./character_pipeline bash wrapper is not used on Windows)
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install .
# 3) Put AssetStudioModCLI v0.20.0 portable into tools\AssetStudioModCli and Blender 5.3.1 into tools\blender-5.3.1-windows-x64
#    (examples, PowerShell 7+):
#    Invoke-WebRequest https://github.com/aelurum/AssetStudioMod/releases/download/v0.20.0/AssetStudioModCLI_net10_portable.zip -OutFile $env:TEMP\as.zip
#    Expand-Archive $env:TEMP\as.zip -DestinationPath .\tools\AssetStudioModCli -Force
# 4) Create examples\windows\defaults.windows.json (above), then:
.\venv\Scripts\character_pipeline.exe --defaults .\examples\windows\defaults.windows.json doctor
.\venv\Scripts\character_pipeline.exe --defaults .\examples\windows\defaults.windows.json discover ".\models\<Character>\<Costume>"
```

### 2.4 Typical end-to-end command sequence (Windows, once fixed)

```powershell
$cp = '.\.venv\Scripts\character_pipeline.exe'
$def = '.\examples\windows\defaults.windows.json'
$src = '.\models\<Character>\<Costume>'
# Read-only checks first
& $cp --defaults $def doctor
& $cp --defaults $def discover $src
# Draft a config from source bundles (writes draft + provenance report; review human_choices / human_decisions)
& $cp --defaults $def init-config --source $src --output .\workspace\configs\draft.json --report .\workspace\configs\draft.report.json
# After a person reviews/approves inferred bindings and forbidden tokens:
& $cp --defaults $def plan --config .\workspace\configs\draft.json
& $cp --defaults $def run --config .\workspace\configs\draft.json --output .\workspace\runs\<costume>\r1
# One-step export into an existing Unity project
& $cp --defaults $def add $src --export-to 'C:\Unity\MyProject' --dry-run
& $cp --defaults $def add $src --export-to 'C:\Unity\MyProject' --yes
```

### 2.5 Example minimal test config (for hermetic Windows stage 01–02 smoke test)

Keep in `tests` or `examples/windows/toy_config.json` (not a valid full production config; only for CI smoke testing orchestration; pass directly to `run_pipeline` dict or extend schema fixture):

```json
{
  "run_name": "toy_01_02",
  "character": {"name": "Toy", "slug": "toy"},
  "costume": {"name": "Sample", "slug": "sample"},
  "source": {
    "source_root": "work/toy/source",
    "shared_shader_root": "work/toy/shaders",
    "expected_bundles": ["3d_chara_head_123_456_hq.unity3d", "3d_md_body456_hq.unity3d"],
    "bundle_roles": {
      "3d_chara_head_123_456_hq.unity3d": "head_geometry_animation_materials_textures_hq",
      "3d_md_body456_hq.unity3d": "body_geometry_rig_materials_hq"
    },
    "expected_shared_shader_bundles": 1,
    "expected_total_bundles": 3
  },
  "tools": {
    "assetstudio_executable": "tools/AssetStudioModCli/AssetStudioModCLI.exe",
    "dotnet_root": "C:/Program Files/dotnet",
    "shader_template_dir": "src/character_pipeline/resources/templates/shaders",
    "cs_template_dir": "src/character_pipeline/resources/templates/cs",
    "unity_project_template": "src/character_pipeline/resources/templates/unity_project"
  },
  "blender": {"primary_executable": "tools/blender-5.3.1-windows-x64/blender.exe"}
}
```

(In the actual codebase, prefer adding a dedicated `doctor`/smoke harness rather than shipping a partial config that could be mistaken for schema-valid.)

---

## 3. Suggested implementation order / PR split

1. **PR-1 (P0-1):** `locking.py` Windows backend + tests; update `cli.py` import placement so unsupported platforms/import failures return clean errors.
2. **PR-2 (P0-2):** commit/generate `CharacterPrototypeController.cs`; fix resources/templates references; verify `shared-init` → `shared-validate` → `validate_workspace.py` PASS.
3. **PR-3 (P1-1):** Windows-aware defaults / example defaults + BOM-tolerant JSON loading + missing-tool preflight errors + docs.
4. **PR-4 (P1-2):** `doctor` command (human + `--json`), PowerShell quickstart docs, optional `setup_windows.ps1`, `%APPDATA%` defaults lookup.
5. **PR-5 (P1-3):** Windows process-tree kill on timeout, atomic-write retry, ANSI stripping, temp cleanup; tests.
6. **PR-6 (P2-1/P2-2):** test path/temp/OS portability, fixture skip hygiene, Windows CI workflow, README/doc corrections.

---

## 4. Definition of done / verification checklist

- [ ] `git status`-clean fresh clone on Windows 10/11:
  - [ ] `python -m pip install .` succeeds and `character_pipeline.exe --version` works.
  - [ ] `python -m unittest discover -s tests` is green (or only clearly annotated fixture/data skips; zero `fcntl`/import errors).
  - [ ] `--defaults examples/windows/defaults.windows.json doctor` reports Python/dotnet 10/AssetStudio/Blender/templates/source all OK.
  - [ ] `shared-init` → `shared-validate` all 9 checks PASS; `scripts/validate_workspace.py` exit 0 on clean initialized workspace.
  - [ ] `discover`, `resume`/`--overwrite`, `plan` on valid config, `run --from 01_discovery --to 02_analysis` PASS with sample bundle; error cases show clean messages & documented exit codes (2 usage/config, 1 pipeline).
  - [ ] Timeout test proves grandchild killed and no leftover `TemporaryFile` spools.
  - [ ] Concurrent `write_json` test passes (or documented skip with rationale).
- [ ] Linux test suite and behavior unchanged (CI matrix green on ubuntu + windows).
- [ ] No new runtime dependencies beyond Python stdlib; no character-specific hardcoding; existing determinism/GUID goldens unchanged.
- [ ] Windows docs include AssetStudioModCLI v0.20.0 download, .NET 10 runtime requirement, `dotnet_root` semantics, `pip install .` console script, and UTF-8 (no BOM) / `--defaults` example.

---

## 5. References for the agent

- Original report with full logs/evidence: `C:\Users\%USER%\Desktop\New folder\REPORT.md`
- Test logs: `%TEMP%\cp_tests.log`, `%TEMP%\cp_tests_layout.log`, `%TEMP%\cp_tests_patched.log`
- Key files: `src/character_pipeline/locking.py`, `src/character_pipeline/util.py`, `src/character_pipeline/config.py`, `src/character_pipeline/fingerprint.py`, `src/character_pipeline/shared_candidate.py`, `src/character_pipeline/shared_validation.py`, `src/character_pipeline/resources/defaults.json`, `src/character_pipeline/resources/templates/`, `tests/test_p2_1_hygiene.py`, `tests/test_locking.py`, `tests/test_p2_9_packaging_strictness.py`, `tests/test_p3_4_self_contained.py`.
- Scratch working examples from this investigation: `work\patched-layout\tools\character_pipeline\src\character_pipeline\locking.py` (Windows lock shim), `work\run\defaults-win.json`, `work\run\draft4.report.json`, `work\toy\run_toy\stages\02_analysis\analysis.json`.

---

# Character Pipeline — Windows Agent Handoff: Bugs & UX Improvements

> **Planning note:** `tests/fixtures/` game-derived data and local runtime configs/shaders/blenders are intentionally not committed in this repository (only `tests/fixtures/README.md` is tracked). Fixture-missing skips and local-tool path failures in the report below are therefore expected on a bare checkout unless fixture/tool data is restored; focus implementation work on the reproducible code/test bugs (BUG-1 through BUG-5, BUG-7 through BUG-9) and UX items.

**For:** the next coding agent working on `character_pipeline`  
**Repo state:** standalone checkout at `C:\Users\%USER%\Desktop\New folder\characterpipeline`, branch `HEAD` = `0a1c078` ("[win] First Attempt to Support Windows")  
**Environment:** Windows 10 (AMD64), Python 3.15.3, .NET 10.0.16, after a full `scripts\setup_windows.ps1` run (`.venv` + `tools\AssetStudioModCli` + `%APPDATA%\character_pipeline\defaults.json` exist; Blender, `shaders/` still missing)  
**Companion report:** `characterpipeline-run-report.md` (raw run results)

Baseline gates right now:

- `python -B scripts/run_tests.py` → `Ran 260 tests ... FAILED (failures=3, errors=4, skipped=90)`
- `.venv\Scripts\character_pipeline.exe doctor` (AppData defaults) → exit 1, only `shared_shader_root` and `blender` fail
- `.venv\Scripts\character_pipeline.exe --defaults .\examples\windows\defaults.windows.json doctor` → exit 1, `shared_shader_root`, `assetstudio`, `blender` all fail (wrong paths, see BUG-5)

---

## Part A — Bugs (verified)

### BUG-1 (High) — Windows lock file hides its own metadata / loses holder diagnostics

- **Where:** `src/character_pipeline/locking.py` — `_ensure_lock_byte` (69–73), `_try_acquire_lock` (76–86), metadata write (143–150), `_read_holder` (49–54)
- **Failing tests:**
  - `test_locking.ProjectLockTests.test_windows_msvcrt_lock_backend_is_selected_and_metadata_persists`
  - `test_locking.ProjectLockTests.test_lock_file_metadata_is_valid_json_and_persists`
- **Actual:** `msvcrt.locking(fd, LK_NBLCK, 1)` locks byte 0, then the JSON metadata is written starting at byte 0. On Windows a locked byte range cannot be read by *any* process, including the holder, so `lock_path.read_text()` raises `PermissionError: [Errno 13]` and every test that inspects the lock file while held errors.
- **Second effect (diagnostics):** from another process, `_read_holder` swallows the `PermissionError` and returns `None`; the busy error loses `pid/host/operation`.
- **Evidence (isolated repro):**

  ```text
  same-process read FAILED: PermissionError [Errno 13] Permission denied
  child rc: 7
  MSG: project busy: ...\proj is locked by another character_pipeline process; close the other operation and retry.
  HOLDER: None
  after release, read: {"acquired_at": "...", "host": ...   # readable again after release
  ```

- **Note:** mutual exclusion itself works (child was refused with exit 7).
- **Fix direction:** lock a byte outside the metadata region (e.g. `os.lseek(fd, 4096, ...)` before `msvcrt.locking`, or a separately named `.lck` file) so metadata bytes stay readable; or use `LockFileEx` on a reserved range. Keep `_ensure_lock_byte` only for the locked offset. Add a Windows test that reads metadata while the lock is held and asserts the holder details appear in the conflicting process's error.

### BUG-2 (High, Windows) — `promote_source_snapshot` fails to rewrite Windows paths inside JSON reports

- **Where:** `src/character_pipeline/shared_work_cache.py` — `promote_source_snapshot` (121–135)
- **Failing test:** `test_source_snapshot.SourceSnapshotTests.test_promote_source_snapshot_moves_contents_rewrites_paths_and_replaces_old_cache`
- **Actual:** `text.replace(old_prefix, new_prefix)` matches the plain `.log` file, but JSON-encoded paths contain doubled backslashes (`C:\\Users\\...`), so `extract_character.json` still contains the deleted staging path after promotion.
- **Fix direction:** replace both raw and JSON-escaped forms, e.g. `old_prefix` + `json.dumps(old_prefix)[1:-1]` (and same for new), or parse `.json` files and rewrite string values. Add an assertion that no escaped occurrence remains.

### BUG-3 (Medium, Windows) — `write_json` / `write_bytes_atomic` fails under concurrent readers/writers

- **Where:** `src/character_pipeline/util.py` — `ATOMIC_REPLACE_ATTEMPTS = 8`, `ATOMIC_REPLACE_BACKOFF_SECONDS = 0.02`, `write_bytes_atomic` (326–356)
- **Failing test:** `test_p2_1_hygiene.AtomicJsonTests.test_concurrent_write_json_never_corrupts_and_leaves_no_tmp_files`
- **Actual:** on Windows `os.replace` over a file another thread has open raises `PermissionError` (`winerror` 5/32); the reader also intermittently gets `PermissionError`. Retrying 8 times (~0.56 s total) is exhausted under continuous contention. No `.tmp` leftovers, final JSON valid.
- **Isolated repro counts:** `Counter({('reader', 'PermissionError', None): 106, ('writer', 'PermissionError', 5): 4})`
- **Fix direction:** decide the contract. Options: (a) longer/adaptive retry budget and jitter, (b) document that Windows readers must retry, add `read_json` retry helper and use it in callers, (c) make the test platform-aware (fewer threads / tolerant reader retry). At minimum the test must not fail on Windows CI.

### BUG-4 (Medium, test regression from Windows commit) — Newly added preflight breaks two POSIX-hardcoded extraction tests

- **Where:** `src/character_pipeline/config_generator.py` (preflight call at 46–48, added in `0a1c078`)
- **Failing tests (ERROR):**
  - `test_source_snapshot.SourceSnapshotTests.test_stage_cache_extraction_uses_single_inspect_extract_and_canonical_paths` (`tests/test_source_snapshot.py:69`)
  - `test_temp_placement.TempPlacementTests.test_init_prepare_extraction_selection_uses_work_dir` (`tests/test_temp_placement.py:97`)
- **Actual:** tests pass `tools = {'assetstudio_executable': sys.executable, 'dotnet_root': '/usr/lib/dotnet'}`. On Windows the new preflight resolves that to `C:\usr\lib\dotnet` and raises `ConfigValidationError: dotnet_root is missing the dotnet executable ... expected C:\usr\lib\dotnet\dotnet.exe`.
- **Fix direction:** in both tests create a temp `dotnet_root` with a dummy `dotnet.exe` (on Windows) / `dotnet` (POSIX) file, and a dummy existing AssetStudio file; or construct paths with `Path(td)`. The preflight itself is behaving as intended.

### BUG-5 (Medium, UX/bug) — Setup script's printed "Next" command fails in a standalone checkout

- **Where:** `scripts/setup_windows.ps1` line 110; `examples/windows/defaults.windows.json`
- **Actual:** after a successful setup, the script prints:
  `.\.venv\Scripts\character_pipeline.exe --defaults .\examples\windows\defaults.windows.json doctor`
  That override uses `../../../AssetStudioModCli/...`, `../../../blender-5.3.1-windows-x64/blender.exe`, `../../../../shaders` — designed for the historical `<repo>/tools/character_pipeline` layout. In this standalone checkout they resolve to `C:\Users\%USER%\Desktop\New folder\AssetStudioModCli`, `C:\Users\%USER%\Desktop\shaders`, etc. Result: doctor still reports `assetstudio: missing` even though the script just installed it (and it overrides the correct paths the script wrote to `%APPDATA%`).
- **Verified:** running without `--defaults` finds AssetStudio (`[OK] assetstudio: ...\characterpipeline\tools\AssetStudioModCli\AssetStudioModCLI.exe`); running with the example override fails.
- **Fix direction:** make the printed next-step command layout-aware: print `--defaults` only when the pipeline directory is under `<repo>/tools/`; otherwise print `.\.venv\Scripts\character_pipeline.exe doctor` (AppData defaults). Alternatively compute the example override paths relative to the checkout or generate a repo-local override during setup.

### BUG-7 (Low, test hygiene) — Running the test suite pollutes the repo with untracked `workspace/`

- **Where:** `tests/test_temp_placement.py` (backup tests using `p1_backup_*` prefixes) and `tests/test_locking.py` (creates `workspace/cache/c_test`)
- **Actual:** after `scripts/run_tests.py`, `git status --short` shows `?? workspace/` containing `workspace/locks/*.lock` (metadata `operation: add-export`, target temp `p1_backup_*`) and `workspace/cache/c_test`. Reproduced during this session and cleaned up manually.
- **Fix direction:** pass an explicit temp `workspace=td/'ws'` in those tests/helpers, or make the test bootstrap set `CHARACTER_PIPELINE_WORKSPACE` to a temp dir. Optionally add `/workspace/` to `.gitignore` as a belt-and-braces measure (but tests should still isolate).

### BUG-8 (Low, repo hygiene) — `scripts\setup_windows.ps1` leaves `tools/` untracked (60 MB)

- **Where:** `.gitignore` (only `.venv` is ignored; `tools/` and `workspace/` are not)
- **Actual:** after setup, `git status --short` → `?? tools/` (60.2 MB of downloaded binaries).
- **Fix direction:** add `tools/` and `/workspace/` to `.gitignore` (or add the setup-created `tools/AssetStudioModCli/` and `tools/blender-*/` entries).

### BUG-9 (Low, secondary) — `add` prints the same failure twice

- **Where:** `src/character_pipeline/cli.py:223-228` (and 229–232) prints a JSON payload to **stdout** and `add failed: <msg>` to **stderr** for the same exception.
- **Observed:** `add <missing> --dry-run` → pretty JSON with `"status": "FAILED"` then `add failed: source directory does not exist...`; exit 1. For scripts that capture stdout, stdout is suddenly JSON-on-error while `discover/plan/run` print plain-text-only errors. See UX-3.

---

## Part B — UX improvements (suggested, grounded in observed runs)

### UX-1 — `doctor` should tell the user *what to do next*, not just `[FAIL]`

Current output is accurate but terminal-dead-end:

```text
[FAIL] shared_shader_root: missing directory: ...\characterpipeline\shaders
[FAIL] blender: missing: ...\characterpipeline\tools\blender-5.3.1-windows-x64\blender.exe
Status: FAILED
```

Suggestions:

- Append a one-line hint per failed check (e.g. `blender`: "download Blender 5.3.1 Windows x64 and place blender.exe at <path>, or set blender.primary_executable in your defaults override"; `shared_shader_root`: "place shared shader .unity3d bundles under <path> or set source.shared_shader_root").
- Print the **defaults source** in the human table (`defaults` already shows it, good) and a footer noting that `--defaults PATH` overrides `%APPDATA%` and the environment variable (the `--defaults` example mismatch burned a full step here).
- Consider a `--fix-hint`/`--verbose` vs default concise mode; keep `--json` unchanged for machines.
- Check AssetStudio is *runnable* (e.g. invoke its `--help`/startup like Blender's `--version` check) instead of only `is_file()`. Right now a present-but-broken exe passes `doctor`.
- `source_root` shows `[SKIP] not configured (pass --config or --source)` — fine, but make it a warning in yellow when the rest passes so users know the doctor was partial.

### UX-2 — `--defaults` placement and layout footguns

- `--defaults` is a global option and must appear **before** the subcommand: `character_pipeline doctor --defaults x.json` → argparse error `unrecognized arguments: --defaults`. README always shows it before, but many users type it after. Add `--defaults` as a parent option on subparsers too (or print a clearer error hint).
- `examples/windows/defaults.windows.json` assumes the historical `<repo>/tools/character_pipeline` depth. README even says layout can be standalone, but the example is then wrong. Options: detect depth in `setup_windows.ps1`, or ship two examples (`defaults.repo.json` / `defaults.standalone.json`), or drop the relative example in favor of the generated `%APPDATA%` file and say so at the top of the Windows quickstart.

### UX-3 — Consistent machine-readable errors and exit codes

Observed inconsistencies on Windows:

| Command | Missing input | Output | Exit |
|---|---|---|---|
| `discover <missing dir>` | source missing | plain-text stderr | 2 |
| `plan --config <missing>` | config missing | plain-text stderr | 2 |
| `run --config <missing>` | config missing | plain-text stderr | 2 |
| `init-config --source <missing>` | source missing | plain-text stderr | 1 |
| `add <missing>` | source missing | JSON on stdout + text on stderr | 1 |
| `shared-validate --workspace <uninit>` | project not initialized | plain-text stderr | 1 |

Suggestions:

- Add a global `--json-errors` (or `--output-format json`) that routes all failures to a single `{"status":"FAILED","error":...,"code":...}` object on stdout and keeps stderr quiet, and make `add`'s JSON-only-on-error behavior opt-in via that flag.
- Normalize "path does not exist" to one exit code across commands (either 2 everywhere, or document the `InitConfigError`/`M15Error` → 1 split in `--help`/docs).
- `add` on missing source returns `"blockers": []` alongside `"status": "FAILED"` — consider putting the error in `blockers` or omitting the empty key.

### UX-4 — Windows onboarding script ergonomics

- Direct `& .\scripts\setup_windows.ps1` is blocked by default PowerShell execution policy. Document the invocation (`powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1`) in the Windows quickstart and in the script's comment header. (The README never mentions the script at all in the quickstart section.)
- The script doesn't fetch Blender and only prints a notice. Either accept a `-BlenderZip`/URL parameter to download/extract a pinned Blender 5.3.1, or make the "not found" message name the exact expected path and environment variable (`blender.primary_executable`) plus the `-BlenderExe` parameter that already exists.
- The script's summary should end with what is still missing (Blender/shaders/models) rather than only the next command, and the next command should be the working one (BUG-5).
- `%APPDATA%\character_pipeline\defaults.json` is written as pretty UTF-8 no BOM — good; keep it. Mention in output that re-running without `-Force` keeps existing defaults.

### UX-5 — Docs / layout clarity for standalone checkouts

- README's layout block and almost all command examples use `tools/character_pipeline/...` paths and `PYTHONPATH=tools/character_pipeline/src`, while this checkout *is* the pipeline directory. There is a paragraph explaining this, but the Quick start and Windows quickstart still assume the historical repo layout. Add a short "Standalone / pipeline-root checkout" block with the two commands actually used here: `PYTHONPATH=src python -m character_pipeline ...` and `.\.venv\Scripts\character_pipeline.exe ...`.
- `run_tests.py` skip summary is good, but the dominant reason `fixture data missing (...; only the README is committed)` is confusing when the README is absent. Once the README exists, also state how to install fixtures. Consider printing pass/fail/skip totals per top-level category, and adding a `--quiet-skips` mode.

### UX-6 — `run_tests.py` / CI confidence on Windows

- Add a short note in `tests/README.md` that the suite must leave `git status` clean, and enforce it (BUG-7).
- Windows CI should run the full suite with fixtures *and* without fixtures; currently 35% of tests skip locally, so a green run can hide most pipeline coverage.
- Mark the two `/usr/lib/dotnet` tests as POSIX-only or make them platform-neutral (BUG-4) rather than letting the new preflight fail them.

### UX-7 — Minor CLI polish

- `--workspace` help text differs across subcommands (`run` describes the env var and default, most others just say "workspace root"). Factor the common description.
- `doctor` has no `--workspace` (it doesn't need one) but users may expect it; fine, though the help could say "read-only, does not touch workspace".
- JSON outputs are sorted and consistent — good. Keep that; when adding `--json-errors`, reuse the same schema conventions (`schema_version`, `status`, `error`).
- `init-config --shared-shader-root` default in help says `<repo>/shaders`, but after setup the real default comes from the defaults override / AppData. Align the help text with the defaults precedence.

---

## Part C — Suggested order of work (small → big)

1. **BUG-2** (`promote_source_snapshot` escaped-path rewrite) — small, self-contained, fixes a data-correctness bug on Windows.
2. **BUG-4** (make the two tests platform-neutral)
3. **BUG-1** (lock byte offset / metadata readability) — localized in `locking.py`, fixes 2 errors and restores useful `project busy` diagnostics.
4. **BUG-7 / BUG-8** (test workspace isolation + `.gitignore` for `tools/`, `/workspace/`) — keeps repo clean.
5. **BUG-3** (decide `write_json` concurrency contract on Windows; retry/read helper or platform-aware test).
6. **BUG-5 + UX-2/UX-4** (layout-aware setup next step, `--defaults` placement/help, execution-policy and Blender guidance).
7. **UX-3** (`--json-errors` and exit-code consistency) and **UX-1** (doctor remediation hints + real AssetStudio launch check).
8. **UX-5/UX-6** (standalone-checkout docs, tests README/clean-tree note).

Acceptance target for the next pass: `scripts/run_tests.py` reports 0 failures / 0 errors on Windows (with and without fixtures), `git status` stays clean after the suite, and `setup_windows.ps1`'s printed next command works in both `tools/character_pipeline` and standalone layouts.

---

## Appendix — exact failing tests at handoff

```text
ERROR test_locking.ProjectLockTests.test_lock_file_metadata_is_valid_json_and_persists
ERROR test_locking.ProjectLockTests.test_windows_msvcrt_lock_backend_is_selected_and_metadata_persists
ERROR test_source_snapshot.SourceSnapshotTests.test_stage_cache_extraction_uses_single_inspect_extract_and_canonical_paths
ERROR test_temp_placement.TempPlacementTests.test_init_prepare_extraction_selection_uses_work_dir
FAIL  test_p2_1_hygiene.AtomicJsonTests.test_concurrent_write_json_never_corrupts_and_leaves_no_tmp_files
FAIL  test_p2_portability.ValidateWorkspaceScriptSmokeTests.test_fixture_readme_is_present
FAIL  test_source_snapshot.SourceSnapshotTests.test_promote_source_snapshot_moves_contents_rewrites_paths_and_replaces_old_cache
```
