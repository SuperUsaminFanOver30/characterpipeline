"""Shared Unity project: public facade over internal shared-project modules.

All state written by this package is separate from legacy standalone runs. Existing
configs/results/projects are never rewritten.
"""
from __future__ import annotations

from character_pipeline.configuration.config import load_config
from character_pipeline.core.util import sha256_file, write_json

from character_pipeline.shared.shared_common import SHARED_NAMESPACE, SHARED_CODE_ROOT, SHARED_PAYLOAD_VERSION, PREFAB_LAYOUT_VERSION, UNITY_AVATAR_SETUP_VERSION, UNITY_AVATAR_SETUP_CODE_DIR, SHARED_FEATURES, CANDIDATE_WORK_PROFILE, CANDIDATE_WORK_STAGES, WORK_CACHE_SCHEMA_VERSION, SOURCE_SNAPSHOT_FILENAME, SOURCE_SNAPSHOT_SCHEMA_VERSION, SHARED_STATE_DIR, SHARED_MANIFEST, COSTUME_MANIFEST_DIR, MIGRATION_DIR, VALIDATION_REPORT, UPGRADE_BACKUP_DIR, STAGING_DIR, DEFAULT_SHARED_TEMPLATES, UNITY_IGNORED_DIRS, UNITY_IGNORED_FILES, FOLDER_META_KIND, STATUS_VALUES, SharedProjectError, _fail, _sha_bytes, _rel, _project_path, unity_lock_path, assert_not_locked, _project_mutation_lock, _shared_state_digest, _require_initialized, _is_folder_meta, _extract_guid
from character_pipeline.shared.shared_manifests import shared_costume_id, resolve_variants, shared_file_guid, costume_guid, folder_guid, build_shared_payload, _shared_payload_digest, _write_folder_metas, _clean_editor_build_settings
from character_pipeline.shared.shared_snapshot import ProjectSnapshot as _ProjectSnapshotImpl, _project_files, _classify_forbidden, check_project_drift, _drift_error_message, _assert_clean_drift, _all_meta_guids, _resources_keys, _read_manifests, _read_migrations, _existing_registry, _preflight_collisions, _collision_error
from character_pipeline.shared.shared_work_cache import _pipeline_code_digest, source_snapshot_manifest, _source_snapshot_ready, _clear_seeded_candidate_outputs, promote_source_snapshot, _stage_code_hash, _payload_hash, _stage_required_artifacts, _stage_cache_key, _artifact_present, _stage_status_passed, _stage_artifacts_ok, _overall_cache_hit, _work_cache_key as _work_cache_key_impl, _prepare_work
from character_pipeline.shared.shared_candidate import _write_with_meta, _legacy_archive_roots, _find_legacy_project as _find_legacy_project_impl, _build_migration_record as _build_migration_record_impl, _build_costume_candidate, config_hash_for_manifest, _atomic_write_bytes, _copy_stream, _atomic_copy_file, _store_candidate_bytes, _store_candidate_file, _validate_candidate_config, _diff_file_sets, _candidate_staging_dir
from character_pipeline.shared.shared_validation import VALIDATION_CACHE_SCHEMA_VERSION, _check_status, _validator_semantic_cache_version, _semantic_validation_cache_key as _semantic_validation_cache_key_impl, _default_validation_cache_path, _load_validation_cache, _save_validation_cache, validate_shared_project as _validate_shared_project_impl
from character_pipeline.shared.shared_transactions import init_shared_project as _init_shared_project, _init_shared_project_impl, _backup_costume_state, _restore_costume_state, shared_sync as _shared_sync_impl, shared_remove as _shared_remove, _shared_remove_impl, _backup_dirs, _next_backup_id, _plan_payload_diff, shared_upgrade as _shared_upgrade, _shared_upgrade_impl, shared_prefab_migrate as _shared_prefab_migrate_impl, shared_avatar_setup as _shared_avatar_setup_impl, shared_validate as _shared_validate_impl


class ProjectSnapshot(_ProjectSnapshotImpl):
    """Facade snapshot using this module's patchable sha256_file helper."""

    def sha256(self, rel: str) -> str:
        if rel not in self._sha:
            self._sha[rel] = sha256_file(self._paths[rel])
        return self._sha[rel]


