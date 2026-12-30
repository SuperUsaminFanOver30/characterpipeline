import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
TEMPLATES = TEMPLATES_ROOT / 'shaders'
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.source import shader_registry
from character_pipeline.runner import StageContext, WORK_PROFILE_CANDIDATE_ASSETS
from character_pipeline.stages import analysis as analysis_stage
from character_pipeline.stages import materials as materials_stage
from character_pipeline.core.util import write_json


class MaterialIndexingTests(unittest.TestCase):
    def test_index_material_dumps_scans_once_and_parses_matched_files_once(self):
        with tempfile.TemporaryDirectory(prefix='p22_mats_') as td:
            dump_dir = Path(td) / 'dump'
            dump_dir.mkdir()
            (dump_dir / 'M_A @11.json').write_text(json.dumps({'m_Name': 'M_A', 'v': 1}))
            (dump_dir / 'M_A @99.json').write_text(json.dumps({'m_Name': 'M_A', 'v': 2}))
            (dump_dir / 'Other @1.json').write_text('{not valid json')
            real_read = materials_stage.read_json
            reads = []

            def counting_read(path):
                reads.append(Path(path).name)
                return real_read(path)

            plans = [
                {'name': 'M_A', 'source_path_id': 11},
                {'name': 'M_A', 'source_path_id': 11},
                {'name': 'M_A', 'source_path_id': 77},
            ]
            with mock.patch.object(materials_stage, 'read_json', side_effect=counting_read):
                index = materials_stage._index_material_dumps(dump_dir, plans)
            self.assertEqual(set(index), {('M_A', 11), ('M_A', 77)})
            self.assertEqual(index[('M_A', 11)][0].name, 'M_A @11.json')
            self.assertEqual(index[('M_A', 11)][1]['v'], 1)
            self.assertEqual(index[('M_A', 77)][0].name, 'M_A @11.json')
            self.assertEqual(Counter(reads), Counter({'M_A @11.json': 1}))
            with self.assertRaisesRegex(RuntimeError, r'material dump not found: M_Missing @5'):
                materials_stage._index_material_dumps(dump_dir, [{'name': 'M_Missing', 'source_path_id': 5}])

    def test_index_exported_pngs_maps_path_ids(self):
        paths = [Path('tx_a @-12.png'), Path('tx_b @34.png'), Path('noat.png'), Path('readme.txt')]
        index = materials_stage._index_exported_pngs(paths)
        self.assertEqual({k: [p.name for p in v] for k, v in index.items()},
                         {'-12': ['tx_a @-12.png'], '34': ['tx_b @34.png']})

    def test_make_material_yaml_reuses_pre_sanitized_values_and_matches_default(self):
        mat = {
            'm_Name': 'M_Test',
            'm_SavedProperties': {
                'm_TexEnvs': [],
                'm_Floats': [{'Key': '_Cutoff', 'Value': 0.5}],
                'm_Colors': [{'Key': '_Color', 'Value': {'r': 1, 'g': 0, 'b': 0, 'a': 1}}],
            },
        }
        floats, colors, _conversions = materials_stage.sanitize_material_saved_properties(mat)
        default_yaml = materials_stage._make_material_yaml(mat, [], {}, 'b' * 32, {})
        with mock.patch.object(materials_stage, 'sanitize_material_saved_properties',
                               side_effect=AssertionError('sanitizer should not run again')):
            reused_yaml = materials_stage._make_material_yaml(
                mat, [], {}, 'b' * 32, {}, sanitized=(floats, colors))
        self.assertEqual(reused_yaml, default_yaml)


class RegistryCacheTests(unittest.TestCase):
    def test_registry_and_builtin_lines_cache_are_reused(self):
        self.assertTrue((TEMPLATES / 'shader_registry.json').is_file())
        r1 = shader_registry.load_registry(TEMPLATES)
        r2 = shader_registry.load_registry(TEMPLATES)
        self.assertIs(r1, r2)
        lines = shader_registry.builtin_material_shader_lines(TEMPLATES)
        with mock.patch.object(shader_registry, 'load_registry',
                               side_effect=AssertionError('cached builtin lines should avoid reload')):
            lines2 = shader_registry.builtin_material_shader_lines(TEMPLATES)
        self.assertEqual(lines2, lines)

    def test_validate_no_blocked_materials_accepts_precomputed_map(self):
        resolved = {
            'templates': [{
                'template_shader_name': 'T1',
                'blocked_materials': [{'material': 'M_Blocked', 'reason': 'test block', 'status': 'BLOCKED'}],
            }],
        }
        blocked = shader_registry.blocked_material_map(resolved)
        with mock.patch.object(shader_registry, 'blocked_material_map',
                               side_effect=AssertionError('precomputed map should be reused')):
            shader_registry.validate_no_blocked_materials(
                resolved, ['M_Allowed'], context='test', blocked_map=blocked)
            with self.assertRaisesRegex(shader_registry.ShaderRegistryError, 'M_Blocked: test block'):
                shader_registry.validate_no_blocked_materials(
                    resolved, ['M_Blocked'], context='test', blocked_map=blocked)


class Stage02SinglePassTests(unittest.TestCase):
    def test_analysis_collects_classifications_and_dependencies_in_one_parse_pass(self):
        with tempfile.TemporaryDirectory(prefix='p22_stage02_') as td:
            td = Path(td)
            cfg = {
                'run_name': 'p22', '_path': 'p22.json',
                'tools': {'assetstudio_executable': sys.executable, 'dotnet_root': '/usr/lib/dotnet'},
            }
            ctx = StageContext(cfg, td / 'run', td / 'cache',
                               work_profile=WORK_PROFILE_CANDIDATE_ASSETS)
            write_json(ctx.stage_dir('01_discovery') / 'discovery.json', {
                'bundles': [{'group': 'character', 'bundle_file': 'bundle.unity3d'}],
            })

            def fake_run(cmd, **kwargs):
                outdir = Path(cmd[cmd.index('-o') + 1])
                outdir.mkdir(parents=True, exist_ok=True)
                (outdir / 'Material @1.json').write_text(json.dumps({
                    'm_Name': 'M1', 'm_SavedProperties': {}, 'm_Shader': {'m_PathID': 1}}))
                (outdir / 'AssetBundle @2.json').write_text(json.dumps({
                    'm_PreloadTable': [], 'm_Container': {}, 'm_Dependencies': ['dep_a', 'dep_b']}))
                return {'exit_code': 0, 'stdout': '', 'stderr': ''}

            real_read = analysis_stage.read_json
            reads = []

            def counting_read(path):
                reads.append(Path(path).name)
                return real_read(path)

            with mock.patch.object(analysis_stage, 'run_command', side_effect=fake_run), \
                 mock.patch.object(analysis_stage, 'read_json', side_effect=counting_read):
                report = analysis_stage.run(ctx)
            self.assertEqual(report['declared_dependencies'], {'bundle': ['dep_a', 'dep_b']})
            self.assertEqual(report['summary']['total_json_files'], 2)
            self.assertEqual(report['bundles'][0]['asset_counts'],
                             {'AssetBundle': 1, 'Material': 1})
            counts = Counter(reads)
            self.assertEqual(counts['Material @1.json'], 1)
            self.assertEqual(counts['AssetBundle @2.json'], 1)
            self.assertEqual(counts['discovery.json'], 1)


if __name__ == '__main__':
    unittest.main()
