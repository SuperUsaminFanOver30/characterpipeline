import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.core import locking
from character_pipeline.shared import shared_project as SP
from character_pipeline.add import costume as M15
from character_pipeline.add import assets as E


class ProjectLockTests(unittest.TestCase):
    def test_project_lock_is_exclusive_across_processes_and_persistent(self):
        with tempfile.TemporaryDirectory(prefix='p17_lock_') as td:
            td = Path(td)
            target = td / 'target_project'
            other = td / 'other_project'
            ws = td / 'ws'
            with locking.project_lock(target, 'parent', workspace=ws) as metadata:
                lock_path = locking.lock_path_for(target, workspace=ws)
                self.assertTrue(lock_path.is_file())
                self.assertEqual(metadata['operation'], 'parent')
                self.assertEqual(metadata['pid'], os.getpid())
                # Different target is independent and can be locked concurrently.
                with locking.project_lock(other, 'other', workspace=ws):
                    pass
                script = (
                    "import sys\n"
                    "from character_pipeline.core.locking import project_lock, ProjectLockError\n"
                    "try:\n"
                    "    with project_lock(sys.argv[1], 'child', workspace=sys.argv[2]):\n"
                    "        print('ACQUIRED')\n"
                    "except ProjectLockError as exc:\n"
                    "    print(str(exc), file=sys.stderr)\n"
                    "    raise SystemExit(7)\n"
                )
                env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
                           PYTHONPATH=str(PIPELINE_DIR / 'src'))
                child = subprocess.run([sys.executable, '-B', '-c', script, str(target), str(ws)],
                                       env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual(child.returncode, 7, child.stderr)
                self.assertIn('project busy', child.stderr)
                self.assertNotIn('ACQUIRED', child.stdout)
            # Lock file is intentionally persistent after release and reusable.
            self.assertTrue(lock_path.is_file())
            with locking.project_lock(target, 'again', workspace=ws) as metadata2:
                self.assertEqual(metadata2['operation'], 'again')
            self.assertTrue(lock_path.is_file())

    def test_unsupported_lock_backend_reports_clean_project_lock_error(self):
        with tempfile.TemporaryDirectory(prefix='p01_backend_') as td:
            td = Path(td)
            with mock.patch.object(locking, '_LOCK_BACKEND', None):
                with self.assertRaisesRegex(locking.ProjectLockError, 'unsupported'):
                    with locking.project_lock(td / 'target', 'op', workspace=td / 'ws'):
                        pass

    def test_cli_import_failure_returns_clean_error_without_traceback(self):
        from character_pipeline import cli
        err = io.StringIO()
        with mock.patch.dict(sys.modules, {'character_pipeline.shared.shared_project': None}):
            with contextlib.redirect_stderr(err):
                rc = cli.main(['shared-init'])
        self.assertEqual(rc, 1)
        text = err.getvalue()
        self.assertIn('shared-init failed:', text)
        self.assertNotIn('Traceback', text)

    @unittest.skipUnless(os.name == 'nt', 'Windows msvcrt lock backend')
    def test_windows_msvcrt_lock_backend_is_selected_and_metadata_persists(self):
        self.assertEqual(locking._LOCK_BACKEND, 'msvcrt')
        with tempfile.TemporaryDirectory(prefix='p2_winlock_') as td:
            td = Path(td)
            target = td / 'target'
            ws = td / 'ws'
            lock_path = locking.lock_path_for(target, workspace=ws)
            with locking.project_lock(target, 'win_op', workspace=ws) as meta:
                self.assertEqual(meta['operation'], 'win_op')
                self.assertTrue(lock_path.is_file())
                self.assertGreaterEqual(lock_path.stat().st_size, 1)
                data = json.loads(lock_path.read_text(encoding='utf-8'))
                self.assertEqual(data['pid'], os.getpid())
                child = subprocess.run(
                    [sys.executable, '-B', '-c',
                     'import sys; from character_pipeline.core.locking import project_lock, ProjectLockError\n'
                     'try:\n'
                     '    with project_lock(sys.argv[1], "child", workspace=sys.argv[2]):\n'
                     '        print("ACQUIRED")\n'
                     'except ProjectLockError as exc:\n'
                     '    print(str(exc), file=sys.stderr); raise SystemExit(7)\n',
                     str(target), str(ws)],
                    env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
                             PYTHONPATH=str(PIPELINE_DIR / 'src')),
                    capture_output=True, text=True, timeout=30)
                self.assertEqual(child.returncode, 7, child.stderr)
                self.assertIn('project busy', child.stderr)
                self.assertIn(f'pid={os.getpid()}', child.stderr)
                self.assertIn('operation=win_op', child.stderr)
            with locking.project_lock(target, 'win_again', workspace=ws):
                pass

    def test_windows_busy_errors_are_classified_as_lock_contention(self):
        self.assertTrue(locking._is_lock_busy(BlockingIOError('busy')))
        self.assertTrue(locking._is_lock_busy(OSError(13, 'Access is denied')))
        for code in (33, 36):
            exc = OSError(13, 'Access is denied')
            exc.winerror = code
            self.assertTrue(locking._is_lock_busy(exc))
        self.assertFalse(locking._is_lock_busy(OSError(2, 'No such file or directory')))

    def test_lock_file_metadata_is_valid_json_and_persists(self):
        with tempfile.TemporaryDirectory(prefix='p01_meta_') as td:
            td = Path(td)
            target = td / 'target'
            ws = td / 'ws'
            with locking.project_lock(target, 'meta_op', workspace=ws):
                lock_path = locking.lock_path_for(target, workspace=ws)
                data = json.loads(lock_path.read_text(encoding='utf-8'))
                self.assertEqual(data['schema_version'], locking.LOCK_SCHEMA_VERSION)
                self.assertEqual(data['operation'], 'meta_op')
                self.assertEqual(data['pid'], os.getpid())
                self.assertEqual(data['target'], str(target.resolve()))
            self.assertTrue(lock_path.is_file())
            # Lock file never grows stale trailing bytes from a previous longer value.
            with locking.project_lock(target, 'x', workspace=ws):
                pass
            data = json.loads(lock_path.read_text(encoding='utf-8'))
            self.assertEqual(data['operation'], 'x')

    def test_stale_lock_file_does_not_block_and_lock_metadata_is_reused(self):
        with tempfile.TemporaryDirectory(prefix='p17_stale_') as td:
            td = Path(td)
            target = td / 'target'
            ws = td / 'ws'
            lock_path = locking.lock_path_for(target, workspace=ws)
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            lock_path.write_text(json.dumps({'pid': 999999, 'operation': 'dead'}) + '\n')
            with locking.project_lock(target, 'fresh', workspace=ws) as meta:
                self.assertEqual(meta['operation'], 'fresh')
            self.assertTrue(lock_path.is_file())

    @requires_fixtures
    def test_shared_sync_detects_target_change_during_precompute_and_releases_lock(self):
        with tempfile.TemporaryDirectory(prefix='p17_sync_changed_') as td:
            td = Path(td)
            project = td / 'shared_project'
            shutil.copytree(FIXTURES / 'shared_project', project)
            cid = 'takamori_aiko_reception_of_smiles'
            work_dir = FIXTURES / 'work' / cid
            ws = td / 'ws'
            pv = project / 'ProjectSettings/ProjectVersion.txt'
            original_pv = pv.read_text()
            before_marker = (project / 'Pipeline/costumes' / f'{cid}.json').read_text()
            real_prepare = SP._prepare_work

            def mutate_during_precompute(cfg, wd, *, reuse=True):
                pv.write_text(original_pv + '# changed during precompute\n')
                return {'cache_hit': True, 'work_dir': Path(wd), 'cache_key': 'test'}

            with mock.patch.object(SP, '_prepare_work', side_effect=mutate_during_precompute):
                with self.assertRaisesRegex(SP.SharedProjectError, 'TARGET_CHANGED_DURING_PRECOMPUTE') as ctx:
                    SP.shared_sync(project, FIXTURES / 'configs/legacy/takamori_aiko_reception_of_smiles.json',
                                   work_dir=work_dir, workspace=ws)
            self.assertEqual(ctx.exception.details.get('code'), 'TARGET_CHANGED_DURING_PRECOMPUTE')
            # No costume commit occurred; the injected allowed change remains and lock was released.
            self.assertEqual((project / 'Pipeline/costumes' / f'{cid}.json').read_text(), before_marker)
            self.assertIn('# changed during precompute', pv.read_text())
            with locking.project_lock(project, 'after_failure', workspace=ws):
                pass

    @requires_fixtures
    def test_shared_remove_reports_project_busy_when_lock_held(self):
        with tempfile.TemporaryDirectory(prefix='p17_busy_shared_') as td:
            td = Path(td)
            project = td / 'shared_project'
            shutil.copytree(FIXTURES / 'shared_project', project)
            ws = td / 'ws'
            cid = 'abe_nana_usamin_the_secret'
            before = SP._shared_state_digest(project)
            with locking.project_lock(project, 'held-by-test', workspace=ws):
                with self.assertRaisesRegex(SP.SharedProjectError, 'project busy') as ctx:
                    SP.shared_remove(project, cid, workspace=ws)
            self.assertEqual(ctx.exception.details.get('code'), 'PROJECT_BUSY')
            self.assertEqual(SP._shared_state_digest(project), before)

    def test_export_detects_busy_lock_and_target_change_during_precompute(self):
        with tempfile.TemporaryDirectory(prefix='p17_export_') as td:
            td = Path(td)
            target = td / 'export_project'
            target.mkdir()
            (target / 'Assets').mkdir()
            (target / 'Assets/Existing.txt').write_text('seed\n')
            ws = td / 'ws'
            candidate = {
                'files': {},
                'models': {},
                'materials': [],
                'textures': [],
                'animations': [],
            }
            args = dict(
                target=target,
                cfg={'source': {}},
                shared_id='c_test',
                variants={'active_variants': ['hq'], 'variant_profile_label': 'BASE_DISABLED',
                          'base_variant_status': 'BASE_DISABLED', 'variant_states': {}},
                profile='standard',
                source_path=td,
                config_path=td / 'cfg.json',
                reused=True,
                decisions={},
                approvals=[],
                warnings=[],
                pipeline_info={'pipeline': 'built-in'},
                preflight={},
                overwrite=True,
                approve_shader_upgrade=False,
                work_dir=td / 'work',
                workspace=ws,
                run_id='r1',
            )
            with mock.patch('character_pipeline.add.costume._prepare_work', return_value={'cache_hit': True}), \
                 mock.patch.object(E, 'needed_shared_shader_files', return_value={}), \
                 mock.patch.object(E, 'inspect_shared_shader_folder', return_value={'actions': [], 'conflicts': []}), \
                 mock.patch.object(E, 'build_export_candidate', return_value=candidate):
                with locking.project_lock(target, 'held-by-test', workspace=ws):
                    with self.assertRaises(M15.M15Error) as busy:
                        M15._execute_export(**args)
                self.assertEqual(busy.exception.blockers[0]['code'], 'PROJECT_BUSY')

                def change_target(*a, **kw):
                    (target / 'Assets/Existing.txt').write_text('changed during precompute\n')
                    return candidate

                with mock.patch.object(E, 'build_export_candidate', side_effect=change_target):
                    with self.assertRaises(M15.M15Error) as changed:
                        M15._execute_export(**args)
                self.assertEqual(changed.exception.blockers[0]['code'], 'TARGET_CHANGED_DURING_PRECOMPUTE')
                self.assertEqual((target / 'Assets/Existing.txt').read_text(), 'changed during precompute\n')
                self.assertFalse((target / 'Assets/CharacterExports').exists())


if __name__ == '__main__':
    unittest.main()
