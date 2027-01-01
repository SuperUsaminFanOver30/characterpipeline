# Shared Unity project (M14)

**Layout note:** examples use `PYTHONPATH=tools/character_pipeline/src` for the historical repo layout; in a standalone pipeline-root checkout use `PYTHONPATH=src python3 -m character_pipeline ...` or the installed console script (`.\.venv\Scripts\character_pipeline.exe` on Windows).

One Unity project holds all costumes under `Assets/Characters/<shared_id>/` with one shared copy of runtime, editor and shader code under `Assets/CharacterPipeline/` (`Runtime/`, `Editor/`, `Shaders/`, shared prototype ground under `Resources/`).

```bash
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline manual shared-init --project <shared_project>
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline manual shared-plan --project <shared_project> --config <config> --work-dir <work_dir>
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline manual shared-sync --project <shared_project> --config <config> --work-dir <work_dir>
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline manual shared-remove --project <shared_project> --costume <shared_id>
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline manual shared-validate --project <shared_project> [--costume <shared_id>]
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline manual shared-upgrade --project <shared_project> --plan
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline manual shared-upgrade --project <shared_project> --apply
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline manual shared-upgrade --project <shared_project> --rollback <backup_id>
```

Shared-project policies:

- `shared_id` is derived as `<character_slug>_<costume_slug>` (underscores, stable if Base is toggled). Shared FBX `.meta` files are generated with VRChat-compatible mesh import settings (`isReadable: 1`, `legacyComputeAllNormalsFromSmoothingGroupsWhenMeshHasBlendShapes: 1`), and `shared-avatar-setup --apply --force` enforces them plus adds the VRChat `PipelineManager` component when the SDK is present. The config schema intentionally has no `shared_id` override keys (`names.shared_id`/`unity.shared_id` are rejected as unknown keys). Every costume owns only `Assets/Characters/<shared_id>/**` plus its pipeline manifest; shared code/shaders/ProjectSettings are one copy and immutable during costume sync.
- HQ is enabled by default; Base is disabled unless `source.enabled_variants` explicitly includes `"base"` (standard source packages only). Reports distinguish `BASE_DISABLED` (source present, config disabled) from `HQ_ONLY` (Base source absent); Base checks for disabled/absent variants are listed as `DISABLED` / `NOT_APPLICABLE` and never `PASSED`. Legacy standalone `run` behavior remains unchanged.
- All runtime-loaded per-costume files live under `Resources/<shared_id>/...` so Resources keys are globally unique (`<shared_id>/MaterialSlotMapping`, etc.). Collision preflight rejects duplicate costume IDs, paths, GUIDs, names and Resources keys before any write; retired legacy `M8Prototype` GUIDs cannot be reused.
- `.meta` GUIDs use deterministic shared/costume seeds. Legacy `M8Prototype` configs are mapped in `Pipeline/migration/<shared_id>.json` (old namespace/seeds/classes and legacy GUID mapping/retired set) without modifying old projects/results. The legacy project lookup searches repository/workspace `history/` archive roots as well as legacy `M*_AUTOMATION/` roots, and records explicit `legacy_project_status`, `legacy_project_search_roots`, `legacy_guid_mapping_status`, and `legacy_guid_mapping_unavailable_reason` fields when no historical project is available.
- Corrupt or unreadable shared-project state fails explicitly instead of being silently omitted: corrupt/invalid `Pipeline/shared_project.json`, `Pipeline/costumes/*.json` and `Pipeline/migration/*.json` raise `SharedProjectError` with structured `details.code` (`CORRUPT_*`/`INVALID_*`) and the offending path; analysis/verifier JSON parse errors report bundle and file path.
- Sync is transactional (backup/rollback); regenerating one costume or disabling Base only changes that costume folder/manifest. Debug scenes live under `Assets/Characters/<shared_id>/Debug/Scenes/` and are never added to `EditorBuildSettings`; all Editor tools live under `Assets/CharacterPipeline/Editor/`.
- Unity drift policy: expected Unity/package-manager changes are allowed and preserved:
  - `ProjectSettings/**` and `Packages/packages-lock.json`;
  - VRChat Creator Companion/VPM files (`Packages/com.vrchat*/**`, `Packages/manifest.json`, `Packages/vpm-manifest.json`, `Packages/vpm-lock.json`, `Packages/.gitignore`, `Assets/VRCSDK/**`, `Assets/VRChatExamples/**`, `Assets/Plugins/VRCSDK/**`);
  - any **untracked addition** under `Packages/**` (Unity/local packages are not pipeline-owned);
  - user-editable `AvatarSetupConfig*.json` files and their `.meta` files (including extra custom configs under `Assets/` and edits to generated sidecars);
  - Unity/VRChat-saved character `.prefab` files, `.fbx.meta` import settings, and `.mat` material assets (`prefab_asset` / `fbx_import_settings` / `unity_material`); material semantic shader/texture integrity is still validated;
  - folder `.meta` files (GUID unchanged for tracked folders) and re-saved debug scenes.
  IDE-generated files (`.vscode/**`, `.idea/**`, `*.csproj`, `*.sln`, `*.user`, `*.suo`) and generated `Reports/avatar_setup/**` reports are ignored entirely.
  Changes to pipeline-owned materials, GUIDs, import settings, code, shaders, shared payloads, or tracked `Assets/Characters/**` files outside those allowances still fail with the differing file paths listed. `shared-sync`, `shared-remove` and `shared-upgrade` refuse to run while `Temp/UnityLockfile` exists (Unity has the project open).
- `shared-upgrade` supports `--plan` (no writes, lists changes), `--apply` (backup under `Pipeline/backups/`, validation of all installed costumes, automatic rollback on failure) and `--rollback <id>` (restore backup and validate all installed costumes). Pipeline validation is mandatory in all shared operations.
- Unity Editor import/compile/runtime/validator and visual checks remain `NOT_TESTED` / `REQUIRES_MANUAL_REVIEW` until externally run.
