# Adding a costume

## One-step add (M15)

**Global options:** `--workspace PATH`, `--defaults PATH`, and `--json-errors` are accepted before or after the subcommand (for example `character_pipeline --workspace C:\cpws add ...` or `character_pipeline add ... --workspace C:\cpws`).

**Layout note:** examples use `PYTHONPATH=tools/character_pipeline/src` for the historical repo layout; in a standalone pipeline-root checkout use `PYTHONPATH=src python3 -m character_pipeline ...` (PowerShell: `$env:PYTHONPATH='src'; python -m character_pipeline ...`) or the installed console script. `configs/` is optional/local and may not be present.

The recommended entry point for a new costume is `add`. It detects the source profile, drafts/verifies the config, shows decisions, asks for confirmation (and separate approval for inferred texture bindings), saves the approved config outside the target project, then either syncs into the shared Unity project or exports Unity assets into an existing Unity project.

```bash
# one-step add into the shared project (new/empty target is initialized; existing same costume needs --overwrite)
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline add "models/<Character>/<Costume>" \
  [--project <shared_project>] [--enable-base] [--yes] [--overwrite] [--work-dir <work>] [--config-out <path>] [--workspace <root>]

# instead of syncing, export assets into an existing Unity project, one folder per costume
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline add "models/<Character>/<Costume>" \
  [--export-to <UnityProject>] [--enable-base] [--yes] [--overwrite] [--work-dir <work>] [--workspace <root>]

# read-only plan: no prompts, no target/config writes; lists blockers (collisions/lock/pipeline/approvals)
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline add "models/<Character>/<Costume>" \
  --export-to <UnityProject> --dry-run

# inferred texture bindings need separate explicit approval (never approved by --yes alone)
# interactive: separate y/N prompt per inferred binding; non-interactive:
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline add "models/<Character>/<Costume>" \
  --export-to <UnityProject> --yes \
  --approve-inferred-binding <material>.<property>=<texture> [--approve-inferred-binding ...]
```

`add` behavior:

- **Profile detection:** complete 11-bundle standard template (`standard`) or complete 9-bundle HQ-only template (`hq-only`, `HQ_ONLY`, Base source absent). Recognized costume-scoped optional particle/stage bundles (`3d_particle_<costume>[_hq].unity3d`, `3d_stage_<costume>[_hq].unity3d`, and `3d_stage_<costume>_variable*` variants) beside a complete set are accepted, listed in `source.ignored_bundles`/reports, and **not imported** into geometry/materials/textures/animation. Extra `3d_tx_body<costume>*` bundles are accepted as `ignored_texture_bundle` only after validation: all payload assets are Texture2D, no imported character bundle depends on them, and no active material texture binding references their assets. Extra `3d_md_body<costume>_NN` bundles are accepted as `ignored_body_variant_bundle` only when they are non-skinned (no `SkinnedMeshRenderer`, with `Mesh` + `MeshRenderer`) and unreferenced (no imported bundle depends on them); skinned/referenced variants fail. Missing required or unrecognized extra bundles still fail, and an imported costume bundle declaring a dependency on an ignored bundle stops with an error. Profile detection never guesses.
- **New config naming:** new configs derive `names.asset_prefix` from both character and costume (e.g. `TakamoriAikoBlackForestMaiden`), so multiple costumes of one character have distinct paths/names. Existing/installed configs retain their legacy `asset_prefix`, names and deterministic GUID seeds unchanged.
- **Variant policy:** HQ is on by default; Base is off (`BASE_DISABLED` for standard packages) unless `--enable-base` is given. `HQ_ONLY` and `BASE_DISABLED` are reported separately.
- **Decisions/confirmation:** prints detected profile/variant policy, human choices/decision groups, forbidden-token review and inferred texture-binding list; requires explicit general confirmation (`--yes` for non-interactive; `--recursive` implies `--yes`) and **separate per-binding approval** for inferred texture bindings (`--approve-inferred-binding material.property=texture`). `--yes` alone never approves inferred bindings. Declining/EOF aborts with no target or config writes. Forbidden tokens are optional and empty by default (no placeholder); supply a list with repeatable `--forbidden-token TOKEN` on `init-config`/`add`, or `--no-forbidden-tokens` explicitly for the default empty list.
- **Approved config persistence:** approved config is saved under the configurable workspace by default at `workspace/configs/<shared_id>/approved.json` (override with `--config-out`). Re-running `add` for the same source/target reuses the saved approved config (including Base opt-in and approved inferred-binding reasons), so re-exporting keeps approvals. Dry-run never saves configs.
- **Overwrite/lock:** existing same-costume target folder requires `--overwrite`; without it `add` refuses. With it only that costume's folder may be replaced. Refuses if `Temp/UnityLockfile` exists (Unity project open). Collisions on GUID, path (including parent components) and shader name fail with affected paths before writes.
- **Target project detection:** URP/HDRP targets are detected from `Packages/manifest.json` / `GraphicsSettings` / `QualitySettings` and refused unless `--allow-urp-hdrp` explicit override is given; override is recorded and does not modify project settings. Export shaders are Built-in only.
- **Path resolution:** all user-supplied relative paths (source, `--project`, `--export-to`, `--work-dir`, `--config-out`, `--report-out`, `--config`, etc.) resolve against the caller's current working directory. Running from `tools/character_pipeline` therefore accepts `../../models/<Character>/<Costume>` and relative targets/config/work paths. The default shared shader library comes from `defaults.source.shared_shader_root` (overridable via `--defaults`/env/platform user defaults: `%APPDATA%` on Windows or XDG on POSIX; default `<repo>/shaders`, resolved from the active project root); config/template defaults come from packaged resources; the default approved-config path is still a sibling of the resolved target, outside the project.

