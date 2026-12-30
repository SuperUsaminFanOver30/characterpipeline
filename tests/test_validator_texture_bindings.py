import json, re, shutil, tempfile, unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.configuration.config import load_config
from character_pipeline.stages import validation as V
from character_pipeline.stages.materials import derive_source_texture_binding_state, derive_source_texture_bindings, _make_material_yaml

KIRARI_CFG = FIXTURES / 'configs/legacy/moroboshi_kirari_happy_happy_wonderland.json'
NAO_CFG = FIXTURES / 'configs/legacy/kamiya_nao_gust_of_passion.json'
NEW_RUNS = FIXTURES / 'runs'
KIRARI_RUN = NEW_RUNS / 'm81_kirari'
NAO_RUN = NEW_RUNS / 'm81_nao'
ABE_RUN = NEW_RUNS / 'm81_abe'

LUMINOUS_MATERIALS = [
    'mt_body3902_lum',
    'mt_body3902_lum_hq',
    'mt_chr0271_3902_obj_lum',
    'mt_chr0271_3902_obj_lum_hq',
]


class SourceTextureBindingDerivationTests(unittest.TestCase):
    def test_path_id_zero_is_source_unset_and_nonzero_is_source_set(self):
        self.assertEqual(derive_source_texture_binding_state({'file_id': 0, 'path_id': 0}), 'SOURCE_UNSET')
        self.assertEqual(derive_source_texture_binding_state({'file_id': 0, 'path_id': None}), 'SOURCE_UNSET')
        self.assertEqual(derive_source_texture_binding_state({'file_id': 0, 'path_id': 2681332229659664001}), 'SOURCE_SET')
        d = derive_source_texture_bindings({
            '_ControlMap': {'path_id': 0},
            '_MainTex': {'path_id': 12345},
        })
        self.assertEqual(d['_ControlMap']['source_binding_state'], 'SOURCE_UNSET')
        self.assertFalse(d['_ControlMap']['required'])
        self.assertEqual(d['_MainTex']['source_binding_state'], 'SOURCE_SET')
        self.assertTrue(d['_MainTex']['required'])

    def test_material_yaml_leaves_source_unset_slot_unbound_without_placeholder(self):
        src_tex = {
            '_MainTex': {'path_id': 12345, 'scale': {'x': 1, 'y': 1}, 'offset': {'x': 0, 'y': 0}},
            '_ControlMap': {'path_id': 0, 'scale': {'x': 1, 'y': 1}, 'offset': {'x': 0, 'y': 0}},
        }
        plan = [
            {'property': '_MainTex', 'binding_state': 'resolved', 'texture_name': 'tx_main', 'required': True},
            {'property': '_ControlMap', 'binding_state': 'unset_or_default_texture', 'texture_name': None, 'required': False},
        ]
        yaml = _make_material_yaml({'m_Name': 'M_Test', 'm_SavedProperties': {'m_TexEnvs': []}}, plan,
                                   {'tx_main': 'a' * 32}, 'b' * 32, src_tex)
        self.assertIn(f"    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {'a' * 32}, type: 3}}", yaml)
        self.assertIn('    - _ControlMap:\n        m_Texture: {fileID: 0}', yaml)
        self.assertNotIn('placeholder', yaml.lower())

    def test_config_required_must_match_source_binding_state(self):
        src_set = {'_ControlMap': {'path_id': 987, 'scale': {'x': 1, 'y': 1}, 'offset': {'x': 0, 'y': 0}}}
        plan_unset = [{'property': '_ControlMap', 'binding_state': 'unset_or_default_texture', 'texture_name': None, 'required': False}]
        with self.assertRaisesRegex(RuntimeError, 'source/config texture binding mismatch.*SOURCE_SET'):
            _make_material_yaml({'m_Name': 'M_Set', 'm_SavedProperties': {'m_TexEnvs': []}}, plan_unset, {}, 'b' * 32, src_set)
        src_unset = {'_ControlMap': {'path_id': 0, 'scale': {'x': 1, 'y': 1}, 'offset': {'x': 0, 'y': 0}}}
        plan_req = [{'property': '_ControlMap', 'binding_state': 'resolved', 'texture_name': 'tx', 'required': True}]
        with self.assertRaisesRegex(RuntimeError, 'source/config texture binding mismatch.*SOURCE_UNSET'):
            _make_material_yaml({'m_Name': 'M_Unset', 'm_SavedProperties': {'m_TexEnvs': []}}, plan_req, {'tx': 'a' * 32}, 'b' * 32, src_unset)


class ValidatorSourceBindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for p in (KIRARI_RUN, NAO_RUN, ABE_RUN):
            if not (p / 'unity_project').is_dir():
                raise unittest.SkipTest(f'clean validator-fix run not present: {p}')

    def _copy_project(self, run):
        td = Path(tempfile.mkdtemp(prefix='m81_bind_'))
        self.addCleanup(shutil.rmtree, td, True)
        shutil.copytree(run / 'unity_project', td / 'unity_project')
        return td

    def _validate(self, cfg, run, td):
        return V.validate_project(cfg, td, stage4_dir=run / 'stages/04_materials',
                                  stage3_dir=run / 'stages/03_geometry', stage5_dir=run / 'stages/05_animation')

    def _check(self, res, name):
        return next(c for c in res['checks'] if c['name'] == name)

    def test_kirari_controlmap_is_source_unset_passes_and_listed(self):
        cfg = load_config(KIRARI_CFG)
        res = V.validate_project(cfg, KIRARI_RUN)
        self.assertEqual(res['status'], 'PASSED', [c for c in res['checks'] if c['status'] != 'PASSED'])
        slots = res['source_unset_texture_slots']
        got = {(s['material'], s['property'], s['state']) for s in slots}
        for mat in LUMINOUS_MATERIALS:
            self.assertIn((mat, '_ControlMap', 'SOURCE_UNSET'), got)
        check = self._check(res, 'renderer_material_assignments_and_required_textures')
        self.assertEqual(check['status'], 'PASSED')
        listed = {(s['material'], s['property'], s['state']) for s in check['details']['source_unset_slots']}
        for mat in LUMINOUS_MATERIALS:
            self.assertIn((mat, '_ControlMap', 'SOURCE_UNSET'), listed)
        self.assertTrue(check['details']['derived_from_source_bindings'])
        # stage 04 audit lists source-unset slots and derived states
        mats = json.loads((KIRARI_RUN / 'stages/04_materials/materials.json').read_text())
        audit = mats['texture_binding_audit']
        audit_set = {(s['material'], s['property'], s['state']) for s in audit['source_unset_slots']}
        for mat in LUMINOUS_MATERIALS:
            self.assertIn((mat, '_ControlMap', 'SOURCE_UNSET'), audit_set)
        # mapping carries derived source states; generated material has fileID 0, no placeholder
        mapping = json.loads((KIRARI_RUN / 'unity_project/Assets/MoroboshiKirari/Resources/MaterialSlotMapping.json').read_text())
        for mat in LUMINOUS_MATERIALS:
            slot = next(s for v in mapping['variants'] for s in v['slots'] if s['material'] == mat)
            tb = {b['property']: b for b in slot['textureBindings']}
            self.assertEqual(tb['_ControlMap']['sourceBindingState'], 'SOURCE_UNSET')
            self.assertFalse(tb['_ControlMap']['required'])
            self.assertEqual(tb['_MainTex']['sourceBindingState'], 'SOURCE_SET')
            self.assertTrue(tb['_MainTex']['required'])
            mat_path = KIRARI_RUN / 'unity_project' / slot['materialAssetPath']
            txt = mat_path.read_text()
            self.assertRegex(txt, r'    - _ControlMap:\n        m_Texture: \{fileID: 0\}')
        self.assertIn('SOURCE_UNSET', (KIRARI_RUN / 'unity_project/Assets/MoroboshiKirari/Editor/CharacterEditorValidator.cs').read_text())

    def test_source_set_texture_unbound_still_fails(self):
        cfg = load_config(KIRARI_CFG)
        td = self._copy_project(KIRARI_RUN)
        p = td / 'unity_project/Assets/MoroboshiKirari/Resources/Materials/Base/mt_body3902_lum.mat'
        txt = p.read_text()
        txt = re.sub(r'(    - _MainTex:\n        m_Texture: )\{fileID: 2800000, guid: [0-9a-f]{32}, type: 3\}', r'\1{fileID: 0}', txt)
        p.write_text(txt)
        res = self._validate(cfg, KIRARI_RUN, td)
        self.assertEqual(res['status'], 'FAILED')
        check = self._check(res, 'renderer_material_assignments_and_required_textures')
        self.assertEqual(check['status'], 'FAILED')
        self.assertTrue(any('required texture unbound mt_body3902_lum._MainTex (SOURCE_SET)' in x for x in check['details']['issues']))

    def test_source_set_controlmap_is_not_globally_exempt(self):
        cfg = load_config(NAO_CFG)
        td = self._copy_project(NAO_RUN)
        p = td / 'unity_project/Assets/KamiyaNao/Resources/Materials/HQ/mt_body2609_hq.mat'
        txt = p.read_text()
        txt = re.sub(r'(    - _ControlMap:\n        m_Texture: )\{fileID: 2800000, guid: [0-9a-f]{32}, type: 3\}', r'\1{fileID: 0}', txt)
        p.write_text(txt)
        res = self._validate(cfg, NAO_RUN, td)
        self.assertEqual(res['status'], 'FAILED')
        check = self._check(res, 'renderer_material_assignments_and_required_textures')
        self.assertEqual(check['status'], 'FAILED')
        self.assertTrue(any('required texture unbound mt_body2609_hq._ControlMap (SOURCE_SET)' in x for x in check['details']['issues']))

    def test_generated_validator_uses_source_binding_states_not_hardcoded_props(self):
        txt = (KIRARI_RUN / 'unity_project/Assets/MoroboshiKirari/Editor/CharacterEditorValidator.cs').read_text()
        self.assertIn('binding.sourceBindingState == "SOURCE_SET"', txt)
        self.assertIn('binding.sourceBindingState == "SOURCE_UNSET"', txt)
        self.assertIn('slot.textureBindings', txt)
        self.assertIn('source_unset_texture_slots', txt)
        self.assertNotIn('prop != "_SpecTex"', txt)
        self.assertNotIn('prop == "_ControlMap"', txt)

    def test_nao_and_abe_controlmap_source_set_and_required(self):
        for cfg_path, run, mat_hq in ((NAO_CFG, NAO_RUN, 'mt_body2609_hq'), (FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json', ABE_RUN, 'mt_body1307_hq')):
            res = V.validate_project(load_config(cfg_path), run)
            self.assertEqual(res['status'], 'PASSED', [c for c in res['checks'] if c['status'] != 'PASSED'])
            mats = json.loads((run / 'stages/04_materials/materials.json').read_text())
            ma = next(m for m in mats['material_assets'] if m['name'] == mat_hq)
            tb = {b['property']: b for b in ma['texture_bindings']}
            self.assertEqual(tb['_ControlMap']['source_binding_state'], 'SOURCE_SET')
            self.assertTrue(tb['_ControlMap']['required'])


if __name__ == '__main__':
    unittest.main()
