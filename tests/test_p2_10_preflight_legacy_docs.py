import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.add import costume as M15
from character_pipeline.add import assets as E
from character_pipeline.shared import shared_project as SP
from character_pipeline.configuration.config import load_config


def _snapshot(root: Path):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob('*')) if p.is_file()}


@requires_fixtures
class StagedExportPreflightTests(unittest.TestCase):
    CID = 'tada_riina_dear_my_music'

    def test_staged_export_candidate_matches_in_memory_and_retains_no_content(self):
        cfg = load_config(FIXTURES / 'configs/riina_hq_only.json')
        variants = SP.resolve_variants(cfg)
        shared_files = E.needed_shared_shader_files(cfg, set(variants['active_variants']))
        work = FIXTURES / 'work' / self.CID
        mem = E.build_export_candidate(cfg, work, self.CID, variants, shared_files,
                                       runtime_clips=True, staging_dir=None)
        with tempfile.TemporaryDirectory(prefix='p210_expstage_') as td:
            stage = Path(td) / 'stage'
            staged = E.build_export_candidate(cfg, work, self.CID, variants, shared_files,
                                              runtime_clips=True, staging_dir=stage)
            self.assertEqual(staged['staging_dir'], stage)
            for key in ('manifest_files', 'models', 'materials', 'textures', 'animations',
                        'mapping_variants', 'shared_shader_files', 'active_variants',
                        'variant_profile_label', 'base_variant_status', 'variant_states'):
                self.assertEqual(staged[key], mem[key], key)
            self.assertTrue(staged['files'])
            for rel, rec in staged['files'].items():
                self.assertNotIn('content', rec, rel)
                path = stage / rel
                self.assertTrue(path.is_file(), rel)
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),
                                 staged['manifest_files'][rel]['sha256'], rel)
            for rel, rec in mem['files'].items():
                self.assertEqual((stage / rel).read_bytes(), rec['content'], rel)

    def _args(self, td: Path, target: Path, ws: Path):
        variants = {'active_variants': ['hq'], 'variant_profile_label': 'BASE_DISABLED',
                    'base_variant_status': 'BASE_DISABLED', 'variant_states': {}}
        return dict(
            target=target, cfg={'source': {}}, shared_id='c_test', variants=variants,
            profile='standard', source_path=td, config_path=td / 'cfg.json', reused=True,
            decisions={}, approvals=[], warnings=[], pipeline_info={'pipeline': 'built-in'},
            preflight={}, overwrite=True, approve_shader_upgrade=False,
            work_dir=td / 'work', workspace=ws, run_id='r1',
        )

    def test_actual_candidate_preflight_blocks_path_and_guid_collisions_before_delete(self):
        with tempfile.TemporaryDirectory(prefix='p210_preflight_') as td:
            td = Path(td)
            ws = td / 'ws'
            for kind in ('path', 'guid'):
                with self.subTest(kind=kind):
                    target = td / f'export_{kind}'
                    old = target / E.EXPORT_ROOT / 'c_test' / 'Models/old.fbx'
                    old.parent.mkdir(parents=True)
                    old.write_bytes(b'original-old')
                    other = target / 'Assets/Other/Blocked.txt'
                    other.parent.mkdir(parents=True)
                    other.write_text('blocked\n')
                    candidate_files = {
                        f'{E.EXPORT_ROOT}/c_test/Models/new.fbx': {'content': b'new-bytes'},
                    }
                    if kind == 'path':
                        candidate_files['Assets/Other/Blocked.txt'] = {'content': b'collide'}
                        expected_code = 'PATH_COLLISION'
                    else:
                        guid = 'a' * 32
                        (target / 'Assets/Other/Blocked.txt.meta').write_text(
                            'fileFormatVersion: 2\nguid: ' + guid + '\n')
                        candidate_files[f'{E.EXPORT_ROOT}/c_test/Models/new.fbx.meta'] = {
                            'content': ('fileFormatVersion: 2\nguid: ' + guid + '\n').encode()
                        }
                        expected_code = 'GUID_COLLISION'
                    candidate = {
                        'files': candidate_files,
                        'models': {}, 'materials': [], 'textures': {}, 'animations': [],
                    }
                    before = _snapshot(target)
                    args = self._args(td, target, ws)
                    with mock.patch('character_pipeline.add.costume._prepare_work', return_value={'cache_hit': True}), \
                         mock.patch.object(E, 'needed_shared_shader_files', return_value={}), \
                         mock.patch.object(E, 'inspect_shared_shader_folder', return_value={'actions': [], 'conflicts': []}), \
                         mock.patch.object(E, 'build_export_candidate', return_value=candidate):
                        with self.assertRaises(M15.M15Error) as ctx:
                            M15._execute_export(**args)
                    codes = [b.get('code') for b in ctx.exception.blockers]
                    self.assertIn(expected_code, codes)
                    self.assertEqual(_snapshot(target), before)
                    self.assertEqual(old.read_bytes(), b'original-old')
                    self.assertEqual(list((ws / 'cache/c_test').glob('.export_candidate_*')), [])


