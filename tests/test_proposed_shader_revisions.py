import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures, requires_repo_files)
TEMPLATES = TEMPLATES_ROOT / 'shaders'
REGISTRY = TEMPLATES / 'shader_registry.json'
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.source import shader_registry
from character_pipeline.stages.materials import (
    _make_material_yaml, sanitize_material_saved_properties, STEPPED_TANGENT_FLAG,
)


@requires_repo_files('research/chara_tex_anim/proposed/shader_registry_entry.proposed.json', 'research/chara_tex_color_blend/proposed/shader_registry_entry.proposed.json', 'research/chara_tex_scroll/proposed/shader_registry_entry.proposed.json', 'research/standard/proposed/shader_registry_entry.proposed.json', 'research/vertexlit/proposed/shader_registry_entry.proposed.json', 'research/chara_tex_anim/uv_texture_validation.json', 'research/chara_tex_color_blend/curve_validation.json', 'research/chara_tex_scroll/mesh_uv_usage.json', 'research/standard/proposed/builtin_shader_mapping.proposed.json', 'research/vertexlit/evidence.json')
class ProposedShaderRevisionTests(unittest.TestCase):
    def _json(self, rel):
        with open(ROOT / rel, encoding='utf-8') as fh:
            return json.load(fh)

    def test_registry_has_round2_approved_sets_chained_in_order(self):
        reg = json.loads(REGISTRY.read_text(encoding='utf-8'))
        self.assertEqual(set(reg['template_sets']), {
            'character_neutral_v1', 'character_neutral_v2',
            'character_neutral_v3', 'character_neutral_v4',
            'character_neutral_v5', 'character_neutral_v6',
            'character_neutral_v7', 'character_neutral_v8'})
        expected_parents = {
            'character_neutral_v2': 'character_neutral_v1',
            'character_neutral_v3': 'character_neutral_v2',
            'character_neutral_v4': 'character_neutral_v3',
            'character_neutral_v5': 'character_neutral_v4',
            'character_neutral_v6': 'character_neutral_v5',
            'character_neutral_v7': 'character_neutral_v6',
            'character_neutral_v8': 'character_neutral_v7',
        }
        for child, parent in expected_parents.items():
            self.assertEqual(reg['template_sets'][child]['extends'], parent, child)
        # Each round-2 version adds exactly one mapping and keeps prior sets intact.
        self.assertEqual(len(shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v4')['templates']), 10)
        self.assertEqual(len(shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v5')['templates']), 11)
        self.assertEqual(len(shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v6')['templates']), 12)
        self.assertEqual(len(shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v7')['templates']), 13)
        self.assertEqual(len(shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v8')['templates']), 14)
        # Existing costumes remain on their existing sets.
        self.assertEqual(shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v1')['by_source']['Unlit/Texture']['template_shader_name'],
                         'Character/Fallback/UnlitTexture')
        # Research proposals remain historical proposal records (not the installed registry).
        for rel in (
            'research/chara_tex_anim/proposed/shader_registry_entry.proposed.json',
            'research/chara_tex_color_blend/proposed/shader_registry_entry.proposed.json',
            'research/chara_tex_scroll/proposed/shader_registry_entry.proposed.json',
            'research/standard/proposed/shader_registry_entry.proposed.json',
            'research/vertexlit/proposed/shader_registry_entry.proposed.json',
        ):
            proposal = self._json(rel)
            self.assertFalse(proposal.get('approved'))
            self.assertEqual(proposal.get('base_approved_set'), 'character_neutral_v4')
            self.assertNotIn('proposed_template_set', proposal, rel)

    def test_anim_installed_row_direction_and_bitmask(self):
        self.assertTrue((TEMPLATES / 'Cygames_CharaTexAnim.shader').exists())
        src = (TEMPLATES / 'Cygames_CharaTexAnim.shader').read_text(encoding='utf-8')
        self.assertIn('ROW DIRECTION VERIFIED for the 7x3 sheet', src)
        self.assertIn('_MainTex_TexelSize', src)
        self.assertIn('float2 frameUV = i.uv +', src)
        self.assertNotIn('i.uv * tile', src)
        self.assertIn('rowIndex = floor(frameIdx / cols)', src)
        self.assertIn('float2 frameOffsetPx = float2(colIndex * frameInfo.x, rowIndex * frameInfo.y);', src)
        self.assertIn('switchBits & frameBit', src)
        self.assertIn('frameIndexU', src)
        v5 = shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v5')
        entry = v5['by_source']['Cygames/3DLive/Chara/CharaTexAnim']
        self.assertEqual(entry['status'], 'APPROXIMATE')
        self.assertEqual(entry['template_file'], 'Cygames_CharaTexAnim.shader')
        self.assertTrue(any('Row direction verified' in x for x in entry['confirmed_behavior']))
        val = self._json('research/chara_tex_anim/uv_texture_validation.json')
        self.assertEqual(val['summary']['materials_tested'], 14)
        self.assertTrue(val['summary']['all_frame_predictions_inside_texture'])
        self.assertEqual(val['summary']['luminous_masks_observed'], [0, 1, 2097151])
        by_mat = {t['material']: t for t in val['tests']}
        self.assertEqual(by_mat['mt_body1607_anim']['frameInfo_xyzw'], [125.0, 0.0, 8, 8])
        self.assertEqual(by_mat['mt_body3917_1_anim']['frameInfo_xyzw'], [40.0, -250.0, 7, 21])
        self.assertEqual(by_mat['mt_chr0126_1108_anim']['frameInfo_xyzw'], [0.0, 0.0, 1, 1])
        # Katagiri 7x3 rows move downward in PNG (decreasing Unity V) using signed -250.
        checks = by_mat['mt_body3917_1_anim']['frame_bounds_checks']
        self.assertEqual((checks[0]['col'], checks[0]['row']), (0, 0))
        self.assertEqual((checks[7]['col'], checks[7]['row']), (0, 1))
        self.assertGreater(checks[7]['png_rect_xyxy'][1], checks[0]['png_rect_xyxy'][1])
        self.assertEqual((checks[20]['col'], checks[20]['row']), (6, 2))
        lum = val['luminous_switch_tests']
        self.assertEqual(lum['3d_md_body1607.unity3d:mt_body1607_anim']['bits_set_in_0_to_maxFrames_minus_1'], [])
        self.assertEqual(lum['3d_chara_head_0126_1108.unity3d:mt_chr0126_1108_anim']['bits_set_in_0_to_maxFrames_minus_1'], [0])
        self.assertEqual(lum['3d_md_body3917.unity3d:mt_body3917_1_anim']['bits_set_in_0_to_maxFrames_minus_1'], list(range(21)))

    def test_colorblend_installed_finite_stepped_flags_and_chevalier_revised_approval(self):
        self.assertTrue((TEMPLATES / 'Cygames_CharaTexColorBlend.shader').exists())
        src = (TEMPLATES / 'Cygames_CharaTexColorBlend.shader').read_text(encoding='utf-8')
        self.assertIn('CharaKeyHasSteppedTangents', src)
        self.assertIn('CharaCurveSegment', src)
        self.assertIn('abs(p.z) > 0.5 || abs(p.w) > 0.5', src)
        self.assertNotIn('3.402823', src)
        self.assertNotIn('Infinity', src)
        self.assertNotIn('isinf', src.lower())
        self.assertIn('return (t < xb) ? va : vb;', src)
        v6 = shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v6')
        entry = v6['by_source']['Cygames/3DLive/Chara/CharaTexColorBlend']
        self.assertEqual(entry['status'], 'APPROXIMATE')
        # Revised Chevalier verdict: no longer a blocked material; explicit variant-aware
        # unset-_MainTex policy is recorded instead.
        self.assertFalse(entry.get('blocked_materials'))
        policies = entry.get('approved_unset_texture_policies') or []
        self.assertEqual(len(policies), 1)
        self.assertEqual(policies[0]['id'], 'chara_tex_colorblend_body_ble_maintex_variant_aware_v1')
        self.assertEqual(policies[0]['on_missing_or_ambiguous'], 'REQUIRES_REVIEW')
        self.assertEqual(policies[0]['must_remain_unset'], ['_OutlineTex', '_ControlMap'])
        shader_registry.validate_no_blocked_materials(v6, ['mt_body2710_ble_hq'])
        # Non-finite source tangent components are exported as finite stepped flags.
        mat = {'m_Name': 'M_Curve', 'm_SavedProperties': {
            'm_Floats': [],
            'm_Colors': [
                {'Key': '_clrCurvePt1', 'Value': {'r': 0.0, 'g': 0.0, 'b': 'Infinity', 'a': 'Infinity'}},
                {'Key': '_lumCurvePt2', 'Value': {'r': 0.5, 'g': 1.0, 'b': 0.0, 'a': 0.0}},
            ]}}
        floats, colors, conversions = sanitize_material_saved_properties(mat)
        self.assertEqual(len(conversions), 2)
        self.assertEqual(colors[0]['Value']['b'], STEPPED_TANGENT_FLAG)
        self.assertEqual(colors[0]['Value']['a'], STEPPED_TANGENT_FLAG)
        self.assertEqual(colors[1]['Value']['b'], 0.0)
        yaml = _make_material_yaml(mat, [], {}, 'b' * 32, {})
        self.assertNotIn('Infinity', yaml)
        self.assertNotIn('inf', yaml.lower())
        self.assertIn('b: 1, a: 1', yaml)
        # Non-finite non-tangent values are refused instead of leaking into Unity YAML.
        bad = {'m_Name': 'M_Bad', 'm_SavedProperties': {'m_Floats': [], 'm_Colors': [
            {'Key': '_Color', 'Value': {'r': 'Infinity', 'g': 0, 'b': 0, 'a': 1}}]}}
        with self.assertRaisesRegex(RuntimeError, 'non-finite value'):
            sanitize_material_saved_properties(bad)
        val = self._json('research/chara_tex_color_blend/curve_validation.json')
        self.assertEqual(val['chevalier_block']['material'], 'mt_body2710_ble_hq')
        self.assertTrue(val['chevalier_block']['all_three_texture_slots_unset'])
        self.assertEqual(val['chevalier_block']['textures'],
                         {'_ControlMap': 0, '_MainTex': 0, '_OutlineTex': 0})
        tests = val['curve_evaluator_tests']
        self.assertTrue(tests['mt_body3702_1_ble:clr']['tangents_stepped'])
        self.assertNotAlmostEqual(tests['mt_body3702_1_ble:clr']['samples']['0.25']['step_preserving'],
                                  tests['mt_body3702_1_ble:clr']['samples']['0.25']['linear_only_wrong'], places=2)
        self.assertTrue(any(v == 'Infinity' for p in val['raw_material_json_recheck']['mt_body3702_1_ble']['curve_components_verified'].values()
                              for v in p.values()))
        proposal = self._json('research/chara_tex_color_blend/proposed/shader_registry_entry.proposed.json')
        self.assertTrue(proposal['blocked_materials'])
        self.assertEqual(proposal['blocked_materials'][0]['material'], 'mt_body2710_ble_hq')

    def test_scroll_installed_triangle_uv_usage_and_band_confinement(self):
        self.assertTrue((TEMPLATES / 'Cygames_CharaTexScroll.shader').exists())
        src = (TEMPLATES / 'Cygames_CharaTexScroll.shader').read_text(encoding='utf-8')
        self.assertIn('float2 bandUV = float2(frac(i.uv.x + scrollU + pendulumU), i.uv.y);', src)
        self.assertNotIn('i.uv + scrollOffset + pendulumOffset', src)
        v7 = shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v7')
        entry = v7['by_source']['Cygames/3DLive/Chara/CharaTexScroll']
        self.assertEqual(entry['status'], 'APPROXIMATE')
        self.assertEqual(entry['template_file'], 'Cygames_CharaTexScroll.shader')
        usage = self._json('research/chara_tex_scroll/mesh_uv_usage.json')
        for variant in ('base', 'hq'):
            u = usage['variants'][variant]['scroll_material_usage']
            self.assertEqual(u['submesh_index'], 0)
            self.assertEqual(u['triangles'], 160)
            self.assertEqual(u['triangle_index_range'], [0, 160])
            self.assertLess(u['uv0_bbox']['v_max'], 0.0621)
            self.assertGreater(u['uv0_bbox']['v_min'], 0.0039)
            self.assertGreater(u['uv0_bbox']['u_min'], 0.009)
            self.assertGreater(u['uv0_bbox']['u_max'], 0.99)
        self.assertEqual(usage['status'], 'INVESTIGATION_ONLY_ON_HOLD_AWAITING_REVISION')
        proposal = self._json('research/chara_tex_scroll/proposed/shader_registry_entry.proposed.json')
        self.assertEqual(proposal['status'], 'ON_HOLD_REVISION_PENDING_REVIEW')

    def test_standard_builtin_mapping_and_vertexlit_rejected_fallback_only(self):
        self.assertFalse((TEMPLATES / 'Standard.shader').exists())
        self.assertFalse(any(p.name.lower() in ('standard.shader', 'unity_standard.shader') for p in TEMPLATES.iterdir()))
        v8 = shader_registry.resolve_template_set(TEMPLATES, 'character_neutral_v8')
        std = v8['by_source']['Standard']
        self.assertTrue(shader_registry.is_builtin_entry(std))
        self.assertEqual(std['builtin_shader_name'], 'Standard')
        self.assertEqual(shader_registry.builtin_shader_reference(std),
                         {'fileID': 46, 'guid': '0000000000000000f000000000000000', 'type': 0})
        self.assertNotIn('template_file', std)
        # VertexLit is a fallback name only; no mapping/template and no material requirement.
        self.assertNotIn('Legacy Shaders/VertexLit', v8['by_source'])
        self.assertNotIn('Legacy Shaders/VertexLit', v8['by_template'])
        self.assertIn('Legacy Shaders/VertexLit', v8['fallback_names'])
        self.assertIn('VertexLit', v8['fallback_names'])
        shader_registry.require_shader_names(TEMPLATES, 'character_neutral_v8', ['Standard', 'Legacy Shaders/VertexLit'])
        with self.assertRaises(shader_registry.ShaderRegistryError):
            shader_registry.require_shader_names(TEMPLATES, 'character_neutral_v8', ['Legacy Shaders/VertexLit'], context='material')
        # Builtin material YAML emits the engine built-in reference and no template GUID.
        mat = {'m_Name': 'Default_Material', 'm_SavedProperties': {'m_Floats': [{'Key': '_Glossiness', 'Value': 0}],
               'm_Colors': [{'Key': '_Color', 'Value': {'r': 0.5, 'g': 0.5, 'b': 0.5, 'a': 1}}]}}
        yaml = _make_material_yaml(mat, [], {}, {'fileID': 46, 'guid': '0000000000000000f000000000000000', 'type': 0}, {})
        self.assertIn('m_Shader: {fileID: 46, guid: 0000000000000000f000000000000000, type: 0}', yaml)
        self.assertIn('_Color: {r: 0.5, g: 0.5, b: 0.5, a: 1}', yaml)
        mapping = self._json('research/standard/proposed/builtin_shader_mapping.proposed.json')
        by_src = {m['source_names'][0]: m for m in mapping['builtin_mappings']}
        self.assertEqual(by_src['Standard']['builtin_shader_name'], 'Standard')
        vl = self._json('research/vertexlit/evidence.json')
        self.assertEqual(vl['material_occurrence_count'], 0)
        self.assertEqual(vl['shader_occurrence_count'], 7)
        self.assertEqual(len(vl['canonical_shader']['properties']), 5)


if __name__ == '__main__':
    unittest.main()
