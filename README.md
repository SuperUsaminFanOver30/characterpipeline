# Character Integration Automation CLI (M8)

Stdlib-only Python CLI that automates the validated Unity character integration workflow from source AssetBundles to a Unity-ready project. It is configuration-driven and contains no character names or counts.

## Layout

The pipeline can be checked out at `<repo>/tools/character_pipeline` (the historical repo layout) or copied/cloned as a standalone pipeline directory. Paths in docs use `tools/character_pipeline/...` for the repo layout; from the pipeline directory itself the same files are `./...`, and tests resolve paths package-relative rather than assuming a fixed repo prefix.

```text
tools/character_pipeline/                  (or standalone pipeline root)
  README.md, pyproject.toml
  character_pipeline                       POSIX shell wrapper (not used on Windows; use pip console script or python -m)
  docs/                                    usage, configuration, shared-project, workspace, development docs
  examples/windows/defaults.windows.json   Windows relative-path defaults override template
  src/character_pipeline/                  CLI, config validation, runner, 8 stages, source decode helpers
  src/character_pipeline/_vendor/unity_bundle_inspector/
                                           bundled stdlib-only UnityFS/LZ4 bundle inspector library
  src/character_pipeline/resources/
                                           packaged defaults.json + runtime templates (shaders, C# controller/editor,
                                           Blender helpers, Unity scene/FBX meta templates, unity_project template)
  configs/                                 optional/local costume configs (repo-layout checkouts may include checked-in configs; standalone/local checkouts may have no configs/ directory)
  tests/                                   unit + negative regression tests; tests/fixtures/ is local-only (README committed)
  scripts/validate_workspace.py            read-only workspace config/shared/export validation
  scripts/setup_windows.ps1                optional non-destructive Windows bootstrap
  scripts/run_tests.py                     unittest runner that prints a skip-reason summary
  scripts/archive/                         archived historical M8/M17 scripts (unsupported, unchanged)
```

Runtime defaults/templates are loaded from packaged resources through `importlib.resources`; no `defaults.json` or `templates/` source-checkout symlinks are required. On Windows install with `python -m pip install .` and run the generated `.venv\Scripts\character_pipeline.exe` (or `python -m character_pipeline`); the bash wrapper is POSIX-only. On Linux/macOS `pip install .` likewise provides the `character_pipeline` console script.

## Quick start

The CLI is packaged with its bundled inspector and runtime resources, and works from a source checkout or standalone copied pipeline directory. `pip install .` installs the `character_pipeline` entry point. User defaults can override external tools and shared shader locations without editing installed files; see [`docs/configuration.md`](docs/configuration.md) for packaging, path resolution, defaults precedence, configuration rules, and texture-binding policy.

**Layout note for commands:** examples below use the historical `<repo>/tools/character_pipeline` repo layout. If your checkout root *is* the pipeline directory (standalone layout), run commands from that root with either `PYTHONPATH=src python3 -m character_pipeline ...` (PowerShell: `$env:PYTHONPATH='src'; python -m character_pipeline ...`) or the installed console script (`.\.venv\Scripts\character_pipeline.exe ...` on Windows). `configs/` is optional/local and may not exist in a standalone checkout; create a config with `init-config` or pass your own `<config.json>` path.

```bash
# repo layout: prefix PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline
# standalone layout: cd <pipeline-root>; prefix PYTHONPATH=src python3 -m character_pipeline
# (or use the installed character_pipeline / .venv\Scripts\character_pipeline.exe console script)

# one-step add into a shared project or exported asset folder
PYTHONPATH=src python3 -m character_pipeline add "models/<Character>/<Costume>" \
  --project <shared_project> --yes

# one-step batch add: continues after per-source failures
PYTHONPATH=src python3 -m character_pipeline add-batch \
  "models/<CharacterA>/<CostumeA>" "models/<CharacterB>/<CostumeB>" \
  --project <shared_project> --yes

# dry-run plan (use a config created by init-config or supplied locally; configs/ is optional)
PYTHONPATH=src python3 -m character_pipeline plan --config <config.json>
```

See the documentation index below for the full command reference, workspaces, stages, shared-project operations, and cache maintenance.

## Windows quickstart (PowerShell)

