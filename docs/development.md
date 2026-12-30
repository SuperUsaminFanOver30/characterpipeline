# Development context, stages, and verification

## Stages

1. `01_discovery` — uses the bundled `character_pipeline._vendor.unity_bundle_inspector` library (inspect + extract) into isolated directories; validates expected bundles/roles, recognizes configured ignored particle/stage/texture-only extra bundles (not extracted/imported; listed separately); hashes sources.
2. `02_analysis` — AssetStudioModCLI `jsonDump` for character + shared shader bundles; asset counts/dependency map.
3. `03_geometry` — AssetStudio `splitObjects` FBX, Blender 5.3 combined import + canonical armature union + FBX export + roundtrip validation (vertices, triangles, bones, skinning, variants).
4. `04_materials` — AssetStudio texture export, fresh dump material property parsing, neutral shader template set, material YAML with `m_SavedProperties.m_TexEnvs`, deterministic metas, canonical `material_slot_mapping.json`.
5. `05_animation` — fresh dump clip decode, canonical path remapping (nested targets supported), strict recursive target validation, `.anim` + direct `facial_pose_data.json` authoring.
6. `06_blender` — Blender 5.3 prototype blend, 63/58 actions, representative pose validation/previews.
7. `07_unity` — Unity 2022.3.22f1 project: FBX with persistent `externalObjects` + `materialImportMode: 2`, ready Base/HQ prefabs, neutral C# controller/editor, canonical mapping resource, scene, provenance, Unity Editor validator script.
8. `08_validation` — static validation of shader gates, material `m_TexEnvs`, required texture GUIDs, FBX remaps/prefabs/single mapping, project/input-system/playables/camera fixes, animations/direct pose playback, leftover names, provenance.

## Package layout

`src/character_pipeline/` is organized into subsystem packages:

- `core/` — `util`, `errors`, `locking`, `fingerprint`, `inspector_runtime`
- `configuration/` — `config`, `config_generator`, `init_config`, `policy_defaults`, `provenance`, `cg_common`
- `source/` — source parsing, classification, derivation and verification helpers (`asset_classifier`, `source_anim`, `source_geom`, `source_profiles`, `clip_naming`, `texture_binding_policy`, `shader_registry`, `derive_*`, `prepare_source`, `verify_draft`)
- `add/` — `costume`, `assets`, `anim_writer`, `unity_emit`
- `shared/` — shared-project implementation modules (`shared_*`)
- `ops/` — `doctor`, `cache_ops`
- `stages/` — the eight pipeline stage modules
- Package root keeps `__init__.py`, `__main__.py`, `cli.py`, `runner.py`, `_vendor/`, and `resources/`.

Old top-level module paths such as `character_pipeline.config` are intentionally not shimmed; import from the subsystem packages instead.

## Unity Editor validator (external, NOT_TESTED here)

Generated at `Assets/<asset-root>/Editor/CharacterEditorValidator.cs`.

- Menu: `M8 Pipeline/Run Unity Editor Validator`
- Batch mode:
  ```bash
  Unity -batchmode -quit -projectPath <workspace>/runs/abe_nana_usamin_the_secret/r1/unity_project \
    -executeMethod M8Prototype.EditorTools.CharacterEditorValidator.RunBatch \
    -logFile /tmp/m8_unity_validator.log
  ```
  Optionally set `M8_VALIDATION_REPORT=/abs/report.json`. Report covers compile/shader errors, missing/fallback/embedded materials on Base/HQ FBX and prefabs, unbound required textures, unresolved animation targets, and both scene builder variants. Unity compile/runtime/validator/visual quality remain `NOT_TESTED`/`REQUIRES_MANUAL_REVIEW` in this container.

## Determinism and tests

Generated GUIDs are deterministic hashes of asset paths/config seeds; no timestamps are written into generated text assets/reports. External AssetStudio/Blender `.blend`/`.fbx` binaries embed timestamps/random FileIds/object UIDs and are declared volatile in determinism comparison; all other generated files match across repeated runs after run-path/volatile-hash normalization.

M8.1 fixes report serialization of Python sets in Blender export settings: `src/character_pipeline/resources/templates/blender/report_utils.py` emits sorted lists (`export_settings.object_types` is `['ARMATURE', 'MESH']`) instead of hash-seed-dependent `str(set)` output. `pipeline_code` fingerprinting also ignores generated `__pycache__`/`.pyc` artifacts.

```bash
# Repo layout (<repo>/tools/character_pipeline):
PYTHONPATH=tools/character_pipeline/src python3 -m unittest discover -s tools/character_pipeline/tests -v
python tools/character_pipeline/scripts/run_tests.py
# Standalone pipeline-root checkout (run from the pipeline directory):
PYTHONPATH=src python3 -m unittest discover -s tests -v
python scripts/run_tests.py
```

