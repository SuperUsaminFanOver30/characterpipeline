import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'tools/character_pipeline/src'))

from character_pipeline import util
from character_pipeline.runner import StageContext, _execute_pipeline_stage


def _pid_running(pid: int) -> bool:
    stat = Path(f'/proc/{pid}/stat')
    if not stat.exists():
        return False
    try:
        state = stat.read_text().split(') ', 1)[1].split()[0]
    except Exception:
        return False
    return state != 'Z'


class AtomicJsonTests(unittest.TestCase):
    def test_concurrent_write_json_never_corrupts_and_leaves_no_tmp_files(self):
        with tempfile.TemporaryDirectory(prefix='p21_json_', dir='/tmp/opencode') as td:
            td = Path(td)
            target = td / 'shared.json'
            errors = []
            stop = threading.Event()

            def writer(idx):
                try:
                    for iteration in range(40):
                        util.write_json(target, {'writer': idx, 'iteration': iteration,
                                                 'payload': 'x' * 2000})
                except Exception as exc:
                    errors.append(exc)

            def reader():
                while not stop.is_set():
                    if target.exists():
                        try:
                            data = json.loads(target.read_text(encoding='utf-8'))
                            if 'writer' not in data:
                                errors.append(AssertionError(f'invalid payload: {data}'))
                        except Exception as exc:
                            errors.append(exc)

            threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
            reader_thread = threading.Thread(target=reader)
            reader_thread.start()
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)
            stop.set()
            reader_thread.join(timeout=10)
            self.assertEqual(errors, [])
            self.assertEqual({p.name for p in td.iterdir()}, {target.name})
            final = json.loads(target.read_text(encoding='utf-8'))
            self.assertIn('writer', final)

    def test_write_json_failed_replace_preserves_target_and_cleans_tmp(self):
        with tempfile.TemporaryDirectory(prefix='p21_json_fail_', dir='/tmp/opencode') as td:
            td = Path(td)
            target = td / 'data.json'
            target.write_text('{"old": true}\n', encoding='utf-8')
            with mock.patch.object(util.os, 'replace', side_effect=OSError('replace failed')):
                with self.assertRaises(OSError):
                    util.write_json(target, {'new': True})
            self.assertEqual(target.read_text(encoding='utf-8'), '{"old": true}\n')
            self.assertEqual({p.name for p in td.iterdir()}, {target.name})


