# Character Pipeline — Windows Guide

Stdlib-only Python CLI that turns game source AssetBundles into a validated Unity character project or exported Unity asset folder. It is configuration-driven and contains no character-specific hardcoded values.

This README is written for Windows users working from a standalone pipeline checkout (`characterpipeline\`). Historical repo-layout notes are at the end.

## Requirements

- Windows 10/11 x64
- Python 3.11+ x64 with `py` or `python` available
- .NET 10 runtime (`Microsoft.NETCore.App 10.x`), download: <https://dotnet.microsoft.com/download/dotnet/10.0>
- PowerShell (the bootstrap script supports Windows PowerShell 5.1 and PowerShell 7+)
- Optional: Blender 5.3.1 Windows x64 (the bootstrap downloads it by default)
- Optional: Unity Editor 2022.3.22f1 (Unity Hub default install path is discovered by the bootstrap script; required for `shared-prefab-migrate` and `shared-avatar-setup`)

The AssetStudioModCLI portable zip does **not** bundle the .NET runtime. Verify .NET before running:

```powershell
& 'C:\Program Files\dotnet\dotnet.exe' --list-runtimes | Select-String 'Microsoft.NETCore.App 10\.'
```

## 1. Bootstrap setup (recommended)

From the pipeline checkout root:

```powershell
Set-Location 'C:\path\to\characterpipeline'
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1
```

The bootstrap script is non-destructive unless `-Force` is used. It:

1. Creates `.venv\` and installs `character-pipeline` from this checkout.
2. Downloads AssetStudioModCLI v0.20.0 portable into `tools\AssetStudioModCli\` and verifies its pinned SHA-256.
3. Downloads Blender 5.3.1 Windows x64 into `tools\blender-5.3.1-windows-x64\` by default, verifies its pinned SHA-256, and flattens the official nested ZIP folder automatically.
4. Discovers a typical Unity Editor install (`Unity\Hub\Editor\<version>\Editor\Unity.exe` under Program Files, or `Unity\Editor\Unity.exe`) and records it as `tools.unity_executable`.
5. Writes UTF-8 (no BOM) user defaults to `%APPDATA%\character_pipeline\defaults.json`.

Useful options:

```powershell
# Reuse a local Blender zip or an existing blender.exe instead of downloading:
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1 -BlenderZip 'C:\path\blender-5.3.1-windows-x64.zip'
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1 -BlenderExe 'C:\path\to\blender.exe'

# Skip Blender download, skip checksum verification for a custom zip, or replace existing tools/defaults:
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1 -SkipBlender
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1 -BlenderZip .\custom.zip -SkipBlenderChecksum
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1 -Force

# Point setup at a specific Unity Editor executable or search version:
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1 -UnityExe 'C:\Program Files\Unity\Hub\Editor\2022.3.22f1\Editor\Unity.exe'
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1 -UnityVersion '2022.3.22f1'
```

After setup, run the CLI with the installed console script (recommended), or activate the virtual environment first:

```powershell
$cp = '.\.venv\Scripts\character_pipeline.exe'
& $cp --version
# Alternative:
.\.venv\Scripts\Activate.ps1
character_pipeline --version
```

Do **not** use `.\character_pipeline` on Windows; that is a POSIX bash wrapper.

### Expected directory layout

```text
characterpipeline\
  .venv\                                    Python venv + installed CLI
  tools\
    AssetStudioModCli\AssetStudioModCLI.exe
    blender-5.3.1-windows-x64\blender.exe
  models\
    <Character>\
      <Costume>\*.unity3d                   source AssetBundles
  shaders\*.unity3d                         optional shared-shader bundles
  examples\windows\
    defaults.windows.json                   override template for <repo>\tools\character_pipeline layout
    defaults.standalone.windows.json        override template for standalone layout
  workspace\                                generated configs/runs/cache/projects (default workspace)
```

## 2. Check the installation with `doctor`

`doctor` is read-only and never modifies the workspace. Run it after setup and after moving tools or bundles:

```powershell
$cp = '.\.venv\Scripts\character_pipeline.exe'

# Check tools, .NET 10 runtime, Blender, templates, and defaults source:
& $cp doctor

# Also validate a costume source directory and/or an existing config:
& $cp doctor --source 'C:\path\to\models\Character\Costume'
& $cp doctor --config '.\workspace\configs\my_costume\approved.json'

# Machine-readable output:
& $cp doctor --json
```

`doctor` prints `OK`, `FAIL`, and `WARN`/`SKIP` lines with remediation hints. Exit code is `0` only when configured checks pass. In particular it verifies:

- Python/platform and the packaged runtime templates
- `%APPDATA%\character_pipeline\defaults.json` (or `--defaults PATH`) and the defaults precedence
- AssetStudio executable is present **and runnable** (`--help` with the configured `DOTNET_ROOT`)
- `.NET 10` (`Microsoft.NETCore.App 10.x`) is installed
- Blender is present and returns a version
- The configured Unity Editor executable (`tools.unity_executable`) exists, with the target version and remediation hint (pass `--unity` to shared Unity commands to override it)
- Shared shader root / source root existence and `.unity3d` contents

If `shared_shader_root` has no local `shaders\*.unity3d` bundles, the default `shaders` self-references the packaged `resources\templates\shaders` directory for `doctor`/`plan`; actual pipeline stages can run with zero shared-shader bundles. A real `shaders\` folder with `.unity3d` bundles still takes precedence.

## 3. Configure manually (defaults and config files)

You are expected to review and edit JSON config files yourself before running the pipeline. The tool generates drafts/reports; it does not silently approve human decisions.

### 3.1 Tool and path defaults: `%APPDATA%\character_pipeline\defaults.json`

Precedence is:

1. `--defaults PATH` (accepted before or after the subcommand)
2. `CHARACTER_PIPELINE_DEFAULTS` environment variable
3. `%APPDATA%\character_pipeline\defaults.json`
4. packaged `resources/defaults.json`

The bootstrap script writes the user defaults file with absolute paths. You can edit it directly. Write JSON as **UTF-8 without BOM** (BOM is tolerated, but no-BOM is preferred). Important keys:

```json
{
  "source": {
    "shared_shader_root": "C:/work/characterpipeline/shaders"
  },
  "tools": {
    "python": "python",
    "assetstudio_executable": "C:/work/characterpipeline/tools/AssetStudioModCli/AssetStudioModCLI.exe",
    "dotnet_root": "C:/Program Files/dotnet",
    "unity_executable": "C:/Program Files/Unity/Hub/Editor/2022.3.22f1/Editor/Unity.exe"
  },
  "blender": {
    "primary_executable": "C:/work/characterpipeline/tools/blender-5.3.1-windows-x64/blender.exe",
    "secondary_executable": "C:/work/characterpipeline/tools/blender-5.3.1-windows-x64/blender.exe"
  }
}
```

Notes:

- `dotnet_root` is the directory containing `dotnet.exe` (usually `C:/Program Files/dotnet`), **not** the AssetStudio folder.
- `unity_executable` is the Unity Editor executable used by `shared-prefab-migrate --apply` and `shared-avatar-setup --apply` when `--unity <path>` is not supplied on the command line. `setup_windows.ps1` discovers typical Windows Unity Hub/Editor paths and writes it; a CLI `--unity` always takes precedence.
- `source`/`shared_shader_root` may be omitted; the default `shaders` resolves to `<repo>\shaders` when present or to packaged `templates\shaders` otherwise (a generated config records the stable marker `templates/shaders` for the packaged fallback).
- `fbx_zlib_preload` is POSIX-only and ignored on Windows.
- Relative paths in an override file resolve against that override file's directory; use absolute paths in the `%APPDATA%` copy.
- Create/edit the file with PowerShell without a BOM:

```powershell
$dir = Join-Path $env:APPDATA 'character_pipeline'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$json = Get-Content .\examples\windows\defaults.standalone.windows.json -Raw
[System.IO.File]::WriteAllText((Join-Path $dir 'defaults.json'), $json, (New-Object System.Text.UTF8Encoding($false)))
```

### 3.2 Per-costume config files: review generated drafts manually

`init-config` writes a draft config and a provenance report; it does **not** make the config automatically approved. Default output is under `workspace\configs\<costume>\draft.json` and `draft.report.json` (or explicit `--output`/`--report` paths). `validate_workspace.py` ignores `draft.json` and `*.report.json`; your approved config is the file you pass to `plan`/`run`/`add`.

Typical manual review steps:

1. Read `draft.report.json` (`human_choices`, `human_decisions`, `forbidden_tokens_review`, `independent_verification`, `effective_config`).
2. Copy `draft.json` to `approved.json` (or edit `draft.json` in place if you prefer) and resolve every `__REQUIRES_HUMAN_REVIEW...` placeholder.
3. **Forbidden tokens (optional):** `validation.forbidden_tokens` is empty by default, so no placeholder blocks generation. Supply repeatable `--forbidden-token TOKEN` on `init-config`/`add` if you want a forbidden-token list, or pass `--no-forbidden-tokens` to explicitly keep it empty (now the default; kept for compatibility).
4. **Variant policy:** standard profiles default to HQ active / Base disabled (`BASE_DISABLED`). Set/approve `enabled_variants` deliberately if you need Base (`--enable-base` for `add`, or edit config/use `init-config` options).
5. **Inferred texture bindings:** review any `materials.texture_overrides` with `__REQUIRES_HUMAN_REVIEW_...` reasons; replace/approve them explicitly (or pass `--approve-inferred-binding material.property=texture` to `add`).
6. Confirm `source.source_root`, `source.shared_shader_root`, and `source.expected_bundles` match your local folders.
7. Run `plan --config approved.json` and check `readiness: READY` before running stages.

`plan` is read-only; it reports `READY`/`NOT_READY` and unresolved fields. Common JSON edits are plain text edits with PowerShell, VS Code, or Notepad; always save UTF-8 without BOM.

## 4. Main workflow: `add`

`add` is the normal entry point. It detects the source profile, generates and validates the approved config, runs the pipeline, and installs the costume into the shared Unity project (or exports assets into an existing Unity project).

```powershell
$cp = '.\.venv\Scripts\character_pipeline.exe'
$ws = 'C:\cpws'   # optional short workspace; default is <checkout>\workspace
$src = 'C:\path\to\models\<Character>\<Costume>'

# Read-only check first: shows profile, decisions, inferred bindings and blockers
& $cp --workspace $ws add $src --dry-run

# Main one-step command: generate config + run pipeline + install into shared project
& $cp --workspace $ws add $src --yes

# Or export assets into an existing Unity project instead of the shared project
& $cp --workspace $ws add $src --export-to 'C:\Unity\MyProject' --yes

# Batch multiple costumes; continues after per-source failures
& $cp --workspace $ws add "C:\path\CharacterA\CostumeA" "C:\path\CharacterB\CostumeB" --yes

# Recursively discover every costume directory under a models root (--yes is implied by --recursive)
& $cp --workspace $ws add --recursive 'C:\path\models'
```

Forbidden tokens are optional and empty by default; provide your reviewed list explicitly when needed:

```powershell
& $cp --workspace $ws add $src --yes --forbidden-token Kamiya --forbidden-token TakamoriAiko
# explicit empty list (same as the default; kept for compatibility):
& $cp --workspace $ws add $src --yes --no-forbidden-tokens
```

`add` saves the approved config under `workspace\configs\<costume>\approved.json` and reuses it on later runs. You can inspect or manually edit that JSON (UTF-8 without BOM) before re-running `add`; it is the file that controls the generated project. Common manual edits are the same as in Section 3.2 (forbidden tokens, variant policy, inferred texture bindings, source paths). `add` refuses to overwrite existing same-costume output unless you pass `--overwrite` or use a fresh workspace/run id.

### Debugging / inspection commands

The other commands exist mainly for debugging, inspection, and manual control; they live under `manual` (legacy direct names remain accepted):

- `doctor` — read-only environment/tool/config health check (run this first when something fails).
- `discover <source>` — inspect source bundle inventory only.
- `init-config --source <source>` — generate a draft config + provenance report for manual review without running stages.
- `plan --config <config.json>` — validate a config and print the stage plan without writing outputs.
- `run --config <config.json> [--output DIR]` — run the 8 stages directly without shared-project sync/export; useful for isolating a stage or output.
- `validate --config <config.json> --output <dir>` — validate an existing run output.
- `shared-init`, `shared-sync`, `shared-plan`, `shared-remove`, `shared-validate`, `shared-upgrade`, `shared-prefab-migrate`, `shared-avatar-setup` — low-level shared-project maintenance/debugging. Drift validation allows VRChat Creator Companion/VPM files under `Packages/com.vrchat*/**`, `Packages/manifest.json`, `Packages/vpm-manifest.json`, `Packages/vpm-lock.json`, `Packages/.gitignore`, `Assets/VRCSDK/**`, `Assets/VRChatExamples/**`, and `Assets/Plugins/VRCSDK/**`, any untracked additions under `Packages/**`, user-editable `AvatarSetupConfig*.json` files/meta files, Unity/VRChat-saved character `.prefab` files, `.fbx.meta` import settings, and `.mat` material assets, plus `ProjectSettings/**` and `Packages/packages-lock.json`; IDE files (`.vscode/**`, `.idea/**`, `*.csproj`, `*.sln`, `*.user`, `*.suo`) and generated `Reports/avatar_setup/**` reports are ignored. Tracked pipeline-owned asset/code/shader/GUID drift remains forbidden.
  - `shared-prefab-migrate --plan` (default) reports costumes whose prefab layout is older than the current Unity-owned layout version without modifying files.
  - `shared-prefab-migrate --apply [--unity <UnityEditor>]` explicitly runs `CharacterPipeline.EditorTools.CharacterPrefabBuilder.RebuildAllBatch`, rebuilds prefabs under Unity, validates root `Animator` binding, and updates manifest/PROVENANCE hashes atomically with rollback on failure. `--unity` overrides the configured `tools.unity_executable`. Shared sync/upgrade never rewrite user prefabs implicitly.
  - `shared-avatar-setup --plan` (default) reports missing tracked `AvatarSetupConfig_<variant>.json` sidecars and whether the Unity Avatar Setup shared payload is installed.
  - `shared-avatar-setup --apply [--unity <UnityEditor>]` runs the shared `CharacterPipeline.EditorTools.CharacterAvatarSetupBridge.RunAllBatch` flow (using `tools.unity_executable` unless `--unity` overrides it): Unity Avatar Setup Humanoid configuration for every active FBX, Unity prefab rebuild + Animator binding validation, then VRChat Avatar Descriptor/ViewPosition setup. It also enforces VRChat-required FBX mesh settings (`Read/Write Enabled`, `Legacy Blendshape Normals`) and adds the VRChat `PipelineManager` component to avatar prefab roots when the SDK is installed. Reports, hashes and manifests are updated atomically with rollback on failure; `--plan` writes nothing; add `--force` to re-run when already marked configured (for example after installing the VRChat SDK). Shared sync/upgrade never rewrite avatars/descriptors implicitly.
  - New shared syncs include `Assets/Characters/<id>/AvatarSetupConfig_<variant>.json` and the tracked Unity Avatar Setup Editor scripts under `Assets/CharacterPipeline/Editor/UnityAvatarSetup/` plus `CharacterAvatarSetupBridge.cs`.
- `cache-info`, `cache-prune` — inspect/prune regenerable cache entries.
- `discover`, `init-config`, and `plan` are read-only on the source; `run`/`add` write outputs/caches.

When manually reviewing a generated config, remember to resolve every `__REQUIRES_HUMAN_REVIEW...` placeholder and save UTF-8 without BOM (`validation.forbidden_tokens` is optional and defaults to an empty list). Validate the workspace after an `add` with:

```powershell
& $cp manual shared-validate --project (Join-Path $ws 'projects\shared_unity_project')
# Script path: scripts/validate_workspace.py
python scripts\validate_workspace.py --workspace $ws
```

`--workspace PATH`, `--defaults PATH`, and `--json-errors` are global and work before or after the subcommand (`--workspace` is also accepted by debugging commands such as `plan`/`discover`). `--json-errors` prints one JSON error object on stdout and keeps stderr quiet.

## 5. Troubleshooting on Windows

- **Long paths (`LongPathsEnabled = 0`):** Python file reads/writes, cache operations, and cleanup use `\\?\` extended paths where needed, but third-party tools can still be sensitive to deep dump trees. If AssetStudio or Blender reports path errors, use a short workspace root such as `--workspace C:\cpws`.
- **PowerShell script blocked:** run with `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1` (or use `-BlenderZip`/`-BlenderExe` after manual downloads).
- **`doctor` fails a tool check:** edit `%APPDATA%\character_pipeline\defaults.json` (absolute paths), or pass `--defaults PATH`; rerun `& $cp doctor`. If Unity Editor is installed in a nonstandard location, set `tools.unity_executable` (or rerun `setup_windows.ps1 -Force -UnityExe <path>`).
- **Config still `NOT_READY`:** `plan` lists `unresolved_human_review_fields`; replace those placeholders in your config.
- **Existing output/config refused:** `init-config`/`add` intentionally avoid overwriting existing configs/reports/work directories; choose a fresh `--output`, `--config-out`, `--run-id`, or `--workspace`.
- **Unity Editor validation / visuals:** generated Unity projects still require manual Unity Editor validation (`M8 Pipeline/Run Unity Editor Validator`) and visual inspection; these are reported as `NOT_TESTED` by the CLI.

## 6. Minimal Linux guide

**Requirements:** Python 3.11+, the .NET 10 runtime (`Microsoft.NETCore.App 10.x`), `bash`, AssetStudioModCLI v0.20.0 (Linux build/portable apphost), and Blender 5.3.1. The AssetStudio portable package does not bundle .NET.

Install into a venv from the pipeline checkout:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
```

By default, tool paths can be overridden in `${XDG_CONFIG_HOME:-$HOME/.config}/character_pipeline/defaults.json` (or via `CHARACTER_PIPELINE_DEFAULTS` / `--defaults PATH`). Edit that JSON file manually with UTF-8 no BOM; important keys are `tools.assetstudio_executable`, `tools.dotnet_root` (the directory containing `dotnet`, e.g. `/usr/lib/dotnet`), and `blender.primary_executable`. Example:

```json
{
  "tools": {
    "assetstudio_executable": "/opt/AssetStudioModCli/AssetStudioModCLI",
    "dotnet_root": "/usr/lib/dotnet"
  },
  "blender": {
    "primary_executable": "/opt/blender/5.3.1/blender"
  }
}
```

After generating a draft with `init-config`, edit the per-costume config JSON manually and resolve every `__REQUIRES_HUMAN_REVIEW...` placeholder before treating it as approved. You can copy `workspace/configs/<costume>/draft.json` to `approved.json` and edit it (or edit the draft in place); forbidden tokens are optional and empty by default, and `--forbidden-token TOKEN` can supply a list directly. The main command is `add` (it generates the config, runs the pipeline, and installs/exports the costume); use `doctor` for environment checks:

```bash
character_pipeline doctor
character_pipeline --workspace /path/to/workspace add "<source>" --yes
```

Secondary/manual commands (`discover`, `plan`, `batch`, `validate`, `init-config`, `run`, `shared-*`) are grouped under `manual`; legacy direct command names still work. Check a config with `character_pipeline manual plan --config workspace/configs/<costume>/approved.json`.

The existing Windows sections above describe all configuration fields in more detail.

## 7. Repo-layout notes

- Historical repo layout puts this directory at `<repo>\tools\character_pipeline`; standalone layout has the pipeline files at the checkout root. All examples above use the standalone checkout root. For the repo layout, examples can use `examples\windows\defaults.windows.json`, or pass explicit absolute paths in `%APPDATA%\character_pipeline\defaults.json`.
- POSIX users can use the `./character_pipeline` bash wrapper or `pip install .` console script, with `PYTHONPATH=src python3 -m character_pipeline ...` from a standalone checkout.

## Documentation

- [`docs/add-costume.md`](docs/add-costume.md) — one-step `add` (single, batch, `--recursive`), manual approvals, overwrite/lock rules, export mode
- [`docs/workspace-and-commands.md`](docs/workspace-and-commands.md) — workspace layout, commands, exit codes/resume, cache info/prune, validation
- [`docs/configuration.md`](docs/configuration.md) — defaults override precedence, config model, `init-config`, variants, texture bindings, shader registry
- [`docs/shared-project.md`](docs/shared-project.md) — shared Unity project lifecycle, migration, drift, upgrade/rollback
- [`docs/development.md`](docs/development.md) — stages, Windows compatibility notes, testing, history
- [`tests/README.md`](tests/README.md) and [`tests/fixtures/README.md`](tests/fixtures/README.md) — test runner and local fixture data
