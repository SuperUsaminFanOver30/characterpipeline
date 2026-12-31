import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
sys.path.insert(0, str(SRC_DIR))

from character_pipeline import cli
from character_pipeline.add.costume import M15Error


class AddBatchCliTests(unittest.TestCase):
    def _run_cli(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_add_batch_continues_after_m15_and_unexpected_failures_and_writes_summary(self):
        with tempfile.TemporaryDirectory(prefix='add_batch_fail_') as td:
            td = Path(td)
            ws = td / 'workspace'
            target = td / 'shared_project'
            sources = [td / f'source_{i}' for i in range(4)]
            for src in sources:
                src.mkdir()
            calls = []

            def fake_add(source, **kwargs):
                calls.append((source, kwargs))
                index = len(calls)
                if index == 2:
                    raise M15Error('blocked by collision',
                                   blockers=[{'code': 'OVERWRITE_REQUIRED', 'path': 'Assets/X'}],
                                   details={'detail': 'collision'})
                if index == 3:
                    raise RuntimeError('unexpected boom')
                cid = f'costume_{index}'
                return {
                    'status': 'PASSED', 'operation': 'add', 'mode': 'shared', 'dry_run': False,
                    'source': f'fixtures/source_{index}', 'costume_id': cid, 'profile': 'standard',
                    'approved_config_path': f'workspace/configs/{cid}/approved.json',
                    'reused_approved_config': False,
                    'report_path': f'workspace/runs/{cid}/r1/report.json',
                    'warnings': [], 'blockers': [],
                }

            with mock.patch('character_pipeline.add.costume.add_costume', side_effect=fake_add):
                rc, out, err = self._run_cli([
                    'add', str(sources[0]), str(sources[1]), str(sources[2]), str(sources[3]),
                    '--project', str(target), '--workspace', str(ws),
                    '--enable-base', '--overwrite', '--yes',
                    '--approve-inferred-binding', 'mat.prop=tex',
                    '--allow-urp-hdrp', '--approve-shared-shader-upgrade', '--run-id', 'r1',
                ])
            self.assertEqual(rc, 1, err)
            self.assertIn('blocked by collision', err)
            self.assertIn('unexpected boom', err)
            self.assertEqual([c[0] for c in calls], [s.resolve() for s in sources])
            for _source, kwargs in calls:
                self.assertEqual(kwargs['project'], target.resolve())
                self.assertIsNone(kwargs['export_to'])
                self.assertTrue(kwargs['enable_base'])
                self.assertFalse(kwargs['dry_run'])
                self.assertTrue(kwargs['overwrite'])
                self.assertTrue(kwargs['yes'])
                self.assertEqual(kwargs['approve_inferred_bindings'], ['mat.prop=tex'])
                self.assertTrue(kwargs['allow_urp_hdrp'])
                self.assertTrue(kwargs['approve_shader_upgrade'])
                self.assertEqual(kwargs['workspace'], str(ws))
                self.assertEqual(kwargs['run_id'], 'r1')
                self.assertNotIn('config_out', kwargs)
                self.assertNotIn('report_out', kwargs)
                self.assertNotIn('work_dir', kwargs)

            summary = json.loads(out)
            summary_path = ws / 'runs' / 'add_batch_summary.json'
            self.assertTrue(summary_path.is_file())
            self.assertEqual(json.loads(summary_path.read_text()), summary)
            self.assertEqual(summary['schema_version'], 1)
            self.assertEqual(summary['operation'], 'add')
            self.assertEqual(summary['batch_status'], 'FAILED')
            self.assertFalse(summary['dry_run'])
            self.assertFalse(summary['no_writes_performed'])
            self.assertEqual(summary['mode'], 'shared')
            self.assertEqual(Path(summary['target']), target.resolve())
            self.assertEqual(Path(summary['summary_path']), summary_path.resolve())
            self.assertEqual([r['status'] for r in summary['runs']],
                             ['PASSED', 'FAILED', 'FAILED', 'PASSED'])
            failed_m15 = summary['runs'][1]
            self.assertEqual(failed_m15['source'], str(sources[1].resolve()))
            self.assertIn('blocked by collision', failed_m15['error'])
            self.assertEqual(failed_m15['blockers'], [{'code': 'OVERWRITE_REQUIRED', 'path': 'Assets/X'}])
            self.assertEqual(failed_m15['details'], {'detail': 'collision'})
            failed_other = summary['runs'][2]
            self.assertIn('unexpected boom', failed_other['error'])
            self.assertEqual(summary['runs'][0]['costume_id'], 'costume_1')
            self.assertEqual(summary['runs'][0]['source'], 'fixtures/source_1')
            self.assertEqual(summary['runs'][3]['costume_id'], 'costume_4')

    def test_add_batch_defaults_to_no_forbidden_tokens_without_extra_flag(self):
        with tempfile.TemporaryDirectory(prefix='add_no_forbidden_') as td:
            td = Path(td)
            ws = td / 'workspace'
            source = td / 'costume'
            source.mkdir()
            captured = []

            def fake_add(src, **kwargs):
                captured.append(kwargs.get('forbidden_tokens'))
                return {
                    'status': 'PASSED', 'operation': 'add', 'mode': 'shared', 'dry_run': False,
                    'source': str(src), 'costume_id': 'costume', 'profile': 'standard',
                    'blockers': [], 'warnings': [], 'no_writes_performed': False,
                }

            with mock.patch('character_pipeline.add.costume.add_costume', side_effect=fake_add):
                rc, out, err = self._run_cli([
                    'add', str(source), '--project', str(td / 'target'),
                    '--workspace', str(ws), '--yes',
                ])
            self.assertEqual(rc, 0, err)
            self.assertEqual(captured, [[]])

    def test_add_batch_dry_run_plans_all_sources_without_writing_summary_or_workspace(self):
        with tempfile.TemporaryDirectory(prefix='add_batch_dry_') as td:
            td = Path(td)
            ws = td / 'workspace'
            target = td / 'export_project'
            sources = [td / 'a', td / 'b']
            calls = []

            def fake_add(source, **kwargs):
                calls.append((source, kwargs))
                return {
                    'status': 'PLAN', 'operation': 'add', 'mode': 'export', 'dry_run': True,
                    'source': source.name, 'costume_id': source.name, 'profile': 'standard',
                    'approved_config_path': None,
                    'config_out_path': f'workspace/configs/{source.name}/approved.json',
                    'blockers': [], 'warnings': [], 'no_writes_performed': True,
                }

            with mock.patch('character_pipeline.add.costume.add_costume', side_effect=fake_add):
                rc, out, err = self._run_cli([
                    'add', '--sources', str(sources[0]), str(sources[1]),
                    '--export-to', str(target), '--workspace', str(ws), '--dry-run', '--yes',
                ])
            self.assertEqual(rc, 0, err)
            self.assertEqual([c[0] for c in calls], [s.resolve() for s in sources])
            for _source, kwargs in calls:
                self.assertIsNone(kwargs['project'])
                self.assertEqual(kwargs['export_to'], target.resolve())
                self.assertTrue(kwargs['dry_run'])
                self.assertTrue(kwargs['yes'])
                self.assertEqual(kwargs['workspace'], str(ws))
            summary = json.loads(out)
            self.assertEqual(summary['operation'], 'add')
            self.assertEqual(summary['batch_status'], 'PASSED')
            self.assertTrue(summary['dry_run'])
            self.assertTrue(summary['no_writes_performed'])
            self.assertEqual(summary['mode'], 'export')
            self.assertIsNone(summary['summary_path'])
            self.assertEqual(Path(summary['target']), target.resolve())
            self.assertEqual([r['status'] for r in summary['runs']], ['PLAN', 'PLAN'])
            self.assertEqual([r['config_out_path'] for r in summary['runs']],
                             ['workspace/configs/a/approved.json',
                              'workspace/configs/b/approved.json'])
            self.assertFalse(ws.exists())
            self.assertFalse((ws / 'runs' / 'add_batch_summary.json').exists())

    def test_add_batch_blocked_dry_run_returns_nonzero_with_blockers_and_no_writes(self):
        with tempfile.TemporaryDirectory(prefix='add_batch_block_') as td:
            td = Path(td)
            ws = td / 'workspace'
            target = td / 'export_project'
            source = td / 'source'
            source.mkdir()
            (source / 'bundle.unity3d').write_bytes(b'x')
            with mock.patch('character_pipeline.add.costume.add_costume', return_value={
                    'status': 'BLOCKED', 'operation': 'add', 'mode': 'export', 'dry_run': True,
                    'source': 'source', 'blockers': [{'code': 'INFERRED_TEXTURE_BINDING_APPROVAL_REQUIRED',
                                                       'bindings': [{'binding': 'm.p', 'texture': 't'}]}],
                    'warnings': [{'code': 'SOME_WARNING'}], 'no_writes_performed': True}):
                rc, out, err = self._run_cli([
                    'add', '--recursive', str(source), '--export-to', str(target),
                    '--workspace', str(ws), '--dry-run', '--yes',
                ])
            self.assertEqual(rc, 1, err)
            self.assertIn('INFERRED_TEXTURE_BINDING_APPROVAL_REQUIRED', err)
            summary = json.loads(out)
            self.assertTrue(summary['recursive'])
            self.assertEqual(summary['batch_status'], 'FAILED')
            self.assertEqual(summary['runs'][0]['status'], 'BLOCKED')
            self.assertEqual(summary['runs'][0]['blockers'][0]['code'],
                             'INFERRED_TEXTURE_BINDING_APPROVAL_REQUIRED')
            self.assertEqual(summary['runs'][0]['warnings'], [{'code': 'SOME_WARNING'}])
            self.assertIsNone(summary['summary_path'])
            self.assertFalse(ws.exists())

    def test_add_batch_validates_sources_and_target_flags(self):
        with tempfile.TemporaryDirectory(prefix='add_batch_args_') as td:
            td = Path(td)
            ws = td / 'workspace'
            rc, out, err = self._run_cli(['add', '--workspace', str(ws)])
            self.assertEqual(rc, 2)
            self.assertIn('at least one source is required', err)
            self.assertFalse(ws.exists())
            with self.assertRaises(SystemExit) as ctx:
                self._run_cli(['add', 'src', '--project', str(td / 'p'), '--export-to', str(td / 'e')])
            self.assertEqual(ctx.exception.code, 2)

    def test_add_multiple_sources_uses_batch_summary(self):
        with tempfile.TemporaryDirectory(prefix='add_multi_') as td:
            td = Path(td)
            ws = td / 'workspace'
            target = td / 'shared_project'
            sources = [td / 'a', td / 'b']
            calls = []

            def fake_add(source, **kwargs):
                calls.append((source, kwargs))
                return {
                    'status': 'PASSED', 'operation': 'add', 'mode': 'shared', 'dry_run': False,
                    'source': str(source), 'costume_id': source.name, 'profile': 'standard',
                    'approved_config_path': f'workspace/configs/{source.name}/approved.json',
                    'report_path': f'workspace/runs/{source.name}/r1/report.json',
                    'blockers': [], 'warnings': [], 'no_writes_performed': False,
                }

            with mock.patch('character_pipeline.add.costume.add_costume', side_effect=fake_add):
                rc, out, err = self._run_cli([
                    'add', str(sources[0]), str(sources[1]),
                    '--project', str(target), '--workspace', str(ws), '--yes',
                    '--forbidden-token', 'OtherCharacter',
                ])
            self.assertEqual(rc, 0, err)
            self.assertEqual([c[0] for c in calls], [s.resolve() for s in sources])
            for _source, kwargs in calls:
                self.assertEqual(kwargs['project'], target.resolve())
                self.assertEqual(kwargs['forbidden_tokens'], ['OtherCharacter'])
            summary = json.loads(out)
            self.assertEqual(summary['operation'], 'add')
            self.assertEqual(summary['batch_status'], 'PASSED')
            self.assertFalse(summary['recursive'])
            self.assertEqual([r['costume_id'] for r in summary['runs']], ['a', 'b'])
            summary_path = ws / 'runs' / 'add_batch_summary.json'
            self.assertTrue(summary_path.is_file())
            self.assertEqual(json.loads(summary_path.read_text()), summary)

    def test_add_recursive_discovers_costumes_deterministically(self):
        with tempfile.TemporaryDirectory(prefix='add_recursive_') as td:
            td = Path(td)
            ws = td / 'workspace'
            target = td / 'shared_project'
            root = td / 'models'
            costumes = [
                root / 'Character A' / 'Costume One',
                root / 'Character A' / 'Costume Two',
                root / 'Character B' / 'Costume Three',
            ]
            for i, costume in enumerate(costumes):
                costume.mkdir(parents=True)
                (costume / f'bundle_{i}.unity3d').write_bytes(b'x')
            # Hidden directories and directories without bundles are skipped.
            hidden = root / '.hidden' / 'Hidden Costume'
            hidden.mkdir(parents=True)
            (hidden / 'hidden.unity3d').write_bytes(b'x')
            (root / 'Empty Character').mkdir(parents=True)
            # A recognized costume directory is not descended into.
            nested = costumes[0] / 'nested'
            nested.mkdir()
            (nested / 'nested.unity3d').write_bytes(b'x')
            calls = []

            def fake_add(source, **kwargs):
                calls.append(source)
                return {
                    'status': 'PASSED', 'operation': 'add', 'mode': 'shared', 'dry_run': False,
                    'source': str(source), 'costume_id': source.name, 'profile': 'standard',
                    'blockers': [], 'warnings': [], 'no_writes_performed': False,
                }

            yes_values = []

            def fake_add_with_yes(source, **kwargs):
                yes_values.append(kwargs.get('yes'))
                return fake_add(source, **kwargs)

            with mock.patch('character_pipeline.add.costume.add_costume', side_effect=fake_add_with_yes):
                rc, out, err = self._run_cli([
                    'add', '--recursive', str(root), str(root),
                    '--project', str(target), '--workspace', str(ws),
                ])
            self.assertEqual(rc, 0, err)
            expected = sorted(costumes, key=lambda p: p.as_posix())
            self.assertEqual(calls, expected)
            self.assertTrue(yes_values)
            self.assertTrue(all(yes_values), yes_values)
            summary = json.loads(out)
            self.assertEqual(summary['operation'], 'add')
            self.assertTrue(summary['recursive'])
            self.assertEqual(summary['batch_status'], 'PASSED')
            self.assertEqual([r['costume_id'] for r in summary['runs']],
                             [p.name for p in expected])
            self.assertTrue((ws / 'runs' / 'add_batch_summary.json').is_file())

    def test_add_recursive_reports_empty_and_missing_roots_without_stopping(self):
        with tempfile.TemporaryDirectory(prefix='add_recursive_fail_') as td:
            td = Path(td)
            ws = td / 'workspace'
            empty = td / 'empty'
            empty.mkdir()
            missing = td / 'missing'
            with mock.patch('character_pipeline.add.costume.add_costume') as add_mock:
                rc, out, err = self._run_cli([
                    'add', '--recursive', str(empty), str(missing),
                    '--workspace', str(ws), '--dry-run', '--yes',
                ])
            self.assertEqual(rc, 1, err)
            add_mock.assert_not_called()
            summary = json.loads(out)
            self.assertEqual(summary['batch_status'], 'FAILED')
            self.assertTrue(summary['recursive'])
            self.assertTrue(summary['dry_run'])
            self.assertIsNone(summary['summary_path'])
            self.assertEqual([r['status'] for r in summary['runs']], ['FAILED', 'FAILED'])
            self.assertIn('recursively under', summary['runs'][0]['error'])
            self.assertIn('does not exist', summary['runs'][1]['error'])
            self.assertFalse(ws.exists())

    def test_add_single_explicit_source_preserves_report_and_single_options(self):
        with tempfile.TemporaryDirectory(prefix='add_single_') as td:
            td = Path(td)
            ws = td / 'workspace'
            source = td / 'costume'
            source.mkdir()
            target = td / 'shared_project'
            work_dir = td / 'work'
            config_out = td / 'configs' / 'approved.json'
            report_out = td / 'reports' / 'report.json'
            calls = []

            def fake_add(src, **kwargs):
                calls.append((src, kwargs))
                return {
                    'status': 'PASSED', 'operation': 'add', 'mode': 'shared', 'dry_run': False,
                    'source': str(src), 'costume_id': 'costume', 'profile': 'standard',
                    'blockers': [], 'warnings': [], 'no_writes_performed': False,
                }

            with mock.patch('character_pipeline.add.costume.add_costume', side_effect=fake_add):
                rc, out, err = self._run_cli([
                    'add', str(source), '--project', str(target), '--workspace', str(ws),
                    '--work-dir', str(work_dir), '--config-out', str(config_out),
                    '--report-out', str(report_out), '--yes',
                ])
            self.assertEqual(rc, 0, err)
            rep = json.loads(out)
            self.assertEqual(rep['status'], 'PASSED')
            self.assertNotIn('batch_status', rep)
            src, kwargs = calls[0]
            self.assertEqual(src, source.resolve())
            self.assertEqual(kwargs['work_dir'], work_dir.resolve())
            self.assertEqual(kwargs['config_out'], config_out.resolve())
            self.assertEqual(kwargs['report_out'], report_out.resolve())
            self.assertFalse((ws / 'runs' / 'add_batch_summary.json').exists())

    def test_add_batch_mode_rejects_single_source_only_path_options(self):
        with tempfile.TemporaryDirectory(prefix='add_batch_opts_') as td:
            td = Path(td)
            ws = td / 'workspace'
            with mock.patch('character_pipeline.add.costume.add_costume') as add_mock:
                rc, out, err = self._run_cli([
                    'add', str(td / 'a'), str(td / 'b'),
                    '--workspace', str(ws), '--work-dir', str(td / 'work'), '--yes',
                ])
            self.assertEqual(rc, 2)
            self.assertIn('require a single explicit source', err)
            add_mock.assert_not_called()
            self.assertFalse(ws.exists())


if __name__ == '__main__':
    unittest.main()