def _work_cache_key(cfg: dict, *, source_manifest=None, tool_identities=None, tool_cache=None) -> str:
    return _work_cache_key_impl(
        cfg, source_manifest=source_manifest, tool_identities=tool_identities,
        tool_cache=tool_cache, schema_version=WORK_CACHE_SCHEMA_VERSION,
        work_profile=CANDIDATE_WORK_PROFILE, candidate_stages=CANDIDATE_WORK_STAGES)


def _find_legacy_project(run_name: str):
    return _find_legacy_project_impl(run_name, legacy_roots_fn=_legacy_archive_roots)


def _build_migration_record(cfg: dict, cid: str, candidate: dict, shared_manifest: dict) -> dict:
    return _build_migration_record_impl(
        cfg, cid, candidate, shared_manifest, legacy_roots_fn=_legacy_archive_roots)


def _semantic_validation_cache_key(manifest: dict, shared_payload_digest: str, *,
                                   config_hash: str | None = None) -> str:
    return _semantic_validation_cache_key_impl(
        manifest, shared_payload_digest, config_hash=config_hash,
        validator_version_fn=_validator_semantic_cache_version)


def validate_shared_project(project, *, costume_id: str | None = None, write_report: bool = False,
                            snapshot=None, use_validation_cache: bool = False,
                            validation_cache_path=None) -> dict:
    return _validate_shared_project_impl(
        project, costume_id=costume_id, write_report=write_report, snapshot=snapshot,
        use_validation_cache=use_validation_cache, validation_cache_path=validation_cache_path,
        load_config_fn=load_config, cache_key_fn=_semantic_validation_cache_key)


def init_shared_project(project=None, *, templates_root=None, workspace=None) -> dict:
    return _init_shared_project(project, templates_root=templates_root, workspace=workspace)


def shared_sync(project=None, config=None, *, work_dir=None, plan=False, reuse_work_dir=True,
                use_m15_runtime_clips=False, workspace=None, run_id='shared',
                use_validation_cache=False, validation_cache_path=None) -> dict:
    return _shared_sync_impl(
        project, config, work_dir=work_dir, plan=plan, reuse_work_dir=reuse_work_dir,
        use_m15_runtime_clips=use_m15_runtime_clips, workspace=workspace, run_id=run_id,
        use_validation_cache=use_validation_cache, validation_cache_path=validation_cache_path,
        prepare_work_fn=_prepare_work, validate_shared_project_fn=validate_shared_project,
        write_json_fn=write_json, build_migration_fn=_build_migration_record)


def shared_remove(project=None, costume_id: str = None, *, workspace=None) -> dict:
    return _shared_remove(
        project, costume_id, workspace=workspace,
        validate_shared_project_fn=validate_shared_project, write_json_fn=write_json)


def shared_upgrade(project=None, *, action: str = 'plan', templates_root=None,
                   backup_id: str | None = None, workspace=None) -> dict:
    return _shared_upgrade(
        project, action=action, templates_root=templates_root, backup_id=backup_id,
        workspace=workspace, validate_shared_project_fn=validate_shared_project,
        write_json_fn=write_json)


def shared_prefab_migrate(project=None, *, action: str = 'plan', unity=None, timeout: int = 1800,
                          workspace=None) -> dict:
    return _shared_prefab_migrate_impl(
        project, action=action, unity=unity, timeout=timeout, workspace=workspace,
        validate_shared_project_fn=validate_shared_project, write_json_fn=write_json)


def shared_avatar_setup(project=None, *, action: str = 'plan', unity=None, timeout: int = 1800,
                        force: bool = False, workspace=None) -> dict:
    return _shared_avatar_setup_impl(
        project, action=action, unity=unity, timeout=timeout, force=force, workspace=workspace,
        validate_shared_project_fn=validate_shared_project, write_json_fn=write_json)


def shared_validate(project=None, *, costume_id=None, workspace=None, use_validation_cache=False,
                    validation_cache_path=None) -> dict:
    return _shared_validate_impl(
        project, costume_id=costume_id, workspace=workspace,
        use_validation_cache=use_validation_cache, validation_cache_path=validation_cache_path,
        validate_shared_project_fn=validate_shared_project)
