import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
PIPELINE = PIPELINE_DIR
FIXTURES = PIPELINE / 'tests/fixtures'
sys.path.insert(0, str(PIPELINE / 'src'))

from character_pipeline import cli
from character_pipeline.configuration import config
from character_pipeline.ops import doctor
from character_pipeline.core import util
from character_pipeline.core.errors import ConfigValidationError
from character_pipeline.core.util import resource_text, templates_root


class WindowsDefaultsTests(unittest.TestCase):
    def test_platform_defaults_are_windows_specific_and_linux_unchanged(self):
        base = json.loads(resource_text('defaults.json'))
        windows = copy.deepcopy(base)
        config._apply_platform_defaults(
            windows, windows=True, env={'ProgramFiles': 'C:/Program Files'},
            root=Path('/tmp/repo'))
        self.assertEqual(windows['tools']['python'], 'python')
        self.assertEqual(windows['tools']['dotnet_root'], str(Path('C:/Program Files') / 'dotnet'))
        self.assertTrue(windows['tools']['assetstudio_executable'].endswith('AssetStudioModCLI.exe'))
        self.assertEqual(windows['tools']['fbx_zlib_preload'], '')
        self.assertEqual(windows['tools']['unity_executable'],
                         str(Path('C:/Program Files') / 'Unity/Hub/Editor/2022.3.22f1/Editor/Unity.exe'))
        self.assertTrue(windows['tools']['unity_executable'].endswith('Unity.exe'))
        self.assertTrue(windows['blender']['primary_executable'].endswith('blender.exe'))
        self.assertEqual(windows['blender']['primary_executable'],
                         windows['blender']['secondary_executable'])
        # Linux base defaults are not mutated by the Windows overlay.
        linux = copy.deepcopy(base)
        config._apply_platform_defaults(linux, windows=False, env={}, root=Path('/tmp/repo'))
        self.assertEqual(linux, base)

    def test_platform_defaults_discovers_tool_blender_under_tools(self):
        with tempfile.TemporaryDirectory(prefix='p11_blender_') as td:
            root = Path(td)
            blender = root / 'tools' / 'blender-custom-windows-x64' / 'blender.exe'
            blender.parent.mkdir(parents=True)
            blender.write_bytes(b'blender')
            data = json.loads(resource_text('defaults.json'))
            config._apply_platform_defaults(data, windows=True, env={}, root=root)
            self.assertEqual(data['blender']['primary_executable'],
                             'tools/blender-custom-windows-x64/blender.exe')

    def test_windows_defaults_loaded_with_platform_override_and_appdata(self):
        with tempfile.TemporaryDirectory(prefix='p11_appdata_') as td:
            appdata = Path(td) / 'AppData/Roaming'
            user_defaults = appdata / 'character_pipeline' / 'defaults.json'
            user_defaults.parent.mkdir(parents=True)
            custom_unity = appdata / 'Unity/Editor/Unity.exe'
            user_defaults.write_text(json.dumps({
                'unity': {'target_version': '2099.2.2'},
                'tools': {'unity_executable': str(custom_unity)},
            }), encoding='utf-8-sig')
            env = {'APPDATA': str(appdata)}
            with mock.patch.object(config, 'IS_WINDOWS', True), \
                 mock.patch.dict(os.environ, env, clear=True):
                defaults = config.load_defaults()
            self.assertEqual(defaults['unity']['target_version'], '2099.2.2')
            self.assertEqual(defaults['tools']['unity_executable'], str(custom_unity.resolve()))
            self.assertEqual(defaults['tools']['python'], 'python')
            self.assertEqual(defaults['tools']['fbx_zlib_preload'], '')
            self.assertTrue(defaults['tools']['assetstudio_executable'].lower().endswith(
                'assetstudiomodcli.exe'))

    def test_defaults_bom_is_accepted_and_invalid_json_is_clear(self):
        with tempfile.TemporaryDirectory(prefix='p11_bom_') as td:
            td = Path(td)
            override_dir = td / 'cfg'
            (override_dir / 'bin').mkdir(parents=True)
            override = override_dir / 'defaults.json'
            text = json.dumps({
                'tools': {'assetstudio_executable': 'bin/AssetStudioModCLI.exe',
                          'unity_executable': 'unity/Editor/Unity.exe'},
                'blender': {'primary_executable': 'blender/blender.exe'},
                'source': {'shared_shader_root': '../shaders'},
            })
            override.write_bytes(b'\xef\xbb\xbf' + text.encode('utf-8'))
            defaults = config.load_defaults(override)
            self.assertEqual(defaults['tools']['assetstudio_executable'],
                             str((override_dir / 'bin/AssetStudioModCLI.exe').resolve()))
            self.assertEqual(defaults['tools']['unity_executable'],
                             str((override_dir / 'unity/Editor/Unity.exe').resolve()))
            self.assertEqual(defaults['blender']['primary_executable'],
                             str((override_dir / 'blender/blender.exe').resolve()))
            self.assertEqual(defaults['source']['shared_shader_root'],
                             str((override_dir / '../shaders').resolve()))
            bad = td / 'bad.json'
            bad.write_bytes(b'\xef\xbb\xbf{not valid')
            with self.assertRaisesRegex(ConfigValidationError, 'not valid JSON'):
                config.load_defaults(bad)
            unknown = td / 'unknown.json'
            unknown.write_text(json.dumps({'unknown_section': {}}), encoding='utf-8-sig')
            with self.assertRaisesRegex(ConfigValidationError, 'valid keys') as ctx:
                config.load_defaults(unknown)
            self.assertIn('tools', str(ctx.exception))

    def test_default_shader_root_self_references_packaged_templates_when_repo_shaders_missing(self):
        with tempfile.TemporaryDirectory(prefix='p1_shader_selfref_') as td:
            resolved = util.resolve_config_path('shaders', legacy_root=Path(td))
            self.assertEqual(resolved.resolve(), (templates_root() / 'shaders').resolve())
            self.assertTrue((resolved / 'shader_registry.json').is_file())
            # An explicit existing repo shaders directory still wins.
            (Path(td) / 'shaders').mkdir()
            resolved_existing = util.resolve_config_path('shaders', legacy_root=Path(td))
            self.assertEqual(resolved_existing, (Path(td) / 'shaders').resolve())

    def test_doctor_accepts_packaged_template_shader_root_without_local_bundles(self):
        with tempfile.TemporaryDirectory(prefix='p1_doc_selfref_') as td:
            td = Path(td)
            defaults = {
                'source': {'shared_shader_root': 'shaders'},
                'tools': {'assetstudio_executable': 'as', 'dotnet_root': 'dotnet', 'fbx_zlib_preload': ''},
                'blender': {'primary_executable': 'blender'},
            }
            good = {'ok': True, 'detail': 'ok', 'skipped': False}
            with mock.patch.object(doctor, 'load_defaults', return_value=defaults), \
                 mock.patch.object(doctor, 'defaults_override_path', return_value=None), \
                 mock.patch.object(doctor, 'ROOT', td), \
                 mock.patch.object(doctor, 'templates_root', return_value=templates_root()), \
                 mock.patch.object(doctor, '_check_templates', return_value=dict(good)), \
                 mock.patch.object(doctor, '_check_tool', return_value=dict(good)), \
                 mock.patch.object(doctor, '_check_dotnet', return_value={'ok': True, 'detail': 'ok', 'root': str(td)}):
                report = doctor.run_doctor()
            shared = next(c for c in report['checks'] if c['name'] == 'shared_shader_root')
            self.assertTrue(shared['ok'])
            self.assertIn('packaged shader templates', shared['detail'])
            self.assertTrue(report['ok'])

    def test_windows_extended_path_helpers_build_long_path_prefixes(self):
        self.assertEqual(util._windows_extended_path_str(r'C:\very\long\path'),
                         '\\\\?\\C:\\very\\long\\path')
        self.assertEqual(util._windows_extended_path_str(r'\\server\share\dir'),
                         '\\\\?\\UNC\\server\\share\\dir')
        already = r'\\?\C:\already\prefixed'
        self.assertEqual(util._windows_extended_path_str(already), already)
        with mock.patch.object(util, 'IS_WINDOWS', True), \
             mock.patch.object(util.os.path, 'isabs', return_value=True):
            self.assertEqual(util.extended_path(r'C:\foo\bar'), '\\\\?\\C:\\foo\\bar')
        with mock.patch.object(util, 'IS_WINDOWS', False):
            self.assertEqual(util.extended_path(Path('/tmp/foo')), os.fspath(Path('/tmp/foo')))

    def test_cleanup_tempdir_never_raises_on_cleanup_failure(self):
        obj = SimpleNamespace(name='/nonexistent/tempdir')
        obj.cleanup = mock.Mock(side_effect=OSError('cleanup failed'))
        util.cleanup_tempdir(obj)
        obj.cleanup.assert_called_once()
        util.cleanup_tempdir(None)

    def test_resolve_config_path_selects_exe_suffix_on_windows(self):
        with tempfile.TemporaryDirectory(prefix='p11_exe_') as td:
            td = Path(td)
            bin_dir = td / 'bin'
            bin_dir.mkdir()
            exe = bin_dir / 'AssetStudioModCLI.exe'
            exe.write_bytes(b'fake')
            with mock.patch.object(util, 'IS_WINDOWS', True):
                rel = util.resolve_config_path('bin/AssetStudioModCLI', base_dir=td, legacy_root=td)
                absolute = util.resolve_config_path(str(bin_dir / 'AssetStudioModCLI'), legacy_root=td)
            self.assertEqual(rel, exe.resolve())
            self.assertEqual(absolute, exe.resolve())

    def test_assetstudio_env_omits_ld_preload_on_windows_and_blank_preload(self):
        cfg = {'tools': {'dotnet_root': '/dotnet', 'fbx_zlib_preload': '/lib/libz.so.1'}, '_path': None}
        with mock.patch.object(util, 'IS_WINDOWS', True):
            env = util.assetstudio_env(cfg)
        self.assertIn('DOTNET_ROOT', env)
        self.assertNotIn('LD_PRELOAD', env)
        with mock.patch.object(util, 'IS_WINDOWS', False):
            env_posix = util.assetstudio_env(cfg)
            self.assertEqual(env_posix['LD_PRELOAD'], str((Path('/lib/libz.so.1')).resolve()))
            blank = util.assetstudio_env({'tools': {'dotnet_root': '/dotnet', 'fbx_zlib_preload': ''}})
            self.assertNotIn('LD_PRELOAD', blank)

    def test_preflight_reports_resolved_missing_tools_with_actionable_hint(self):
        with tempfile.TemporaryDirectory(prefix='p11_pre_') as td:
            td = Path(td)
            cfg = {
                '_path': None,
                'tools': {
                    'assetstudio_executable': str(td / 'missing-as'),
                    'dotnet_root': str(td / 'missing-dotnet'),
                    'fbx_zlib_preload': '',
                },
                'blender': {'primary_executable': str(td / 'missing-blender')},
            }
            with self.assertRaises(ConfigValidationError) as ctx:
                config.preflight_tool_paths(cfg, require_blender=True)
            msg = str(ctx.exception)
            self.assertIn('assetstudio_executable not found', msg)
            self.assertIn(str(td / 'missing-as'), msg)
            self.assertIn('dotnet_root is missing the dotnet executable', msg)
            self.assertIn('Microsoft.NETCore.App 10.x', msg)
            self.assertIn('blender.primary_executable not found', msg)
            self.assertIn('--defaults', msg)
            # Supply valid files and verify preflight succeeds.
            as_exe = td / 'as'
            as_exe.write_bytes(b'as')
            dotnet_root = td / 'dotnet'
            dotnet_root.mkdir()
            (dotnet_root / ('dotnet.exe' if config.IS_WINDOWS else 'dotnet')).write_bytes(b'dotnet')
            blender = td / 'blender'
            blender.write_bytes(b'blender')
            good = {
                '_path': None,
                'tools': {'assetstudio_executable': str(as_exe),
                          'dotnet_root': str(dotnet_root),
                          'fbx_zlib_preload': ''},
                'blender': {'primary_executable': str(blender)},
            }
            resolved = config.preflight_tool_paths(good, require_blender=True)
            self.assertEqual(resolved['assetstudio_executable'], str(as_exe.resolve()))
            self.assertEqual(resolved['blender_primary_executable'], str(blender.resolve()))


