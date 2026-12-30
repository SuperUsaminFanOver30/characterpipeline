# Workspace and command reference

## Workspace layout (M17)

All generated/config state is organized under a configurable workspace root (default `<repo>/workspace`; override with `--workspace PATH` or `CHARACTER_PIPELINE_WORKSPACE`):

```text
workspace/
  INDEX.md, index.json          latest status of every costume and run
  configs/<costume>/            approved costume configs (verbatim, bindings/GUIDs unchanged)
  projects/                     current Unity projects (shared_unity_project, export_project)
  runs/<costume>/<run_id>/      logs, reports, validation for one run
  cache/<costume>/<run_id>/     regenerable stage/extraction work caches
  research/<topic>/             M5/M9/M16 research and CharaTexFlake proposal
  history/                      verbatim historical M* copies (reports unchanged)
  manifests/                    migration hash manifest and verification summary
```

`run` without `--output` writes `workspace/runs/<costume>/<run_id>/` and stages under `workspace/cache/<costume>/<run_id>/` (`--run-id` optional). `add` defaults to `workspace/projects/shared_unity_project`, `workspace/configs/<shared_id>/approved.json`, workspace cache/run directories; explicit `--project`, `--export-to`, `--config-out`, `--work-dir`, `--report-out`, and `--output` remain supported. Tests use only the pipeline-relative `tests/fixtures/` directory (local-only data; see `tests/fixtures/README.md`) and temporary workspaces. `workspace/projects`, `runs`, `cache`, `history`, assets and source bundles are excluded from version control.

## Commands

Relative paths supplied on the command line resolve against the caller's current working directory (source roots may also be config-relative or external absolute paths; the default shared shader root comes from overridable defaults resolved against the active project root, and packaged defaults/templates resolve from package resources). The examples below are shown from the repository root; `PYTHONPATH=tools/character_pipeline/src` is equivalent to `./tools/character_pipeline/character_pipeline` on POSIX, and the wrapper can be invoked from any directory or from a standalone copied pipeline directory (with a defaults override pointing external tools/shared shaders at their current locations when needed). On Windows use the installed `character_pipeline.exe` or `python -m character_pipeline`; the shell wrapper is POSIX-only.

```bash
# M15 one-step add (see add-costume.md first)
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline add "models/<Character>/<Costume>" --project <shared_project>
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline add "models/<Character>/<Costume>" --export-to <UnityProject>

# one-step batch add: continues after per-source failures
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline add-batch \
  "models/<CharacterA>/<CostumeA>" "models/<CharacterB>/<CostumeB>" \
  --project <shared_project> --yes

# read-only source bundle discovery
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline discover "models/Abe Nana/Usamin The Secret"

# dry run (validates config and prints stage plan; writes nothing)
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline plan --config tools/character_pipeline/configs/abe_nana_usamin_the_secret.json

# full pipeline for one config (omit --output to use workspace/runs/<costume>/<run_id>)
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline run \
  --config workspace/configs/abe_nana_usamin_the_secret/legacy_tools.json

# stage subset / resume-safe rerun / explicit overwrite
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline run \
  --config tools/character_pipeline/configs/abe_nana_usamin_the_secret.json \
  --output workspace/runs/abe_nana_usamin_the_secret/r1 --from 05_animation --to 08_validation
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline run \
  --config tools/character_pipeline/configs/abe_nana_usamin_the_secret.json \
  --output workspace/runs/abe_nana_usamin_the_secret/r1 --resume
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline run \
  --config tools/character_pipeline/configs/abe_nana_usamin_the_secret.json \
  --output workspace/runs/abe_nana_usamin_the_secret/r1 --overwrite

# batch: continues after a failed config, writes <output-root>/batch_summary.json
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline batch \
  --configs workspace/configs/kamiya_nao_gust_of_passion/legacy_tools.json \
            workspace/configs/abe_nana_usamin_the_secret/legacy_tools.json \
  --output-root workspace/runs

# validation on existing output
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline validate \
  --config workspace/configs/abe_nana_usamin_the_secret/legacy_tools.json \
  --output workspace/runs/abe_nana_usamin_the_secret/r1

# draft a new costume config from source bundles (read-only on source; refuses existing outputs)
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline init-config \
  --source "models/<Character>/<Costume>" \
  --output <new-draft-config.json> \
  --report <new-draft-report.json>
```

