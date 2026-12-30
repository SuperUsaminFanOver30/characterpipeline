import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.configuration import config as config_mod
from character_pipeline.configuration.config_generator import InitConfigError, _assert_no_ignored_dependency, _expected_bundle_names, _ignored_bundle_role, _validate_ignored_body_variant_bundles, _validate_ignored_texture_bundles, plan_source_bundle_set
from character_pipeline.source import clip_naming, source_anim
from character_pipeline.add.anim_writer import make_editor_anim_yaml


def _bundle_record(type_name, path_id, data):
    return {'type': type_name, 'path_id': path_id, 'data': data}


def _asset_bundle(dependencies=None):
    return _bundle_record('AssetBundle', 1, {
        'm_Container': {},
        'm_Dependencies': list(dependencies or []),
    })


class ApprovedStageVariableTests(unittest.TestCase):
    def test_variable_stage_variants_are_recognized_and_scoped(self):
        self.assertEqual(_ignored_bundle_role('3d_stage_2005_variable.unity3d', '2005'),
                         'ignored_stage_bundle')
        self.assertEqual(_ignored_bundle_role('3d_stage_2005_variable_hq.unity3d', '2005'),
                         'ignored_stage_bundle')
        self.assertEqual(_ignored_bundle_role('3d_stage_2005_variable_low.unity3d', '2005'),
                         'ignored_stage_bundle')
        self.assertEqual(_ignored_bundle_role('3d_stage_2005_variable_extra.unity3d', '2005'),
                         'ignored_stage_bundle')
        self.assertIsNone(_ignored_bundle_role('3d_stage_2005_custom.unity3d', '2005'))
        self.assertIsNone(_ignored_bundle_role('3d_stage_9999_variable.unity3d', '2005'))

    def test_plan_source_bundle_set_accepts_variable_stage_variants(self):
        expected = sorted(_expected_bundle_names('0178', '2005', 'standard'))
        extras = [
            '3d_stage_2005_variable.unity3d',
            '3d_stage_2005_variable_hq.unity3d',
            '3d_stage_2005_variable_low.unity3d',
        ]
        imported, ignored = plan_source_bundle_set(expected + extras, '0178', '2005', 'standard')
        self.assertEqual(imported, expected)
        self.assertEqual(ignored, {name: 'ignored_stage_bundle' for name in extras})

    def test_ignored_to_ignored_dependency_allowed_but_imported_dependency_rejected(self):
        ignored = {
            '3d_stage_2005_variable.unity3d': 'ignored_stage_bundle',
            '3d_stage_2005.unity3d': 'ignored_stage_bundle',
        }
        ignored_only = {
            '3d_stage_2005_variable': {'records': {
                1: _asset_bundle(['3d_stage_2005.unity3d']),
            }},
            '3d_stage_2005': {'records': {1: _asset_bundle()}},
        }
        # ignored -> ignored is allowed
        _assert_no_ignored_dependency(ignored_only, ignored)

        imported = dict(ignored_only)
        imported['3d_md_body2005'] = {'records': {
            1: _asset_bundle(['3d_stage_2005_variable.unity3d']),
        }}
        with self.assertRaisesRegex(InitConfigError, 'depends on ignored bundle'):
            _assert_no_ignored_dependency(imported, ignored)


