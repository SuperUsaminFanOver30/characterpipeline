import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.core import fingerprint as FP
from character_pipeline.add import assets
from character_pipeline.shared import shared_candidate, shared_manifests, shared_project
from character_pipeline.shared import shared_snapshot
from character_pipeline.source import source_anim as A
from character_pipeline.source import source_geom as G
from character_pipeline.core import util


class DeadCodeCleanupTests(unittest.TestCase):
    def test_dead_private_helpers_removed_and_public_compat_helpers_deprecated(self):
        for obj, name in (
            (assets, '_rb_meta'),
            (assets, 'guaranteed_parent_dirs'),
            (assets, '_copy_with_guid'),
            (assets, 'shader_files_candidate'),
            (shared_manifests, '_meta_template_for_rel'),
            (shared_snapshot, '_all_project_meta_guids'),
            (shared_candidate, '_add_file_entry'),
            (shared_project, '_meta_template_for_rel'),
            (shared_project, '_all_project_meta_guids'),
            (shared_project, '_add_file_entry'),
        ):
            self.assertFalse(hasattr(obj, name), name)
        for name in ('WORK', 'SCRATCH'):
            self.assertFalse(hasattr(G, name), name)
        for name in ('ROOT', 'WORK', 'SCRATCH'):
            self.assertFalse(hasattr(A, name), name)
        for fn in (G.bind_pose_matrices, G.shape_key_summary, G.hierarchy_snapshot,
                   G.inv4, G.mat_to_trs, G.qangle_deg, G.unity_quat_to_blender,
                   A.sha256_text, util.resolve_tool_path, util.source_bundle_files,
                   util.tool_versions):
            self.assertIn('Deprecated', fn.__doc__ or '', fn.__name__)


class PipelineCodeHashCleanupTests(unittest.TestCase):
    def test_legacy_blender_tooling_excluded_from_runtime_code_hash(self):
        with tempfile.TemporaryDirectory(prefix='p31_hash_') as td:
            root = Path(td)
            src = root / 'src/character_pipeline'
            templates = src / 'resources/templates'
            runtime = templates / 'blender/combine_character.py'
            legacy = templates / 'blender/integration/rendering.py'
            for path, text in (
                (runtime, '# runtime v1\n'),
                (legacy, '# legacy v1\n'),
                (templates / 'blender/integration/integration_validator.py', '# legacy validator\n'),
                (templates / 'blender/integration/material_reconstruction.py', '# legacy material\n'),
                (templates / 'shaders/UnlitTexture.shader', 'Shader "Unlit" {}\n'),
                (src / 'core' / 'util.py', 'X = 1\n'),
            ):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding='utf-8')
            first = FP.pipeline_code_hashes(root)
            self.assertIn('src/character_pipeline/core/util.py', first)
            self.assertIn('src/character_pipeline/resources/templates/blender/combine_character.py', first)
            self.assertIn('src/character_pipeline/resources/templates/shaders/UnlitTexture.shader', first)
            self.assertFalse(any('integration/rendering.py' in k or 'integration_validator.py' in k
                                 or 'material_reconstruction.py' in k for k in first))
            legacy.write_text('# legacy v2\n', encoding='utf-8')
            self.assertEqual(FP.pipeline_code_hashes(root), first)
            runtime.write_text('# runtime v2\n', encoding='utf-8')
            self.assertNotEqual(FP.pipeline_code_hashes(root), first)


if __name__ == '__main__':
    unittest.main()
