import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures, requires_repo_files)
TEMPLATES = TEMPLATES_ROOT / 'shaders'
EVIDENCE = ROOT / 'research/chara_tex_distortion/evidence.json'
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.source import shader_registry
from character_pipeline.stages import validation as V


class CharaTexDistortionApprovalTests(unittest.TestCase):
    def _source(self):
        return (TEMPLATES / 'Cygames_CharaTexDistortion.shader').read_text(encoding='utf-8')

    def test_registry_v4_is_approved_extension_of_v3_only(self):
        v3 = shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v3')
        v4 = shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v4')
        self.assertEqual(len(v3['templates']), 9)
        self.assertEqual(len(v4['templates']), 10)
        reg = shader_registry.load_registry(TEMPLATES)
        self.assertEqual(reg['template_sets']['character_neutral_v4']['extends'], 'character_neutral_v3')
        # v4 remains the approved Distortion set; later round-2 sets extend it in order.
        for child, parent in (('character_neutral_v5', 'character_neutral_v4'),
                              ('character_neutral_v6', 'character_neutral_v5'),
                              ('character_neutral_v7', 'character_neutral_v6'),
                              ('character_neutral_v8', 'character_neutral_v7')):
            self.assertEqual(reg['template_sets'][child]['extends'], parent, child)
        entry = v4['by_source']['Cygames/3DLive/Chara/CharaTexDistortion']
        self.assertEqual(entry['status'], 'APPROXIMATE')
        self.assertEqual(entry['template_file'], 'Cygames_CharaTexDistortion.shader')
        self.assertTrue(entry.get('confirmed_behavior'))
        self.assertTrue(entry.get('inferred_behavior'))
        self.assertTrue(entry.get('unknown_behavior'))

    @requires_repo_files('research/chara_tex_distortion/evidence.json')
    def test_template_declares_all_canonical_and_serialized_properties(self):
        src = self._source()
        with open(EVIDENCE, encoding='utf-8') as fh:
            ev = json.load(fh)
        declared = {p['name'] for p in ev['canonical_shared_shader']['properties']}
        serialized = set()
        for m in ev['materials']:
            serialized.update(m['values_floats'])
            serialized.update(m['values_colors'])
            serialized.update(t['property'] for t in m['texture_bindings'])
        props = set(re.findall(r'^\s*(?:\[[^\]]*\]\s*)*([A-Za-z_][A-Za-z0-9_]*)\s*\(', src, re.M))
        self.assertEqual(declared - props, set())
        self.assertEqual(serialized - props, set())
        self.assertIn('Shader "Cygames/3DLive/Chara/CharaTexDistortion"', src)
        self.assertIn('Fallback "Cygames/3DLive/Chara/CharaDefaultNoOutLine"', src)

    @requires_repo_files('research/chara_tex_distortion/evidence.json')
    def test_channel_mapping_verified_and_used_explicitly(self):
        src = self._source()
        self.assertIn('float2 scroll = float2(layer.x, layer.y)', src)
        self.assertIn('float2 tiling = float2(layer.z, layer.w)', src)
        with open(EVIDENCE, encoding='utf-8') as fh:
            ev = json.load(fh)
        cm = ev['approval_revision']['channel_mapping_verification']
        sample = cm['raw_material_example']['m_Colors']
        self.assertEqual(sample['_layerR'], {'r': 0.0, 'g': -0.03, 'b': 3.0, 'a': 3.0})
        self.assertEqual(sample['_layerB'], {'r': -0.03, 'g': -0.06, 'b': 3.0, 'a': 3.0})
        self.assertIn('r=x=Scroll.x', cm['confirmed_mapping'])

    def test_disabled_layers_add_nothing(self):
        src = self._source()
        self.assertEqual(src.count('#pragma shader_feature_local USE_LAYER_G'), 1)
        self.assertEqual(src.count('#pragma shader_feature_local USE_LAYER_B'), 1)
        self.assertNotIn('USE_LAYER_G USE_LAYER_B', src)
        g_block = src.split('#ifdef USE_LAYER_G', 1)[1].split('#endif', 1)[0]
        b_block = src.split('#ifdef USE_LAYER_B', 1)[1].split('#endif', 1)[0]
        self.assertIn('_colorG', g_block)
        self.assertIn('_colorB', b_block)
        # layer term starts at zero and only R is unconditional
        self.assertIn('half3 layerTerm = half3(0.0, 0.0, 0.0);', src)

    def test_output_headroom_bounded(self):
        src = self._source()
        self.assertIn('saturate(1.0 - baseCol)', src)
        self.assertIn('saturate(1.0 - afterLayer)', src)
        self.assertIn('fixed4 outCol = fixed4(saturate(col), 1.0);', src)
        # deterministic Python bound model: 3 layers*0.12, luminous<=0.25, headroom applied
        import random
        rng = random.Random(0)
        for _ in range(1000):
            base = [rng.random() for _ in range(3)]
            layer = [rng.random() * 0.12 * 3 for _ in range(3)]
            lum = [rng.random() * 0.25 for _ in range(3)]
            after_layer = [min(1.0, b + l * (1.0 - b)) for b, l in zip(base, layer)]
            out = [min(1.0, x + l * (1.0 - x)) for x, l in zip(after_layer, lum)]
            self.assertTrue(all(0.0 <= c <= 1.0 for c in out))

    def test_unsupported_blend_mode_values_fail(self):
        reg = shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v4')
        entry = reg['by_source']['Cygames/3DLive/Chara/CharaTexDistortion']
        for ok in (0, 0.0, 1, 1.0):
            shader_registry.validate_material_value_constraints(entry, {'_blendMode': ok})
        for bad in (2, 3, -1, 1.5, 99, float('inf'), float('nan')):
            with self.assertRaises(shader_registry.ShaderRegistryError):
                shader_registry.validate_material_value_constraints(entry, {'_blendMode': bad})
        src = self._source()
        self.assertIn('if (_blendMode < -0.5 || _blendMode > 1.5)', src)
        self.assertIn('return fixed4(1.0, 0.0, 1.0, 1.0);', src)

    def test_installed_shader_static_source_checks(self):
        r = V.check_shader_sources(TEMPLATES)
        self.assertTrue(r['spec_color_redeclaration_free'])
        self.assertTrue(r['fragment_return_semantics_ok'])
        self.assertTrue(r['shared_neutral_include_ok'])


if __name__ == '__main__':
    unittest.main()
