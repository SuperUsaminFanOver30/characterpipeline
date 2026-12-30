import hashlib
import json
import shutil
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.configuration import config_generator as CG
from character_pipeline.source import source_anim as A
from character_pipeline.source import source_geom as G
from character_pipeline.configuration.config import load_config
from character_pipeline.runner import StageContext
from character_pipeline.stages import animation as animation_stage


def _write_gameobject_dump(dump_root: Path, stem: str, name: str):
    d = dump_root / stem
    d.mkdir(parents=True, exist_ok=True)
    (d / 'GO@1.json').write_text(json.dumps({'m_Name': name, 'm_Component': [], 'm_Layer': 0}) + '\n')


class SourceContextTests(unittest.TestCase):
    def test_module_has_no_mutable_source_root_globals(self):
        self.assertFalse(hasattr(G, 'DUMP_ROOT'))
        self.assertFalse(hasattr(G, 'UNWRAP_ROOT'))

    def test_bundle_index_caches_loads_and_releases_bundles(self):
        with tempfile.TemporaryDirectory(prefix='p14_index_') as td:
            dump_root = Path(td) / 'dumps'
            _write_gameobject_dump(dump_root, 'bundle_a', 'RootA')
            _write_gameobject_dump(dump_root, 'bundle_b', 'RootB')
            ctx = G.SourceContext(dump_root)
            index = G.BundleIndex(ctx)
            first = index.load_bundle('bundle_a')
            second = index.load_bundle('bundle_a')
            self.assertIs(first, second)
            self.assertEqual(index.load_count, 1)
            self.assertEqual(index.loaded_stems(), ['bundle_a'])
            self.assertIn('bundle_a', index)
            index.load_bundle('bundle_b')
            self.assertEqual(index.load_count, 2)
            self.assertTrue(index.release('bundle_a'))
            self.assertFalse(index.release('bundle_a'))
            self.assertEqual(index.loaded_stems(), ['bundle_b'])
            with G.BundleIndex(ctx) as scoped:
                scoped.load_bundle('bundle_a')
                self.assertEqual(scoped.loaded_stems(), ['bundle_a'])
            self.assertEqual(len(scoped), 0)

    def test_contexts_are_isolated_across_threads_for_same_stem(self):
        with tempfile.TemporaryDirectory(prefix='p14_ctx_') as td:
            td = Path(td)
            root_a = td / 'dumps_a'
            root_b = td / 'dumps_b'
            _write_gameobject_dump(root_a, 'same_stem', 'ContextA')
            _write_gameobject_dump(root_b, 'same_stem', 'ContextB')
            index_a = G.BundleIndex(G.SourceContext(root_a))
            index_b = G.BundleIndex(G.SourceContext(root_b))
            barrier = threading.Barrier(2)

            def load_name(index, expected):
                barrier.wait()
                names = []
                for _ in range(5):
                    names.append(index.load_bundle('same_stem')['records'][1]['data']['m_Name'])
                self.assertTrue(all(n == expected for n in names))
                return names[-1]

            with ThreadPoolExecutor(max_workers=2) as pool:
                fa = pool.submit(load_name, index_a, 'ContextA')
                fb = pool.submit(load_name, index_b, 'ContextB')
                self.assertEqual(fa.result(), 'ContextA')
                self.assertEqual(fb.result(), 'ContextB')
            self.assertEqual(index_a.load_count, 1)
            self.assertEqual(index_b.load_count, 1)

    def test_source_anim_helpers_accept_index_context_and_preloaded_bundle(self):
        work = FIXTURES / 'work/takamori_aiko_reception_of_smiles'
        dump_root = work / 'stages/02_analysis/dumps/character'
        extracted_root = work / 'stages/01_discovery/extracted/character'
        if not dump_root.is_dir():
            self.skipTest('Aiko work fixture dumps not present')
        head = '3d_chara_head_0235_3610'
        head_hq = head + '_hq'
        ctx = G.SourceContext(dump_root, extracted_root)
        index = G.BundleIndex(ctx)
        merged, per = A.collect_avatar_tos([head, head_hq], index=index)
        self.assertTrue(merged)
        self.assertEqual(set(per), {head, head_hq})
        self.assertEqual(index.load_count, 2)
        tos, avatars = A.bundle_avatar_tos(head, index=index)
        self.assertTrue(tos)
        self.assertTrue(avatars)
        self.assertEqual(index.load_count, 2)
        rest = A.source_rest_for_bundle(head, index=index)
        self.assertTrue(rest)
        rest_ctx = A.source_rest_for_bundle(head, context=ctx)
        self.assertEqual(rest_ctx, rest)
        preloaded = index.load_bundle(head)
        self.assertEqual(A.source_rest_for_bundle_from_bundle(preloaded), rest)
        tos_ctx, _ = A.bundle_avatar_tos(head, context=ctx)
        self.assertEqual(tos_ctx, tos)
        merged_ctx, per_ctx = A.collect_avatar_tos([head, head_hq], context=ctx)
        self.assertEqual(merged_ctx, merged)
        self.assertEqual(per_ctx, per)

    def test_derive_verify_and_stage05_load_counts_are_bounded(self):
        source = FIXTURES / 'models/Takamori Aiko/Reception Of Smiles'
        run = FIXTURES / 'runs/m10_aiko'
        extracted = run / 'stages/01_discovery/extracted/character'
        dumps = run / 'stages/02_analysis/dumps/character'
        shared = FIXTURES / 'source_roots/shared_shaders'
        if not (extracted.is_dir() and dumps.is_dir()):
            self.skipTest('M10 source dump fixture not present')
        hashes = {
            p.name: {'size_bytes': p.stat().st_size,
                     'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
                     'relative_path': p.relative_to(ROOT).as_posix()}
            for p in sorted(source.glob('*.unity3d'))
        }
        calls = []
        orig_load = G.load_bundle

        def counting_load(stem, context=None):
            calls.append(stem)
            return orig_load(stem, context=context)

        with mock.patch.object(G, 'load_bundle', side_effect=counting_load):
            draft, report = CG.derive_draft_from_dumps(
                source_abs=source, extracted_root=extracted, dumps_root=dumps,
                shared_shader_dir=shared, shared_shader_count=len(list(shared.rglob('*.unity3d'))),
                bundle_hashes=hashes, variant_profile='standard')
        self.assertEqual(len(calls), len(draft['source']['bundle_roles']))
        self.assertEqual(len(calls), len(set(calls)))
        calls.clear()
        with mock.patch.object(G, 'load_bundle', side_effect=counting_load):
            ver = CG.verify_draft_independent(
                report['effective_config'], source_abs=source, extracted_root=extracted,
                dumps_root=dumps, shared_shader_dir=shared)
        self.assertEqual(ver['status'], 'PASSED')
        self.assertEqual(calls, [])

        work_fixture = FIXTURES / 'work/takamori_aiko_reception_of_smiles'
        work_dumps = work_fixture / 'stages/02_analysis/dumps/character'
        if not work_dumps.is_dir():
            self.skipTest('Aiko work fixture dumps not present')
        cfg = load_config(FIXTURES / 'configs/legacy/takamori_aiko_reception_of_smiles.json')
        with tempfile.TemporaryDirectory(prefix='p14_stage05_') as td:
            td = Path(td)
            work = td / 'work'
            (work / 'stages/02_analysis/dumps').mkdir(parents=True)
            link = work / 'stages/02_analysis/dumps/character'
            try:
                link.symlink_to(work_dumps, target_is_directory=True)
            except OSError:
                # Windows without symlink privilege: fall back to copying the fixture dumps.
                shutil.copytree(work_dumps, link)
            (work / 'stages/05_animation').mkdir(parents=True)
            ctx = StageContext(cfg, work, work)
            calls.clear()
            with mock.patch.object(G, 'load_bundle', side_effect=counting_load):
                res = animation_stage.run(ctx)
            self.assertEqual(res['status'], 'PASSED')
            expected = set(cfg['animation']['head_bundles'])
            variants = cfg['source'].get('enabled_variants') or ['base', 'hq']
            rig_variant = 'base' if 'base' in variants else 'hq'
            expected.add(cfg['geometry']['bundle_stems'][f'body_{rig_variant}'])
            self.assertEqual(len(calls), len(expected))
            self.assertEqual(set(calls), expected)


if __name__ == '__main__':
    unittest.main()
