import contextlib
import io
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures, expected_default_assetstudio)
PIPELINE = PIPELINE_DIR
FIXTURES = PIPELINE / 'tests/fixtures'
sys.path.insert(0, str(PIPELINE / 'src'))

from character_pipeline.configuration import config
from character_pipeline.configuration import config_generator as CG
from character_pipeline.source import prepare_source as PS
from character_pipeline.core import util
from character_pipeline.stages import discovery as discovery_stage


def make_unityfs_payload(body: bytes | None = None) -> bytes:
    """Build a minimal plain UnityFS byte sequence accepted by the bundled inspector."""
    if body is None:
        body = bytes((i * 37 + 11) % 251 for i in range(96))
    header_prefix = (
        b'UnityFS\x00'
        + struct.pack('>I', 7)
        + b'5.x.x\x00'
        + b'2020.3.8f1\x00'
    )
    tail_len = 8 + 4 + 4 + 4
    total = len(header_prefix) + tail_len + len(body)
    return (
        header_prefix
        + struct.pack('>q', total)
        + struct.pack('>III', 0, 0, 0)
        + body
    )


def _copy_pipeline(destination: Path, *, repo_layout: bool) -> tuple[Path, Path]:
    """Copy only the self-contained pipeline files to a detached destination."""
    if repo_layout:
        pipeline_dir = destination / 'tools/character_pipeline'
    else:
        pipeline_dir = destination
    pipeline_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        PIPELINE / 'src', pipeline_dir / 'src',
        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo'))
    shutil.copy2(PIPELINE / 'pyproject.toml', pipeline_dir / 'pyproject.toml')
    shutil.copy2(PIPELINE / 'character_pipeline', pipeline_dir / 'character_pipeline')
    return destination, pipeline_dir


def _clean_env(**updates) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ('PYTHONPATH', 'CHARACTER_PIPELINE_DEFAULTS',
                        'CHARACTER_PIPELINE_WORKSPACE', 'XDG_CONFIG_HOME', 'APPDATA')}
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env.update(updates)
    return env


def _run_subprocess(cmd, *, cwd: Path, env: dict, timeout: int = 120):
    return subprocess.run([str(c) for c in cmd], cwd=str(cwd), env=env,
                          capture_output=True, text=True, timeout=timeout)


def _cli_command(pipeline_dir: Path, args, *, env: dict) -> list:
    if os.name == 'nt':
        env['PYTHONPATH'] = str(pipeline_dir / 'src')
        return [sys.executable, '-B', '-m', 'character_pipeline'] + list(args)
    wrapper = pipeline_dir / 'character_pipeline'
    return [str(wrapper)] + list(args)


def _write_fake_assetstudio(td: Path, calls_file: Path):
    impl = td / 'fake_assetstudio_impl.py'
    calls_file_abs = str(calls_file)
    impl.write_text(
        'import sys\n'
        'from pathlib import Path\n'
        'args = sys.argv[1:]\n'
        f'Path({calls_file_abs!r}).write_text("\\n".join(args) + "\\n")\n'
        'out = Path(args[args.index("-o") + 1])\n'
        'out.mkdir(parents=True, exist_ok=True)\n'
        '(out / "asset@1.json").write_text("{}\\n")\n',
        encoding='utf-8')
    if os.name == 'nt':
        cmd = td / 'AssetStudioModCLI.cmd'
        cmd.write_text(f'@echo off\r\n"{sys.executable}" "{impl}" %*\r\n', encoding='utf-8')
        return cmd
    cmd = td / 'AssetStudioModCLI'
    cmd.write_text(
        f'#!{sys.executable}\n'
        'import runpy, sys\n'
        f'sys.argv = [{str(impl)!r}] + sys.argv[1:]\n'
        f'runpy.run_path({str(impl)!r}, run_name="__main__")\n',
        encoding='utf-8')
    cmd.chmod(cmd.stat().st_mode | stat.S_IXUSR)
    return cmd