## Exit codes, outputs, and resume

Exit codes: `0` success/requested range passed, `1` pipeline/validation failure (`PipelineError` family, `SourceAnalysisError`/`InitConfigError`, `ToolExecutionError`, `PipelineStageError`, `ValidationFailedError`, `M15Error`, `SharedProjectError`, including missing source/project paths reported by `init-config`, `add`, and `shared-*`), `2` CLI/config/usage error (`CliUsageError`, `ConfigValidationError`, including missing paths reported by `discover`/`plan`/`run`). Global options `--defaults PATH` and `--json-errors` may appear before or after the subcommand. With `--json-errors`, command failures print one schema-versioned JSON error object (`status`, `command`, `error`, `code`, `exit_code`, optional `blockers`/`details`) on stdout and keep stderr quiet; `add` no longer prints duplicate text+JSON errors without that flag.

Existing non-empty output is refused unless `--overwrite` or `--resume`. `--resume` skips only `PASSED` stages and only when configuration, source-bundle and tool/code hashes match; otherwise it refuses and requires `--overwrite`. Stage outputs are written under `<output>/stages/<stage-id>/`; logs under `<output>/logs/`; generated project under `<output>/unity_project/`; deterministic manifest at `<output>/run_manifest.json`.

## Workspace cache reporting and pruning (P3-3)

Cache maintenance is never automatic during pipeline runs. The workspace `<cache>` tree contains regenerable stage/work caches `<cache>/<costume>/<run_id>/`, optional leftover staging directories, `<cache>/shared_validation/` validation-cache files, and `<cache>/tool_hash_cache.json`.

```bash
# read-only inventory: entries, apparent bytes (st_size) and allocated bytes (st_blocks*512)
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline cache-info --workspace <root>

# prune preview (default is dry-run; writes/deletes nothing)
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline cache-prune --workspace <root> [--dry-run] [--costume <id>] [--run-id <id>]

# actual deletion only with explicit --apply
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline cache-prune --workspace <root> --apply [--costume <id>] [--run-id <id>]
```

`cache-prune` reports `candidates`, `reclaimable_*_bytes`, `deleted`, `freed_*_bytes`, and `dry_run`/`mode` fields. `--dry-run` and `--apply` are mutually exclusive; without `--apply` pruning is always a read-only dry run. Unrecognized top-level files/directories are reported as non-prunable `other` entries and left untouched.

## Doctor

```bash
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline --defaults <override.json> doctor
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline --defaults <override.json> doctor --json
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline doctor --config <config.json> --source <costume-dir> --json
```

`doctor` is read-only. It checks Python version/platform, packaged templates (`CharacterPrototypeController.cs`, `shader_registry.json`, Unity project template), shared shader root and optional source root (must exist and contain `.unity3d` files), AssetStudio executable, `dotnet_root`/`dotnet.exe` plus `Microsoft.NETCore.App 10.x` runtime, Blender executable (`--version`), and optional config schema validation. It prints a human table or `--json` report and exits `0` only when all configured checks pass (`1` on failed checks, `2` for usage/config errors). On Windows use `.venv\Scripts\character_pipeline.exe --defaults examples\windows\defaults.windows.json doctor`; user defaults can also live at `%APPDATA%\character_pipeline\defaults.json`.

## Workspace validation

```bash
python3 tools/character_pipeline/scripts/validate_workspace.py --workspace workspace
# Windows PowerShell:
# py -3 tools\character_pipeline\scripts\validate_workspace.py --workspace workspace
```

`validate_workspace.py` performs read-only validation of configs under `<workspace>/configs`, the shared Unity project (`<workspace>/projects/shared_unity_project` unless `--shared-project` is given), and the export project (`<workspace>/projects/export_project` unless `--export-project` is given). It exits `0` only when all discovered configs are ready and all discovered projects validate. Historical `m8_validate_delivery.py`/`migrate_to_workspace.py` scripts are archived unchanged under `scripts/archive/` and are not current entry points.