class SharedIdAndLegacyMigrationTests(unittest.TestCase):
    @requires_fixtures
    def test_shared_id_is_derived_and_schema_rejects_dead_override_keys(self):
        raw = json.loads((FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json').read_text())
        with tempfile.TemporaryDirectory(prefix='p210_sid_') as td:
            td = Path(td)
            for section in ('names', 'unity'):
                bad = json.loads(json.dumps(raw))
                bad[section]['shared_id'] = 'custom_id'
                p = td / f'{section}.json'
                p.write_text(json.dumps(bad))
                with self.assertRaisesRegex(ValueError, 'unknown keys'):
                    load_config(p)
        cfg = {'character': {'slug': 'test-character'}, 'costume': {'slug': 'test-costume'},
               'names': {'shared_id': 'ignored_dead_key'}, 'unity': {'shared_id': 'ignored_too'}}
        self.assertEqual(SP.shared_costume_id(cfg), 'test_character_test_costume')

    def test_legacy_lookup_uses_archive_roots_and_reports_unavailable_explicitly(self):
        with tempfile.TemporaryDirectory(prefix='p210_legacy_') as td:
            td = Path(td)
            archive = td / 'history'
            legacy = archive / 'M10_AUTOMATION/runs/run_found/unity_project/Assets'
            legacy.mkdir(parents=True)
            old_guid = '1' * 32
            (legacy / 'Foo.cs.meta').write_text('fileFormatVersion: 2\nguid: ' + old_guid + '\n')
            cfg = {'run_name': 'run_found',
                   'character': {'slug': 'cid'}, 'costume': {'slug': 'co'},
                   'names': {'namespace': 'M8Prototype', 'controller_guid_prefix': 'p',
                             'animation_guid_prefix': 'a', 'pose_guid_prefix': 's',
                             'controller_class': 'Ctrl', 'builder_class': 'Bld'}}
            candidate = {'files': {
                'Assets/Characters/cid/Scripts/Foo.cs.meta': {'guid': '2' * 32, 'kind': 'meta'},
            }}
            with mock.patch.object(SP, '_legacy_archive_roots', return_value=[archive]):
                rec = SP._build_migration_record(cfg, 'cid', candidate, {'shared_payload': {}})
                self.assertEqual(rec['legacy_project_status'], 'FOUND')
                self.assertEqual(rec['legacy_project'], 'history/M10_AUTOMATION/runs/run_found/unity_project'
                                 if archive.is_relative_to(ROOT) else str(legacy.parent))
                self.assertEqual(rec['legacy_guid_mapping_status'], 'AVAILABLE')
                self.assertEqual(rec['legacy_guid_count'], 1)
                self.assertEqual(rec['legacy_to_shared_guid_mapping'][old_guid], '2' * 32)
                self.assertEqual(rec['legacy_project_search_roots'], [str(archive)])
                missing_cfg = dict(cfg, run_name='run_missing')
                missing = SP._build_migration_record(missing_cfg, 'cid', candidate, {'shared_payload': {}})
                self.assertEqual(missing['legacy_project_status'], 'UNAVAILABLE')
                self.assertEqual(missing['legacy_guid_mapping_status'], 'UNAVAILABLE')
                self.assertIn('run_missing', missing['legacy_guid_mapping_unavailable_reason'])
                self.assertEqual(missing['legacy_project_search_roots'], [str(archive)])
                self.assertIsNone(missing['legacy_project'])


class WorkspaceValidatorScriptTests(unittest.TestCase):
    @requires_fixtures
    def test_validate_workspace_script_and_readme_smoke(self):
        script = PIPELINE_DIR / 'scripts/validate_workspace.py'
        self.assertTrue(script.is_file())
        self.assertTrue((PIPELINE_DIR / 'scripts/archive/m8_validate_delivery.py').is_file())
        self.assertTrue((PIPELINE_DIR / 'scripts/archive/migrate_to_workspace.py').is_file())
        readme = (PIPELINE_DIR / 'README.md').read_text()
        self.assertIn('scripts/validate_workspace.py', readme)
        self.assertNotIn('python3 tools/character_pipeline/scripts/m8_validate_delivery.py', readme)
        with tempfile.TemporaryDirectory(prefix='p210_wsval_') as td:
            ws = Path(td) / 'workspace'
            (ws / 'configs').mkdir(parents=True)
            shutil.copy2(FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json',
                         ws / 'configs/approved.json')
            SP.init_shared_project(ws / 'projects/shared_unity_project')
            (ws / 'projects/export_project/Assets').mkdir(parents=True)
            res = subprocess.run([sys.executable, '-B', str(script), '--workspace', str(ws)],
                                 capture_output=True, text=True, timeout=120,
                                 env={**__import__('os').environ,
                                      'PYTHONDONTWRITEBYTECODE': '1'})
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out['status'], 'PASSED')
            self.assertEqual(out['counts'], {'configs': 1, 'configs_ready': 1,
                                             'shared_project_validated': True,
                                             'export_project_validated': True})
            # An unresolved human-review config makes the workspace validator fail.
            bad = json.loads((FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json').read_text())
            bad['animation']['representative_clips'] = ['__REQUIRES_HUMAN_REVIEW__clip']
            (ws / 'configs/not_ready.json').write_text(json.dumps(bad))
            res2 = subprocess.run([sys.executable, '-B', str(script), '--workspace', str(ws)],
                                  capture_output=True, text=True, timeout=120,
                                  env={**__import__('os').environ,
                                       'PYTHONDONTWRITEBYTECODE': '1'})
            self.assertEqual(res2.returncode, 1)
            out2 = json.loads(res2.stdout)
            self.assertEqual(out2['status'], 'FAILED')
            self.assertEqual(out2['configs']['configs/not_ready.json']['status'], 'NOT_READY')


if __name__ == '__main__':
    unittest.main()
