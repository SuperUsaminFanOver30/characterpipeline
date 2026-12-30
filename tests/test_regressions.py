import json, shutil, tempfile, unittest
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.configuration.config import load_config
from character_pipeline.stages import validation as V
from character_pipeline.stages.animation import validate_recursive_target_paths

TEMPLATES = TEMPLATES_ROOT / 'shaders'
FIXTURES = FIXTURES_DIR
ABE_CFG = FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json'
ABE_RUN = FIXTURES / 'runs/m08_abe'
NAO_RUN = FIXTURES / 'runs/m08_kamiya'

class ShaderRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='m8_shader_'))
        self.dir = self.tmp / 'shaders'; shutil.copytree(TEMPLATES, self.dir)
    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
    def test_neutral_shader_templates_pass(self):
        r = V.check_shader_sources(self.dir)
        self.assertTrue(r['spec_color_redeclaration_free'], r)
        self.assertTrue(r['fragment_return_semantics_ok'], r)
        self.assertTrue(r['shared_neutral_include_ok'], r)
        self.assertTrue(r['outline_position_clip_space'], r)
        self.assertFalse(r['outline_old_object_space_extrusion_present'])
    def test_spec_color_redeclaration_fails(self):
        p = self.dir / 'CharacterCommon.cginc'; p.write_text(p.read_text() + '\nfixed4 _SpecColor;\n')
        r = V.check_shader_sources(self.dir)
        self.assertFalse(r['spec_color_redeclaration_free'])
        self.assertTrue(r['spec_color_redeclarations'])
    def test_missing_sv_target_fails(self):
        p = self.dir / 'CharacterCommon.cginc'; t = p.read_text().replace('inline fixed4 CharaOutlineFrag(chara_outline_v2f i) : SV_Target', 'inline fixed4 CharaOutlineFrag(chara_outline_v2f i)')
        p.write_text(t)
        r = V.check_shader_sources(self.dir)
        self.assertFalse(r['fragment_return_semantics_ok'])
    def test_object_space_outline_extrusion_fails(self):
        p = self.dir / 'CharacterCommon.cginc'; t = p.read_text()
        start = t.index('inline float4 CharaOutlinePosition(chara_appdata v)')
        end = t.index('\n}', start) + 2
        t = t[:start] + 'inline float4 CharaOutlinePosition(chara_appdata v)\n{\n    float3 n = normalize(v.normal);\n    v.vertex.xyz += n * 0.01;\n    return UnityObjectToClipPos(v.vertex);\n}' + t[end:]
        p.write_text(t)
        r = V.check_shader_sources(self.dir)
        self.assertFalse(r['outline_position_clip_space'])
        self.assertTrue(r['outline_old_object_space_extrusion_present'])

class MaterialAndValidationRegressionTests(unittest.TestCase):
    def test_m_texenvs_requires_header(self):
        good = '  m_SavedProperties:\n    serializedVersion: 3\n    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {fileID: 2800000, guid: 0123456789abcdef0123456789abcdef, type: 3}\n'
        self.assertTrue(V.parse_material_texenvs(good)['has_header'])
        bad = good.replace('    m_TexEnvs:\n', '')
        self.assertFalse(V.parse_material_texenvs(bad)['has_header'])

    def test_recursive_nested_target_validator_fails_direct_child_assumption(self):
        src_prefix = 'Position/Neck/Head/'
        canon_prefix = 'Position/Root/Waist/Chest/Neck/Head/'
        paths = ['Position/Neck/Head/Eye_L', 'Position/Neck/Head/Eye_L/EX_eye_L_01']
        prefixes = {'Position', 'Position/Root', 'Position/Root/Waist', 'Position/Root/Waist/Chest', 'Position/Root/Waist/Chest/Neck', 'Position/Root/Waist/Chest/Neck/Head'}
        canonical = prefixes | {canon_prefix + 'Eye_L', canon_prefix + 'Eye_L/EX_eye_L_01', canon_prefix + 'Head'}
        leaves = {'Eye_L': [canon_prefix + 'Eye_L'], 'EX_eye_L_01': [canon_prefix + 'Eye_L/EX_eye_L_01']}
        canon, issues, nested = validate_recursive_target_paths(paths, canonical, src_prefix, canon_prefix, leaves)
        self.assertFalse(issues); self.assertEqual(len(nested), 1)
        # broken direct-child assumption: nested path missing from canonical set
        canonical_broken = canonical - {canon_prefix + 'Eye_L/EX_eye_L_01'}
        _, issues_broken, _ = validate_recursive_target_paths(paths, canonical_broken, src_prefix, canon_prefix, leaves)
        self.assertTrue(issues_broken)

class GeneratedProjectNegativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (ABE_RUN / 'unity_project').is_dir():
            raise unittest.SkipTest('generated runs not present; run M8 pipeline first')
        cls.cfg = load_config(ABE_CFG)
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='m8_neg_'))
        shutil.copytree(ABE_RUN / 'unity_project', self.tmp / 'unity_project')
    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
    def _validate(self):
        return V.validate_project(self.cfg, self.tmp, stage4_dir=ABE_RUN / 'stages/04_materials', stage3_dir=ABE_RUN / 'stages/03_geometry', stage5_dir=ABE_RUN / 'stages/05_animation')
    def _assert_failed(self, res, check_name):
        self.assertEqual(res['status'], 'FAILED')
        bad = [c['name'] for c in res['checks'] if c['status'] != 'PASSED']
        self.assertIn(check_name, bad)
    def test_generated_abe_project_passes(self):
        res = self._validate(); self.assertEqual(res['status'], 'PASSED', [c for c in res['checks'] if c['status']!='PASSED'])
    def test_missing_m_texenvs_fails(self):
        p = self.tmp / 'unity_project/Assets/AbeNana/Resources/Materials/HQ/mt_body1307_hq.mat'
        p.write_text(p.read_text().replace('    m_TexEnvs:\n', '', 1))
        self._assert_failed(self._validate(), 'materials_m_texenvs_layout')
    def test_unbound_required_texture_fails(self):
        root = self.tmp / 'unity_project/Assets/AbeNana/Resources/Materials/HQ'
        p = root / 'mt_body1307_hq.mat'; txt = p.read_text()
        import re
        txt = re.sub(r'    - _MainTex:\n        m_Texture: \{fileID: 2800000, guid: [0-9a-f]{32}, type: 3\}', '    - _MainTex:\n        m_Texture: {fileID: 0}', txt)
        p.write_text(txt)
        self._assert_failed(self._validate(), 'renderer_material_assignments_and_required_textures')
    def test_missing_fbx_external_objects_fails(self):
        p = self.tmp / 'unity_project/Assets/AbeNana/Resources/Models/AbeNana_Integrated_HQ.fbx.meta'
        import re
        t = re.sub(r'  externalObjects:\n(?:  - first:\n(?:.*\n)*?    second: \{fileID: 2100000, guid: [0-9a-f]{32}, type: 2\}\n)+', '  externalObjects: {}\n', p.read_text())
        p.write_text(t)
        self._assert_failed(self._validate(), 'canonical_slot_mapping_fbx_remaps_and_prefabs')
    def test_missing_prefab_fails(self):
        (self.tmp / 'unity_project/Assets/AbeNana/Prefabs/AbeNana_Base.prefab').unlink()
        self._assert_failed(self._validate(), 'canonical_slot_mapping_fbx_remaps_and_prefabs')
    def test_mapping_mismatch_fails(self):
        p = self.tmp / 'unity_project/Assets/AbeNana/Resources/MaterialSlotMapping.json'
        d = json.loads(p.read_text()); d['variants'][0]['slots'][0]['materialGuid'] = '0'*32; p.write_text(json.dumps(d))
        self._assert_failed(self._validate(), 'renderer_material_assignments_and_required_textures')
    def test_leftover_other_character_name_fails(self):
        p = self.tmp / 'unity_project/Assets/AbeNana/README_EXTRA.md'; p.write_text('leftover Kamiya Nao text')
        self._assert_failed(self._validate(), 'no_leftover_other_character_names')
    def test_missing_audio_module_fails(self):
        p = self.tmp / 'unity_project/Packages/manifest.json'; d = json.loads(p.read_text()); d['dependencies'].pop('com.unity.modules.audio', None); p.write_text(json.dumps(d))
        self._assert_failed(self._validate(), 'project_runtime_and_animation_controller_fixes')
    def test_legacy_name_remap_in_controller_fails(self):
        p = self.tmp / 'unity_project/Assets/AbeNana/Scripts/AbeNanaPrototypeController.cs'
        p.write_text(p.read_text().replace('slot.materialResourcePath', 'byName[slot.material]'))
        self._assert_failed(self._validate(), 'canonical_slot_mapping_fbx_remaps_and_prefabs')

if __name__ == '__main__':
    unittest.main()