def _minimal_raw_config() -> dict:
    raw = json.loads((FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json').read_text())
    raw.pop('tools', None)
    raw.pop('unity', None)
    raw['blender'].pop('primary_executable', None)
    raw['blender'].pop('secondary_executable', None)
    return raw


class DetachedCopyTests(unittest.TestCase):
    def test_flat_and_repo_layout_copies_run_wrapper_cli_and_bundled_inspector(self):
        with tempfile.TemporaryDirectory(prefix='p34_copy_') as td:
            td = Path(td)
            empty_xdg = td / 'empty_xdg'
            empty_xdg.mkdir()
            for label, repo_layout in (('flat', False), ('repo', True)):
                with self.subTest(layout=label):
                    dest = td / label
                    root, pipeline_dir = _copy_pipeline(dest, repo_layout=repo_layout)
                    self.assertFalse((root / 'tools/unity_bundle_inspector').exists())
                    self.assertFalse((root / 'tools/AssetStudioModCli').exists())
                    self.assertFalse((root / 'shaders').exists())
                    env = _clean_env(XDG_CONFIG_HOME=str(empty_xdg))
                    cmd_args = ['--help']
                    help_run = _run_subprocess(_cli_command(pipeline_dir, cmd_args, env=env),
                                               cwd=root, env=env)
                    self.assertEqual(help_run.returncode, 0, help_run.stderr)
                    self.assertIn('character_pipeline', help_run.stdout)

                    probe_code = (
                        'import json; '
                        'from character_pipeline.core import util, fingerprint as FP; '
                        'from character_pipeline.core.inspector_runtime import inspector_package_dir, inspector_source_files; '
                        'print(json.dumps({"root": str(util.ROOT), "repo_root": str(util.REPO_ROOT), '
                        '"inspector_dir": str(inspector_package_dir()), '
                        '"inspector_files": [p.name for p in inspector_source_files()], '
                        '"identity": FP.inspector_identity()}))'
                    )
                    probe = _run_subprocess(
                        [sys.executable, '-B', '-c', probe_code], cwd=root,
                        env=_clean_env(PYTHONPATH=str(pipeline_dir / 'src'),
                                       XDG_CONFIG_HOME=str(empty_xdg)))
                    self.assertEqual(probe.returncode, 0, probe.stderr)
                    info = json.loads(probe.stdout.strip())
                    self.assertEqual(Path(info['root']), root.resolve())
                    self.assertEqual(Path(info['repo_root']), root.resolve())
                    self.assertTrue(Path(info['inspector_dir']).is_relative_to(root.resolve()))
                    self.assertTrue(Path(info['inspector_dir']).is_relative_to(pipeline_dir.resolve()))
                    self.assertEqual(set(info['inspector_files']),
                                     {'__init__.py', '__main__.py', 'cli.py', 'core.py', 'lz4.py'})
                    self.assertEqual(len(info['identity']), 64)

                    payload = make_unityfs_payload()
                    bundle = root / 'sample.unity3d'
                    bundle.write_bytes(payload)
                    report = root / 'inspect.json'
                    inspect_run = _run_subprocess(
                        [sys.executable, '-B', '-m', 'character_pipeline._vendor.unity_bundle_inspector',
                         'inspect', str(bundle), '--json', str(report)],
                        cwd=root, env=_clean_env(PYTHONPATH=str(pipeline_dir / 'src'),
                                                 XDG_CONFIG_HOME=str(empty_xdg)))
                    self.assertEqual(inspect_run.returncode, 0, inspect_run.stderr)
                    report_data = json.loads(report.read_text())
                    self.assertTrue(report_data['summary']['all_passed'])
                    self.assertEqual(report_data['results'][0]['detected_format'], 'PLAIN_UNITYFS')
                    outdir = root / 'extracted_out'
                    extract_run = _run_subprocess(
                        [sys.executable, '-B', '-m', 'character_pipeline._vendor.unity_bundle_inspector',
                         'extract', str(bundle), '--output', str(outdir)],
                        cwd=root, env=_clean_env(PYTHONPATH=str(pipeline_dir / 'src'),
                                                 XDG_CONFIG_HOME=str(empty_xdg)))
                    self.assertEqual(extract_run.returncode, 0, extract_run.stderr)
                    self.assertEqual((outdir / 'sample.unity3d').read_bytes(), payload)

    def test_real_stage01_discovery_runs_with_bundled_inspector_in_detached_copy(self):
        with tempfile.TemporaryDirectory(prefix='p34_stage01_') as td:
            td = Path(td)
            root, pipeline_dir = _copy_pipeline(td / 'repo', repo_layout=True)
            source = td / 'Character' / 'Costume'
            source.mkdir(parents=True)
            shared = td / 'shared_shaders'
            shared.mkdir()
            char_payload = make_unityfs_payload(b'character-bundle')
            shared_payload = make_unityfs_payload(b'shader-bundle')
            (source / 'bundle.unity3d').write_bytes(char_payload)
            (shared / 'shader.unity3d').write_bytes(shared_payload)
            run_dir = td / 'run'
            cache_dir = td / 'cache'
            script = (
                'import json, sys\n'
                'from character_pipeline.runner import StageContext, WORK_PROFILE_FULL\n'
                'from character_pipeline.stages import discovery\n'
                'cfg = {\n'
                '  "_path": None, "run_name": "p34_self_test",\n'
                '  "source": {\n'
                '    "source_root": sys.argv[1], "shared_shader_root": sys.argv[2],\n'
                '    "expected_bundles": ["bundle.unity3d"],\n'
                '    "expected_shared_shader_bundles": 1, "expected_total_bundles": 2,\n'
                '    "bundle_roles": {"bundle.unity3d": "test_role"}\n'
                '  }\n'
                '}\n'
                'ctx = StageContext(cfg, __import__("pathlib").Path(sys.argv[3]),\n'
                '                   __import__("pathlib").Path(sys.argv[4]), work_profile=WORK_PROFILE_FULL)\n'
                'print(json.dumps(discovery.run(ctx)))\n'
            )
            cp = _run_subprocess(
                [sys.executable, '-B', '-c', script, str(source), str(shared),
                 str(run_dir), str(cache_dir)],
                cwd=root, env=_clean_env(PYTHONPATH=str(pipeline_dir / 'src'),
                                         XDG_CONFIG_HOME=str(td / 'empty_xdg')))
            self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
            result = json.loads(cp.stdout.strip().splitlines()[-1])
            self.assertEqual(result['status'], 'PASSED')
            self.assertEqual(result['bundle_counts'], {'character': 1, 'shaders': 1, 'total': 2})
            self.assertEqual(
                (cache_dir / 'stages/01_discovery/extracted/character/bundle.unity3d').read_bytes(),
                char_payload)
            self.assertEqual(
                (cache_dir / 'stages/01_discovery/extracted/shaders/shader.unity3d').read_bytes(),
                shared_payload)
            log = (run_dir / 'logs/01_discovery/inspect_character.log').read_text()
            self.assertIn('character_pipeline._vendor.unity_bundle_inspector', log)
            self.assertNotIn('tools/unity_bundle_inspector', log)

    @requires_fixtures
    def test_override_defaults_supply_current_assetstudio_and_config_relative_roots(self):
        with tempfile.TemporaryDirectory(prefix='p34_override_') as td:
            td = Path(td)
            root, pipeline_dir = _copy_pipeline(td / 'repo', repo_layout=True)
            empty_xdg = td / 'empty_xdg'
            empty_xdg.mkdir()
            override_dir = td / 'override_assets'
            override_dir.mkdir()
            override_shared = override_dir / 'shaders_local'
            override_shared.mkdir()
            (override_shared / 'dummy.unity3d').write_bytes(b'x')
            override_blender = override_dir / 'blender_bin'
            override_blender.write_text('#!/bin/sh\n', encoding='utf-8')
            override_blender.chmod(0o755)
            current_assetstudio = expected_default_assetstudio()
            override = {
                'tools': {'assetstudio_executable': current_assetstudio},
                'blender': {'primary_executable': 'blender_bin'},
                'source': {'shared_shader_root': 'shaders_local'},
            }
            override_path = override_dir / 'defaults.json'
            override_path.write_text(json.dumps(override), encoding='utf-8')

            # Config-relative source root plus default shared shader root from override file.
            cfg_dir = td / 'cfg'
            (cfg_dir / 'source').mkdir(parents=True)
            (cfg_dir / 'shared').mkdir()
            raw1 = _minimal_raw_config()
            raw1['source']['source_root'] = 'source'
            raw1['source'].pop('shared_shader_root', None)
            cfg1 = cfg_dir / 'one.json'
            cfg1.write_text(json.dumps(raw1), encoding='utf-8')
            # Config-relative shared shader root explicit override.
            raw2 = _minimal_raw_config()
            raw2['source']['source_root'] = 'source'
            raw2['source']['shared_shader_root'] = 'shared'
            cfg2 = cfg_dir / 'two.json'
            cfg2.write_text(json.dumps(raw2), encoding='utf-8')

            env = _clean_env(XDG_CONFIG_HOME=str(empty_xdg))
            args = ['--defaults', override_path, 'plan', '--config', cfg1, '--config', cfg2]
            cp = _run_subprocess(_cli_command(pipeline_dir, args, env=env),
                                 cwd=root, env=env)
            self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
            data = json.loads(cp.stdout)
            self.assertEqual(data['readiness'], 'READY')
            self.assertEqual(len(data['plans']), 2)
            plan1, plan2 = data['plans']
            self.assertEqual(plan1['tools']['assetstudio'], current_assetstudio)
            self.assertEqual(plan1['tools']['blender_primary'], str(override_blender.resolve()))
            self.assertEqual(plan1['inputs']['shared_shader_root'], str(override_shared.resolve()))
            self.assertEqual(plan2['tools']['assetstudio'], current_assetstudio)
            self.assertEqual(plan2['inputs']['shared_shader_root'], 'shared')

            probe_code = (
                'import json; from pathlib import Path; '
                'from character_pipeline.configuration import config; from character_pipeline.core import util; '
                'd=config.load_defaults(); '
                'print(json.dumps({"root": str(util.ROOT), '
                '"assetstudio": d["tools"]["assetstudio_executable"], '
                '"defaults": str(config.DEFAULTS_PATH)}))'
            )
            probe = _run_subprocess(
                [sys.executable, '-B', '-c', probe_code], cwd=root,
                env=_clean_env(PYTHONPATH=str(pipeline_dir / 'src'),
                               XDG_CONFIG_HOME=str(empty_xdg)))
            self.assertEqual(probe.returncode, 0, probe.stderr)
            info = json.loads(probe.stdout.strip())
            self.assertEqual(Path(info['root']), root.resolve())
            self.assertEqual(Path(info['assetstudio']),
                             (root / 'tools/AssetStudioModCli/AssetStudioModCLI').resolve())
            self.assertFalse(Path(info['assetstudio']).is_relative_to(pipeline_dir / 'src'))


class BundledInspectorRuntimeTests(unittest.TestCase):
    def test_prepare_source_uses_bundled_inspector_and_tool_override_executable(self):
        with tempfile.TemporaryDirectory(prefix='p34_prep_') as td:
            td = Path(td)
            source = td / 'source'
            source.mkdir()
            payload = make_unityfs_payload(b'prepare-source-bundle')
            (source / 'bundle.unity3d').write_bytes(payload)
            shared = td / 'shared'
            shared.mkdir()
            calls_file = td / 'assetstudio_calls.txt'
            fake_as = _write_fake_assetstudio(td, calls_file)
            dotnet_root = td / 'dotnet'
            dotnet_root.mkdir()
            work = td / 'work'
            recorded = []

            def recording_run(cmd, **kwargs):
                recorded.append(([str(x) for x in cmd], dict(kwargs)))
                return util.run_command(cmd, **kwargs)

            extracted, dumps = PS._prepare_extraction_and_dumps(
                source, work, shared,
                {'assetstudio_executable': str(fake_as), 'dotnet_root': str(dotnet_root)},
                layout=PS.WORK_LAYOUT_INIT, run_command=recording_run)
            self.assertEqual((extracted / 'bundle.unity3d').read_bytes(), payload)
            self.assertTrue((dumps / 'bundle' / 'asset@1.json').is_file())
            self.assertIn('-m\njsonDump\n', calls_file.read_text())
            inspector_calls = [c for c, _ in recorded
                               if any('unity_bundle_inspector' in x for x in c)]
            self.assertEqual(len(inspector_calls), 1)
            self.assertIn('character_pipeline._vendor.unity_bundle_inspector', inspector_calls[0])
            env = recorded[0][1].get('env') or {}
            self.assertNotIn('tools/unity_bundle_inspector', env.get('PYTHONPATH', ''))
            self.assertEqual(recorded[-1][0][0], str(fake_as))

    @requires_fixtures
    def test_init_config_default_shared_shader_root_uses_defaults_override(self):
        with tempfile.TemporaryDirectory(prefix='p34_initdef_') as td:
            td = Path(td)
            override_dir = td / 'override'
            override_dir.mkdir()
            shaders = override_dir / 'alt_shaders'
            shaders.mkdir()
            (shaders / 'shader0.unity3d').write_bytes(b'x')
            override = override_dir / 'defaults.json'
            override.write_text(json.dumps({'source': {'shared_shader_root': 'alt_shaders'}}),
                                encoding='utf-8')
            source = FIXTURES / 'models/Takamori Aiko/Reception Of Smiles'
            out = td / 'draft.json'
            report = td / 'report.json'
            seen = {}

            def stop_prepare(source_arg, work_arg, shared_arg, tools_arg, **kwargs):
                seen['shared'] = shared_arg
                raise RuntimeError('stop_after_shared_root')

            with mock.patch.dict(os.environ, {config.DEFAULTS_ENV: str(override)}):
                with mock.patch.object(CG, '_prepare_extraction_and_dumps', side_effect=stop_prepare):
                    with self.assertRaisesRegex(RuntimeError, 'stop_after_shared_root'):
                        CG.init_config(str(source), str(out), report=str(report), work_dir=str(td / 'work'))
            self.assertEqual(seen['shared'], shaders.resolve())
            self.assertFalse(out.exists())
            self.assertFalse(report.exists())

    def test_resolve_config_path_finds_bare_command_on_path(self):
        with tempfile.TemporaryDirectory(prefix='p34_path_') as td:
            td = Path(td)
            bindir = td / 'bin'
            bindir.mkdir()
            if os.name == 'nt':
                cmd = bindir / 'fake-assetstudio.cmd'
                cmd.write_text('@echo off\r\nexit /b 0\r\n', encoding='utf-8')
                name = 'fake-assetstudio'
            else:
                cmd = bindir / 'fake-assetstudio'
                cmd.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
                cmd.chmod(0o755)
                name = 'fake-assetstudio'
            old_path = os.environ.get('PATH', '')
            os.environ['PATH'] = str(bindir) + os.pathsep + old_path
            try:
                resolved = util.resolve_config_path(name, legacy_root=td / 'repo')
            finally:
                if old_path:
                    os.environ['PATH'] = old_path
                else:
                    os.environ.pop('PATH', None)
            self.assertEqual(resolved, cmd.resolve())


if __name__ == '__main__':
    unittest.main()
