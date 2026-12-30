import math
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
TEMPLATES = TEMPLATES_ROOT / 'shaders'
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.stages import validation as V

# Constants mirrored from CharacterCommon.cginc.
REFERENCE_DISTANCE = 4.0
REFERENCE_FOV_DEG = 32.0
OUTLINE_WIDTH = 0.7
OUTLINE_Z_OFFSET = 0.0015
VIEWPORT_HEIGHT_PX = 1080


def outline_ndc_width(distance, *, fov_deg=REFERENCE_FOV_DEG, width=OUTLINE_WIDTH,
                      z_offset=OUTLINE_Z_OFFSET, multiplier=1.0, enabled=True):
    """CPU reference model of CharaOutlinePosition's screen-space NDC width."""
    base_width_ndc = max(width, 0.0) * max(z_offset, 0.0) * 4.0
    width_multiplier = max(multiplier, 0.0) * min(max(enabled, 0.0), 1.0)
    reference_projection_y = 1.0 / math.tan(math.radians(REFERENCE_FOV_DEG * 0.5))
    projection_y = 1.0 / math.tan(math.radians(fov_deg * 0.5))
    fov_ratio = max(abs(projection_y), 1e-5) / reference_projection_y
    reference_depth = REFERENCE_DISTANCE * fov_ratio
    distance_scale = min(max(reference_depth / max(distance, 1e-4), 0.0), 1.0)
    return base_width_ndc * width_multiplier * distance_scale


def ndc_width_to_px(width_ndc, viewport_height_px=VIEWPORT_HEIGHT_PX):
    # NDC spans [-1, 1] vertically (2 units = viewport height).
    return width_ndc * 0.5 * viewport_height_px


class OutlineDistanceScalingTests(unittest.TestCase):
    def setUp(self):
        self.cg = (TEMPLATES / 'CharacterCommon.cginc').read_text(encoding='utf-8')
        self.shaders = {p.name: p.read_text(encoding='utf-8')
                        for p in sorted(TEMPLATES.glob('*.shader'))}

    def test_shared_include_has_distance_fov_falloff_and_global_controls(self):
        for token in ('CHARACTER_OUTLINE_REFERENCE_DISTANCE', 'CHARACTER_OUTLINE_REFERENCE_FOV_DEG',
                      '_OutlineWidthMultiplier', '_OutlineEnabled', 'widthMultiplier',
                      'UNITY_MATRIX_P._m11', 'saturate(referenceDepth / max(clipPos.w, 1e-4))',
                      'baseWidthNdc * widthMultiplier * distanceScale',
                      'clipPos.xy += offsetDir * widthNdc * clipPos.w'):
            self.assertIn(token, self.cg)
        # Close-up width formula remains the original _outlineParam.x * _outlineZOffset * 4.
        self.assertIn('max(_outlineParam.x, 0.0) * max(_outlineZOffset, 0.0) * 4.0', self.cg)
        # Disable clips shell outside the view volume.
        self.assertIn('return float4(2.0, 2.0, 2.0, 1.0);', self.cg)

    def test_all_outline_templates_expose_single_shared_controls(self):
        outline_templates = []
        for name, src in self.shaders.items():
            has_outline_pass = bool(re.search(r'#pragma\s+vertex\s+CharaOutlineVert\b', src))
            if has_outline_pass:
                outline_templates.append(name)
                self.assertRegex(src, r'_OutlineWidthMultiplier\s+\("[^"]*",\s*Float\)\s*=\s*1')
                self.assertRegex(src, r'\[Toggle\]\s+_OutlineEnabled\s+\("[^"]*",\s*Float\)\s*=\s*1')
            else:
                self.assertNotIn('CharaOutlineVert', src, name)
        self.assertEqual(sorted(outline_templates), [
            'Cygames_CharaDefault.shader',
            'Cygames_CharaDefaultNoOutLine.shader',
            'Cygames_CharaDefaultRich.shader',
            'Cygames_CharaTexLuminous.shader',
        ])

    def test_static_shader_source_report_flags(self):
        rep = V.check_shader_sources(TEMPLATES)
        self.assertTrue(rep['outline_position_clip_space'], rep)
        self.assertTrue(rep['outline_distance_scaling_ok'], rep)
        self.assertTrue(rep['outline_width_controls_ok'], rep)
        self.assertEqual(sorted(rep['outline_templates']), [
            'Cygames_CharaDefault.shader',
            'Cygames_CharaDefaultNoOutLine.shader',
            'Cygames_CharaDefaultRich.shader',
            'Cygames_CharaTexLuminous.shader',
        ])

    def test_near_medium_and_far_distance_widths(self):
        base = max(OUTLINE_WIDTH, 0.0) * max(OUTLINE_Z_OFFSET, 0.0) * 4.0
        near = outline_ndc_width(3.5)
        medium = outline_ndc_width(8.0)
        far = outline_ndc_width(16.0)
        # Near (<= 4m reference at 32 deg FOV) keeps the exact close-up NDC width.
        self.assertAlmostEqual(near, base, places=12)
        self.assertAlmostEqual(medium, base * 0.5, places=12)
        self.assertAlmostEqual(far, base * 0.25, places=12)
        # Screen-space pixels at 1080p: near matches old ~2.27px, medium halves, far thin.
        near_px = ndc_width_to_px(near)
        medium_px = ndc_width_to_px(medium)
        far_px = ndc_width_to_px(far)
        self.assertGreater(near_px, 2.0)
        self.assertLess(medium_px, near_px)
        self.assertLess(far_px, 1.0)
        self.assertGreater(far_px, 0.0)
        self.assertLess(medium_px, near_px * 0.75)
        # Incorrect old behavior was constant width at every distance.
        self.assertNotAlmostEqual(near, far)

    def test_field_of_view_adjusts_distance_transition(self):
        # At 8m, wider FOV makes the subject smaller on screen and shrinks outlines sooner;
        # narrower FOV keeps more width.
        w32 = outline_ndc_width(8.0, fov_deg=32.0)
        w60 = outline_ndc_width(8.0, fov_deg=60.0)
        w20 = outline_ndc_width(8.0, fov_deg=20.0)
        self.assertLess(w60, w32)
        self.assertLess(w32, w20)
        self.assertAlmostEqual(w60 / w32, (1.0 / math.tan(math.radians(30.0))) /
                               (1.0 / math.tan(math.radians(16.0))), places=12)
        # At the reference FOV the close-up width is unchanged up to the reference distance.
        self.assertAlmostEqual(outline_ndc_width(3.5, fov_deg=32.0),
                               max(OUTLINE_WIDTH, 0.0) * max(OUTLINE_Z_OFFSET, 0.0) * 4.0, places=12)

    def test_global_multiplier_and_disable(self):
        base = max(OUTLINE_WIDTH, 0.0) * max(OUTLINE_Z_OFFSET, 0.0) * 4.0
        self.assertAlmostEqual(outline_ndc_width(2.0, multiplier=0.5), base * 0.5, places=12)
        self.assertAlmostEqual(outline_ndc_width(2.0, multiplier=2.0), base * 2.0, places=12)
        self.assertEqual(outline_ndc_width(2.0, multiplier=0.0), 0.0)
        self.assertEqual(outline_ndc_width(2.0, enabled=False), 0.0)
        self.assertEqual(outline_ndc_width(16.0, multiplier=0.0), 0.0)


if __name__ == '__main__':
    unittest.main()