## Batch and recursive add (built into `add`)

`add` accepts one or more source directories as positional arguments or `--sources`. A single explicit source keeps the single-costume report output and supports `--work-dir`, `--config-out`, and `--report-out`. Multiple sources, or any `--recursive` invocation, use batch mode: each discovered costume is added in deterministic order to the same shared/export target, and an `M15Error` or unexpected per-source failure does not stop the remaining sources. Batch mode reports `batch_status` (`PASSED` only when every run is `PASSED` or `PLAN`), per-source `status`/`costume_id`/`approved_config_path`/`report_path`/`error`/`blockers`, and returns `1` if any source fails or is blocked. Per-source failures are also logged immediately to stderr as they occur instead of waiting for the final summary. Non-dry-run batches write `workspace/runs/add_batch_summary.json`; `--dry-run` writes nothing (no summary/config/target writes).

`--recursive` walks each supplied directory (skipping hidden directories), treats every directory containing direct `.unity3d` bundles as a costume source, does not descend into a recognized costume source, and implies `--yes` for general confirmation (separate inferred-binding approval is still required). Discovered sources are sorted deterministically and de-duplicated across inputs; a missing/empty root is reported as a failed batch entry without stopping other roots. `--work-dir`, `--config-out`, and `--report-out` are rejected in batch mode.

```bash
# batch add: adds every source to the same shared project/export target,
# continues after per-source failures, and (unless --dry-run) writes workspace/runs/add_batch_summary.json
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline add \
  "models/<CharacterA>/<CostumeA>" "models/<CharacterB>/<CostumeB>" \
  --project <shared_project> --yes [--enable-base] [--overwrite]
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline add \
  --sources "models/<CharacterA>/<CostumeA>" "models/<CharacterB>/<CostumeB>" \
  --export-to <UnityProject> --dry-run

# recursive add: discover every costume directory under a models root
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline add --recursive \
  "models" --export-to <UnityProject>
```

## Asset export mode (`--export-to <UnityProject>`)

Writes only inside `Assets/CharacterExports/<shared_id>/` plus shared shaders/includes in `Assets/CharacterExports/_Shared/Shaders/` (the only write allowed outside a costume folder). Existing target content/settings/packages remain untouched.

```text
<UnityProject>/Assets/CharacterExports/_Shared/Shaders/
  <required .shader/.cginc files + .meta>       # one shared copy, fixed GUIDs, identical template content
<UnityProject>/Assets/CharacterExports/<shared_id>/
  Models/       <shared_id>_HQ.fbx (+ .meta), optional _Base.fbx
  Textures/     referenced active textures (.png + .meta)
  Materials/    HQ/*.mat, optional Base/*.mat (+ .meta)
  Animations/   runtime-playable *.anim (+ .meta)
```

- No C#, scenes, prefabs, project settings, package files or runtime mapping JSON are copied; no Editor scripts/postprocessors are required.
- **FBX material remaps:** models are exported with `.fbx.meta` `materialImportMode: 2` and complete `externalObjects` remaps to the exported `.mat` files. Textures are **not embedded** in the FBX; no postprocessor C# is exported. Unity appearance remains `NOT_TESTED` in this container until verified in Unity (see manual checklist).
- **Shared shaders:** required `.shader` and `.cginc` files are copied once into `_Shared/Shaders` with fixed GUIDs. Identical existing files are reused without rewriting. If an existing shared file's content differs from the current template, export fails unless `--approve-shared-shader-upgrade` is passed; the approved upgrade updates shared shader files and validates **all exported costumes** in the target project, rolling back on failure.
- **Runtime `.anim` clips:** exported clips use runtime `m_FloatCurves` data plus editor mirror and canonical generic bindings; they do not need the pipeline controller or `facial_pose_data.json`.
  **How to play without the runtime controller:** (1) drop the exported FBX into a scene; (2) ensure the model root has an `Animator` component (Generic rig, root bone `Position`); (3) create an Animator Controller asset and add a state using the desired `.anim` clip; (4) assign that controller to the Animator and enter Play mode (or preview in the Animator/Animation window). Clips are static facial poses; adjust loop/transitions in the Animator. Unity playback/visual checks remain `NOT_TESTED` until you run them.
- **Local-use notice:** extracted assets are for local use only; do not publish or redistribute them.