From `tools/character_pipeline` the deterministic test command is:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -B -m unittest discover -s tests
# becomes on Windows:
# py -3 -B -m unittest discover -s tests   (with PYTHONPATH=src)
# or portable runner with skip summary:
python scripts/run_tests.py
```

A fresh clone has only `tests/fixtures/README.md`; fixture-dependent tests are annotated with `requires_fixtures` and skip with a reason, while the hermetic suite runs. See [`tests/fixtures/README.md`](../tests/fixtures/README.md) and `.github/workflows/ci.yml` (Ubuntu + Windows matrix).

Tests include invalid config/duplicate mapping/resume-mismatch/batch-failure behavior and negative regressions for every M7 failure class (shader `_SpecColor`/`SV_Target`/object-space outline, missing `m_TexEnvs`, unbound required texture, missing FBX `externalObjects`/prefab, mapping mismatch/legacy remap, leftover other-character name, missing audio module, nested animation target direct-child assumption).

## Windows compatibility notes

- Project locks never import `fcntl` on Windows; the POSIX `flock` backend is replaced by `msvcrt.locking` on a reserved byte at offset `LOCK_BYTE_OFFSET=4096` beyond the JSON metadata (persistent lock files under `<workspace>/locks/`), so metadata stays readable and busy errors include holder details. Unsupported platforms fail with a clear `ProjectLockError`.
- `run_command` uses process-group kill on POSIX and `taskkill /PID <pid> /T /F` on Windows timeout, always closing and removing spool temp files; ANSI escape sequences are stripped and `\r` progress output is split/collapsed before warning extraction and returned tails.
- `write_bytes_atomic`/`write_json` retry transient Windows `PermissionError` / sharing violations (`winerror` 5/32) on `os.replace` with bounded backoff/jitter while preserving unique temp names and cleanup. `read_json` also retries transient sharing violations, so Windows readers should prefer `read_json` over direct `Path.read_text()`.
- JSON defaults/config loading accepts UTF-8 with or without BOM (`utf-8-sig`); generated files are written UTF-8 without BOM.
- `--defaults`/`CHARACTER_PIPELINE_DEFAULTS` resolve relative paths against the override file directory and are accepted before or after the subcommand; Windows user defaults use `%APPDATA%\character_pipeline\defaults.json`. `--json-errors` emits structured JSON errors on stdout. `doctor` includes per-failure remediation hints and runs AssetStudio `--help` with the configured `DOTNET_ROOT` so present-but-broken executables fail.
- The bash wrapper `character_pipeline` is POSIX-only; Windows uses the installed console script `character_pipeline.exe` or `python -m character_pipeline`.
- Windows long-path handling (`LongPathsEnabled=0`): file reads/writes, JSON parsing, cache inventory/deletion and temp cleanup normalize paths through the `\\?\` extended-length prefix helper in `core/util.py`; `init_config` cleanup is best-effort and never masks the original exception. Very deep AssetStudio dump trees may still exceed legacy limits in third-party tools; a short workspace root (for example `C:\cpws`) remains a safe workaround.
- `validate_workspace.py` ignores `init-config`'s default `draft.json` and `*.report.json` artifacts under `configs/`; only approved/ready configs affect exit status.
- `scripts/setup_windows.ps1` silences PowerShell progress, verifies pinned SHA-256 checksums (use `-SkipBlenderChecksum` to opt out for a custom Blender zip), extracts tools to a temp directory before swapping (preferring `tar.exe -xf` with a .NET ZipFile fallback instead of PowerShell 5.1 `Expand-Archive`), repairs incomplete AssetStudio folders, and checks `venv`/`pip` exit codes.

## History map

- **M8/M8.1** — standalone CLI, neutral shader registry, deterministic report fixes (see `configuration.md` and this document).
- **M11/M11.1** — default merging, generated draft provenance, forbidden-token review, readiness gating (see `configuration.md`).
- **M12/M12b** — explicit HQ-only source profile and variant-aware ColorBlend texture binding policy (see `configuration.md`).
- **M13** — configuration deduplication/derived aliases and bundled Unity template project (see `configuration.md`).
- **M14** — shared Unity project lifecycle, migration, drift policy, backup/rollback (see `shared-project.md`).
- **M15** — one-step `add` workflow (single, batch, `--recursive`) and direct asset export mode (see `add-costume.md`).
- **M17** — configurable workspace layout and run/cache paths (see `workspace-and-commands.md`).
- **P3-3** — read-only cache inventory and explicit `--apply` pruning (see `workspace-and-commands.md`).

Unity Editor/import/runtime and visual checks remain `NOT_TESTED` in this container until externally verified.
