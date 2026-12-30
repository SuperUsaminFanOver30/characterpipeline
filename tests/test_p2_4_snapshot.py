import copy
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
SHARED_FIXTURE = FIXTURES / 'shared_project'
WORK = FIXTURES / 'work'
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.shared import shared_project as SP
from character_pipeline.configuration.config import load_config


class ProjectSnapshotTests(unittest.TestCase):
    def test_snapshot_single_walk_filters_drift_and_caches_lazy_data(self):
        with tempfile.TemporaryDirectory(prefix='p24_snap_') as td:
            root = Path(td)
            (root / 'Assets').mkdir()
            (root / 'Pipeline').mkdir()
            (root / 'Library').mkdir()
            a = root / 'Assets/a.txt'
            a.write_text('alpha', encoding='utf-8')
            meta = root / 'Assets/a.txt.meta'
            meta.write_text('fileFormatVersion: 2\nguid: ' + 'a' * 32 + '\n', encoding='utf-8')
            (root / 'Pipeline/shared_project.json').write_text('{}\n', encoding='utf-8')
            (root / 'Assets/x.tmp').write_text('temp', encoding='utf-8')
            (root / 'Library/ignored.txt').write_text('ignored', encoding='utf-8')
            snap = SP.ProjectSnapshot(root)
            self.assertTrue(snap.exists('Assets/a.txt'))
            self.assertTrue(snap.exists('Pipeline/shared_project.json'))
            self.assertFalse(snap.exists('Library/ignored.txt'))
            self.assertEqual(snap.drift_paths(), ['Assets/a.txt', 'Assets/a.txt.meta'])
            self.assertEqual(snap.guid('Assets/a.txt.meta'), 'a' * 32)
            # Mutate after snapshot: cached hash/text stay stable (point-in-time view).
            first_text = snap.text('Assets/a.txt')
            first_sha = snap.sha256('Assets/a.txt')
            a.write_text('changed', encoding='utf-8')
            meta.write_text('fileFormatVersion: 2\nguid: ' + 'b' * 32 + '\n', encoding='utf-8')
            self.assertEqual(snap.text('Assets/a.txt'), first_text)
            self.assertEqual(snap.sha256('Assets/a.txt'), first_sha)
            self.assertEqual(snap.guid('Assets/a.txt.meta'), 'a' * 32)

    def test_snapshot_hashes_each_file_once(self):
        with tempfile.TemporaryDirectory(prefix='p24_snap_cache_') as td:
            root = Path(td)
            (root / 'Assets').mkdir()
            (root / 'Assets/f.txt').write_text('payload', encoding='utf-8')
            snap = SP.ProjectSnapshot(root)
            orig = SP.sha256_file
            calls = []
            def counting(p):
                calls.append(Path(p).name)
                return orig(p)
            with mock.patch.object(SP, 'sha256_file', side_effect=counting):
                self.assertEqual(snap.sha256('Assets/f.txt'), snap.sha256('Assets/f.txt'))
            self.assertEqual(calls, ['f.txt'])


