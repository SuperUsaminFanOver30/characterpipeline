import hashlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.configuration.config_generator import InitConfigError, _Provenance, _validate_roles_against_content, derive_draft_from_dumps, verify_draft_independent
from character_pipeline.add.costume import detect_profile
from character_pipeline.stages.discovery import discover_source
from character_pipeline.core.util import prepare_selected_source, source_ignored_files, contains_forbidden_token


class NonShaderFixTests(unittest.TestCase):
    def test_forbidden_token_boundaries_avoid_numeric_and_word_false_positives(self):
        self.assertFalse(contains_forbidden_token('value: 0.10048522', '100485'))
        self.assertTrue(contains_forbidden_token('/100485 - Dreamin', '100485'))
        self.assertFalse(contains_forbidden_token('anastasia_shine_by_me', 'Shin'))
        self.assertTrue(contains_forbidden_token('KamiyaNao', 'Kamiya'))
        self.assertTrue(contains_forbidden_token('Sato Shin', 'Shin'))
    def test_source_scan_only_unity3d_and_lists_ignored_files(self):
        with tempfile.TemporaryDirectory(prefix='source_scan_') as td:
            src = Path(td) / 'Character' / 'Costume'
            src.mkdir(parents=True)
            (src / '3d_chara_head_0100_1000.unity3d').write_bytes(b'x')
            (src / 'card.json').write_text('{}')
            self.assertEqual(source_ignored_files(src), ['card.json'])
            selection = Path(td) / 'selection'
            out = prepare_selected_source(src, ['3d_chara_head_0100_1000.unity3d'], selection)
            self.assertEqual(out.resolve(), selection.resolve())
            self.assertEqual(sorted(p.name for p in out.iterdir()), ['3d_chara_head_0100_1000.unity3d'])
            self.assertTrue((src / 'card.json').is_file())
            disc = discover_source(src)
            self.assertEqual(disc['bundle_count'], 1)
            self.assertEqual(disc['ignored_files'], ['card.json'])

    def test_detect_profile_lists_ignored_card_json(self):
        with tempfile.TemporaryDirectory(prefix='profile_scan_') as td:
            src = Path(td) / 'Character' / 'Costume'
            src.mkdir(parents=True)
            for name in (
                '3d_chara_body_1000.unity3d',
                '3d_chara_head_0100_1000.unity3d',
                '3d_chara_head_0100_1000_flare.unity3d',
                '3d_chara_head_0100_1000_hq.unity3d',
                '3d_md_body1000.unity3d',
                '3d_md_body1000_flare.unity3d',
                '3d_md_body1000_hq.unity3d',
                '3d_tx_body1000.unity3d',
                '3d_tx_body1000_hq.unity3d',
                '3d_tx_body1000_multi.unity3d',
                '3d_tx_body1000_spec.unity3d',
            ):
                (src / name).write_bytes(b'x')
            (src / 'card.json').write_text('{}')
            info = detect_profile(src)
            self.assertEqual(info['profile'], 'standard')
            self.assertEqual(info['ignored_files'], ['card.json'])

    def test_inactive_base_role_content_not_validated(self):
        prov = _Provenance()
        bundles = {'3d_chara_head_0131_1013': {'records': {1: {'type': 'AnimationClip'}, 2: {'type': 'Texture2D'}}}}
        hashes = {'3d_chara_head_0131_1013.unity3d': {'sha256': '0' * 64}}
        roles = {'3d_chara_head_0131_1013.unity3d': 'head_geometry_animation_materials_textures_base'}
        # Base disabled: clips/textures-only base head is accepted; strict Base+HQ validation still fails.
        _validate_roles_against_content(roles, bundles, prov, hashes, active_variants=['hq'])
        with self.assertRaisesRegex(InitConfigError, 'lacks SkinnedMeshRenderer'):
            _validate_roles_against_content(roles, bundles, _Provenance(), hashes, active_variants=['base', 'hq'])

    def test_base_disabled_draft_validates_hq_only_and_keeps_base_clips(self):
        source = FIXTURES / 'models/Takamori Aiko/Reception Of Smiles'
        run = FIXTURES / 'runs/m10_aiko'
        extracted = run / 'stages/01_discovery/extracted/character'
        dumps = run / 'stages/02_analysis/dumps/character'
        shared = FIXTURES / 'source_roots/shared_shaders'
        if not (extracted.is_dir() and dumps.is_dir()):
            self.skipTest('M10 fixture dumps not present')
        hashes = {p.name: {'size_bytes': p.stat().st_size,
                           'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
                           'relative_path': p.as_posix()}
                  for p in sorted(source.glob('*.unity3d'))}
        draft, report = derive_draft_from_dumps(
            source_abs=source, extracted_root=extracted, dumps_root=dumps,
            shared_shader_dir=shared, shared_shader_count=len(list(shared.rglob('*.unity3d'))),
            bundle_hashes=hashes, variant_profile='standard', enabled_variants=['hq'])
        eff = report['effective_config']
        self.assertEqual(draft['source']['enabled_variants'], ['hq'])
        self.assertEqual(report['variant_profile_label'], 'BASE_DISABLED')
        self.assertEqual(report['base_variant_status'], 'BASE_DISABLED')
        self.assertEqual(set(eff['geometry']['armature_names']), {'hq'})
        self.assertEqual(set(eff['geometry']['bundle_stems']), {'body_hq', 'head_hq'})
        self.assertEqual(eff['geometry']['expected_source_mesh_occurrences'], 3)
        self.assertEqual({m['variant'] for m in eff['materials']['material_plan']}, {'hq'})
        # Base clips remain part of animation verification even with Base disabled.
        self.assertEqual(eff['animation']['head_bundles'],
                         ['3d_chara_head_0235_3610', '3d_chara_head_0235_3610_hq'])
        self.assertEqual(eff['animation']['expected_occurrences'], 116)
        ver = verify_draft_independent(eff, source_abs=source, extracted_root=extracted,
                                       dumps_root=dumps, shared_shader_dir=shared)
        self.assertEqual(ver['status'], 'PASSED')


if __name__ == '__main__':
    unittest.main()
