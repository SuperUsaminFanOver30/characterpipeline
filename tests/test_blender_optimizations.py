import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
BLENDER = TEMPLATES_ROOT / 'blender'
GEOMETRY_STAGE = PIPELINE_DIR / 'src/character_pipeline/stages/geometry.py'


class BlenderOptimizationContractTests(unittest.TestCase):
    def test_blender_scripts_are_valid_python(self):
        for path in (
            BLENDER / 'blender_combined_import.py',
            BLENDER / 'combine_character.py',
            BLENDER / 'blender_import_combine.py',
            BLENDER / 'build_prototype.py',
        ):
            compile(path.read_text(encoding='utf-8'), str(path), 'exec')

    def test_stage03_uses_single_process_import_combine_orchestrator(self):
        geom = GEOMETRY_STAGE.read_text(encoding='utf-8')
        self.assertIn('blender_import_combine.py', geom)
        self.assertNotIn('blender_combined_import.py', geom)
        self.assertNotIn('combine_character.py', geom)
        orchestrator = (BLENDER / 'blender_import_combine.py').read_text(encoding='utf-8')
        self.assertIn('importer.run_import(', orchestrator)
        self.assertIn('combiner.run_combine(', orchestrator)
        self.assertIn('def run_import(', (BLENDER / 'blender_combined_import.py').read_text(encoding='utf-8'))
        self.assertIn('def run_combine(', (BLENDER / 'combine_character.py').read_text(encoding='utf-8'))

    def test_prototype_and_combine_hot_loop_optimizations_present(self):
        proto = (BLENDER / 'build_prototype.py').read_text(encoding='utf-8')
        self.assertIn('fc.keyframe_points.add(2)', proto)
        self.assertIn('preview_material_cache', proto)
        self.assertIn('reset_pose(update=False)', proto)
        combine = (BLENDER / 'combine_character.py').read_text(encoding='utf-8')
        self.assertIn('collections.Counter(p.material_index', combine)
        self.assertIn('struct.pack', combine)


if __name__ == '__main__':
    unittest.main()
