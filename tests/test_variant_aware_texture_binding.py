import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.source import texture_binding_policy as TBP


def _tex(name, stem='3d_tx_body2710_hq', pid=100, width=1024, height=1024):
    return {
        'name': name, 'stem': stem, 'bundle': stem + '.unity3d', 'path_id': pid,
        'width': width, 'height': height, 'format_raw': 34, 'rel_path': f'{name} @{pid}.json',
    }


def _uv(u_min=0.00443971, u_max=0.03266966, v_min=0.18871921, v_max=0.23315579):
    return {'u_min': u_min, 'u_max': u_max, 'v_min': v_min, 'v_max': v_max,
            'submesh_index': 1, 'vertex_count': 25, 'triangle_count': 32}


def _plan(name='mt_body2710_ble_hq', variant='hq', main_texture='tx_body2710_hq',
          main_state='INFERRED', main_source='SOURCE_UNSET', main_required=True,
          outline=None, control=None):
    bindings = [
        control or {'property': '_ControlMap', 'binding_state': 'unset_or_default_texture',
                    'texture_name': None, 'required': False},
        {'property': '_MainTex', 'binding_state': main_state, 'texture_name': main_texture,
         'required': main_required},
        outline or {'property': '_OutlineTex', 'binding_state': 'unset_or_default_texture',
                    'texture_name': None, 'required': False},
    ]
    if main_state == 'INFERRED':
        bindings[1]['source_binding_state'] = main_source
    return {'bundle': '3d_md_body2710_hq', 'variant': variant, 'name': name,
            'shader_name': TBP.COLORBLEND_SHADER, 'texture_bindings': bindings}


def _override(name='mt_body2710_ble_hq', variant='hq', texture='tx_body2710_hq',
              prop='_MainTex'):
    return {
        'variant': variant, 'material': name, 'property': prop, 'texture_name': texture,
        'binding_state': 'INFERRED', 'source_binding_state': 'SOURCE_UNSET',
        'reason': 'Human-approved inferred texture binding test',
    }


