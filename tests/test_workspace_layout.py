import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.core.util import workspace_root, json_hash, sha256_file, tree_manifest
from character_pipeline.configuration.config import load_config
from character_pipeline.runner import (
    StageContext, run_pipeline, STAGE_ORDER,
    WORK_PROFILE_CANDIDATE_ASSETS, WORK_PROFILE_FULL,
)
from character_pipeline.stages import validation as validation_stage
from character_pipeline.stages import discovery as discovery_stage, analysis as analysis_stage
from character_pipeline.add.costume import default_config_path
from character_pipeline.shared.shared_project import CANDIDATE_WORK_PROFILE, CANDIDATE_WORK_STAGES, WORK_CACHE_SCHEMA_VERSION, _prepare_work, _stage_required_artifacts, _work_cache_key, init_shared_project


class WorkspaceLayoutTests(unittest.TestCase):
    def test_workspace_root_override_and_env(self):
        with tempfile.TemporaryDirectory(prefix='wsroot_') as td:
            td = Path(td)
            old = os.environ.get('CHARACTER_PIPELINE_WORKSPACE')
            try:
                self.assertEqual(workspace_root(str(td / 'explicit')), (td / 'explicit').resolve())
                os.environ['CHARACTER_PIPELINE_WORKSPACE'] = str(td / 'envws')
                self.assertEqual(workspace_root(), (td / 'envws').resolve())
                self.assertEqual(workspace_root(str(td / 'explicit')), (td / 'explicit').resolve())
                self.assertEqual(default_config_path(Path(td) / 'whatever', 'costume_x'),
                                 (td / 'envws').resolve() / 'configs' / 'costume_x' / 'approved.json')
            finally:
                if old is None: os.environ.pop('CHARACTER_PIPELINE_WORKSPACE', None)
                else: os.environ['CHARACTER_PIPELINE_WORKSPACE'] = old

    @requires_fixtures
    def test_run_pipeline_workspace_writes_run_and_cache_split(self):
        cfg_path = FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json'
        with tempfile.TemporaryDirectory(prefix='runws_') as td:
            ws = Path(td) / 'workspace'
            def fake_stage_factory(sid):
                def run(ctx):
                    sd = ctx.stage_dir(sid)
                    sd.mkdir(parents=True, exist_ok=True)
                    (sd / 'report.json').write_text(json.dumps({'stage': sid, 'ok': True}) + '\n')
                    if sid == '08_validation':
                        (sd / 'static_validation.json').write_text(json.dumps({'status': 'PASSED'}) + '\n')
                return SimpleNamespace(run=run)
            with mock.patch('character_pipeline.runner._stage_module', side_effect=fake_stage_factory):
                m = run_pipeline(cfg_path, None, workspace=ws, run_id='r1', quiet=True)
            self.assertEqual(m['overall_status'], 'PASSED')
            costume = 'abe_nana_usamin_the_secret'
            run_dir = ws / 'runs' / costume / 'r1'
            cache_dir = ws / 'cache' / costume / 'r1'
            self.assertTrue((run_dir / 'run_manifest.json').is_file())
            self.assertTrue((run_dir / 'reports/01_discovery/report.json').is_file())
            self.assertTrue((run_dir / 'validation/static_validation.json').is_file())
            self.assertTrue((cache_dir / 'stages/01_discovery/report.json').is_file())
            manifest = json.loads((run_dir / 'run_manifest.json').read_text())
            self.assertEqual(manifest['run_dir'], str((ws / 'runs' / costume / 'r1').resolve()))
            self.assertEqual(manifest['cache_dir'], str((ws / 'cache' / costume / 'r1').resolve()))

    def test_init_shared_project_defaults_to_workspace_projects(self):
        with tempfile.TemporaryDirectory(prefix='wsinit_') as td:
            ws = Path(td) / 'workspace'
            rep = init_shared_project(workspace=ws)
            self.assertEqual(rep['status'], 'PASSED')
            self.assertTrue((ws / 'projects/shared_unity_project/Pipeline/shared_project.json').is_file())


