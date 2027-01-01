import hashlib
import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.source import asset_classifier as AC
from character_pipeline.source import source_anim as A
from character_pipeline.source import source_geom as G
from character_pipeline.add import unity_emit as UE
from character_pipeline.add.anim_writer import make_anim_yaml, make_editor_anim_yaml, make_runtime_anim_yaml
from character_pipeline.shared.shared_project import _shared_payload_digest, build_shared_payload
from character_pipeline.stages import analysis as analysis_stage
from character_pipeline.core.util import templates_root


@requires_fixtures
class AnimWriterConsolidationTests(unittest.TestCase):
    def test_modes_match_fixture_editor_and_runtime_anim_bytes(self):
        work = FIXTURES / 'work/tada_riina_dear_my_music'
        inv = json.loads((work / 'stages/05_animation/ANIMATION_INVENTORY.json').read_text())
        mapping = json.loads((work / 'stages/05_animation/ANIMATION_MAPPING.json').read_text())
        canon = {e['source_path']: e['canonical_path'] for e in mapping['entries']}
        clips = {c['name']: c for c in inv['clips']}
        self.assertTrue(clips)
        editor_dir = work / 'stages/05_animation/unity_animations'
        runtime_dir = FIXTURES / 'm15/export_project/Assets/CharacterExports/tada_riina_dear_my_music/Animations'
        for name, clip in clips.items():
            self.assertEqual(make_editor_anim_yaml(clip, canon),
                             (editor_dir / f'{name}.anim').read_text(), name)
            runtime_path = runtime_dir / f'{name}.anim'
            if runtime_path.is_file():
                self.assertEqual(make_runtime_anim_yaml(clip, canon), runtime_path.read_text(), name)
        # Modes are explicit and intentionally different (runtime has m_FloatCurves data).
        sample = clips[sorted(clips)[0]]
        editor = make_anim_yaml(sample, canon, mode='editor_curves_only')
        runtime = make_anim_yaml(sample, canon, mode='runtime_float_curves')
        self.assertIn('  m_FloatCurves: []', editor)
        self.assertNotIn('  m_FloatCurves: []', runtime)
        self.assertIn('  - curve:', runtime.split('  m_EditorCurves:', 1)[1])
        with self.assertRaises(ValueError):
            make_anim_yaml(sample, canon, mode='unknown')