class SubprocessHygieneTests(unittest.TestCase):
    def test_run_command_streams_logs_bounded_tails_and_warning_lines(self):
        with tempfile.TemporaryDirectory(prefix='p21_cmd_', dir='/tmp/opencode') as td:
            td = Path(td)
            log = td / 'logs' / 'cmd.log'
            script = (
                "import os, sys\n"
                "print('first [Warning] early-marker')\n"
                "print('x' * (200 * 1024))\n"
                "print('SESSION', os.getsid(0) == os.getpid())\n"
                "print('last-tail-marker')\n"
                "print('err [Error] stderr-marker', file=sys.stderr)\n"
            )
            res = util.run_command([sys.executable, '-c', script], log_path=log)
            self.assertEqual(res['exit_code'], 0)
            self.assertFalse(res['timed_out'])
            self.assertIn('SESSION True', res['stdout'])
            self.assertLessEqual(len(res['stdout'].encode('utf-8')), util.SUBPROCESS_OUTPUT_TAIL_BYTES)
            self.assertIn('last-tail-marker', res['stdout'])
            self.assertNotIn('first [Warning] early-marker', res['stdout'])
            self.assertTrue(any('first [Warning] early-marker' in line for line in res['warning_lines']))
            self.assertTrue(any('err [Error] stderr-marker' in line for line in res['warning_lines']))
            self.assertEqual(util.extract_warning_lines(res), res['warning_lines'])
            log_text = log.read_text(encoding='utf-8')
            self.assertIn('--- STDOUT ---', log_text)
            self.assertIn('first [Warning] early-marker', log_text)
            self.assertIn('last-tail-marker', log_text)
            self.assertIn('err [Error] stderr-marker', log_text)
            self.assertIn('EXIT_CODE: 0', log_text)
            self.assertIn('TIMED_OUT: false', log_text)
            self.assertIn('DURATION_SECONDS:', log_text)
            self.assertEqual(list(log.parent.iterdir()), [log])

    def test_run_command_timeout_kills_process_group_and_logs_in_finally(self):
        with tempfile.TemporaryDirectory(prefix='p21_timeout_', dir='/tmp/opencode') as td:
            td = Path(td)
            log = td / 'logs' / 'timeout.log'
            script = (
                "import subprocess, sys, time\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                "print('GRANDCHILD', child.pid, flush=True)\n"
                "time.sleep(60)\n"
            )
            with self.assertRaises(subprocess.TimeoutExpired):
                util.run_command([sys.executable, '-c', script], log_path=log, timeout=1)
            log_text = log.read_text(encoding='utf-8')
            match = re.search(r'GRANDCHILD (\d+)', log_text)
            self.assertIsNotNone(match, log_text[:500])
            pid = int(match.group(1))
            try:
                deadline = time.monotonic() + 5
                while _pid_running(pid) and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertFalse(_pid_running(pid), f'grandchild {pid} survived process-group timeout kill')
            finally:
                if _pid_running(pid):
                    try:
                        os.kill(pid, 9)
                    except OSError:
                        pass
            self.assertIn('TIMED_OUT: true', log_text)
            self.assertIn('EXIT_CODE: TIMEOUT', log_text)
            self.assertIn('DURATION_SECONDS:', log_text)
            self.assertIn('--- STDERR ---', log_text)
            self.assertEqual(list(log.parent.iterdir()), [log])

    def test_extract_warning_lines_fallback_for_mocked_results(self):
        result = {'exit_code': 0, 'stdout': 'ok\n[Warning] from stdout', 'stderr': 'bad\n[Fatal] from stderr'}
        self.assertEqual(util.extract_warning_lines(result),
                         ['[Warning] from stdout', '[Fatal] from stderr'])


class StageTracebackTests(unittest.TestCase):
    def test_stage_failure_writes_full_traceback_to_logs_not_status_json(self):
        with tempfile.TemporaryDirectory(prefix='p21_tb_', dir='/tmp/opencode') as td:
            td = Path(td)
            cfg = {'run_name': 'p21'}
            ctx = StageContext(cfg, td / 'run', td / 'cache')

            def fail(ctx):
                raise ValueError('injected-stage-boom')

            with mock.patch('character_pipeline.runner._stage_module',
                            return_value=SimpleNamespace(run=fail)):
                rec = _execute_pipeline_stage(ctx, cfg, '03_geometry', quiet=True)
            self.assertEqual(rec['status'], 'FAILED')
            tb_path = ctx.run_dir / 'logs/03_geometry/traceback.log'
            self.assertTrue(tb_path.is_file())
            tb = tb_path.read_text(encoding='utf-8')
            self.assertIn('Traceback (most recent call last)', tb)
            self.assertIn('ValueError: injected-stage-boom', tb)
            status = json.loads((ctx.stage_dir('03_geometry') / 'status.json').read_text())
            self.assertEqual(status['status'], 'FAILED')
            self.assertNotIn('Traceback', json.dumps(status))
            # A successful rerun clears the stale failure traceback.
            with mock.patch('character_pipeline.runner._stage_module',
                            return_value=SimpleNamespace(run=lambda ctx: None)):
                rec2 = _execute_pipeline_stage(ctx, cfg, '03_geometry', quiet=True)
            self.assertEqual(rec2['status'], 'PASSED')
            self.assertFalse(tb_path.exists())


if __name__ == '__main__':
    unittest.main()
