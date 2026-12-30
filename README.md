# Character Integration Automation CLI (M8)

Stdlib-only Python CLI that automates the validated Unity character integration workflow from source AssetBundles to a Unity-ready project. It is configuration-driven and contains no character names or counts.

## Layout

```text
tools/character_pipeline/
  README.md, pyproject.toml, character_pipeline (shell entry point)
  docs/                        detailed usage, configuration, shared-project, and development context
  src/character_pipeline/      CLI, config validation, runner, 8 stages, source decode helpers
  src/character_pipeline/_vendor/unity_bundle_inspector/
                               bundled stdlib-only UnityFS/LZ4 bundle inspector library (no sibling tools/ checkout needed)
  src/character_pipeline/resources/
                               packaged defaults.json + runtime templates (shader set, C# controller/editor/validator, Blender helpers, Unity scene/FBX meta templates)
  templates/, defaults.json    convenience symlinks to the packaged resources for source checkouts
  configs/                     one versioned JSON per character+costume (Kamiya Nao/Gust, Abe Nana/Usamin)
  tests/                       unit + negative regression tests
  scripts/validate_workspace.py  read-only workspace config/shared/export validation
  scripts/archive/             archived historical M8/M17 scripts (unsupported, unchanged)
```

## Quick start

The CLI is packaged with its bundled inspector and runtime resources, and works from a source checkout or standalone copied pipeline directory. `pip install .` installs the `character_pipeline` entry point. User defaults can override external tools and shared shader locations without editing installed files; see [`docs/configuration.md`](docs/configuration.md) for packaging, path resolution, defaults precedence, configuration rules, and texture-binding policy.

```bash
# one-step add into a shared project or exported asset folder
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline add "models/<Character>/<Costume>" \
  --project <shared_project> --yes

# one-step batch add: continues after per-source failures
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline add-batch \
  "models/<CharacterA>/<CostumeA>" "models/<CharacterB>/<CostumeB>" \
  --project <shared_project> --yes

# dry-run plan
PYTHONPATH=tools/character_pipeline/src python3 -m character_pipeline plan \
  --config tools/character_pipeline/configs/abe_nana_usamin_the_secret.json
```

See the documentation index below for the full command reference, workspaces, stages, shared-project operations, and cache maintenance.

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

python3 tools/character_pipeline/scripts/validate_workspace.py --workspace workspace
```

Unity Editor import/compile/runtime, validator, and visual checks remain `NOT_TESTED`/`REQUIRES_MANUAL_REVIEW` in this container until externally verified.