class ApprovedBodyVariantTests(unittest.TestCase):
    def test_body_variant_role_and_plan(self):
        self.assertEqual(_ignored_bundle_role('3d_md_body2407_01.unity3d', '2407'),
                         'ignored_body_variant_bundle')
        self.assertIsNone(_ignored_bundle_role('3d_md_body2407_hq.unity3d', '2407'))
        self.assertIsNone(_ignored_bundle_role('3d_md_body9999_01.unity3d', '2407'))
        expected = sorted(_expected_bundle_names('0227', '2407', 'standard'))
        imported, ignored = plan_source_bundle_set(
            expected + ['3d_md_body2407_01.unity3d'], '0227', '2407', 'standard')
        self.assertEqual(imported, expected)
        self.assertEqual(ignored, {'3d_md_body2407_01.unity3d': 'ignored_body_variant_bundle'})

    def _non_skinned(self):
        return {'3d_md_body2407_01': {'records': {
            1: _asset_bundle(['3d_tx_body2407.unity3d']),
            2: _bundle_record('Mesh', 2, {'m_Name': 'M_Body'}),
            3: _bundle_record('MeshRenderer', 3, {'m_Name': 'M_Body'}),
            4: _bundle_record('Material', 4, {'m_Name': 'mt_body2407'}),
        }}}

    def test_body_variant_validation_accepts_non_skinned_unreferenced(self):
        ignored = {'3d_md_body2407_01.unity3d': 'ignored_body_variant_bundle'}
        evidence = _validate_ignored_body_variant_bundles(
            self._imported_with_material(), self._non_skinned(), ignored)
        ev = evidence['3d_md_body2407_01.unity3d']
        self.assertTrue(ev['non_skinned'])
        self.assertEqual(ev['mesh_renderer_count'], 1)
        self.assertEqual(ev['skinned_mesh_renderer_count'], 0)

    def test_body_variant_validation_rejects_skinned(self):
        cand = self._non_skinned()
        cand['3d_md_body2407_01']['records'][5] = _bundle_record(
            'SkinnedMeshRenderer', 5, {'m_Name': 'M_Body'})
        with self.assertRaisesRegex(InitConfigError, 'SkinnedMeshRenderer'):
            _validate_ignored_body_variant_bundles(
                self._imported_with_material(), cand,
                {'3d_md_body2407_01.unity3d': 'ignored_body_variant_bundle'})

    def test_body_variant_validation_rejects_non_renderer_or_dependency(self):
        cand = self._non_skinned()
        del cand['3d_md_body2407_01']['records'][3]
        with self.assertRaisesRegex(InitConfigError, 'Mesh and MeshRenderer'):
            _validate_ignored_body_variant_bundles(
                self._imported_with_material(), cand,
                {'3d_md_body2407_01.unity3d': 'ignored_body_variant_bundle'})
        with self.assertRaisesRegex(InitConfigError, 'depends on ignored bundle'):
            _validate_ignored_body_variant_bundles(
                self._imported_with_material(dependencies=['3d_md_body2407_01.unity3d']),
                self._non_skinned(),
                {'3d_md_body2407_01.unity3d': 'ignored_body_variant_bundle'})

    def _imported_with_material(self, *, dependencies=None):
        return {'3d_md_body2407': {'records': {
            1: _asset_bundle(dependencies),
            2: _bundle_record('Material', 2, {'m_Name': 'mt_body2407'}),
        }}}