@requires_fixtures
class WorkspaceStageValidationTests(unittest.TestCase):
    CFG_PATH = FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json'
    FIXTURE_RUN = FIXTURES / 'runs/m08_abe'
    FAKE_FP = {
        'config_hash': 'c' * 64, 'input_hash': 'i' * 64, 'tool_hash': 't' * 64,
        'tool_hashes': {}, 'fingerprint': 'f' * 64,
    }

    def setUp(self):
        self.assertTrue((self.FIXTURE_RUN / 'unity_project').is_dir(), 'fixture project missing')
        self.assertTrue((self.FIXTURE_RUN / 'stages/04_materials/materials.json').is_file(), 'fixture stage04 missing')

    def _populate_upstream(self, ctx):
        """Materialize fixture stage outputs into cache and project into run_dir like stages 01-07."""
        for sid in ('03_geometry', '04_materials', '05_animation'):
            dst = ctx.stage_dir(sid)
            if not dst.exists():
                shutil.copytree(self.FIXTURE_RUN / 'stages' / sid, dst)
        proj_dst = ctx.run_dir / 'unity_project'
        if not proj_dst.exists():
            shutil.copytree(self.FIXTURE_RUN / 'unity_project', proj_dst)

    def test_default_workspace_run_with_real_stage08_passes(self):
        def stage_factory(sid):
            if sid == '08_validation':
                return validation_stage
            def run(ctx):
                self._populate_upstream(ctx)
            return SimpleNamespace(run=run)

        with tempfile.TemporaryDirectory(prefix='ws_real_s8_') as td:
            ws = Path(td) / 'workspace'
            with mock.patch('character_pipeline.runner._stage_module', side_effect=stage_factory), \
                 mock.patch('character_pipeline.runner.compute_fingerprint', return_value=self.FAKE_FP):
                m = run_pipeline(self.CFG_PATH, None, workspace=ws, run_id='r1', quiet=True)
            self.assertEqual(m['overall_status'], 'PASSED', [s for s in m['stages'] if s['status'] != 'PASSED'])
            costume = 'abe_nana_usamin_the_secret'
            run_dir = ws / 'runs' / costume / 'r1'
            cache_dir = ws / 'cache' / costume / 'r1'
            self.assertFalse((run_dir / 'stages').exists())
            self.assertTrue((cache_dir / 'stages/08_validation/static_validation.json').is_file())
            validation_json = json.loads((run_dir / 'validation/static_validation.json').read_text())
            self.assertEqual(validation_json['status'], 'PASSED')
            manifest_on_disk = json.loads((run_dir / 'run_manifest.json').read_text())
            self.assertEqual(manifest_on_disk['output_manifest'], m['output_manifest'])
            prov = json.loads((cache_dir / 'stages/08_validation/provenance_summary.json').read_text())
            self.assertEqual(prov['stage_statuses']['04_materials']['status'], 'PASSED')
            self.assertEqual(prov['artifact_hashes']['canonical_mapping'],
                             sha256_file(cache_dir / 'stages/04_materials/material_slot_mapping.json'))

    def test_validate_only_uses_cache_stage_dirs(self):
        with tempfile.TemporaryDirectory(prefix='ws_val_only_') as td:
            td = Path(td)
            run_dir = td / 'runs/r1'
            cache_dir = td / 'cache/r1'
            shutil.copytree(self.FIXTURE_RUN / 'unity_project', run_dir / 'unity_project')
            shutil.copytree(self.FIXTURE_RUN / 'stages', cache_dir / 'stages')
            ctx = StageContext(load_config(self.CFG_PATH), run_dir, cache_dir)
            res = validation_stage.validate_only(ctx)
            self.assertEqual(res['status'], 'PASSED')
            self.assertTrue((run_dir / 'validation/static_validation.json').is_file())
            self.assertFalse((run_dir / 'stages').exists())

    def test_output_manifest_excludes_manifest_and_is_stable_on_resume(self):
        fail_once = {'failed': False}
        def stage_factory(sid):
            def run(ctx):
                if sid == '03_geometry' and not fail_once['failed']:
                    fail_once['failed'] = True
                    raise RuntimeError('injected stage failure')
                sd = ctx.stage_dir(sid)
                sd.mkdir(parents=True, exist_ok=True)
                (sd / 'report.json').write_text(json.dumps({'stage': sid, 'ok': True}) + '\n')
                if sid == '08_validation':
                    (sd / 'static_validation.json').write_text(json.dumps({'status': 'PASSED'}) + '\n')
            return SimpleNamespace(run=run)

        with tempfile.TemporaryDirectory(prefix='ws_resume_manifest_') as td:
            ws = Path(td) / 'workspace'
            with mock.patch('character_pipeline.runner._stage_module', side_effect=stage_factory), \
                 mock.patch('character_pipeline.runner.compute_fingerprint', return_value=self.FAKE_FP):
                first = run_pipeline(self.CFG_PATH, None, workspace=ws, run_id='r1', quiet=True)
                self.assertEqual(first['overall_status'], 'FAILED')
                resumed = run_pipeline(self.CFG_PATH, None, workspace=ws, run_id='r1', resume=True, quiet=True)
                no_op_resume = run_pipeline(self.CFG_PATH, None, workspace=ws, run_id='r1', resume=True, quiet=True)

            self.assertEqual(resumed['overall_status'], 'PASSED')
            run_dir = ws / 'runs/abe_nana_usamin_the_secret/r1'
            manifest_on_disk = json.loads((run_dir / 'run_manifest.json').read_text())
            self.assertNotIn('run_manifest.json', manifest_on_disk['output_manifest'])
            expected_manifest = tree_manifest(run_dir, exclude_dirs=('logs',), exclude_names=('run_manifest.json',), exclude_suffixes=('.tmp',))
            self.assertEqual(manifest_on_disk['output_manifest'], expected_manifest)
            self.assertIn('reports/01_discovery/report.json', manifest_on_disk['output_manifest'])
            self.assertEqual(no_op_resume['output_manifest'], resumed['output_manifest'])


