import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
sys.path.insert(0, str(SRC_DIR))

from character_pipeline import cli
from character_pipeline.ops.cache_ops import cache_info, cache_prune


def _snapshot(root: Path):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob('*'))


class CacheCommandTests(unittest.TestCase):
    def _make_workspace(self, td: Path):
        ws = td / 'ws'
        cache = ws / 'cache'
        files = {
            'cid1/run1/stages/01_discovery/a.bin': b'A' * 100,
            'cid1/run1/stages_cache.json': b'{"schema_version": 3}',
            'cid1/run2/output.txt': b'B' * 50,
            'cid1/.shared_candidate_stale/file.bin': b'C' * 20,
            'cid2/run3/output.txt': b'D' * 30,
            'shared_validation/cache.json': b'{"entries": {}}',
            'tool_hash_cache.json': b'{}',
            'keep_me.txt': b'KEEP',
        }
        for rel, data in files.items():
            p = cache / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        return ws, cache, files

    def test_cache_info_reports_sizes_without_creating_or_deleting(self):
        with tempfile.TemporaryDirectory(prefix='p33_info_') as td:
            td = Path(td)
            ws, cache, files = self._make_workspace(td)
            before = _snapshot(ws)
            info = cache_info(ws)
            self.assertEqual(info['operation'], 'cache-info')
            self.assertTrue(info['exists'])
            self.assertEqual(_snapshot(ws), before)
            self.assertEqual(info['apparent_bytes'], sum(len(v) for v in files.values()))
            self.assertEqual(info['file_count'], len(files))
            self.assertGreaterEqual(info['allocated_bytes'], 0)
            entries = {e['path']: e for e in info['entries']}
            self.assertEqual(entries['cid1/run1']['kind'], 'work_cache')
            self.assertEqual(entries['cid1/run1']['costume_id'], 'cid1')
            self.assertEqual(entries['cid1/run1']['run_id'], 'run1')
            self.assertEqual(entries['cid1/run1']['apparent_bytes'], 100 + len(b'{"schema_version": 3}'))
            self.assertEqual(entries['cid1/.shared_candidate_stale']['kind'], 'staging')
            self.assertEqual(entries['shared_validation']['kind'], 'shared_validation_cache')
            self.assertEqual(entries['tool_hash_cache.json']['kind'], 'tool_hash_cache')
            self.assertEqual(entries['keep_me.txt']['kind'], 'other')
            self.assertFalse(entries['keep_me.txt']['prunable'])
            for kind in ('work_cache', 'staging', 'shared_validation_cache', 'tool_hash_cache', 'other'):
                self.assertIn(kind, info['by_kind'])
            # Nonexistent workspace is read-only and not created.
            empty = td / 'empty_ws'
            empty_info = cache_info(empty)
            self.assertFalse(empty_info['exists'])
            self.assertEqual(empty_info['entry_count'], 0)
            self.assertFalse((empty / 'cache').exists())

    def test_cache_prune_defaults_to_dry_run_and_apply_is_explicit_and_filtered(self):
        with tempfile.TemporaryDirectory(prefix='p33_prune_') as td:
            td = Path(td)
            ws, cache, files = self._make_workspace(td)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(['cache-info', '--workspace', str(ws)])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out.getvalue())['apparent_bytes'], sum(len(v) for v in files.values()))

            before = _snapshot(ws)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(['cache-prune', '--workspace', str(ws)])
            self.assertEqual(rc, 0)
            dry = json.loads(out.getvalue())
            self.assertTrue(dry['dry_run'])
            self.assertEqual(dry['status'], 'DRY_RUN')
            self.assertEqual(dry['candidate_count'], 6)
            self.assertEqual(dry['deleted'], [])
            self.assertEqual(_snapshot(ws), before)
            # Explicit --dry-run is also a no-op.
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(['cache-prune', '--workspace', str(ws), '--dry-run'])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(out.getvalue())['dry_run'])
            self.assertEqual(_snapshot(ws), before)

            # Apply only one selected run.
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(['cache-prune', '--workspace', str(ws), '--apply',
                               '--costume', 'cid1', '--run-id', 'run2'])
            self.assertEqual(rc, 0)
            applied = json.loads(out.getvalue())
            self.assertFalse(applied['dry_run'])
            self.assertEqual(applied['status'], 'PASSED')
            self.assertEqual(applied['deleted'], ['cid1/run2'])
            self.assertEqual(applied['freed_apparent_bytes'], 50)
            self.assertFalse((cache / 'cid1/run2').exists())
            self.assertTrue((cache / 'cid1/run1').is_dir())
            self.assertTrue((cache / 'cid2/run3').is_dir())
            self.assertTrue((cache / 'keep_me.txt').is_file())

            # Apply one costume (remaining run + stale staging).
            res = cache_prune(ws, apply=True, costume_id='cid1')
            self.assertEqual(res['deleted'], ['cid1/.shared_candidate_stale', 'cid1/run1'])
            self.assertFalse((cache / 'cid1').exists())
            self.assertTrue((cache / 'cid2/run3').is_dir())
            self.assertTrue((cache / 'shared_validation').is_dir())

            # Apply everything prunable leaves unknown non-cache files intact.
            res = cache_prune(ws, apply=True)
            self.assertEqual(res['deleted'], ['cid2/run3', 'shared_validation', 'tool_hash_cache.json'])
            self.assertEqual(_snapshot(ws), ['cache', 'cache/keep_me.txt'])
            post = cache_info(ws)
            self.assertEqual(post['entry_count'], 1)
            self.assertEqual(post['entries'][0]['kind'], 'other')
            self.assertEqual(post['apparent_bytes'], len(b'KEEP'))

    def test_cache_prune_rejects_conflicting_cli_flags(self):
        with tempfile.TemporaryDirectory(prefix='p33_flags_') as td:
            ws = Path(td) / 'ws'
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    cli.main(['cache-prune', '--workspace', str(ws), '--dry-run', '--apply'])
            self.assertEqual(ctx.exception.code, 2)
            self.assertFalse((ws / 'cache').exists())


if __name__ == '__main__':
    unittest.main()
