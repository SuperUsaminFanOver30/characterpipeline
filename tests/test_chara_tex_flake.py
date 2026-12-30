import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures, requires_repo_files)
TEMPLATES = TEMPLATES_ROOT / 'shaders'
EVIDENCE = ROOT / 'research/chara_tex_flake/chara_tex_flake_evidence.json'
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.source import shader_registry
from character_pipeline.configuration.config_generator import _Provenance, _select_template_set


class CharaTexFlakeApprovalTests(unittest.TestCase):
    def test_registry_v3_is_approximate_extension_with_confirmed_inferred_unknown(self):
        v2 = shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v2')
        v3 = shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v3')
        self.assertEqual(len(v2['templates']), 8)
        self.assertEqual(len(v3['templates']), 9)
        flake = v3['by_template']['Cygames/3DLive/Chara/CharaTexFlake']
        self.assertEqual(flake['status'], 'APPROXIMATE')
        self.assertEqual(flake['template_file'], 'Cygames_CharaTexFlake.shader')
        self.assertTrue(flake.get('confirmed_behavior'))
        self.assertTrue(flake.get('inferred_behavior'))
        self.assertTrue(flake.get('unknown_behavior'))
        self.assertTrue(flake.get('d3d_static_review'))
        self.assertTrue(any('_ControlMap' in x and 'INFERRED' in x for x in flake['inferred_behavior']))
        self.assertTrue(any('Ref 127' in x and 'Replace' in x for x in flake['confirmed_behavior']))

    def test_template_static_contract_render_state_values_and_flake_separation(self):
        shader = (TEMPLATES / 'Cygames_CharaTexFlake.shader').read_text()
        for marker in ('STATUS: APPROXIMATE', 'CONFIRMED', 'STRONGLY INFERRED', 'UNKNOWN',
                       'Shader "Cygames/3DLive/Chara/CharaTexFlake"'):
            self.assertIn(marker, shader)
        for state in ('Cull Back', 'ZWrite On', 'ZTest LEqual', 'Blend One Zero',
                      'Ref [_StencilValue]', 'Comp [_StencilComparison]',
                      'Pass [_StencilPassOperation]', 'Fail Keep', 'ZFail Keep',
                      'Offset 1, 1', 'Fallback "Cygames/3DLive/Chara/CharaDefaultNoOutLine"'):
            self.assertIn(state, shader)
        self.assertRegex(shader, r'_StencilValue\s+\("[^"]*",\s*Float\)\s*=\s*127')
        self.assertRegex(shader, r'_StencilComparison\s+\("[^"]*",\s*Float\)\s*=\s*8')
        self.assertRegex(shader, r'_StencilPassOperation\s+\("[^"]*",\s*Float\)\s*=\s*2')
        # Single-pass stereo macros are present in both passes.
        for macro in ('UNITY_VERTEX_INPUT_INSTANCE_ID', 'UNITY_VERTEX_OUTPUT_STEREO',
                      'UNITY_SETUP_INSTANCE_ID', 'UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO',
                      'UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX'):
            self.assertGreaterEqual(shader.count(macro), 1, macro)
        # Main pass declares explicit stereo output; shadow pass uses V2F_SHADOW_CASTER
        # stereo field plus explicit setup/teardown macros in both passes.
        for macro in ('UNITY_SETUP_INSTANCE_ID', 'UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO',
                      'UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX'):
            self.assertGreaterEqual(shader.count(macro), 2, macro)
        self.assertIn('V2F_SHADOW_CASTER;', shader)
        self.assertIn('#pragma multi_compile_instancing', shader)
        # _ControlMap masking is explicitly INFERRED and only affects the separate flake term.
        self.assertIn('_ControlMap masking is INFERRED', shader)
        self.assertIn('half controlMask = saturate(max(controlMap.r, max(controlMap.g, controlMap.b)));', shader)
        # Flake term is separate from base+luminous, zero at _flakeIntensity=0, and bounded.
        frag = shader.split('fixed4 flakeFrag', 1)[1].split('ENDCG', 1)[0]
        flake_section = frag.index('// Separate flake layer')
        before_flake = frag[:flake_section]
        self.assertNotIn('_flakeIntensity', before_flake)
        self.assertNotIn('_SpecTex', before_flake)
        self.assertIn('half flakeStrength = saturate(_flakeIntensity) * controlMask;', frag)
        self.assertIn('half flakeWeight = min(flakeShape * flakeStrength, 0.35);', frag)
        self.assertIn('half darkHeadroom = 1.0 - saturate(dot(saturate(col), half3(0.333, 0.333, 0.333)));', frag)
        self.assertIn('col += flakeTerm * darkHeadroom;', frag)

    @requires_repo_files('research/chara_tex_flake/chara_tex_flake_evidence.json')
    def test_template_declares_all_source_material_float_and_color_names(self):
        with open(EVIDENCE, encoding='utf-8') as fh:
            mat = json.load(fh)['materials'][0]
        shader = (TEMPLATES / 'Cygames_CharaTexFlake.shader').read_text()
        props = set(re.findall(r'^\s*(?:\[[^\]]*\]\s*)*(_[A-Za-z0-9_]+)\s*\(', shader, re.M))
        missing = sorted((set(mat['floats']) | set(mat['colors'])) - props)
        self.assertEqual(missing, [])

    def test_minimal_selection_keeps_v1_v2_and_selects_v3_for_flake(self):
        shimmer = ['Cygames/3DLive/Chara/CharaDefault', 'Cygames/3DLive/Chara/CharaDefaultNoOutLine',
                   'Cygames/3DLive/Chara/CharaDefaultRich', 'Cygames/3DLive/Chara/CharaMayu',
                   'Cygames/3DLive/Chara/CharaMayuRich', 'Cygames/3DLive/Chara/CharaTexFlake',
                   'Cygames/3DLive/Chara/Transparent2Tex', 'Unlit/Texture']
        self.assertEqual(_select_template_set(shimmer, TEMPLATES, _Provenance())[0], 'character_neutral_v3')
        base_only = ['Cygames/3DLive/Chara/CharaDefault', 'Cygames/3DLive/Chara/CharaDefaultNoOutLine', 'Unlit/Texture']
        self.assertEqual(_select_template_set(base_only, TEMPLATES, _Provenance())[0], 'character_neutral_v1')
        luminous = base_only + ['Cygames/3DLive/Chara/CharaTexLuminous']
        self.assertEqual(_select_template_set(luminous, TEMPLATES, _Provenance())[0], 'character_neutral_v2')


if __name__ == '__main__':
    unittest.main()