class DoctorTests(unittest.TestCase):
    def _fake_defaults(self):
        return {
            'source': {'shared_shader_root': 'shaders'},
            'tools': {'assetstudio_executable': 'as', 'dotnet_root': 'dotnet', 'fbx_zlib_preload': ''},
            'blender': {'primary_executable': 'blender'},
        }

    def test_doctor_report_structure_status_and_format(self):
        with tempfile.TemporaryDirectory(prefix='p12_doc_') as td:
            td = Path(td)
            good = {'ok': True, 'detail': 'ok', 'skipped': False}
            with mock.patch.object(doctor, 'load_defaults', return_value=self._fake_defaults()), \
                 mock.patch.object(doctor, 'defaults_override_path', return_value=None), \
                 mock.patch.object(doctor, '_check_templates', return_value=dict(good)), \
                 mock.patch.object(doctor, '_check_source_root', return_value=dict(good)), \
                 mock.patch.object(doctor, '_check_tool', return_value=dict(good)), \
                 mock.patch.object(doctor, '_check_dotnet', return_value=dict(good)):
                report = doctor.run_doctor(source=td)
            self.assertTrue(report['ok'])
            self.assertEqual(report['status'], 'PASSED')
            names = [c['name'] for c in report['checks']]
            for expected in ('python', 'platform', 'defaults', 'templates', 'shared_shader_root',
                             'source_root', 'assetstudio', 'dotnet', 'blender', 'unity_executable'):
                self.assertIn(expected, names)
            text = doctor.format_doctor_report(report)
            self.assertIn('[OK] python:', text)
            self.assertIn('Status: PASSED', text)

    def test_doctor_failed_checks_include_hints_and_mark_partial_source_as_warning(self):
        with tempfile.TemporaryDirectory(prefix='p12_hints_') as td:
            td = Path(td)
            defaults = self._fake_defaults()
            defaults['source']['shared_shader_root'] = str(td / 'missing_shaders')
            with mock.patch.object(doctor, 'load_defaults', return_value=defaults), \
                 mock.patch.object(doctor, 'defaults_override_path', return_value=None), \
                 mock.patch.object(doctor, '_check_templates', return_value={'ok': True, 'detail': 'ok'}), \
                 mock.patch.object(doctor, '_check_tool', return_value={'ok': False, 'detail': 'missing: blender',
                                                                        'hint': 'install blender'}), \
                 mock.patch.object(doctor, '_check_dotnet', return_value={'ok': True, 'detail': 'ok', 'root': str(td)}):
                report = doctor.run_doctor()
            self.assertFalse(report['ok'])
            shared = next(c for c in report['checks'] if c['name'] == 'shared_shader_root')
            self.assertIn('hint', shared)
            self.assertIn('source.shared_shader_root', shared['hint'])
            source = next(c for c in report['checks'] if c['name'] == 'source_root')
            self.assertTrue(source['skipped'])
            self.assertTrue(source['warning'])
            text = doctor.format_doctor_report(report)
            self.assertIn('hint:', text)
            self.assertIn('[WARN] source_root:', text)
            self.assertIn('Defaults precedence:', text)
            self.assertIn('--defaults PATH', text)

    def test_doctor_unity_executable_check_reports_configured_path_and_hint(self):
        with tempfile.TemporaryDirectory(prefix='p12_unity_') as td:
            td = Path(td)
            cfg = {'_path': None, 'unity': {'target_version': '2022.3.22f1'},
                   'tools': {'unity_executable': str(td / 'missing/Unity')}}
            missing = doctor._check_unity(cfg)
            self.assertFalse(missing['ok'])
            self.assertEqual(missing['configured'], str(td / 'missing/Unity'))
            self.assertTrue(missing['resolved'].endswith('Unity'))
            self.assertIn('tools.unity_executable', missing['hint'])
            self.assertEqual(missing['target_version'], '2022.3.22f1')
            exe = td / ('Unity.exe' if os.name == 'nt' else 'Unity')
            exe.write_bytes(b'unity')
            cfg['tools']['unity_executable'] = str(exe)
            present = doctor._check_unity(cfg)
            self.assertTrue(present['ok'])
            self.assertEqual(present['resolved'], str(exe.resolve()))
            self.assertNotIn('hint', present)
            cfg['tools']['unity_executable'] = ''
            blank = doctor._check_unity(cfg)
            self.assertFalse(blank['ok'])
            self.assertEqual(blank['detail'], 'not configured')
            self.assertIn('tools.unity_executable', blank['hint'])

    def test_doctor_assetstudio_check_requires_runnable_executable(self):
        with tempfile.TemporaryDirectory(prefix='p12_as_') as td:
            td = Path(td)
            exe = td / ('AssetStudioModCLI.exe' if os.name == 'nt' else 'AssetStudioModCLI')
            if os.name == 'nt':
                exe.write_text('@echo off\r\nexit /b 1\r\n', encoding='utf-8')
            else:
                exe.write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')
                exe.chmod(0o755)
            cfg = {'_path': None, 'tools': {'assetstudio_executable': str(exe)}}
            result = doctor._check_tool(str(exe), cfg, run_help=True, hint='install as')
            self.assertFalse(result['ok'])
            self.assertIn('failed --help', result['detail'])
            self.assertEqual(result['hint'], 'install as')

    def test_doctor_cli_json_output_and_failure_exit_code(self):
        report = {'schema_version': 1, 'ok': True, 'status': 'PASSED',
                  'checks': [{'name': 'python', 'ok': True, 'detail': 'ok'}]}
        out = io.StringIO()
        with mock.patch('character_pipeline.ops.doctor.run_doctor', return_value=report):
            with contextlib.redirect_stdout(out):
                rc = cli.main(['doctor', '--json'])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())['status'], 'PASSED')
        report['ok'] = False
        report['status'] = 'FAILED'
        out = io.StringIO()
        with mock.patch('character_pipeline.ops.doctor.run_doctor', return_value=report):
            with contextlib.redirect_stdout(out):
                rc = cli.main(['doctor'])
        self.assertEqual(rc, 1)
        self.assertIn('Status: FAILED', out.getvalue())

    def test_doctor_missing_config_reports_clean_failure(self):
        with tempfile.TemporaryDirectory(prefix='p12_doc_cfg_') as td:
            td = Path(td)
            with mock.patch.object(doctor, 'load_defaults', return_value=self._fake_defaults()), \
                 mock.patch.object(doctor, 'defaults_override_path', return_value=None), \
                 mock.patch.object(doctor, '_check_templates', return_value={'ok': True, 'detail': 'ok'}), \
                 mock.patch.object(doctor, '_check_source_root', return_value={'ok': True, 'detail': 'ok'}), \
                 mock.patch.object(doctor, '_check_tool', return_value={'ok': True, 'detail': 'ok'}), \
                 mock.patch.object(doctor, '_check_dotnet', return_value={'ok': True, 'detail': 'ok'}):
                report = doctor.run_doctor(config_path=td / 'missing.json')
            self.assertFalse(report['ok'])
            self.assertEqual(report['status'], 'FAILED')
            self.assertFalse(report['config']['ok'])
            self.assertIn('config not found', report['config']['detail'])