class CandidateWorkProfileTests(unittest.TestCase):
    CFG_PATH = FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json'

    def _stage_factory(self, ran, profiles=None):
        def factory(sid):
            def run(ctx):
                ran.append(sid)
                if profiles is not None:
                    profiles.append(ctx.work_profile)
                sd = ctx.stage_dir(sid)
                sd.mkdir(parents=True, exist_ok=True)
                (sd / 'stage.txt').write_text(f'{sid}\n')
                for rel in _stage_required_artifacts(ctx.cfg, sid):
                    p = ctx.cache_dir / rel
                    if rel.endswith('proposed_unity') or '/dumps/character/' in rel:
                        p.mkdir(parents=True, exist_ok=True)
                        (p / 'artifact.json').write_text('{}\n')
                    else:
                        p.parent.mkdir(parents=True, exist_ok=True)
                        p.write_text(f'{sid}\n')
            return SimpleNamespace(run=run)
        return factory

    @requires_fixtures
    def test_stage_context_work_profile_defaults_and_validation(self):
        cfg = load_config(self.CFG_PATH)
        with tempfile.TemporaryDirectory(prefix='ctx_profile_') as td:
            td = Path(td)
            self.assertEqual(StageContext(cfg, td / 'run', td / 'cache').work_profile, WORK_PROFILE_FULL)
            self.assertEqual(StageContext(cfg, td / 'run', td / 'cache',
                                          work_profile=WORK_PROFILE_CANDIDATE_ASSETS).work_profile,
                             WORK_PROFILE_CANDIDATE_ASSETS)
            with self.assertRaises(ValueError):
                StageContext(cfg, td / 'run', td / 'cache', work_profile='unknown_profile')

    def _profile_stage_fixture(self, td, work_profile):
        char_root = td / 'char_src'; char_root.mkdir()
        (char_root / 'c_bundle.unity3d').write_bytes(b'char bundle payload')
        shader_root = td / 'shader_src'; shader_root.mkdir()
        (shader_root / 'shader_bundle_a.unity3d').write_bytes(b'shader a')
        (shader_root / 'shader_bundle_b.unity3d').write_bytes(b'shader b')
        cfg = {
            'run_name': 'profile_stage_test', '_path': 'profile_stage_test.json',
            'tools': {'assetstudio_executable': sys.executable, 'dotnet_root': '/usr/lib/dotnet'},
            'source': {
                'source_root': str(char_root), 'shared_shader_root': str(shader_root),
                'expected_bundles': ['c_bundle.unity3d'], 'expected_shared_shader_bundles': 2,
                'expected_total_bundles': 3, 'bundle_roles': {'c_bundle.unity3d': 'test_role'},
            },
        }
        cache_dir = td / 'cache'; run_dir = td / 'runs'
        ctx = StageContext(cfg, run_dir, cache_dir, work_profile=work_profile)
        sd1 = cache_dir / 'stages/01_discovery'
        sd1.mkdir(parents=True)
        calls = []

        def fake_run_command(cmd, **kwargs):
            calls.append(cmd)
            if '-m' in cmd and cmd[cmd.index('-m') + 1] == 'jsonDump':
                outdir = Path(cmd[cmd.index('-o') + 1])
                outdir.mkdir(parents=True, exist_ok=True)
                (outdir / 'asset.json').write_text('{}\n')
                return {'exit_code': 0, 'stdout': '', 'stderr': ''}
            mode = cmd[3]
            jpath = Path(cmd[cmd.index('--json') + 1])
            if mode == 'inspect':
                jpath.write_text(json.dumps({'summary': {'all_passed': True}}))
            else:
                outdir = Path(cmd[cmd.index('--output') + 1])
                outdir.mkdir(parents=True, exist_ok=True)
                (outdir / 'extracted.txt').write_text('x')
                jpath.write_text(json.dumps({'summary': {'all_passed': True}}))
            return {'exit_code': 0, 'stdout': '', 'stderr': ''}

        return cfg, cache_dir, ctx, calls, fake_run_command

    def test_candidate_profile_extracts_and_dumps_character_bundles_only(self):
        with tempfile.TemporaryDirectory(prefix='candidate_stages_') as td:
            td = Path(td)
            cfg, cache_dir, ctx, calls, fake_run = self._profile_stage_fixture(
                td, WORK_PROFILE_CANDIDATE_ASSETS)
            with mock.patch.object(discovery_stage, 'run_command', side_effect=fake_run), \
                 mock.patch.object(analysis_stage, 'run_command', side_effect=fake_run):
                disc = discovery_stage.run(ctx)
                an = analysis_stage.run(ctx)
            sd1 = cache_dir / 'stages/01_discovery'
            sd2 = cache_dir / 'stages/02_analysis'
            inspector_modes = [c[3] for c in calls if any('unity_bundle_inspector' in str(x) for x in c)]
            self.assertEqual(inspector_modes, ['inspect', 'extract'])
            dumps = [c for c in calls if '-m' in c and c[c.index('-m') + 1] == 'jsonDump']
            self.assertEqual(len(dumps), 1)
            self.assertIn('c_bundle.unity3d', str(dumps[0][1]))
            self.assertTrue(all('shader_bundle_' not in ' '.join(str(x) for x in c) for c in calls))
            self.assertTrue((sd1 / 'extracted/character/extracted.txt').exists())
            self.assertFalse((sd1 / 'extracted/shaders').exists())
            self.assertFalse((sd2 / 'dumps/shaders').exists())
            self.assertTrue((sd2 / 'dumps/character/c_bundle').is_dir())
            self.assertEqual(disc['bundle_counts'], {'character': 1, 'shaders': 2, 'total': 3})
            self.assertEqual(disc['reports']['shaders']['bundle_count'], 2)
            self.assertTrue(disc['reports']['shaders']['skipped'])
            self.assertEqual(disc['reports']['shaders']['skipped_for_work_profile'],
                             WORK_PROFILE_CANDIDATE_ASSETS)
            self.assertEqual(set(disc['extracted_roots']), {'character'})
            self.assertEqual(len(disc['bundles']), 3)
            self.assertEqual({b['group'] for b in disc['bundles']}, {'character', 'shaders'})
            self.assertEqual(disc['work_profile'], WORK_PROFILE_CANDIDATE_ASSETS)
            self.assertEqual(an['summary']['bundle_count'], 1)
            self.assertEqual(an['skipped_shader_bundle_count'], 2)
            self.assertEqual(an['skipped_groups'], ['shaders'])
            self.assertEqual(an['work_profile'], WORK_PROFILE_CANDIDATE_ASSETS)

    def test_discovery_skips_zero_shared_shader_bundles_group(self):
        with tempfile.TemporaryDirectory(prefix='zero_shaders_') as td:
            td = Path(td)
            char_root = td / 'char_src'; char_root.mkdir()
            (char_root / 'c_bundle.unity3d').write_bytes(b'char bundle payload')
            shader_root = td / 'shader_src'; shader_root.mkdir()
            cfg = {
                'run_name': 'zero_shader_test', '_path': 'zero_shader_test.json',
                'source': {
                    'source_root': str(char_root), 'shared_shader_root': str(shader_root),
                    'expected_bundles': ['c_bundle.unity3d'],
                    'expected_shared_shader_bundles': 0,
                    'expected_total_bundles': 1,
                    'bundle_roles': {'c_bundle.unity3d': 'test_role'},
                },
            }
            cache_dir = td / 'cache'; run_dir = td / 'runs'
            ctx = StageContext(cfg, run_dir, cache_dir)
            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                mode = cmd[3]
                jpath = Path(cmd[cmd.index('--json') + 1])
                if mode == 'inspect':
                    jpath.write_text(json.dumps({'summary': {'all_passed': True}}))
                else:
                    outdir = Path(cmd[cmd.index('--output') + 1])
                    outdir.mkdir(parents=True, exist_ok=True)
                    (outdir / 'c_bundle.unity3d').write_bytes(b'extracted')
                    jpath.write_text(json.dumps({'summary': {'all_passed': True}}))
                return {'exit_code': 0, 'stdout': '', 'stderr': ''}

            with mock.patch.object(discovery_stage, 'run_command', side_effect=fake_run):
                res = discovery_stage.run(ctx)
            self.assertEqual(res['status'], 'PASSED')
            self.assertEqual(res['bundle_counts'], {'character': 1, 'shaders': 0, 'total': 1})
            self.assertEqual(res['reports']['shaders']['bundle_count'], 0)
            self.assertIsNone(res['reports']['shaders']['inspect_summary'])
            self.assertTrue((cache_dir / 'stages/01_discovery/extracted/shaders').is_dir())
            # Only the character bundle is inspected/extracted.
            self.assertEqual(len(calls), 2)

    def test_full_profile_still_extracts_and_dumps_shared_shaders(self):
        with tempfile.TemporaryDirectory(prefix='full_stages_') as td:
            td = Path(td)
            cfg, cache_dir, ctx, calls, fake_run = self._profile_stage_fixture(
                td, WORK_PROFILE_FULL)
            with mock.patch.object(discovery_stage, 'run_command', side_effect=fake_run), \
                 mock.patch.object(analysis_stage, 'run_command', side_effect=fake_run):
                disc = discovery_stage.run(ctx)
                an = analysis_stage.run(ctx)
            sd1 = cache_dir / 'stages/01_discovery'
            sd2 = cache_dir / 'stages/02_analysis'
            inspector_modes = [c[3] for c in calls if any('unity_bundle_inspector' in str(x) for x in c)]
            self.assertEqual(inspector_modes, ['inspect', 'extract', 'inspect', 'extract'])
            dumps = [c for c in calls if '-m' in c and c[c.index('-m') + 1] == 'jsonDump']
            self.assertEqual(len(dumps), 3)
            self.assertTrue((sd1 / 'extracted/shaders').is_dir())
            self.assertTrue((sd2 / 'dumps/shaders/shader_bundle_a').is_dir())
            self.assertTrue((sd2 / 'dumps/shaders/shader_bundle_b').is_dir())
            self.assertEqual(disc['bundle_counts'], {'character': 1, 'shaders': 2, 'total': 3})
            self.assertEqual(set(disc['extracted_roots']), {'character', 'shaders'})
            self.assertNotIn('work_profile', disc)
            self.assertEqual(an['summary']['bundle_count'], 3)
            self.assertNotIn('skipped_groups', an)
            self.assertNotIn('work_profile', an)

    @requires_fixtures
    def test_candidate_work_runs_stages_01_to_05_and_reuses_cache(self):
        cfg = load_config(self.CFG_PATH)
        ran = []
        profiles = []
        with tempfile.TemporaryDirectory(prefix='candidate_work_') as td:
            work = Path(td) / 'work'
            with mock.patch('character_pipeline.runner._stage_module',
                            side_effect=self._stage_factory(ran, profiles)):
                first = _prepare_work(cfg, work)
                second = _prepare_work(cfg, work)
            self.assertFalse(first['cache_hit'])
            self.assertTrue(second['cache_hit'])
            self.assertEqual(ran, list(CANDIDATE_WORK_STAGES))
            self.assertEqual(profiles, [WORK_PROFILE_CANDIDATE_ASSETS] * len(CANDIDATE_WORK_STAGES))
            self.assertEqual(list(CANDIDATE_WORK_STAGES),
                             ['01_discovery', '02_analysis', '03_geometry', '04_materials', '05_animation'])
            self.assertIn('06_blender', STAGE_ORDER)
            self.assertEqual(set(first['stages']), set(CANDIDATE_WORK_STAGES))
            for sid in CANDIDATE_WORK_STAGES:
                self.assertTrue((work / 'stages' / sid / 'status.json').is_file())
            self.assertFalse((work / 'stages' / '06_blender').exists())
            marker = json.loads((work / 'stages_cache.json').read_text())
            self.assertEqual(marker['schema_version'], WORK_CACHE_SCHEMA_VERSION)
            self.assertEqual(marker['work_profile'], CANDIDATE_WORK_PROFILE)
            self.assertEqual(marker['cache_key'], _work_cache_key(cfg))
            self.assertEqual(set(marker['stages']), set(CANDIDATE_WORK_STAGES))

    @requires_fixtures
    def test_stale_six_stage_or_unprofiled_marker_cannot_hit_candidate_cache(self):
        cfg = load_config(self.CFG_PATH)
        current_key = _work_cache_key(cfg)
        legacy_stages = ('01_discovery', '02_analysis', '03_geometry', '04_materials',
                         '05_animation', '06_blender')
        legacy_markers = [
            {'schema_version': 1, 'cache_key': 'legacy-key',
             'stages': {sid: 'PASSED' for sid in legacy_stages}},
            {'schema_version': 1, 'work_profile': CANDIDATE_WORK_PROFILE, 'cache_key': current_key,
             'stages': {sid: 'PASSED' for sid in legacy_stages}},
            {'schema_version': WORK_CACHE_SCHEMA_VERSION, 'work_profile': 'full', 'cache_key': current_key,
             'stages': {sid: 'PASSED' for sid in legacy_stages}},
            {'cache_key': current_key, 'stages': {sid: 'PASSED' for sid in legacy_stages}},
        ]
        for marker_data in legacy_markers:
            with self.subTest(marker=marker_data):
                ran = []
                with tempfile.TemporaryDirectory(prefix='candidate_legacy_') as td:
                    work = Path(td) / 'work'
                    for sid in legacy_stages:
                        sdir = work / 'stages' / sid
                        sdir.mkdir(parents=True)
                        (sdir / 'status.json').write_text(json.dumps({'stage': sid, 'status': 'PASSED'}))
                        (sdir / 'legacy.txt').write_text('old\n')
                    (work / 'stages_cache.json').write_text(json.dumps(marker_data))
                    with mock.patch('character_pipeline.runner._stage_module',
                                    side_effect=self._stage_factory(ran)):
                        result = _prepare_work(cfg, work)
                    self.assertFalse(result['cache_hit'])
                    self.assertEqual(ran, list(CANDIDATE_WORK_STAGES))
                    self.assertFalse((work / 'stages' / '06_blender').exists())
                    self.assertFalse((work / 'stages' / '04_materials' / 'legacy.txt').exists())

    @requires_fixtures
    def test_candidate_cache_key_covers_schema_profile_and_stage_list(self):
        cfg = load_config(self.CFG_PATH)
        with mock.patch('character_pipeline.shared.shared_project._pipeline_code_digest', return_value='code'):
            base = _work_cache_key(cfg)
            with mock.patch('character_pipeline.shared.shared_project.WORK_CACHE_SCHEMA_VERSION',
                            WORK_CACHE_SCHEMA_VERSION + 1):
                self.assertNotEqual(_work_cache_key(cfg), base)
            with mock.patch('character_pipeline.shared.shared_project.CANDIDATE_WORK_PROFILE', 'other_profile'):
                self.assertNotEqual(_work_cache_key(cfg), base)
            with mock.patch('character_pipeline.shared.shared_project.CANDIDATE_WORK_STAGES',
                            CANDIDATE_WORK_STAGES + ('06_blender',)):
                self.assertNotEqual(_work_cache_key(cfg), base)
            self.assertEqual(_work_cache_key(cfg), base)


if __name__ == '__main__':
    unittest.main()
