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

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / 'tools/character_pipeline/tests/fixtures'
sys.path.insert(0, str(ROOT / 'tools/character_pipeline/src'))

from character_pipeline import locking
from character_pipeline import shared_project as SP
from character_pipeline import m15_add as M15
from character_pipeline import m15_assets as E


class ProjectLockTests(unittest.TestCase):
    def test_project_lock_is_exclusive_across_processes_and_persistent(self):
        with tempfile.TemporaryDirectory(prefix='p17_lock_', dir='/tmp/opencode') as td:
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
                    "from character_pipeline.locking import project_lock, ProjectLockError\n"
                    "try:\n"
                    "    with project_lock(sys.argv[1], 'child', workspace=sys.argv[2]):\n"
                    "        print('ACQUIRED')\n"
                    "except ProjectLockError as exc:\n"
                    "    print(str(exc), file=sys.stderr)\n"
                    "    raise SystemExit(7)\n"
                )
                env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
                           PYTHONPATH=str(ROOT / 'tools/character_pipeline/src'))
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

    def test_stale_lock_file_does_not_block_and_lock_metadata_is_reused(self):
        with tempfile.TemporaryDirectory(prefix='p17_stale_', dir='/tmp/opencode') as td:
            td = Path(td)
            target = td / 'target'
            ws = td / 'ws'
            lock_path = locking.lock_path_for(target, workspace=ws)
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            lock_path.write_text(json.dumps({'pid': 999999, 'operation': 'dead'}) + '\n')
            with locking.project_lock(target, 'fresh', workspace=ws) as meta:
                self.assertEqual(meta['operation'], 'fresh')
            self.assertTrue(lock_path.is_file())

    def test_shared_sync_detects_target_change_during_precompute_and_releases_lock(self):
        with tempfile.TemporaryDirectory(prefix='p17_sync_changed_', dir='/tmp/opencode') as td:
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

    def test_shared_remove_reports_project_busy_when_lock_held(self):
        with tempfile.TemporaryDirectory(prefix='p17_busy_shared_', dir='/tmp/opencode') as td:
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
        with tempfile.TemporaryDirectory(prefix='p17_export_', dir='/tmp/opencode') as td:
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
            with mock.patch('character_pipeline.m15_add._prepare_work', return_value={'cache_hit': True}), \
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
