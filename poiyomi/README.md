# Poiyomi Hybrid Material Profile — Research Companion Tooling

Optional, non-invasive companion tooling for testing **Poiyomi Toon** on CGSS character exports in **VRChat (Built-in Render Pipeline)**.

- **Full research & pilot model selection:** [`docs/research/poiyomi_shader_profile.md`](../../../docs/research/poiyomi_shader_profile.md)
- **Machine-readable inventory snapshot:** [`docs/research/poiyomi_inventory_snapshot.json`](../../../docs/research/poiyomi_inventory_snapshot.json)
- **Status:** standalone research automations (`APPROXIMATE`/`CONVERTED` visual target, not source-equivalent). Unity Editor, VRChat SDK, and Poiyomi are **not installed** in this container; Unity compile/render/visual results here remain **`NOT_TESTED`**.

## Design guarantees (enforced in code and tested)

1. **Canonical pipeline assets are never modified by the converter.**
   - The Unity converter (`PoiyomiMaterialConverter.cs`) refuses any material output outside `Assets/VRChatMaterials/` or prefab output outside `Assets/VRChatAvatars/`, and explicitly refuses `Assets/CharacterExports/`.
   - Derived Poiyomi materials are separate `.mat` assets; eyebrow and special-effect slots default to keeping their canonical `Cygames_*` materials. Derived prefabs are saved as Prefab Variants/instances of the exported FBX under `Assets/VRChatAvatars/`.
2. **Shared and repo-managed projects are protected.**
   - `install` and `run-unity` refuse projects containing `Pipeline/shared_project.json` and refuse projects under this repository's `projects/` directory. **Copy a project to a disposable folder outside the repo first.**
   - They also refuse to run while `<project>/Temp/UnityLockfile` exists (never delete the lockfile without confirming Unity is closed).
3. **No compile-time coupling to Poiyomi or VRC SDK.**
   - The converter uses only `UnityEditor`/`UnityEngine` APIs plus reflection for optional `PipelineManager` lookup, and resolves Poiyomi properties with `Material.HasProperty`. It compiles whether or not Poiyomi or VRCSDK is installed.
4. **Batch execution checks real reports, not just exit code 0.**
   - `run-unity` allowlists only 3 `-executeMethod` entry points (Humanoid Avatar Setup, Poiyomi conversion, VRChat Avatar Setup) and rejects flag injection (`-projectPath`, `-nographics`, etc.). It passes Unity's **`-force-vulkan`** by default (recommended for Poiyomi shader compilation); pass `--no-force-vulkan` to omit it.
   - Before each step it deletes any stale report inside `<project>/Reports/poiyomi_profile/`, enforces a per-step timeout (killing the process group on timeout), and then verifies the report file exists and contains an accepted status. Failure output includes the report's `errors`, `discovered_poiyomi_shaders`, and warnings.
   - Unlike `-nographics` runs, GPU rendering is left enabled so cheek alpha baking (`Graphics.Blit` + `ReadPixels`) can run.
5. **Determinism.** Generated job JSONs, AvatarSetup configs, property maps, and install `.meta` GUIDs are deterministic (no timestamps).

## Prerequisites on an external Unity host

- Unity Editor `2022.3.22f1` (or the exact Unity version matching your VRChat SDK).
- A **disposable** Built-in RP Unity project outside this repo's `projects/` folder. Do **not** switch it to URP/HDRP (pipeline export blocks URP/HDRP and Poiyomi Toon is Built-in RP).
- VRChat SDK (Avatars) installed via VCC or official VPM packages.
- **Poiyomi Toon** installed in that project from an official `.unitypackage` (use Poiyomi Toon, not Pro-only features). Pin and record the version. Do **not** commit Poiyomi shader files into this repository or redistribute them; CGSS extracted assets are local-use only (never publish them).

## Commands

Use `python` / `py` on Windows or `python3` on Linux/macOS. Script path below is from repo root (`tools/character_pipeline/poiyomi/poiyomi_tool.py`); all flags are identical cross-platform.

### 0. Find the installed Poiyomi shader name and GUID offline (`shaders`)

VPM/ALCOM installs Poiyomi under `Packages/com.poiyomi.toon/` and the package can contain multiple Toon packages/versions (for example `Shaders/9.3/Toon/` and `Shaders/10.0/Toon/`) plus variants (`Two Pass`, `Early Outline`, `Lil Fur`, `World`, `Grab Pass`). Pin one exact main shader with its `.shader.meta` GUID:

```bash
python tools/character_pipeline/poiyomi/poiyomi_tool.py shaders \
  --project "/home/sifi/ALCOM/Projects/PolyomiExperiment" \
  --out /tmp/opencode/poiyomi_shaders.json
```

Example output for this layout lists both main Toon candidates (one per version folder) with their ShaderLab name, GUID, path, and ready-to-copy flags:

```text
Main Poiyomi Toon candidates (pick one):
  shader_name: .poiyomi/Poiyomi Toon
  guid:        <32-hex from 10.0/Toon/Poiyomi Toon.shader.meta>
  path:        Packages/com.poiyomi.toon/_PoiyomiShaders/Shaders/10.0/Toon/Poiyomi Toon.shader  [version 10.0]
  plan flags:  --poiyomi-shader-name ".poiyomi/Poiyomi Toon" --poiyomi-shader-guid <guid>
```

`shaders` reads `.shader` + `.shader.meta` files directly (read-only; no Unity needed), scans `Assets/`, `Packages/`, and `Library/PackageCache/`, and ignores non-Poiyomi shaders. If your package has both `9.3` and `10.0`, choose one consistently and pin its GUID so conversion is reproducible. If both versions declare the same ShaderLab name, the GUID is what disambiguates them.

### 1. Read-only analysis (`analyze`)

```bash
# Summarize approved configs and pilot tiers (writes nothing):
python tools/character_pipeline/poiyomi/poiyomi_tool.py analyze --summary-only

# Save full deterministic analysis:
python tools/character_pipeline/poiyomi/poiyomi_tool.py analyze --out /tmp/opencode/poiyomi_configs.json

# Inspect already-exported costumes in an export project (read-only validator included):
python tools/character_pipeline/poiyomi/poiyomi_tool.py analyze --export-project projects/export_project
```

### 2. Generate conversion jobs (`plan`)

`plan` writes **only** into `--out-dir` (never into `--project`, and never under `Assets/`). It refuses `--out-dir` inside a project's `Assets/` folder.

**Option A — from an existing export folder** (best for the 5 costumes already in `projects/export_project`, no `approved.json` needed):

```bash
python tools/character_pipeline/poiyomi/poiyomi_tool.py plan \
  --from-export-project C:/cp-pilots/poiyomi_proj \
  --export-costume-id kamiya_nao_gust_of_passion \
  --out-dir C:/cp-pilots/jobs/nao_gust \
  --poiyomi-shader-name "<Exact Poiyomi ShaderLab name or asset path>" \
  --poiyomi-shader-guid "<preferred pinned .shader.meta GUID>" \
  --cheek-mode bake_alpha --mayu-mode keep_neutral
```

**Option B — from an approved config** (after `add --export-to` into that disposable project):

```bash
python tools/character_pipeline/poiyomi/poiyomi_tool.py plan \
  --config configs/kamiya_nao_174_200571_gust_of_passion/approved.json \
  --project C:/cp-pilots/fresh_vrc_proj \
  --out-dir C:/cp-pilots/jobs/fresh_nao \
  --poiyomi-shader-name "<Exact Poiyomi ShaderLab name>"
```

Outputs in `--out-dir`:
- `conversion_plan.json` — ordered steps per variant: `humanoid` → `convert` → `vrchat`.
- `poiyomi_job_<id>_<Label>.json` — converter job consumed by Unity (`-poiyomiJob`).
- `AvatarSetupConfig_<Label>_Humanoid.json`, `AvatarSetupConfig_<Label>_VRChat.json` — validated against `tools/unity_avatar_setup/configs/avatar_setup.schema.json` during generation.
- `poiyomi_property_map.json` — effective property/keyword/float/color map (also accepted via `--property-map` on subsequent `plan` runs).

### 3. Install Editor scripts (`install`)

Installs `PoiyomiMaterialConverter.cs` into `<project>/Assets/PoiyomiProfile/Editor/` and (by default) the existing `unity_avatar_setup` scripts into `<project>/Assets/UnityAvatarSetup/Editor/` using that tool's existing installer.

```bash
python tools/character_pipeline/poiyomi/poiyomi_tool.py install --project C:/cp-pilots/poiyomi_proj --dry-run
python tools/character_pipeline/poiyomi/poiyomi_tool.py install --project C:/cp-pilots/poiyomi_proj
```

After installing, let Unity import/compile once or proceed directly to batch execution. Close Unity before batch runs.

### 4. Execute in Unity batch mode (`run-unity`)