@requires_fixtures
class StreamingCandidateTests(unittest.TestCase):
    def test_staged_candidate_matches_in_memory_and_stores_no_content_bytes(self):
        cid = 'tada_riina_dear_my_music'
        cfg = load_config(FIXTURES / 'configs/riina_hq_only.json')
        variants = SP.resolve_variants(cfg)
        shared_manifest = json.loads((SHARED_FIXTURE / 'Pipeline/shared_project.json').read_text())
        work = WORK / cid
        mem_built = SP._build_costume_candidate(cfg, work, cid, variants, shared_manifest, staging_dir=None)
        with tempfile.TemporaryDirectory(prefix='p24_stage_') as td:
            stage = Path(td) / 'staging'
            staged_built = SP._build_costume_candidate(cfg, work, cid, variants, shared_manifest,
                                                       staging_dir=stage)
            self.assertEqual(staged_built['candidate'], mem_built['candidate'])
            self.assertTrue(staged_built['files'])
            for rel, rec in staged_built['files'].items():
                self.assertNotIn('content', rec, rel)
                path = stage / rel
                self.assertTrue(path.is_file(), rel)
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),
                                 mem_built['candidate']['files'][rel]['sha256'], rel)
            for rel, rec in mem_built['files'].items():
                self.assertIn('content', rec, rel)

    def test_candidate_staging_dir_cleans_up_success_and_failure(self):
        with tempfile.TemporaryDirectory(prefix='p24_stage_clean_') as td:
            ws = Path(td) / 'workspace'
            with SP._candidate_staging_dir(ws, 'cid') as stage:
                self.assertTrue(stage.is_dir())
                (stage / 'x.txt').write_text('x')
                stage_path = stage
            self.assertFalse(stage_path.exists())
            failed_stage = None
            with self.assertRaisesRegex(RuntimeError, 'boom'):
                with SP._candidate_staging_dir(ws, 'cid') as stage:
                    failed_stage = stage
                    (stage / 'y.txt').write_text('y')
                    raise RuntimeError('boom')
            self.assertFalse(failed_stage.exists())
            self.assertEqual(list((ws / 'cache/cid').glob('.shared_candidate_*')), [])


@requires_fixtures
class ValidationCacheTests(unittest.TestCase):
    def test_validation_cache_hit_matches_uncached_and_global_drift_still_catches_non_target_mutation(self):
        self.assertTrue((SHARED_FIXTURE / 'Pipeline/shared_project.json').is_file())
        with tempfile.TemporaryDirectory(prefix='p24_valcache_') as td:
            td = Path(td)
            proj = td / 'shared_project'
            shutil.copytree(SHARED_FIXTURE, proj)
            cache_path = td / 'validation_cache.json'
            uncached = SP.validate_shared_project(proj)
            self.assertEqual(uncached['status'], 'PASSED', uncached.get('issues'))
            first = SP.validate_shared_project(proj, use_validation_cache=True,
                                               validation_cache_path=cache_path)
            self.assertEqual(first['status'], 'PASSED')
            self.assertEqual(first, uncached)
            self.assertTrue(cache_path.is_file())
            cached_entries = json.loads(cache_path.read_text())['entries']
            self.assertEqual(len(cached_entries), len(uncached['installed_costumes']))
            # All costumes are cache hits: forbidden scan config loading must not run.
            with mock.patch.object(SP, 'load_config', side_effect=AssertionError('cache hit should not load config')):
                second = SP.validate_shared_project(proj, use_validation_cache=True,
                                                    validation_cache_path=cache_path)
            self.assertEqual(second['status'], 'PASSED')
            self.assertEqual(second, first)
            # Non-target mutation is still caught by the global drift check even with cache enabled.
            added = proj / 'Assets/Characters/abe_nana_usamin_the_secret/UNEXPECTED.txt'
            added.write_text('unexpected\n')
            with mock.patch.object(SP, 'load_config', side_effect=AssertionError('cached costume should not load config')):
                mutated = SP.validate_shared_project(proj, use_validation_cache=True,
                                                     validation_cache_path=cache_path)
            self.assertEqual(mutated['status'], 'FAILED')
            self.assertTrue(any(f.get('path') == added.relative_to(proj).as_posix()
                                for f in mutated['forbidden_changes']), mutated['forbidden_changes'])

    def test_semantic_validation_cache_key_covers_all_components(self):
        manifest = json.loads((SHARED_FIXTURE / 'Pipeline/costumes/abe_nana_usamin_the_secret.json').read_text())
        base = SP._semantic_validation_cache_key(manifest, 'payload-digest')
        other_manifest = copy.deepcopy(manifest)
        other_manifest['config_hash'] = '0' * 64
        self.assertNotEqual(base, SP._semantic_validation_cache_key(other_manifest, 'payload-digest'))
        self.assertNotEqual(base, SP._semantic_validation_cache_key(manifest, 'other-payload'))
        with mock.patch.object(SP, '_validator_semantic_cache_version', return_value='other-validator'):
            self.assertNotEqual(base, SP._semantic_validation_cache_key(manifest, 'payload-digest'))


if __name__ == '__main__':
    unittest.main()
