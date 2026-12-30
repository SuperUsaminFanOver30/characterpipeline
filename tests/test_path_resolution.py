import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures, repo_rel, fixture_rel)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.core.util import ROOT as PKG_ROOT, resolve_user_path, workspace_root
from character_pipeline.configuration.config import load_config
from character_pipeline.add.costume import detect_profile, default_config_path
from character_pipeline.runner import run_pipeline
from character_pipeline.stages.discovery import discover_source
from character_pipeline.shared.shared_project import CANDIDATE_WORK_PROFILE, WORK_CACHE_SCHEMA_VERSION, _work_cache_key
from character_pipeline.configuration import config_generator as CG

SUBDIR = PIPELINE_DIR
WRAPPER = SUBDIR / 'character_pipeline'
RIINA_SRC_REL = 'tests/fixtures/models/Tada Riina/Dear My Music'
AIKO_SRC_REL = 'tests/fixtures/models/Takamori Aiko/Reception Of Smiles'
BLACK_SRC_REL = 'tests/fixtures/models/Takamori Aiko/Black Forest Maiden'
BLACK_CONFIG_REL = 'tests/fixtures/configs/black_forest.json'
BLACK_CONFIG = FIXTURES / 'configs/black_forest.json'
BLACK_WORK = FIXTURES / 'work/takamori_aiko_black_forest_maiden'


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _temp_work_copy(src_work: Path, cfg_path: Path, dst: Path) -> Path:
    """Copy prebuilt fixture work cache into a temp dir and stamp the current cache key.

    Keeps tests off fixture work dirs (so _prepare_work's rmtree on cache miss can never
    destroy fixture caches) while reusing prebuilt stages instead of 0-byte source bundles.
    """
    shutil.copytree(src_work, dst)
    marker = dst / 'stages_cache.json'
    data = json.loads(marker.read_text())
    data['schema_version'] = WORK_CACHE_SCHEMA_VERSION
    data['work_profile'] = CANDIDATE_WORK_PROFILE
    data['cache_key'] = _work_cache_key(load_config(cfg_path))
    marker.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
    return dst


def _rel_from_subdir(p: Path) -> str:
    return os.path.relpath(str(p), str(SUBDIR))


@contextlib.contextmanager
def chdir(path: Path):
    old = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


