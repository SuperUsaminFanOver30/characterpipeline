import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
ABE_CFG = FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json'
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.configuration.config import load_config, validate_config
from character_pipeline.configuration.config_generator import derive_draft_from_dumps, verify_draft_independent


@requires_fixtures
class HeadBundleValidationTests(unittest.TestCase):
    def _raw_cfg(self):
        return json.loads(ABE_CFG.read_text())

    def _load_raw(self, raw, td: Path):
        path = td / 'config.json'
        path.write_text(json.dumps(raw))
        return load_config(path)

    def test_head_bundles_requires_exactly_two_distinct_allowed_stems(self):
        with tempfile.TemporaryDirectory(prefix='p28_heads_') as td:
            td = Path(td)
            base = self._raw_cfg()
            good_heads = base['animation']['head_bundles']
            self.assertEqual(len(good_heads), 2)
            cases = [
                (good_heads[:1], 'exactly 2 bundle stems'),
                (good_heads + [good_heads[0] + '_extra'], 'exactly 2 bundle stems'),
                ('not-a-list', 'exactly 2 bundle stems'),
                ([good_heads[0], good_heads[0]], 'two distinct bundle stems'),
                ([good_heads[0], '3d_chara_head_9999_9999'], 'not in source.expected_bundles'),
                ([good_heads[0], ''], 'non-empty strings'),
            ]
            for heads, pattern in cases:
                with self.subTest(heads=heads):
                    raw = json.loads(json.dumps(base))
                    raw['animation']['head_bundles'] = heads
                    with self.assertRaisesRegex(ValueError, pattern):
                        self._load_raw(raw, td)


@requires_fixtures
class ExternalSourceRootPolicyTests(unittest.TestCase):
    def _fixture_source_files(self):
        source = FIXTURES / 'models/Takamori Aiko/Reception Of Smiles'
        return sorted(p.name for p in source.glob('*.unity3d'))

    def test_absolute_external_roots_validate_but_parent_traversal_and_missing_dirs_fail(self):
        with tempfile.TemporaryDirectory(prefix='p28_roots_') as td:
            td = Path(td)
            ext_src = td / 'External Character' / 'External Costume'
            ext_src.mkdir(parents=True)
            ext_shared = td / 'external shaders'
            ext_shared.mkdir()
            base = json.loads(ABE_CFG.read_text())
            base['source']['source_root'] = str(ext_src)
            base['source']['shared_shader_root'] = str(ext_shared)
            cfg_path = td / 'external_config.json'
            cfg_path.write_text(json.dumps(base))
            loaded = load_config(cfg_path)
            self.assertEqual(loaded['source']['source_root'], str(ext_src))
            self.assertEqual(loaded['source']['shared_shader_root'], str(ext_shared))
            validate_config({k: v for k, v in loaded.items() if not k.startswith('_')})

            for label, source_root, shared_root, pattern in [
                ('relative traversal source', '../outside_source', str(ext_shared), r'must not contain \.\.'),
                ('relative traversal shared', str(ext_src), '../outside_shaders', r'must not contain \.\.'),
                ('missing source', str(td / 'missing_source'), str(ext_shared), 'source root does not exist'),
                ('missing shared', str(ext_src), str(td / 'missing_shared'), 'shared shader root does not exist'),
            ]:
                with self.subTest(case=label):
                    raw = json.loads(json.dumps(base))
                    raw['source']['source_root'] = source_root
                    raw['source']['shared_shader_root'] = shared_root
                    with self.assertRaisesRegex(ValueError, pattern):
                        self._load_raw(raw, td)

    def _load_raw(self, raw, td: Path):
        path = td / 'invalid_config.json'
        path.write_text(json.dumps(raw))
        return load_config(path)

    def test_derive_from_external_source_and_shared_roots_yields_valid_config(self):
        run = FIXTURES / 'runs/m10_aiko'
        extracted = run / 'stages/01_discovery/extracted/character'
        dumps = run / 'stages/02_analysis/dumps/character'
        if not (extracted.is_dir() and dumps.is_dir()):
            self.skipTest('M10 fixture dumps not present')
        with tempfile.TemporaryDirectory(prefix='p28_external_derive_') as td:
            td = Path(td)
            ext_src = td / 'External Character' / 'External Costume'
            ext_src.mkdir(parents=True)
            hashes = {}
            for name in self._fixture_source_files():
                p = ext_src / name
                p.write_bytes(b'')
                hashes[name] = {'size_bytes': 0,
                                'sha256': hashlib.sha256(b'').hexdigest(),
                                'relative_path': str(p)}
            ext_shared = td / 'external_shaders'
            ext_shared.mkdir()
            for i in range(10):
                (ext_shared / f'3d_shader{i}.unity3d').write_bytes(b'')
            draft, report = derive_draft_from_dumps(
                source_abs=ext_src, extracted_root=extracted, dumps_root=dumps,
                shared_shader_dir=ext_shared, shared_shader_count=10,
                bundle_hashes=hashes)
            eff = report['effective_config']
            self.assertEqual(eff['source']['source_root'], str(ext_src.resolve()))
            self.assertEqual(eff['source']['shared_shader_root'], str(ext_shared.resolve()))
            validate_config(eff)
            cfg_path = td / 'derived_external_config.json'
            cfg_path.write_text(json.dumps(draft))
            loaded = load_config(cfg_path)
            self.assertEqual(loaded['source']['source_root'], str(ext_src.resolve()))
            self.assertEqual(loaded['source']['shared_shader_root'], str(ext_shared.resolve()))
            ver = verify_draft_independent(
                eff, source_abs=ext_src, extracted_root=extracted, dumps_root=dumps,
                shared_shader_dir=ext_shared)
            self.assertEqual(ver['status'], 'PASSED')


if __name__ == '__main__':
    unittest.main()
