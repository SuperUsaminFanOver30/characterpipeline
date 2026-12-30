# Archived historical scripts

These scripts document completed historical milestones and are archived for provenance only.
They are not supported entry points and may reference removed directories (`M8_AUTOMATION/`,
`M7_UNITY_INTEGRATION/`, etc.).

- `m8_validate_delivery.py` — historical M8 milestone report generator that wrote into the
  removed `M8_AUTOMATION/` tree. Use `../validate_workspace.py` for read-only current-workspace
  config/shared-project/export-project validation.
- `migrate_to_workspace.py` — one-shot M17 migration script that refused to run against a
  non-empty `workspace/`. Current workspace layout and project artifacts are managed by the
  CLI itself; keep historical copies untouched.

Archived files are kept byte-for-byte unchanged.
