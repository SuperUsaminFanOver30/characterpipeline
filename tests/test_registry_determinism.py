import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))
sys.path.insert(0, str(TEMPLATES_ROOT / 'blender'))
from character_pipeline.configuration.config import load_config, validate_config
from character_pipeline.source import shader_registry
from character_pipeline.runner import pipeline_code_hashes
import report_utils

TEMPLATES = TEMPLATES_ROOT / 'shaders'
KIRARI_CFG = FIXTURES / 'configs/legacy/moroboshi_kirari_happy_happy_wonderland.json'
ABE_CFG = FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json'
COMBINE = TEMPLATES_ROOT / 'blender/combine_character.py'

class RegistryTests(unittest.TestCase):
    def test_v1_and_v2_registry_selection(self):
        v1 = shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v1')
        self.assertEqual(len(v1['templates']), 7)
        v2 = shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v2')
        self.assertEqual(len(v2['templates']), 8)
        names = {t['template_shader_name'] for t in v2['templates']}
        self.assertIn('Cygames/3DLive/Chara/CharaTexLuminous', names)
        lum = v2['by_template']['Cygames/3DLive/Chara/CharaTexLuminous']
        self.assertEqual(lum['status'], 'APPROXIMATE')
        self.assertTrue(lum.get('confirmed_behavior'))
        self.assertTrue(lum.get('inferred_behavior'))
        self.assertTrue(lum.get('unknown_behavior'))
        # explicit separation of confirmed vs inferred/unknown strings
        for c in lum['confirmed_behavior']:
            self.assertIsInstance(c, str)
        self.assertNotEqual(set(lum['confirmed_behavior']), set(lum['inferred_behavior']))
    def test_luminous_template_carries_approximate_label(self):
        txt = (TEMPLATES / 'Cygames_CharaTexLuminous.shader').read_text()
        self.assertIn('STATUS: APPROXIMATE', txt)
        self.assertIn('CONFIRMED', txt)
        self.assertIn('STRONGLY INFERRED', txt)
        self.assertIn('UNKNOWN', txt)
    def test_unknown_shader_fails_clearly(self):
        with self.assertRaisesRegex(shader_registry.ShaderRegistryError, r"unknown shader template.*Cygames/NotARealShader"):
            shader_registry.require_shader_names(TEMPLATES, 'character_neutral_v2', ['Cygames/NotARealShader'], context='test')
    @requires_fixtures
    def test_config_with_wrong_set_fails_clearly(self):
        cfg = json.loads(KIRARI_CFG.read_text())
        cfg['names']['shader_template_set'] = 'character_neutral_v1'
        cfg['materials']['shader_template_set'] = 'character_neutral_v1'
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'bad_set.json'; p.write_text(json.dumps(cfg))
            with self.assertRaisesRegex(ValueError, r"unknown shader template.*CharaTexLuminous"):
                load_config(p)
    @requires_fixtures
    def test_existing_configs_still_validate(self):
        self.assertEqual(load_config(ABE_CFG)['materials']['shader_template_set'], 'character_neutral_v1')
        self.assertEqual(load_config(KIRARI_CFG)['materials']['shader_template_set'], 'character_neutral_v2')

class DeterminismFixTests(unittest.TestCase):
    def test_export_settings_sorted_across_hash_seeds(self):
        outputs = []
        script = ("import sys,json; sys.path.insert(0, %r); from report_utils import canonical_export_settings; "
                  "print(json.dumps(canonical_export_settings({'object_types': {'MESH','ARMATURE'}, 'use_selection': True, "
                  "'axis_forward': '-Z', 'global_scale': 1.0}), sort_keys=True))") % str(TEMPLATES_ROOT / 'blender')
        for seed in ('1', '2', '12345'):
            env = dict(os.environ); env['PYTHONHASHSEED'] = seed
            out = subprocess.check_output([sys.executable, '-c', script], env=env, text=True).strip()
            outputs.append(out)
        self.assertEqual(len(set(outputs)), 1)
        data = json.loads(outputs[0])
        self.assertEqual(data['object_types'], ['ARMATURE', 'MESH'])
        self.assertEqual(data['axis_forward'], '-Z')
    def test_combine_template_uses_canonical_helper_not_str_set(self):
        src = COMBINE.read_text()
        self.assertIn('canonical_export_settings(export_kwargs)', src)
        self.assertNotIn("'export_settings': {k: (str(v)", src)
    def test_pipeline_code_hash_ignores_pycache(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); (root/'src').mkdir(); (root/'templates').mkdir()
            (root/'src'/'a.py').write_text('x = 1\n'); (root/'templates'/'t.txt').write_text('t')
            h1 = pipeline_code_hashes(root)
            (root/'templates'/'__pycache__').mkdir(); (root/'templates'/'__pycache__'/'x.pyc').write_bytes(b'cache')
            h2 = pipeline_code_hashes(root)
            self.assertEqual(h1, h2)
            (root/'src'/'a.py').write_text('x = 2\n')
            self.assertNotEqual(h1, pipeline_code_hashes(root))
    def test_report_utils_ignores_set_insertion_order(self):
        a = {'object_types': {'MESH', 'ARMATURE'}, 'x': 1}
        b = {'x': 1, 'object_types': {'ARMATURE', 'MESH'}}
        self.assertEqual(report_utils.canonical_export_settings(a), report_utils.canonical_export_settings(b))

if __name__ == '__main__':
    unittest.main()