class ApprovedClipScaleAndNamingTests(unittest.TestCase):
    def _clip(self, *, scale=True, unknown=False):
        bindings = [
            {'path': 11, 'attribute': 1, 'typeID': 4},
            {'path': 11, 'attribute': 2, 'typeID': 4},
        ]
        cvals = [0.1, 0.2, 0.3, 0.0, 0.0, 0.0, 1.0]
        if scale:
            bindings.append({'path': 11, 'attribute': 3, 'typeID': 4})
            cvals += [1.0, 1.0, 1.0]
        if unknown:
            bindings.append({'path': 11, 'attribute': 9, 'typeID': 4})
        data = {
            'm_Name': 'Take 001',
            'm_Legacy': False, 'm_Compressed': False, 'm_UseHighQualityCurve': True,
            'm_SampleRate': 60, 'm_WrapMode': 0, 'm_Events': [],
            'm_MuscleClip': {
                'm_StartTime': 0.0, 'm_StopTime': 1.0,
                'm_Clip': {'data': {
                    'm_StreamedClip': {'curveCount': 0, 'data': []},
                    'm_DenseClip': {'m_FrameCount': 0, 'm_CurveCount': 0, 'm_SampleArray': []},
                    'm_ConstantClip': {'data': cvals},
                }},
            },
            'm_ClipBindingConstant': {'genericBindings': bindings},
        }
        return {'path_id': 7, 'data': data}

    def test_scale_decode_and_curves_only_when_scale_present(self):
        tos = {11: 'Position/Neck/Head/Eye_L'}
        rec_no = self._clip(scale=False)
        meta_no = source_anim.decode_clip(rec_no, tos)
        rec_yes = self._clip(scale=True)
        meta_yes = source_anim.decode_clip(rec_yes, tos)
        target_no = meta_no['targets']['Position/Neck/Head/Eye_L']
        target_yes = meta_yes['targets']['Position/Neck/Head/Eye_L']
        self.assertNotIn('scale_unity', target_no)
        self.assertEqual(target_yes['scale_unity'], [1.0, 1.0, 1.0])
        rest = {'Position/Neck/Head/Eye_L': {
            'position': [0.0, 0.0, 0.0], 'rotation_xyzw': [0.0, 0.0, 0.0, 1.0],
            'scale': [1.0, 1.0, 1.0]}}
        va_no = source_anim.clip_value_analysis(meta_no, rest)
        va_yes = source_anim.clip_value_analysis(meta_yes, rest)
        self.assertNotIn('scale_unity', va_no['targets'][0])
        self.assertNotIn('scale_target_count', va_no)
        self.assertEqual(va_yes['targets'][0]['scale_unity'], [1.0, 1.0, 1.0])
        self.assertEqual(va_yes['scale_target_count'], 1)
        canon = {'Position/Neck/Head/Eye_L': 'Position/Neck/Head/Eye_L'}
        clip_no = {'name': 'c1', 'metadata': meta_no, 'muscle_summary': meta_no['muscle_summary'],
                   'binding_records': meta_no['binding_records'], 'value_analysis': va_no}
        clip_yes = {'name': 'c2', 'metadata': meta_yes, 'muscle_summary': meta_yes['muscle_summary'],
                    'binding_records': meta_yes['binding_records'], 'value_analysis': va_yes}
        yaml_no = make_editor_anim_yaml(clip_no, canon)
        yaml_yes = make_editor_anim_yaml(clip_yes, canon)
        self.assertNotIn('m_LocalScale.', yaml_no)
        self.assertEqual(yaml_yes.count('m_LocalScale.'), 3)
        # Existing no-scale output keys remain unchanged.
        self.assertEqual(set(va_no.keys()),
                         {'targets', 'target_count', 'changed_target_count', 'changed_source_paths',
                          'rest_equivalent', 'maximum_position_delta_unity',
                          'maximum_rotation_delta_deg', 'non_finite_target_count',
                          'bad_quaternion_norm_count', 'value_signature_sha256_excluding_name'})

    def test_unknown_attribute_and_cursor_truncation_fail(self):
        with self.assertRaisesRegex(ValueError, 'unsupported clip binding attribute'):
            source_anim.decode_clip(self._clip(scale=False, unknown=True), {11: 'Position/Neck/Head/Eye_L'})
        rec = self._clip(scale=True)
        rec['data']['m_MuscleClip']['m_Clip']['data']['m_ConstantClip']['data'].pop()
        with self.assertRaisesRegex(ValueError, 'constant clip truncated'):
            source_anim.decode_clip(rec, {11: 'Position/Neck/Head/Eye_L'})

    def test_clip_name_resolution_order_and_counts(self):
        entries = [
            {'path_id': 1, 'source_name': 'Take 001', 'signature': 'sig-a'},
            {'path_id': 2, 'source_name': 'Take 001', 'signature': 'sig-b'},
            {'path_id': 3, 'source_name': 'Take 001', 'signature': 'sig-infer-b'},
            {'path_id': 4, 'source_name': 'Take 001', 'signature': 'sig-c'},
            {'path_id': 5, 'source_name': 'Take 001', 'signature': 'sig-e'},
        ]
        controller = {1: ['ctrl_name'], 2: ['amb_a', 'amb_b']}
        container = {2: ['container_name']}
        reference = {'working_costume': 'ref-costume', 'clips': [
            {'path_id': 10, 'name': 'inferred_b', 'signature': 'sig-infer-b'},
            {'path_id': 11, 'name': 'multi_a', 'signature': 'sig-c'},
            {'path_id': 12, 'name': 'multi_b', 'signature': 'sig-c'},
        ]}
        res = clip_naming.resolve_clip_names(entries, controller_names=controller,
                                             container_names=container, reference=reference)
        by_pid = {e['path_id']: e for e in res['entries']}
        self.assertEqual((by_pid[1]['logical_name'], by_pid[1]['name_source']),
                         ('ctrl_name', 'animator_controller'))
        # Controller has two distinct names, so container name is used next.
        self.assertEqual((by_pid[2]['logical_name'], by_pid[2]['name_source']),
                         ('container_name', 'bundle_container'))
        # No unique controller/container name, unique value match to working costume -> INFERRED.
        self.assertEqual((by_pid[3]['logical_name'], by_pid[3]['name_source'], by_pid[3]['inferred']),
                         ('inferred_b', 'working_costume_value_match', True))
        self.assertEqual(by_pid[3]['working_costume'], 'ref-costume')
        # Ambiguous value match rejected; PathID fallback preserves the clip.
        self.assertEqual(by_pid[4]['logical_name'], 'clip_4')
        self.assertEqual(by_pid[4]['name_source'], 'path_id_fallback')
        self.assertFalse(by_pid[4]['inferred'])
        self.assertEqual(by_pid[5]['logical_name'], 'clip_5')
        self.assertEqual(len({e['logical_name'] for e in res['entries']}), 5)
        counts = res['counts']
        self.assertEqual(counts['animator_controller'], 1)
        self.assertEqual(counts['bundle_container'], 1)
        self.assertEqual(counts['working_costume_value_match_inferred'], 1)
        self.assertEqual(counts['path_id_fallback'], 2)
        self.assertEqual(counts['inferred_total'], 1)
        self.assertEqual(counts['controller_ambiguous_clip_count'], 1)
        self.assertEqual(counts['value_match_rejected_clip_count'], 2)

    def test_clip_name_resolution_scopes_controller_and_inferred_names_to_target_costume(self):
        self.assertEqual(
            clip_naming.target_scoped_clip_name('mouth_close12', 'animator_controller', '0126', '1408'),
            'an_chr0126_1408_face12_mouth_close')
        self.assertEqual(
            clip_naming.target_scoped_clip_name('an_chr0126_1008_face00_mouth_smile',
                                                'working_costume_value_match', '0126', '1408'),
            'an_chr0126_1408_face00_mouth_smile')
        entries = [{'path_id': 1, 'source_name': 'Take 001', 'signature': 's1'},
                   {'path_id': 2, 'source_name': 'Take 001', 'signature': 's2'}]
        ref = {'working_costume': 'w', 'clips': [
            {'path_id': 9, 'name': 'an_chr0126_1008_face00_mouth_smile', 'signature': 's2'}]}
        res = clip_naming.resolve_clip_names(
            entries, controller_names={1: ['mouth_close00']}, reference=ref,
            character_id='0126', costume_id='1408')
        by_pid = {e['path_id']: e for e in res['entries']}
        self.assertEqual(by_pid[1]['logical_name'], 'an_chr0126_1408_face00_mouth_close')
        self.assertEqual(by_pid[2]['logical_name'], 'an_chr0126_1408_face00_mouth_smile')
        self.assertEqual(by_pid[2]['working_clip'], 'an_chr0126_1008_face00_mouth_smile')
        self.assertTrue(by_pid[2]['inferred'])

    def test_clip_name_resolution_preserves_unique_source_names(self):
        entries = [{'path_id': 1, 'source_name': 'an_face00_eyeL_open', 'signature': 'x'},
                   {'path_id': 2, 'source_name': 'an_face00_eyeL_close', 'signature': 'y'}]
        res = clip_naming.resolve_clip_names(entries, controller_names={1: ['ignored']})
        self.assertFalse(res['needs_resolution'])
        self.assertEqual([e['logical_name'] for e in res['entries']],
                         ['an_face00_eyeL_open', 'an_face00_eyeL_close'])
        self.assertEqual(res['counts']['source_name'], 2)

    def test_config_schema_rejects_bad_clip_name_resolution(self):
        cfg_path = FIXTURES / 'configs/legacy/takamori_aiko_reception_of_smiles.json'
        if not cfg_path.is_file():
            self.skipTest('fixture config missing')
        base = config_mod.load_config(cfg_path)
        base = {k: v for k, v in base.items() if not k.startswith('_')}
        n = base['animation']['expected_unique_clips']
        good = copy.deepcopy(base)
        good['animation']['clip_name_resolution'] = [
            {'path_id': i, 'source_name': 'Take 001', 'logical_name': f'clip_{i}',
             'name_source': 'path_id_fallback', 'inferred': False}
            for i in range(n)
        ]
        config_mod.validate_config(good)
        # Duplicate logical names are rejected (no merge/drop).
        dup = copy.deepcopy(good)
        dup['animation']['clip_name_resolution'][1]['logical_name'] = \
            dup['animation']['clip_name_resolution'][0]['logical_name']
        with self.assertRaisesRegex(config_mod.ConfigValidationError, 'logical_name duplicate'):
            config_mod.validate_config(dup)
        # inferred must match only working_costume_value_match.
        bad_inf = copy.deepcopy(good)
        bad_inf['animation']['clip_name_resolution'][0]['inferred'] = True
        with self.assertRaisesRegex(config_mod.ConfigValidationError, 'inferred must be true'):
            config_mod.validate_config(bad_inf)
        # Length must equal expected_unique_clips.
        bad_len = copy.deepcopy(good)
        bad_len['animation']['clip_name_resolution'].pop()
        with self.assertRaisesRegex(config_mod.ConfigValidationError, 'length must equal'):
            config_mod.validate_config(bad_len)