Requirements: 64-bit Python 3.11+, the .NET 10 runtime (`Microsoft.NETCore.App 10.x`, download from https://dotnet.microsoft.com/download/dotnet/10.0), Git, [AssetStudioModCLI v0.20.0 portable](https://github.com/aelurum/AssetStudioMod/releases/download/v0.20.0/AssetStudioModCLI_net10_portable.zip), and Blender 5.3.1 for Windows x64. The portable AssetStudio zip does **not** bundle the .NET runtime (it is not self-contained); install the runtime separately and verify with:

```powershell
python --version
& 'C:\Program Files\dotnet\dotnet.exe' --list-runtimes | Select-String 'Microsoft.NETCore.App 10\.'
```

```powershell
git clone <url> C:\work\characterpipeline
Set-Location C:\work\characterpipeline
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install .   # provides .\.venv\Scripts\character_pipeline.exe; ./character_pipeline is bash-only
```

Expected layout under the repo root (both `<repo>/tools/character_pipeline` and standalone pipeline-root checkouts use the same layout below the checkout root):

```text
tools\AssetStudioModCli\AssetStudioModCLI.exe   (all files from AssetStudioModCLI_net10_portable.zip)
tools\blender-5.3.1-windows-x64\blender.exe
models\<Character>\<Costume>\*.unity3d
shaders\*.unity3d
examples\windows\defaults.windows.json                 (relative-path override for <repo>/tools/character_pipeline layout)
examples\windows\defaults.standalone.windows.json      (relative-path override for standalone pipeline-root layout)
```

An optional bootstrap script creates the venv, installs the package, downloads AssetStudioModCLI, and writes `%APPDATA%\character_pipeline\defaults.json` (it is non-destructive unless `-Force` is used). If PowerShell blocks scripts by default, invoke it with an execution-policy bypass:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1
# optional: -BlenderZip C:\path\blender-5.3.1-windows-x64.zip  or  -BlenderExe C:\path\blender.exe
# missing Blender is downloaded from the pinned Blender 5.3.1 URL and SHA-256 verified unless -SkipBlender is passed;
# archives with the official top-level blender-5.3.1-windows-x64/ folder are flattened automatically
```

For a standalone pipeline-root checkout (pipeline files at the checkout root, not under `tools/character_pipeline`), use the console script directly (AppData defaults) or the standalone example override; the shell wrapper is POSIX-only:

```powershell
$cp = '.\.venv\Scripts\character_pipeline.exe'
& $cp doctor
& $cp --defaults .\examples\windows\defaults.standalone.windows.json doctor
```

On POSIX standalone checkouts use `PYTHONPATH=src python3 -m character_pipeline ...` instead of `PYTHONPATH=tools/character_pipeline/src`.

`tools.dotnet_root` is the directory containing `dotnet.exe` (usually `C:/Program Files/dotnet`), not the AssetStudio folder. If `shared_shader_root` is the default `shaders` and no `<repo>/shaders` exists, it self-references the packaged `templates/shaders` directory (no separate shader config data needed for `plan`/`doctor`; real pipeline stages still need shared-shader `.unity3d` bundles). For a repo-layout checkout, pass the relative example override:

```powershell
$cp = '.\.venv\Scripts\character_pipeline.exe'
$def = '.\examples\windows\defaults.windows.json'
& $cp --defaults $def doctor
& $cp --defaults $def discover ".\models\<Character>\<Costume>"
& $cp --defaults $def init-config --source ".\models\<Character>\<Costume>" --output .\workspace\configs\draft.json --report .\workspace\configs\draft.report.json
& $cp --defaults $def plan --config .\workspace\configs\draft.json
```

User defaults on Windows are also read from `%APPDATA%\character_pipeline\defaults.json` when neither `--defaults` nor `CHARACTER_PIPELINE_DEFAULTS` is set; precedence is `--defaults` > `CHARACTER_PIPELINE_DEFAULTS` > `%APPDATA%\character_pipeline\defaults.json`. Write JSON as UTF-8 **without BOM** (the loader accepts BOM for convenience, but no-BOM is preferred):

```powershell
$dir = Join-Path $env:APPDATA 'character_pipeline'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$json = Get-Content .\examples\windows\defaults.windows.json -Raw
[System.IO.File]::WriteAllText((Join-Path $dir 'defaults.json'), $json, (New-Object System.Text.UTF8Encoding($false)))
```

Use absolute paths in the `%APPDATA%` copy (relative paths in an override resolve against that override file's directory). `--defaults` is accepted before or after the subcommand (for example `character_pipeline doctor --defaults x.json`), and `--json-errors` routes command failures to a single JSON error object on stdout for scripts. An optional non-destructive bootstrap script is provided at `scripts\setup_windows.ps1` (`-Force` required to replace existing tools/defaults). `fbx_zlib_preload` is POSIX-only and is ignored on Windows. The `doctor` command is read-only and reports Python/platform, packaged templates, shared shader/source roots, AssetStudio, .NET 10 runtime, Blender, and optional `--config` validity (use `--json` for machine-readable output). See [`docs/configuration.md`](docs/configuration.md#windows-defaults-and-tool-resolution) and [`docs/workspace-and-commands.md`](docs/workspace-and-commands.md#doctor) for details.

## Documentation

- [`docs/add-costume.md`](docs/add-costume.md) — one-step `add`/`add-batch`, approvals, overwrite/lock rules, and asset export mode.
- [`docs/workspace-and-commands.md`](docs/workspace-and-commands.md) — workspace layout, command examples, exit codes/resume, cache info/prune, and workspace validation.
- [`docs/configuration.md`](docs/configuration.md) — installation/packaged resources, defaults overrides, configuration model, `init-config` derivation/readiness, variant profiles, texture bindings, and shader template registry.
- [`docs/shared-project.md`](docs/shared-project.md) — shared Unity project commands, migration, drift policy, and upgrade/rollback behavior.
- [`docs/development.md`](docs/development.md) — pipeline stages, Unity Editor validator command, determinism, test guidance, and history map.

## Verification and status

```bash
cd tools/character_pipeline
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -B -m unittest discover -s tests
python3 -B scripts/run_tests.py          # portable runner with grouped skip summary

python3 tools/character_pipeline/scripts/validate_workspace.py --workspace workspace
```

The test suite leaves the checkout clean (no repo-local `workspace/` pollution); fixture-dependent tests skip with a reason on a fresh clone. See [`tests/README.md`](tests/README.md) and [`tests/fixtures/README.md`](tests/fixtures/README.md).

Unity Editor import/compile/runtime, validator, and visual checks remain `NOT_TESTED`/`REQUIRES_MANUAL_REVIEW` in this container until externally verified.