```bash
# Print exact commands without executing or deleting reports:
python tools/character_pipeline/poiyomi/poiyomi_tool.py run-unity \
  --plan C:/cp-pilots/jobs/nao_gust/conversion_plan.json --dry-run

# Run (passes -force-vulkan by default; no -nographics; add --no-force-vulkan to opt out):
python tools/character_pipeline/poiyomi/poiyomi_tool.py run-unity \
  --plan C:/cp-pilots/jobs/nao_gust/conversion_plan.json \
  --unity "C:/Program Files/Unity/Hub/Editor/2022.3.22f1/Editor/Unity.exe" \
  --timeout 900
```

Outputs:
- Derived materials + baked cheek RGBA textures: `Assets/VRChatMaterials/<id>/<Label>/`
- Derived avatar prefabs: `Assets/VRChatAvatars/<id>_<Label>_Poiyomi.prefab`
- JSON reports: `<project>/Reports/poiyomi_profile/`
- Unity logs: `<project>/Logs/PoiyomiProfile/`

## Phase 0 property/keyword discovery (do this once per Poiyomi version)

Because Poiyomi's internal float/color/keyword names are version-specific and network docs could not be fetched here, the default property map intentionally enables **only universal/main properties** and leaves feature toggles/keywords empty until verified on your installed package. Two ways to get exact names without guessing:

1. **Saved `.mat` inspection (most reliable):**
   - In Unity, create a test material with your chosen Poiyomi shader, enable/configure **Outline**, **Rim Light**, **Emission**, transparency, etc. in the Inspector, save, and open the `.mat` file in a text editor.
   - Copy exact entries from `m_Floats`, `m_Colors`, and `m_ShaderKeywords` into `--property-map` JSON (`fixed_floats_main`, `fixed_colors_main`, `enable_keywords_main`, and corresponding `*_cheek` / `*_mayu` arrays).
2. **Automatic discovery report:**
   - Leave `--poiyomi-shader-name ""`. If multiple Poiyomi shaders exist, conversion reports `FAILED` with `discovered_poiyomi_shaders` entries formatted `"<shader.name> | <asset path> | <guid> | supported=<bool>"` in `<project>/Reports/poiyomi_profile/..._convert.json` (and `last_blocked_report.json` for early config failures). The Unity log now echoes each candidate as a `[PoiyomiProfile] Discovered Poiyomi-related shader:` warning.
   - Re-run `plan` with either `--poiyomi-shader-guid <32-hex .shader.meta GUID>` (preferred exact lookup, searches both `Assets/` and VPM/UPM `Packages/`), or `--poiyomi-shader-name` using the exact ShaderLab name / asset path / unique leaf name (e.g. `Poiyomi Toon` matches `.poiyomi/Poiyomi Toon`).
   - The converter searches `Assets/` and `Packages/` (including VPM packages installed via VCC/ALCOM), treats a shader as Poiyomi when its name or path contains `poiyomi`, disables async shader compilation for the batch run, and reports `graphics_device_type` / `graphics_device_name` plus shader compiler messages if the shader is unsupported.

## Bulk Poiyomi presets

Presets can be applied in two ways:

1. **Automatically during conversion:** pass `--presets <library.json>` to `plan`; the library is embedded in each conversion job and applied after the normal conversion/property-map settings.
2. **Bulk re-style existing derived materials:** `apply-presets` scans every `Assets/VRChatMaterials/<shared_id>/<variant>/*.mat` asset and applies matching presets. Derived prefabs reference those material assets, so every prefab updates automatically. Canonical `Assets/CharacterExports/` and shared projects are never touched.

The preset library format supports both **reference Poiyomi `.mat` presets** (any material asset in `Assets/` or `Packages/`, e.g. a Poiyomi preset material or one you configured in the Inspector) and **inline property presets**:

```json
{
  "schema_version": 1,
  "kind": "poiyomi_preset_library",
  "presets": [
    {
      "name": "soft_toon",
      "source": "material",
      "material_path": "Packages/com.poiyomi.toon/_PoiyomiShaders/Presets/Soft Toon.mat",
      "preserve_properties": ["_MainTex", "_Color"],
      "copy_textures": false
    },
    {
      "name": "cheek_blend",
      "source": "inline",
      "fixed_floats": [
        {"name": "_SrcBlend", "value": 5.0},
        {"name": "_DstBlend", "value": 10.0},
        {"name": "_ZWrite", "value": 0.0}
      ],
      "enable_keywords": [],
      "disable_keywords": [],
      "render_queue": 3000
    }
  ],
  "assignments": [
    {"preset": "soft_toon", "category": "main"},
    {"preset": "cheek_blend", "category": "cheek"},
    {"preset": "soft_toon", "shared_id": "kamiya_nao_174_200571_gust_of_passion", "variant": "HQ", "material_regex": "^mt_body"}
  ]
}
```