class SharedEmitPrimitiveTests(unittest.TestCase):
    def test_controller_single_source_matches_both_modes_golden_hashes(self):
        canonical = templates_root() / 'cs/controller.cs.tmpl'
        shared_file = templates_root() / 'shared/runtime/CharacterPrototypeController.cs'
        self.assertTrue(canonical.is_file())
        self.assertTrue(shared_file.is_file())
        self.assertFalse(shared_file.is_symlink())
        self.assertEqual(shared_file.read_bytes(), canonical.read_bytes())
        template = canonical.read_text()
        shared = UE.render_shared_controller_cs(template)
        standalone = UE.render_standalone_controller_cs(template, {
            'names': {'asset_prefix': 'AbeNana', 'namespace': 'M8Prototype',
                      'controller_class': 'AbeNanaPrototypeController'}})
        self.assertEqual(hashlib.sha256(shared.encode()).hexdigest(),
                         '8a0b1ea638b2fe2e1d3a2e29a94601d8f79aa955a7588853bfa951845f5a0782')
        self.assertEqual(hashlib.sha256(standalone.encode()).hexdigest(),
                         '3893fe5cb5f08d3587b00f2d1e740552f0f2317025c9de5b6f10919b30721ba2')
        files, manifest = build_shared_payload()
        ctrl_rel = 'Assets/CharacterPipeline/Runtime/CharacterPrototypeController.cs'
        self.assertEqual(files[ctrl_rel]['content'].decode('utf-8'), shared)
        self.assertEqual(manifest[ctrl_rel]['sha256'], hashlib.sha256(shared.encode()).hexdigest())

    @requires_fixtures
    def test_meta_fbx_prefab_and_guid_remap_helpers_match_fixture_artifacts(self):
        guid = 'a' * 32
        for kind in ('cs', 'shader', 'cginc', 'native', 'text', 'default', 'folder', 'prefab'):
            self.assertEqual(UE.render_meta(kind, guid), UE._META_TEMPLATES[kind].format(guid=guid))
        self.assertIn('mainObjectFileID: 7400000', UE.native_meta(guid, main_object_file_id=7400000))
        self.assertIn('mainObjectFileID: 2100000', UE.native_meta(guid))
        self.assertEqual(UE.remap_material_guid_refs('guid: ' + '1' * 32, {'1' * 32: '2' * 32}),
                         'guid: ' + '2' * 32)
        with self.assertRaisesRegex(ValueError, 'unknown GUID'):
            UE.remap_material_guid_refs('guid: ' + '3' * 32, {}, on_unknown='error',
                                        context='material M')
        proj = FIXTURES / 'shared_project'
        cid = 'tada_riina_dear_my_music'
        manifest = json.loads((proj / f'Pipeline/costumes/{cid}.json').read_text())
        mapping = json.loads((proj / f'Assets/Characters/{cid}/Resources/{cid}/MaterialSlotMapping.json').read_text())
        variant = mapping['variants'][0]
        fbx_rel = variant['fbxAssetPath']
        fbx_meta_rel = fbx_rel + '.meta'
        rendered_fbx_meta = UE.render_fbx_meta(variant['fbxGuid'], variant['slots'])
        self.assertIn('    isReadable: 1\n', rendered_fbx_meta)
        self.assertIn('    legacyComputeAllNormalsFromSmoothingGroupsWhenMeshHasBlendShapes: 1\n',
                      rendered_fbx_meta)
        expected_fixture_meta = (proj / fbx_meta_rel).read_text()
        expected_fixture_meta = expected_fixture_meta.replace(
            '    isReadable: 0\n', '    isReadable: 1\n', 1).replace(
            '    legacyComputeAllNormalsFromSmoothingGroupsWhenMeshHasBlendShapes: 0\n',
            '    legacyComputeAllNormalsFromSmoothingGroupsWhenMeshHasBlendShapes: 1\n', 1)
        self.assertEqual(rendered_fbx_meta, expected_fixture_meta)
        prefab_rel = variant['prefabAssetPath']
        self.assertEqual(UE.render_prefab_yaml(prefab_rel, variant['fbxGuid'], root_seed='m14-prefab-root::'),
                         (proj / prefab_rel).read_text())
        self.assertIn(fbx_meta_rel, manifest['files'])
        self.assertIn(prefab_rel, manifest['files'])
        self.assertIn('isReadable: 1', rendered_fbx_meta)
        self.assertIn('legacyComputeAllNormalsFromSmoothingGroupsWhenMeshHasBlendShapes: 1', rendered_fbx_meta)


@requires_fixtures
class ClassifierConsolidationTests(unittest.TestCase):
    def test_golden_classification_counts_and_shared_predicates(self):
        root = FIXTURES / 'work/takamori_aiko_reception_of_smiles/stages/02_analysis/dumps/character'
        self.assertTrue(root.is_dir())
        counts_analysis = Counter()
        counts_geom = Counter()
        for p in sorted(root.rglob('*.json')):
            data = json.loads(p.read_text())
            counts_analysis[analysis_stage.classify_dump(data)] += 1
            counts_geom[G.asset_type(data)] += 1
        self.assertEqual(dict(sorted(counts_analysis.items())), {
            'AnimationClip': 116, 'Animator': 4, 'AnimatorController': 2, 'AssetBundle': 11,
            'Avatar': 4, 'GameObject': 372, 'Material': 10, 'Mesh': 6, 'MonoScript': 8,
            'Other': 8, 'Shader': 16, 'SkinnedMeshRenderer': 6, 'Texture2D': 16, 'Transform': 372,
        })
        self.assertEqual(dict(sorted(counts_geom.items())), {
            'AnimationClip': 116, 'Animator': 4, 'AnimatorController': 2, 'AssetBundle': 11,
            'Avatar': 4, 'GameObject': 372, 'Material': 10, 'Mesh': 6, 'MonoBehaviour': 8,
            'MonoScript': 8, 'Shader': 16, 'SkinnedMeshRenderer': 6, 'Texture2D': 16, 'Transform': 372,
        })
        self.assertIs(analysis_stage.classify_dump, AC.classify_dump)
        self.assertIs(A.is_clip, AC.is_clip)
        self.assertIs(A.is_avatar, AC.is_avatar)
        self.assertIs(A.is_controller, AC.is_controller)


if __name__ == '__main__':
    unittest.main()