class VariantAwareColorBlendPolicyTests(unittest.TestCase):
    def test_hq_material_never_receives_regular_texture_when_both_variants_available(self):
        entries = [
            _tex('tx_body2710', stem='3d_tx_body2710', pid=55),
            _tex('tx_body2710_hq', stem='3d_tx_body2710_hq', pid=56),
        ]
        resolved = TBP.resolve_policy_texture(
            'mt_body2710_ble_hq', TBP.COLORBLEND_SHADER, 'hq', entries,
            costume_id='2710', uv_bounds=_uv())
        self.assertEqual(resolved['texture_name'], 'tx_body2710_hq')
        self.assertNotEqual(resolved['texture_name'], 'tx_body2710')
        self.assertEqual(resolved['property'], '_MainTex')
        # Base material resolves the regular texture only.
        base = TBP.resolve_policy_texture(
            'mt_body2710_ble', TBP.COLORBLEND_SHADER, 'base', entries,
            costume_id='2710', uv_bounds=_uv())
        self.assertEqual(base['texture_name'], 'tx_body2710')

    def test_hq_only_material_uses_hq_texture_without_base_variant(self):
        entries = [_tex('tx_body2710_hq')]
        self.assertEqual(TBP.material_variant_for_bundle_stem('3d_md_body2710_hq'), 'hq')
        resolved = TBP.resolve_policy_texture(
            'mt_body2710_ble_hq', TBP.COLORBLEND_SHADER, 'hq', entries,
            costume_id='2710', uv_bounds=_uv())
        self.assertEqual(resolved['texture_name'], 'tx_body2710_hq')

    def test_no_cross_variant_fallback_when_matching_variant_absent(self):
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*absent.*fallback'):
            TBP.resolve_policy_texture(
                'mt_body2710_ble_hq', TBP.COLORBLEND_SHADER, 'hq',
                [_tex('tx_body2710', stem='3d_tx_body2710', pid=55)],
                costume_id='2710', uv_bounds=_uv())
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*absent.*fallback'):
            TBP.resolve_policy_texture(
                'mt_body2710_ble', TBP.COLORBLEND_SHADER, 'base',
                [_tex('tx_body2710_hq')],
                costume_id='2710', uv_bounds=_uv())

    def test_material_name_variant_must_match_bundle_variant(self):
        entries = [_tex('tx_body2710'), _tex('tx_body2710_hq')]
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*conflicts'):
            TBP.resolve_policy_texture(
                'mt_body2710_ble', TBP.COLORBLEND_SHADER, 'hq', entries,
                costume_id='2710', uv_bounds=_uv())
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*conflicts'):
            TBP.resolve_policy_texture(
                'mt_body2710_ble_hq', TBP.COLORBLEND_SHADER, 'base', entries,
                costume_id='2710', uv_bounds=_uv())

    def test_ambiguous_or_wrong_costume_texture_fails_requires_review(self):
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*ambiguous'):
            TBP.resolve_policy_texture(
                'mt_body2710_ble_hq', TBP.COLORBLEND_SHADER, 'hq',
                [_tex('tx_body2710_hq', stem='a', pid=1),
                 _tex('tx_body2710_hq', stem='b', pid=2)],
                costume_id='2710', uv_bounds=_uv())
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*does not match target costume'):
            TBP.resolve_policy_texture(
                'mt_body2710_ble_hq', TBP.COLORBLEND_SHADER, 'hq',
                [_tex('tx_body2710_hq')], costume_id='9999', uv_bounds=_uv())
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*not covered'):
            TBP.resolve_policy_texture(
                'mt_body2710_ble_extra_hq', TBP.COLORBLEND_SHADER, 'hq',
                [_tex('tx_body2710_hq')], costume_id='2710', uv_bounds=_uv())

    def test_uv_out_of_range_or_degenerate_fails_requires_review(self):
        entries = [_tex('tx_body2710_hq')]
        for bad_uv in (
            _uv(u_min=-0.01),
            _uv(u_max=1.2),
            _uv(v_min=float('nan')),
            _uv(u_min=0.5, u_max=0.5),
        ):
            with self.subTest(bad_uv=bad_uv):
                with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*UV0'):
                    TBP.resolve_policy_texture(
                        'mt_body2710_ble_hq', TBP.COLORBLEND_SHADER, 'hq', entries,
                        costume_id='2710', uv_bounds=bad_uv)

    def test_other_missing_maintex_materials_are_not_auto_populated(self):
        entries = [_tex('tx_chr0197_2710_obj_hq', stem='3d_chara_head_0197_2710_hq', pid=77)]
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*not covered'):
            TBP.resolve_policy_texture(
                'mt_chr0197_2710_obj_ble_hq', TBP.COLORBLEND_SHADER, 'hq', entries,
                costume_id='2710', uv_bounds=_uv())
        unset_plan = _plan(main_texture=None, main_state='unset_or_default_texture',
                           main_required=False)
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*lacks approved inferred'):
            TBP.validate_material_plan_policy([unset_plan], [])
        other_unset_name = _plan(name='mt_chr0197_2710_obj_ble_hq')
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*not covered'):
            TBP.validate_material_plan_policy([other_unset_name], [_override(name='mt_chr0197_2710_obj_ble_hq', texture='tx_chr0197_2710_obj_hq')])

    def test_config_policy_accepts_exact_inferred_binding_and_rejects_wrong_variant(self):
        plan = _plan()
        ov = _override()
        TBP.validate_material_plan_policy([plan], [ov])  # exact approved pair passes

        wrong_variant_plan = _plan(main_texture='tx_body2710')
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*does not match approved variant hq target tx_body2710_hq'):
            TBP.validate_material_plan_policy([wrong_variant_plan], [_override(texture='tx_body2710')])

        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*no materials.texture_overrides'):
            TBP.validate_material_plan_policy([plan], [])

        outlined = {'property': '_OutlineTex', 'binding_state': 'resolved',
                    'texture_name': 'tx_body2710_hq', 'required': True}
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*_OutlineTex must remain unset'):
            TBP.validate_material_plan_policy([_plan(outline=outlined)], [ov])
        extra_override = _override(prop='_OutlineTex')
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*_OutlineTex must remain SOURCE_UNSET'):
            TBP.validate_material_plan_policy([plan], [ov, extra_override])

    def test_stage_guard_matches_variant_and_keeps_outline_control_unset(self):
        source = {
            '_MainTex': {'source_binding_state': 'SOURCE_UNSET', 'required': False},
            '_OutlineTex': {'source_binding_state': 'SOURCE_UNSET', 'required': False},
            '_ControlMap': {'source_binding_state': 'SOURCE_UNSET', 'required': False},
        }
        override_by_key = {('hq', 'mt_body2710_ble_hq', '_MainTex'): _override()}
        expected = TBP.validate_stage_source_unset_maintex(
            material_name='mt_body2710_ble_hq', variant='hq',
            shader_name=TBP.COLORBLEND_SHADER, source_bindings=source,
            plan_bindings=_plan()['texture_bindings'], override_by_key=override_by_key)
        self.assertEqual(expected, 'tx_body2710_hq')
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*must be INFERRED'):
            TBP.validate_stage_source_unset_maintex(
                material_name='mt_body2710_ble_hq', variant='hq',
                shader_name=TBP.COLORBLEND_SHADER, source_bindings=source,
                plan_bindings=_plan(main_texture='tx_body2710')['texture_bindings'],
                override_by_key={('hq', 'mt_body2710_ble_hq', '_MainTex'): _override(texture='tx_body2710')})
        bad_source = dict(source)
        bad_source['_OutlineTex'] = {'source_binding_state': 'SOURCE_SET', 'required': True}
        with self.assertRaisesRegex(TBP.TextureBindingReviewRequired, 'REQUIRES_REVIEW.*_OutlineTex must remain SOURCE_UNSET'):
            TBP.validate_stage_source_unset_maintex(
                material_name='mt_body2710_ble_hq', variant='hq',
                shader_name=TBP.COLORBLEND_SHADER, source_bindings=bad_source,
                plan_bindings=_plan()['texture_bindings'], override_by_key=override_by_key)


if __name__ == '__main__':
    unittest.main()
