import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.shared import shared_candidate, shared_common, shared_manifests
from character_pipeline.shared import shared_snapshot, shared_transactions, shared_validation
from character_pipeline.shared import shared_work_cache
from character_pipeline.shared import shared_project as SP


class SharedProjectFacadeTests(unittest.TestCase):
    def test_facade_reexports_internal_symbols_and_public_entrypoints(self):
        self.assertIs(SP.SharedProjectError, shared_common.SharedProjectError)
        self.assertIs(SP._fail, shared_common._fail)
        self.assertIs(SP.resolve_variants, shared_manifests.resolve_variants)
        self.assertIs(SP.build_shared_payload, shared_manifests.build_shared_payload)
        self.assertIs(SP._shared_payload_digest, shared_manifests._shared_payload_digest)
        self.assertIs(SP.check_project_drift, shared_snapshot.check_project_drift)
        self.assertIs(SP._preflight_collisions, shared_snapshot._preflight_collisions)
        self.assertIs(SP._read_manifests, shared_snapshot._read_manifests)
        self.assertIs(SP._prepare_work, shared_work_cache._prepare_work)
        self.assertIs(SP.source_snapshot_manifest, shared_work_cache.source_snapshot_manifest)
        self.assertIs(SP._stage_required_artifacts, shared_work_cache._stage_required_artifacts)
        self.assertIs(SP.promote_source_snapshot, shared_work_cache.promote_source_snapshot)
        self.assertIs(SP._build_costume_candidate, shared_candidate._build_costume_candidate)
        self.assertIs(SP._atomic_copy_file, shared_candidate._atomic_copy_file)
        self.assertIs(SP._validator_semantic_cache_version,
                      shared_validation._validator_semantic_cache_version)
        self.assertIs(SP._load_validation_cache, shared_validation._load_validation_cache)
        self.assertIs(SP._init_shared_project_impl, shared_transactions._init_shared_project_impl)
        self.assertIs(SP._shared_remove_impl, shared_transactions._shared_remove_impl)
        self.assertIs(SP._shared_upgrade_impl, shared_transactions._shared_upgrade_impl)
        self.assertTrue(issubclass(SP.ProjectSnapshot, shared_snapshot.ProjectSnapshot))
        self.assertIsNot(SP.ProjectSnapshot, shared_snapshot.ProjectSnapshot)
        # Public wrappers remain callable and route through facade module globals.
        for name in ('init_shared_project', '_work_cache_key', '_find_legacy_project',
                     '_build_migration_record', '_semantic_validation_cache_key',
                     'validate_shared_project', 'shared_sync', 'shared_remove',
                     'shared_upgrade', 'shared_validate'):
            self.assertTrue(hasattr(SP, name), name)
        self.assertIsNot(SP._work_cache_key, shared_work_cache._work_cache_key)
        self.assertIsNot(SP._build_migration_record, shared_candidate._build_migration_record)
        self.assertIsNot(SP.validate_shared_project, shared_validation.validate_shared_project)
        self.assertIsNot(SP.shared_sync, shared_transactions.shared_sync)
        self.assertIsNot(SP.shared_remove, shared_transactions.shared_remove)
        self.assertIsNot(SP.shared_upgrade, shared_transactions.shared_upgrade)
        self.assertIsNot(SP.shared_validate, shared_transactions.shared_validate)
        self.assertIsNot(SP.init_shared_project, shared_transactions.init_shared_project)
        for name in ('SHARED_NAMESPACE', 'SHARED_CODE_ROOT', 'SHARED_PAYLOAD_VERSION',
                     'CANDIDATE_WORK_PROFILE', 'CANDIDATE_WORK_STAGES',
                     'WORK_CACHE_SCHEMA_VERSION', 'SOURCE_SNAPSHOT_FILENAME',
                     'SOURCE_SNAPSHOT_SCHEMA_VERSION', 'SHARED_MANIFEST',
                     'COSTUME_MANIFEST_DIR', 'MIGRATION_DIR', 'VALIDATION_REPORT',
                     'UPGRADE_BACKUP_DIR', 'STAGING_DIR', 'DEFAULT_SHARED_TEMPLATES',
                     'UNITY_IGNORED_DIRS', 'FOLDER_META_KIND', 'STATUS_VALUES',
                     'VALIDATION_CACHE_SCHEMA_VERSION', 'load_config', 'write_json',
                     'sha256_file'):
            self.assertTrue(hasattr(SP, name), name)
        self.assertEqual(SP.CANDIDATE_WORK_PROFILE, shared_common.CANDIDATE_WORK_PROFILE)
        self.assertEqual(SP.CANDIDATE_WORK_STAGES, shared_common.CANDIDATE_WORK_STAGES)
        self.assertEqual(SP.WORK_CACHE_SCHEMA_VERSION, shared_common.WORK_CACHE_SCHEMA_VERSION)

    def test_facade_wrapper_hooks_are_patchable_at_legacy_module_attributes(self):
        # Dynamic facade lookups keep existing monkeypatch-style tests working.
        manifest = {'config_hash': 'abc'}
        with mock.patch.object(SP, '_validator_semantic_cache_version', return_value='version-a'):
            key_a = SP._semantic_validation_cache_key(manifest, 'payload')
        with mock.patch.object(SP, '_validator_semantic_cache_version', return_value='version-b'):
            key_b = SP._semantic_validation_cache_key(manifest, 'payload')
        self.assertNotEqual(key_a, key_b)

        import tempfile
        with tempfile.TemporaryDirectory(prefix='p26_legacy_') as td:
            td = Path(td)
            legacy = td / 'M1_AUTOMATION/runs/run_name/unity_project'
            legacy.mkdir(parents=True)
            with mock.patch.object(SP, '_legacy_archive_roots', return_value=[td]):
                self.assertEqual(SP._find_legacy_project('run_name'), legacy)

            payload = td / 'payload.txt'
            payload.write_text('payload')
            from character_pipeline.core.util import sha256_file, write_json
            self.assertIs(SP.write_json, write_json)
            self.assertIs(SP.sha256_file, sha256_file)
            with mock.patch.object(SP, 'sha256_file', return_value='patched-hash'):
                snap = SP.ProjectSnapshot(td)
                self.assertEqual(snap.sha256('payload.txt'), 'patched-hash')


if __name__ == '__main__':
    unittest.main()
