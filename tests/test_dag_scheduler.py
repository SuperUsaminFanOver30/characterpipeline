import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.cli import build_parser
from character_pipeline.runner import run_pipeline, STAGE_ORDER

CFG_PATH = FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json'
FAKE_FP = {
    'config_hash': 'c' * 64, 'input_hash': 'i' * 64, 'tool_hash': 't' * 64,
    'tool_hashes': {}, 'fingerprint': 'f' * 64,
}


def _write_stage(ctx, sid):
    sd = ctx.stage_dir(sid)
    sd.mkdir(parents=True, exist_ok=True)
    (sd / 'report.json').write_text(json.dumps({'stage': sid, 'ok': True}) + '\n')
    if sid == '08_validation':
        (sd / 'static_validation.json').write_text(json.dumps({'status': 'PASSED'}) + '\n')


@requires_fixtures
class DagSchedulerTests(unittest.TestCase):
    def test_dag_runs_independent_branches_in_parallel_and_waits_for_dependencies(self):
        calls = []
        lock = threading.Lock()
        done = {sid: threading.Event() for sid in STAGE_ORDER}
        barrier_02_03 = threading.Barrier(2, timeout=5)
        barrier_04_05 = threading.Barrier(2, timeout=5)
        barrier_06_07 = threading.Barrier(2, timeout=5)

        def stage_factory(sid):
            def run(ctx):
                if sid in ('02_analysis', '03_geometry'):
                    barrier_02_03.wait()
                if sid in ('04_materials', '05_animation'):
                    self.assertTrue(done['02_analysis'].is_set(), f'{sid} started before 02 finished')
                    barrier_04_05.wait()
                if sid in ('06_blender', '07_unity'):
                    for dep in ('03_geometry', '04_materials', '05_animation'):
                        self.assertTrue(done[dep].is_set(), f'{sid} started before {dep} finished')
                    barrier_06_07.wait()
                if sid == '08_validation':
                    for dep in ('06_blender', '07_unity'):
                        self.assertTrue(done[dep].is_set(), f'08 started before {dep} finished')
                with lock:
                    calls.append(sid)
                _write_stage(ctx, sid)
                done[sid].set()
            return SimpleNamespace(run=run)

        with tempfile.TemporaryDirectory(prefix='p19_dag_') as td:
            ws = Path(td) / 'ws'
            with mock.patch('character_pipeline.runner._stage_module', side_effect=stage_factory), \
                 mock.patch('character_pipeline.runner.compute_fingerprint', return_value=FAKE_FP):
                manifest = run_pipeline(CFG_PATH, None, workspace=ws, run_id='r1', quiet=True,
                                        scheduler='dag', workers=2)
            self.assertEqual(manifest['overall_status'], 'PASSED')
            self.assertEqual(manifest['requested_status'], 'PASSED')
            self.assertEqual(len(calls), len(STAGE_ORDER))
            self.assertEqual(set(calls), set(STAGE_ORDER))
            self.assertEqual([s['id'] for s in manifest['stages']], STAGE_ORDER)

    def test_dag_failure_blocks_dependents_but_continues_independent_branch(self):
        calls = []
        lock = threading.Lock()

        def stage_factory(sid):
            def run(ctx):
                with lock:
                    calls.append(sid)
                if sid == '02_analysis':
                    raise RuntimeError('injected analysis failure')
                _write_stage(ctx, sid)
            return SimpleNamespace(run=run)

        with tempfile.TemporaryDirectory(prefix='p19_dag_fail_') as td:
            ws = Path(td) / 'ws'
            with mock.patch('character_pipeline.runner._stage_module', side_effect=stage_factory), \
                 mock.patch('character_pipeline.runner.compute_fingerprint', return_value=FAKE_FP):
                manifest = run_pipeline(CFG_PATH, None, workspace=ws, run_id='r1', quiet=True,
                                        scheduler='dag', workers=2)
            status = {s['id']: s['status'] for s in manifest['stages']}
            self.assertEqual(manifest['overall_status'], 'FAILED')
            self.assertEqual(manifest['requested_status'], 'FAILED')
            self.assertEqual(status['01_discovery'], 'PASSED')
            self.assertEqual(status['02_analysis'], 'FAILED')
            self.assertEqual(status['03_geometry'], 'PASSED')
            for sid in ('04_materials', '05_animation', '06_blender', '07_unity', '08_validation'):
                self.assertEqual(status[sid], 'BLOCKED', sid)
            self.assertEqual(set(calls), {'01_discovery', '02_analysis', '03_geometry'})
            cache_dir = ws / 'cache/abe_nana_usamin_the_secret/r1'
            blocked = json.loads((cache_dir / 'stages/04_materials/status.json').read_text())
            self.assertEqual(blocked['status'], 'BLOCKED')

    def test_dag_resume_reruns_only_remaining_branch_after_partial_failure(self):
        fail_once = {'failed': False}
        calls = []
        lock = threading.Lock()

        def stage_factory(sid):
            def run(ctx):
                with lock:
                    calls.append(sid)
                if sid == '03_geometry' and not fail_once['failed']:
                    fail_once['failed'] = True
                    raise RuntimeError('injected geometry failure')
                _write_stage(ctx, sid)
            return SimpleNamespace(run=run)

        with tempfile.TemporaryDirectory(prefix='p19_dag_resume_') as td:
            ws = Path(td) / 'ws'
            with mock.patch('character_pipeline.runner._stage_module', side_effect=stage_factory), \
                 mock.patch('character_pipeline.runner.compute_fingerprint', return_value=FAKE_FP):
                first = run_pipeline(CFG_PATH, None, workspace=ws, run_id='r1', quiet=True,
                                     scheduler='dag', workers=2)
                first_status = {s['id']: s['status'] for s in first['stages']}
                self.assertEqual(first['overall_status'], 'FAILED')
                self.assertEqual(first_status['03_geometry'], 'FAILED')
                self.assertEqual(first_status['04_materials'], 'PASSED')
                self.assertEqual(first_status['05_animation'], 'PASSED')
                self.assertEqual(first_status['06_blender'], 'BLOCKED')
                calls.clear()
                resumed = run_pipeline(CFG_PATH, None, workspace=ws, run_id='r1', quiet=True,
                                       scheduler='dag', workers=2, resume=True)
            self.assertEqual(resumed['overall_status'], 'PASSED')
            self.assertEqual(resumed['requested_status'], 'PASSED')
            self.assertEqual(set(calls), {'03_geometry', '06_blender', '07_unity', '08_validation'})
            self.assertEqual({s['id']: s['status'] for s in resumed['stages']},
                             {sid: 'PASSED' for sid in STAGE_ORDER})

    def test_from_to_selection_requested_status_and_scheduler_cli_options(self):
        calls = []

        def stage_factory(sid):
            def run(ctx):
                calls.append(sid)
                _write_stage(ctx, sid)
            return SimpleNamespace(run=run)

        with tempfile.TemporaryDirectory(prefix='p19_dag_slice_') as td:
            ws = Path(td) / 'ws'
            with mock.patch('character_pipeline.runner._stage_module', side_effect=stage_factory), \
                 mock.patch('character_pipeline.runner.compute_fingerprint', return_value=FAKE_FP):
                manifest = run_pipeline(CFG_PATH, None, from_stage='03_geometry', to_stage='05_animation',
                                        workspace=ws, run_id='r1', quiet=True, scheduler='dag', workers=2)
            self.assertEqual(set(calls), {'03_geometry', '04_materials', '05_animation'})
            status = {s['id']: s['status'] for s in manifest['stages']}
            self.assertEqual(status['01_discovery'], 'NOT_RUN')
            self.assertEqual(status['02_analysis'], 'NOT_RUN')
            for sid in ('03_geometry', '04_materials', '05_animation'):
                self.assertEqual(status[sid], 'PASSED')
            for sid in ('06_blender', '07_unity', '08_validation'):
                self.assertEqual(status[sid], 'BLOCKED')
            self.assertEqual(manifest['requested_status'], 'PASSED')
            self.assertEqual(manifest['overall_status'], 'PARTIAL')
        parser = build_parser()
        defaults = parser.parse_args(['manual', 'run', '--config', 'x'])
        self.assertEqual(defaults.scheduler, 'linear')
        dag = parser.parse_args(['manual', 'run', '--config', 'x', '--scheduler', 'dag', '--workers', '3'])
        self.assertEqual(dag.scheduler, 'dag')
        self.assertEqual(dag.workers, 3)


if __name__ == '__main__':
    unittest.main()