class WindowsSetupScriptTests(unittest.TestCase):
    def test_setup_script_is_layout_aware_and_documents_bypass_and_blender_options(self):
        script = (PIPELINE / 'scripts/setup_windows.ps1').read_text(encoding='utf-8')
        self.assertIn('ExecutionPolicy Bypass', script)
        self.assertIn('$RepoLayout', script)
        self.assertIn('if ($RepoLayout)', script)
        self.assertIn('-BlenderZip', script)
        self.assertIn('-BlenderExe', script)
        self.assertIn('-BlenderUrl', script)
        self.assertIn('$BlenderUrl', script)
        self.assertIn('-UnityExe', script)
        self.assertIn('-UnityVersion', script)
        self.assertIn('function Find-UnityEditor', script)
        self.assertIn('Unity\\Hub\\Editor', script)
        self.assertIn('Unity\\Editor\\Unity.exe', script)
        self.assertIn('unity_executable', script)
        self.assertIn('$UnityPath', script)
        self.assertIn('7545c1e6e505297e8ba63d2cd6939daeba6c90c91946a8f6b7ef741e334b8005', script)
        self.assertIn('06189FCEE753F9DF73FF5928AA93B0CA35D764CB18DDEACE0FF21660A3E86C0A', script)
        self.assertIn('$ProgressPreference = \'SilentlyContinue\'', script)
        self.assertIn('function Download-File', script)
        self.assertIn('curl.exe', script)
        self.assertIn('Downloaded file is missing or empty', script)
        self.assertIn('function Expand-ZipArchive', script)
        self.assertIn('tar.exe -xf', script)
        self.assertNotIn('Expand-Archive', script)
        self.assertIn('-SkipBlenderChecksum', script)
        self.assertIn('Expand-AssetStudioArchive', script)
        self.assertIn('Expand-BlenderArchive', script)
        self.assertIn('Flattening nested Blender archive directory', script)
        self.assertIn('Repairing incomplete AssetStudioModCli directory', script)
        self.assertIn("if ($LASTEXITCODE -ne 0) { throw", script)
        self.assertIn('Still missing:', script)
        # $ShaderDir must be assigned before the defaults block references it.
        self.assertEqual(script.count('$ShaderDir = Join-Path'), 1)
        self.assertLess(script.index('$ShaderDir = Join-Path'), script.index("$Defaults['source']"))
        self.assertIn('re-running setup_windows.ps1 without -Force keeps existing', script)
        self.assertTrue((PIPELINE / 'examples/windows/defaults.windows.json').is_file())
        self.assertTrue((PIPELINE / 'examples/windows/defaults.standalone.windows.json').is_file())
        standalone = json.loads((PIPELINE / 'examples/windows/defaults.standalone.windows.json').read_text())
        self.assertEqual(standalone['tools']['assetstudio_executable'],
                         '../../tools/AssetStudioModCli/AssetStudioModCLI.exe')
        self.assertTrue(standalone['tools']['unity_executable'].endswith(
            'Unity/Hub/Editor/2022.3.22f1/Editor/Unity.exe'))
        repo_example = json.loads((PIPELINE / 'examples/windows/defaults.windows.json').read_text())
        self.assertTrue(repo_example['tools']['unity_executable'].endswith(
            'Unity/Hub/Editor/2022.3.22f1/Editor/Unity.exe'))
        # shared_shader_root is intentionally omitted so the packaged default 'shaders'
        # self-references <repo>/shaders when present or packaged templates/shaders.
        self.assertNotIn('source', standalone)
        self.assertNotIn('source', json.loads((PIPELINE / 'examples/windows/defaults.windows.json').read_text()))


class WindowsSubprocessHelperTests(unittest.TestCase):
    def test_replace_retryable_detects_windows_sharing_and_permission_errors(self):
        self.assertTrue(util._is_replace_retryable(PermissionError(13, 'Access is denied')))
        exc = OSError(13, 'Access is denied')
        exc.winerror = 32
        self.assertTrue(util._is_replace_retryable(exc))
        exc5 = OSError(13, 'Access is denied')
        exc5.winerror = 5
        self.assertTrue(util._is_replace_retryable(exc5))
        self.assertFalse(util._is_replace_retryable(OSError(2, 'No such file')))

    def test_kill_process_group_uses_taskkill_on_windows(self):
        proc = SimpleNamespace(pid=4242, kill=mock.Mock(), wait=mock.Mock())
        with mock.patch.object(util.os, 'name', 'nt'), \
             mock.patch.object(util.subprocess, 'run') as run:
            util._kill_process_group(proc)
        run.assert_called_once()
        argv = run.call_args.args[0]
        self.assertEqual(argv[:4], ['taskkill', '/PID', '4242', '/T'])
        self.assertEqual(argv[4], '/F')
        proc.kill.assert_called_once()
        proc.wait.assert_called_once()


if __name__ == '__main__':
    unittest.main()
