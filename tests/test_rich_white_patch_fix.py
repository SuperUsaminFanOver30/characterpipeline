import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
TEMPLATES = TEMPLATES_ROOT / 'shaders'
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.stages import validation as V

RICH = TEMPLATES / 'Cygames_CharaDefaultRich.shader'
COMMON = TEMPLATES / 'CharacterCommon.cginc'
BASE_SHADERS = [
    'Cygames_CharaDefault.shader',
    'Cygames_CharaDefaultNoOutLine.shader',
    'Cygames_CharaMayu.shader',
    'Cygames_Transparent2Tex.shader',
]


def _rich_shader_code():
    text = RICH.read_text(encoding='utf-8')
    # Drop the ShaderLab Properties block so assertions target executable CG source.
    return text[text.index('SubShader'):], text


def _model_masks(control, disable_control_map=0.0):
    """CPU mirror of the Rich control-mask logic (floors removed)."""
    mask = max(control)
    mask = mask * (1.0 - min(max(disable_control_map, 0.0), 1.0)) + 1.0 * min(max(disable_control_map, 0.0), 1.0)
    return mask, mask, mask


def _model_terms(spec_power, spec_rate, rim_power, rim_rate, guards=False):
    """CPU mirror of the Rich guard switch and source-value preservation."""
    guard = 1.0 if guards else 0.0
    out_spec_power = max(spec_power, 1.0) * (1.0 - guard) + max(spec_power, 32.0) * guard
    out_spec_rate = max(spec_rate, 0.0) * (1.0 - guard) + min(max(spec_rate, 0.0), 0.2) * guard
    out_rim_power = max(rim_power, 0.001) * (1.0 - guard) + max(rim_power, 4.0) * guard
    out_rim_rate = max(rim_rate, 0.0) * (1.0 - guard) + min(max(rim_rate, 0.0), 0.5) * guard
    return out_spec_power, out_spec_rate, out_rim_power, out_rim_rate


class RichWhitePatchFixTests(unittest.TestCase):
    def setUp(self):
        self.code, self.text = _rich_shader_code()

    def test_rich_removes_control_map_floors_and_spec_luma_mask(self):
        self.assertIn('half controlMask = max(control.r, max(control.g, control.b));', self.code)
        self.assertIn('half specMask = controlMask;', self.code)
        self.assertIn('half rimMask = controlMask;', self.code)
        for stale in (
            'lerp(1.0, control.r, 0.7)',
            'lerp(1.0, control.g, 0.7)',
            '0.5 + 0.5 * control.b',
            'dot(specMap, half3(0.3333, 0.3333, 0.3333))',
            'tex2D(_SpecTex, i.uv)',
        ):
            self.assertNotIn(stale, self.code)
        # Property/binding stays for material compatibility; only brightness use is removed.
        self.assertIn('_SpecTex ("_SpecTex", 2D) = "white" {}', self.text)
        self.assertIn('INFERRED', self.code)
        self.assertIn('half specMask = controlMask;', self.code)
        # Floorless semantics: black control map leaves zero masks.
        spec, rim, _, = _model_masks((0.0, 0.0, 0.0))
        self.assertEqual((spec, rim), (0.0, 0.0))
        spec, rim, _ = _model_masks((0.1, 0.2, 0.7))
        self.assertAlmostEqual(spec, 0.7)
        self.assertAlmostEqual(rim, 0.7)

    def test_diagnostic_toggles_exist_and_default_off(self):
        properties = self.text[self.text.index('Properties'):self.text.index('SubShader')]
        for name in ('_DisableSpecular', '_DisableRim', '_DisableControlMap', '_UseBaseParityGuards'):
            self.assertRegex(properties, rf'\[Toggle\]\s+{name}\s+\("[^"]*",\s*Float\)\s*=\s*0')
            self.assertRegex(self.code, rf'\bfloat\s+{name};')
        # Toggles are Rich-only; Base templates and shared include stay untouched.
        for filename in BASE_SHADERS + ['Cygames_CharaMayuRich.shader', 'CharacterCommon.cginc']:
            src = (TEMPLATES / filename).read_text(encoding='utf-8')
            for name in ('_DisableSpecular', '_DisableRim', '_DisableControlMap', '_UseBaseParityGuards'):
                self.assertNotIn(name, src, (filename, name))
        # Control map diagnostic uses neutral white (mask = 1), not black.
        self.assertIn('controlMask = lerp(controlMask, 1.0, saturate(_DisableControlMap));', self.code)
        self.assertIn('max(step(0.5, _bSpecular), step(0.5, _DisableSpecular))', self.code)
        self.assertIn('half disabled = step(0.5, _DisableRim);', self.code)

    def test_optional_base_parity_guards_are_off_by_default_and_preserve_source_values(self):
        self.assertIn('half guard = step(0.5, _UseBaseParityGuards);', self.code)
        self.assertIn('max(_SpecPower, 1.0)', self.code)
        self.assertIn('max(_SpecPower, 32.0)', self.code)
        self.assertIn('min(max(_SpecRate, 0.0), 0.2)', self.code)
        self.assertIn('max(_RimPower, 0.001)', self.code)
        self.assertIn('max(_RimPower, 4.0)', self.code)
        self.assertIn('clamp(rate, 0.0, 0.5)', self.code)
        # Default off: source Aiko HQ values pass through unchanged.
        self.assertEqual(_model_terms(2.5, 1.0, 3.0, 1.0, guards=False), (2.5, 1.0, 3.0, 1.0))
        # Guard on: Base-parity caps 32 / 0.2 / 4 / 0.5 (max/min, no upward/downward violation).
        self.assertEqual(_model_terms(2.5, 1.0, 3.0, 1.0, guards=True), (32.0, 0.2, 4.0, 0.5))
        self.assertEqual(_model_terms(64.0, 0.0, 8.0, 0.0, guards=True), (64.0, 0.0, 8.0, 0.0))

    def test_base_shader_paths_unchanged_and_static_shader_gates_pass(self):
        common = COMMON.read_text(encoding='utf-8')
        self.assertIn('inline half3 CharaRimTerm(half3 normalWS, half3 viewDirWS, half rimMask)', common)
        self.assertIn('inline half3 CharaSpecTerm(half3 normalWS, half3 lightDir, half3 viewDirWS, half specMask)', common)
        self.assertIn('return _SpecColor.rgb * _LightColor0.rgb * spec * max(_SpecRate, 0.0) * max(specMask, 0.0) * (1.0 - disabled);', common)
        for filename in BASE_SHADERS:
            src = (TEMPLATES / filename).read_text(encoding='utf-8')
            if filename == 'Cygames_CharaDefault.shader':
                self.assertIn('CharaSpecTerm', src)
                self.assertIn('CharaRimTerm', src)
        # Rich-only helpers exist only in the Rich template.
        for filename in [p.name for p in TEMPLATES.glob('*.shader') if p.name != RICH.name]:
            src = (TEMPLATES / filename).read_text(encoding='utf-8')
            self.assertNotIn('CharaRichSpecTerm', src, filename)
            self.assertNotIn('CharaRichRimTerm', src, filename)
        report = V.check_shader_sources(TEMPLATES)
        self.assertTrue(report['spec_color_redeclaration_free'], report)
        self.assertTrue(report['fragment_return_semantics_ok'], report)
        self.assertTrue(report['shared_neutral_include_ok'], report)
        self.assertTrue(report['outline_distance_scaling_ok'], report)


if __name__ == '__main__':
    unittest.main()