Rules:

- **`source: "material"`** copies floats, colors, vectors and keywords from the `.mat` asset's Poiyomi shader onto each matching derived material, guarded by `HasProperty`. Textures are **not** copied by default (per-material `_MainTex` and baked cheek RGBA are preserved). If `preserve_properties` is omitted, it defaults to `["_MainTex", "_Color"]`. Set `copy_textures: true` to also copy texture slots (except preserved ones).
- **`source: "inline"`** applies only the listed `fixed_floats`, `fixed_colors` (`{r,g,b,a}` object or 3/4-number array), `enable_keywords`, `disable_keywords`, and `render_queue`.
- **Assignment selectors** (all optional; empty matches all): `category` (`main`, `cheek`, `mayu`, `any`), `shared_id` (exact export costume id), `variant` (`HQ`, `Base`), and `material_regex` (regex matched against material name).
- Assignments are applied **in order**; later matches override earlier ones for the properties they set.
- Category for existing derived materials is inferred from the filename: `*_cheek` → `cheek`, `*_mayu*` → `mayu`, otherwise `main`.

Use presets during future conversions:

```bash
python tools/character_pipeline/poiyomi/poiyomi_tool.py plan \
  --from-export-project "/home/sifi/ALCOM/Projects/PolyomiExperiment" \
  --export-costume-id kamiya_nao_174_200571_gust_of_passion \
  --out-dir /tmp/opencode/poiyomi_jobs \
  --poiyomi-shader-guid "<pinned-guid>" \
  --presets /tmp/opencode/poiyomi_presets.json
```

Bulk apply to all already-converted materials in a project (dry-run first; previews matched materials and presets without modifying anything):

```bash
python tools/character_pipeline/poiyomi/poiyomi_tool.py apply-presets \
  --project "/home/sifi/ALCOM/Projects/PolyomiExperiment" \
  --presets /tmp/opencode/poiyomi_presets.json \
  --out-dir /tmp/opencode/poiyomi_presets_job --dry-run

# Apply with Unity batch (returns 1 unless the Unity report status is PASSED):
python tools/character_pipeline/poiyomi/poiyomi_tool.py apply-presets \
  --project "/home/sifi/ALCOM/Projects/PolyomiExperiment" \
  --presets /tmp/opencode/poiyomi_presets.json \
  --out-dir /tmp/opencode/poiyomi_presets_job \
  --unity "/opt/Unity/Hub/Editor/2022.3.22f1/Editor/Unity" --timeout 900
```

`apply-presets` refuses shared projects, repo `projects/` targets, and projects with `Temp/UnityLockfile`; passes `-force-vulkan` by default; writes `Reports/poiyomi_profile/preset_apply.json` listing every material, category, matched presets, and status. **Reinstall** the Editor scripts after updating this repo (`install --project <proj> --force`) so `PoiyomiPresetCore.cs` and `PoiyomiPresetApplier.cs` are installed alongside `PoiyomiMaterialConverter.cs`.

To use Poiyomi's own UI presets, assign the preset to a material in the Unity Editor, save that material under `Assets/` (or locate the package's preset `.mat`), and reference its project-relative path in `material_path`.

## Troubleshooting

- **`[PoiyomiProfile] Conversion error: Poiyomi shader could not be resolved or is not supported`**
  - Open `<project>/Reports/poiyomi_profile/<id>_<Label>_convert.json` and read `warnings`, `discovered_poiyomi_shaders`, `errors`, and `graphics_device_type`. The last warning/error now contains the exact candidate list and detail.
  - If `discovered_poiyomi_shaders` is empty: Poiyomi is not installed/imported in that project, the import hasn't finished, or the package was not resolved by VPM/ALCOM. Verify the submodule/package is installed and open the project in Unity once until shader compilation completes.
  - If candidates exist but the requested name/GUID did not match: run the `shaders` subcommand (Section 0) or read the Poiyomi main `.shader` file's `Shader "..."` line and `.shader.meta` `guid: ...`. On VPM packages like `com.poiyomi.toon` there are commonly **two** main `Poiyomi Toon` shaders (e.g. `9.3/Toon` and `10.0/Toon`) with the same ShaderLab name, so pass `--poiyomi-shader-guid <guid>`; do not pass the GUI shader display name if it differs from `Shader "..."`.
  - If `graphics_device_type` is `Null` or unsupported: run with graphics enabled (never `-nographics`); the runner passes `-force-vulkan` by default. Prefer running `run-unity` from the tool rather than hand-typed Unity batch commands.
  - If the report has shader compiler messages, remove the partially imported Poiyomi package, re-import the official package in the Unity Editor, ensure console shows zero Poiyomi compile errors, then re-run.