def _run_wrapper(args, cwd=SUBDIR, workspace=None):
    env = os.environ.copy()
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    if workspace is not None:
        env['CHARACTER_PIPELINE_WORKSPACE'] = str(workspace)
    if os.name == 'nt':
        # The repo wrapper is a POSIX shell script; use the module entry point on Windows.
        env['PYTHONPATH'] = str(SUBDIR / 'src')
        cmd = [sys.executable, '-B', '-m', 'character_pipeline'] + list(args)
    else:
        cmd = [str(WRAPPER)] + list(args)
    return subprocess.run(cmd, cwd=str(cwd), env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


class PathResolutionTests(unittest.TestCase):
    @requires_fixtures
    def test_library_paths_resolve_against_callee_cwd_and_defaults_against_repo_root(self):
        with tempfile.TemporaryDirectory(prefix='m17_cwd_') as td:
            td = Path(td)
            with chdir(SUBDIR):
                self.assertEqual(PKG_ROOT, ROOT)
                self.assertEqual(resolve_user_path(RIINA_SRC_REL), FIXTURES / 'models/Tada Riina/Dear My Music')
                self.assertEqual(detect_profile(RIINA_SRC_REL)['profile'], 'hq-only')
                self.assertEqual(discover_source(RIINA_SRC_REL)['bundle_count'], 9)
                # run_pipeline config and output are both resolved against cwd, not ROOT.
                nonempty = td / 'existing_out'; nonempty.mkdir(); (nonempty / 'x').write_text('x')
                with self.assertRaisesRegex(RuntimeError, 'already exists'):
                    run_pipeline('tests/fixtures/configs/legacy/abe_nana_usamin_the_secret.json',
                                 _rel_from_subdir(nonempty), quiet=True)
                # init_config: user paths cwd-relative; default shared shader root remains <repo>/shaders.
                out = td / 'init_configs' / 'aiko.json'
                rep = td / 'reports' / 'aiko.report.json'
                wd = td / 'init_work'
                with mock.patch.object(CG, '_prepare_extraction_and_dumps', side_effect=RuntimeError('stop')) as prep:
                    with self.assertRaisesRegex(RuntimeError, 'stop'):
                        CG.init_config(AIKO_SRC_REL, _rel_from_subdir(out), report=_rel_from_subdir(rep),
                                       work_dir=_rel_from_subdir(wd))
                self.assertFalse(out.exists()); self.assertFalse(rep.exists())
                self.assertEqual(prep.call_args.args[0], FIXTURES / 'models/Takamori Aiko/Reception Of Smiles')
                self.assertEqual(prep.call_args.args[1], wd.resolve())
                self.assertEqual(prep.call_args.args[2], (ROOT / 'shaders').resolve())
                # Explicit --shared-shader-root relative path resolves against cwd too.
                wd2 = td / 'init_work2'
                with mock.patch.object(CG, '_prepare_extraction_and_dumps', side_effect=RuntimeError('stop')) as prep2:
                    with self.assertRaisesRegex(RuntimeError, 'stop'):
                        CG.init_config(AIKO_SRC_REL, _rel_from_subdir(td / 'init_configs' / 'aiko2.json'),
                                       report=_rel_from_subdir(td / 'reports' / 'aiko2.report.json'),
                                       work_dir=_rel_from_subdir(wd2),
                                       shared_shader_root='tests/fixtures/source_roots/shared_shaders')
                self.assertEqual(prep2.call_args.args[2], (FIXTURES / 'source_roots/shared_shaders').resolve())

    @requires_fixtures
    def test_cli_discover_plan_and_shared_init_from_subfolder(self):
        disc = _run_wrapper(['discover', RIINA_SRC_REL])
        self.assertEqual(disc.returncode, 0, disc.stderr)
        info = json.loads(disc.stdout)
        self.assertEqual(info['bundle_count'], 9)
        self.assertEqual(info['source'], repo_rel(FIXTURES / 'models/Tada Riina/Dear My Music'))
        plan = _run_wrapper(['plan', '--config', BLACK_CONFIG_REL])
        self.assertEqual(plan.returncode, 0, plan.stderr)
        planned = json.loads(plan.stdout)
        self.assertEqual(planned['readiness'], 'READY')
        self.assertEqual(planned['plans'][0]['config'], repo_rel(BLACK_CONFIG))
        with tempfile.TemporaryDirectory(prefix='m17_cwd_shared_') as td:
            td = Path(td)
            ws = td / 'workspace'
            init = _run_wrapper(['shared-init', '--workspace', _rel_from_subdir(ws)])
            self.assertEqual(init.returncode, 0, init.stderr)
            self.assertTrue((ws / 'projects/shared_unity_project/Pipeline/shared_project.json').is_file())
            proj = td / 'Shared Project'
            init2 = _run_wrapper(['shared-init', '--project', _rel_from_subdir(proj)])
            self.assertEqual(init2.returncode, 0, init2.stderr)
            work_copy = _temp_work_copy(BLACK_WORK, BLACK_CONFIG, td / 'plan_work')
            sp = _run_wrapper(['shared-plan', '--project', _rel_from_subdir(proj),
                               '--config', BLACK_CONFIG_REL,
                               '--work-dir', _rel_from_subdir(work_copy)])
            self.assertEqual(sp.returncode, 0, sp.stderr)
            self.assertEqual(json.loads(sp.stdout)['status'], 'PLAN')

    @requires_fixtures
    def test_cli_add_from_subfolder_with_relative_export_source_work_and_report_paths(self):
        cfg_before = _sha(BLACK_CONFIG)
        with tempfile.TemporaryDirectory(prefix='m17_cwd_add_') as td:
            td = Path(td)
            target = td / 'target'; (target / 'Assets').mkdir(parents=True)
            rep_path = td / 'reports' / 'black.json'
            work_copy = _temp_work_copy(BLACK_WORK, BLACK_CONFIG, td / 'work')
            res = _run_wrapper([
                'add', BLACK_SRC_REL,
                '--export-to', _rel_from_subdir(target),
                '--config-out', _rel_from_subdir(BLACK_CONFIG),
                '--work-dir', _rel_from_subdir(work_copy),
                '--report-out', _rel_from_subdir(rep_path),
                '--yes',
            ], workspace=td / 'workspace')
            self.assertEqual(res.returncode, 0, res.stderr)
            rep = json.loads(res.stdout)
            self.assertEqual(rep['status'], 'PASSED', rep.get('error'))
            self.assertEqual(rep['mode'], 'export')
            self.assertEqual(rep['source'], repo_rel(FIXTURES / 'models/Takamori Aiko/Black Forest Maiden'))
            self.assertEqual(rep['target'], str(target.resolve()))
            self.assertTrue(rep['reused_approved_config'])
            self.assertEqual(rep['validation']['status'], 'PASSED')
            self.assertTrue(rep_path.is_file())
            self.assertEqual(json.loads(rep_path.read_text())['status'], 'PASSED')
            self.assertEqual(_sha(BLACK_CONFIG), cfg_before)
            self.assertTrue((target / 'Assets/CharacterExports/takamori_aiko_black_forest_maiden/Models').is_dir())
            self.assertFalse((target / 'Assets/CharacterExports/takamori_aiko_black_forest_maiden/Shaders').exists())

    def test_workspace_root_configurable_and_default_paths(self):
        with tempfile.TemporaryDirectory(prefix='m17_ws_') as td:
            td = Path(td)
            self.assertEqual(workspace_root(str(td / 'ws1')), (td / 'ws1').resolve())
            old = os.environ.get('CHARACTER_PIPELINE_WORKSPACE')
            try:
                os.environ['CHARACTER_PIPELINE_WORKSPACE'] = str(td / 'ws2')
                self.assertEqual(workspace_root(), (td / 'ws2').resolve())
                self.assertEqual(default_config_path(td / 'target', 'cid'), td / 'ws2' / 'configs' / 'cid' / 'approved.json')
            finally:
                if old is None: os.environ.pop('CHARACTER_PIPELINE_WORKSPACE', None)
                else: os.environ['CHARACTER_PIPELINE_WORKSPACE'] = old


if __name__ == '__main__':
    unittest.main()