class ApprovedTextureOnlyExtraTests(unittest.TestCase):
    def test_texture_extra_role_and_plan(self):
        self.assertEqual(_ignored_bundle_role('3d_tx_body3908_all.unity3d', '3908'),
                         'ignored_texture_bundle')
        self.assertEqual(_ignored_bundle_role('3d_tx_body2110_wave.unity3d', '2110'),
                         'ignored_texture_bundle')
        self.assertIsNone(_ignored_bundle_role('3d_tx_body9999_all.unity3d', '3908'))
        expected = sorted(_expected_bundle_names('0267', '3908', 'standard'))
        imported, ignored = plan_source_bundle_set(
            expected + ['3d_tx_body3908_all.unity3d'], '0267', '3908', 'standard')
        self.assertEqual(imported, expected)
        self.assertEqual(ignored, {'3d_tx_body3908_all.unity3d': 'ignored_texture_bundle'})
        # HQ_ONLY extra base texture bundle is also a candidate while complete HQ set exists.
        hq = sorted(_expected_bundle_names('0197', '2710', 'hq-only'))
        imp2, ign2 = plan_source_bundle_set(hq + ['3d_tx_body2710.unity3d'], '0197', '2710', 'hq-only')
        self.assertEqual(imp2, hq)
        self.assertEqual(ign2, {'3d_tx_body2710.unity3d': 'ignored_texture_bundle'})
        with self.assertRaisesRegex(InitConfigError, 'unrecognized extra'):
            plan_source_bundle_set(expected + ['3d_tx_body9999_all.unity3d'], '0267', '3908', 'standard')

    def _imported_with_material(self, *, material_pid=None, dependencies=None):
        texenvs = []
        if material_pid is not None:
            texenvs.append({'Key': '_MainTex', 'Value': {'m_Texture': {'m_PathID': material_pid}}})
        return {
            '3d_md_body3908': {'records': {
                1: _asset_bundle(dependencies),
                2: _bundle_record('Material', 2, {
                    'm_Name': 'mt_body3908',
                    'm_Shader': {'m_PathID': 99},
                    'm_SavedProperties': {'m_TexEnvs': texenvs},
                }),
            }},
        }

    def _candidate(self, *, with_texture=True, extra_material=False):
        records = {1: _asset_bundle()}
        if with_texture:
            records[555] = _bundle_record('Texture2D', 555, {
                'm_Name': 'tx_body3908_all', 'm_Width': 1024, 'm_Height': 1024,
            })
        if extra_material:
            records[777] = _bundle_record('Material', 777, {
                'm_Name': 'unexpected_material',
                'm_Shader': {'m_PathID': 99},
                'm_SavedProperties': {'m_TexEnvs': []},
            })
        return {'3d_tx_body3908_all': {'records': records}}

    def test_texture_extra_validation_accepts_unreferenced_texture_only_bundle(self):
        ignored = {'3d_tx_body3908_all.unity3d': 'ignored_texture_bundle'}
        evidence = _validate_ignored_texture_bundles(
            self._imported_with_material(material_pid=999),
            self._candidate(), ignored)
        self.assertEqual(evidence['3d_tx_body3908_all.unity3d']['texture_count'], 1)
        self.assertTrue(evidence['3d_tx_body3908_all.unity3d']['all_payload_assets_texture2d'])
        self.assertEqual(evidence['3d_tx_body3908_all.unity3d']['textures'][0]['name'], 'tx_body3908_all')
        # No texture candidates in ignored set -> no validation/evidence needed.
        self.assertEqual(_validate_ignored_texture_bundles({}, {}, {
            '3d_stage_3908.unity3d': 'ignored_stage_bundle',
        }), {})

    def test_texture_extra_validation_rejects_non_texture_payload(self):
        with self.assertRaisesRegex(InitConfigError, 'expected only Texture2D assets'):
            _validate_ignored_texture_bundles(
                self._imported_with_material(),
                self._candidate(extra_material=True),
                {'3d_tx_body3908_all.unity3d': 'ignored_texture_bundle'})
        with self.assertRaisesRegex(InitConfigError, 'expected only Texture2D assets'):
            _validate_ignored_texture_bundles(
                self._imported_with_material(),
                self._candidate(with_texture=False),
                {'3d_tx_body3908_all.unity3d': 'ignored_texture_bundle'})

    def test_texture_extra_validation_rejects_active_material_reference(self):
        with self.assertRaisesRegex(InitConfigError, 'referenced by active material'):
            _validate_ignored_texture_bundles(
                self._imported_with_material(material_pid=555),
                self._candidate(),
                {'3d_tx_body3908_all.unity3d': 'ignored_texture_bundle'})

    def test_texture_extra_validation_allows_embedded_duplicate_path_id(self):
        # Abyssal Moonlight: imported HQ bundle embeds tx_body2110_wave with the same
        # PathID as the unreferenced extra bundle; active material binds the embedded
        # copy (m_FileID 0), so the extra bundle is still unreferenced.
        imported = self._imported_with_material(material_pid=555)
        imported['3d_md_body3908']['records'][555] = _bundle_record('Texture2D', 555, {
            'm_Name': 'tx_body3908_all', 'm_Width': 1024, 'm_Height': 1024,
        })
        evidence = _validate_ignored_texture_bundles(
            imported, self._candidate(),
            {'3d_tx_body3908_all.unity3d': 'ignored_texture_bundle'})
        self.assertEqual(evidence['3d_tx_body3908_all.unity3d']['texture_count'], 1)

    def test_texture_extra_validation_rejects_imported_bundle_dependency(self):
        with self.assertRaisesRegex(InitConfigError, 'depends on ignored bundle'):
            _validate_ignored_texture_bundles(
                self._imported_with_material(dependencies=['3d_tx_body3908_all.unity3d']),
                self._candidate(),
                {'3d_tx_body3908_all.unity3d': 'ignored_texture_bundle'})


if __name__ == '__main__':
    unittest.main()