- **`Shader 'Cygames/...': fallback shader '...' not found` during Unity import**
  - Harmless for this pilot: the pipeline export copies only active shader templates, not their `Fallback` shader files (`Cygames_CharaDefaultNoOutLine.shader`, `UnlitTexture.shader`). The active canonical shaders still compile and render. It is unrelated to Poiyomi resolution.

## Mapping policy in v1

| Canonical shader on renderer | Default action | Notes |
|---|---|---|
| `Cygames/3DLive/Chara/CharaDefault*` (`CharaDefault`, `CharaDefaultNoOutLine`, `CharaDefaultRich`) | Convert to Poiyomi | Binds main texture + ST, multiplies `_Color * _CharaColor` base tint, maps `_ShadowColor`, nonzero `_RimColor`, and nonzero `_EmissionColor` when target `HasProperty`. Leaves `_SpecTex` and `_ControlMap` unmapped. Outline width is set via your verified `fixed_floats_main` (source `_outlineParam` uses different screen-NDC units). |
| `Cygames/3DLive/Chara/Transparent2Tex` (cheek) | Convert (`cheek_mode=bake_alpha`) or keep | Bakes straight-alpha RGBA PNG: `RGB` from `_MainTex`, `A` from `_MainTexAlpha.r * _CharaColor.a`. Sets `_SrcBlend=5`, `_DstBlend=10` (`SrcAlpha`/`OneMinusSrcAlpha`), `_ZWrite=0`, `renderQueue=3000` via guarded floats (only applied if Poiyomi declares them). If `_MainTexAlpha` is unset/not a Texture2D, warns and keeps the canonical cheek material on that slot (`FALLBACK_KEPT`). |
| `Cygames/3DLive/Chara/CharaMayu*` (eyebrows) | Keep canonical (`mayu_mode=keep_neutral`) | Safer default for bangs/ZWrite/stencil behavior. Opt into Poiyomi with `--mayu-mode poiyomi` for A/B testing. |
| `CharaTexLuminous`, `Flake`, `Distortion`, `Anim`, `ColorBlend`, `Scroll` | Keep canonical (`FALLBACK_KEPT`) | Preserves custom UV scroll, frame-atlas UV animation, color curves, flake/distortion terms that Poiyomi has no drop-in equivalent for. |
| Built-in `Standard` or unknown shaders | Keep existing (`BUILTIN_KEPT` / `FALLBACK_KEPT`) | Recorded in report; unknown non-Cygames canonical shaders are logged in notes. |

In the conversion report, `materials_seen`, `materials_converted`, and `materials_kept` count **distinct material assets** (deduplicated by canonical material path), while `slots_total` and `slots_overridden` count **renderer material slots**. Main base tint (`_Color` candidates) is required on the target shader; shadow/rim/emission colors are optional (skipped if absent on the Poiyomi version unless `--strict-optional-properties` is set).

## Known limitations

- **Not a CGSS look-identical replacement.** Converted main materials trade CGSS approximate shading for Poiyomi's VRChat shading. Compare visually against the canonical materials before adopting.
- **VRChat expression/gesture layers are not authored by this converter.** `AvatarSetup` configures the Humanoid avatar, `VRCAvatarDescriptor`, `ViewPosition`, and `PipelineManager`; configure FX/Gesture/Action playable layers or menus in the VRChat SDK for interactive expressions, or preview the exported `.anim` facial clips directly.
- **Humanoid step touches the exported FBX `.meta`.** The `humanoid` step runs `HumanoidAvatarConfigurator` on the exported FBX (`animationType` Generic → Humanoid, Read/Write enabled, Legacy blendshape normals — all required for VRChat upload). It does not alter FBX binary contents, canonical `.mat` assets, or `externalObjects` remaps. Re-check `validate_exported_project` after Unity runs on the external host (expected `PASSED`, `NOT_TESTED` in this container).
- **Scope:** VRChat PC Built-in RP pilot. Quest/Android shader feature support and URP are out of scope until separately verified.
