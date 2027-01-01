import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures, expected_default_assetstudio)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))

from character_pipeline import cli
from character_pipeline.configuration import config
from character_pipeline.source import source_geom as G
from character_pipeline.shared import shared_project as SP
from character_pipeline.configuration.config_generator import InitConfigError
from character_pipeline.configuration.config_generator import verify_draft_independent
from character_pipeline.runner import StageContext, WORK_PROFILE_CANDIDATE_ASSETS
from character_pipeline.stages import analysis as analysis_stage
from character_pipeline.core.util import resource_text, resource_path, templates_root, write_json


def _minimal_raw_config():
    raw = json.loads((FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json').read_text())
    raw.pop('tools', None)
    raw.pop('unity', None)
    raw['blender'].pop('primary_executable', None)
    raw['blender'].pop('secondary_executable', None)
    return raw


class PackagedResourcesTests(unittest.TestCase):
    def test_defaults_and_runtime_templates_are_loaded_from_package_resources(self):
        self.assertTrue(resource_text('defaults.json').strip().startswith('{'))
        defaults_path = resource_path('defaults.json')
        templates = templates_root()
        resources = resource_path()
        self.assertTrue(defaults_path.is_file())
        self.assertTrue(defaults_path.is_relative_to(resources))
        self.assertTrue(templates.is_dir())
        self.assertTrue(templates.is_relative_to(resources))
        for rel in ('blender/build_prototype.py', 'blender/blender_import_combine.py',
                    'blender/validate_integrated_fbx.py', 'cs/controller.cs.tmpl',
                    'cs/CharacterEditorValidator.cs.tmpl', 'shaders/shader_registry.json',
                    'shared/runtime/CharacterPrototypeController.cs',
                    'unity/PrototypeScene.unity.tmpl',
                    'unity_project/ProjectSettings/ProjectVersion.txt'):
            self.assertTrue((templates / rel).is_file(), rel)
        defaults = config.load_defaults()
        self.assertTrue(Path(defaults['tools']['shader_template_dir']).is_relative_to(templates))
        self.assertTrue(Path(defaults['tools']['cs_template_dir']).is_relative_to(templates))
        self.assertTrue(Path(defaults['tools']['unity_project_template']).is_relative_to(templates))
        self.assertEqual(defaults['tools']['assetstudio_executable'],
                         expected_default_assetstudio())


class DefaultsOverrideTests(unittest.TestCase):
    def _env(self, **updates):
        env = {k: v for k, v in os.environ.items()
               if k not in (config.DEFAULTS_ENV, 'XDG_CONFIG_HOME', 'APPDATA')}
        env.update(updates)
        return env

    def test_explicit_partial_override_merges_and_resolves_relative_executables(self):
        with tempfile.TemporaryDirectory(prefix='p29_over_') as td:
            td = Path(td)
            override = td / 'defaults.json'
            override.write_text(json.dumps({
                'tools': {'assetstudio_executable': 'bin/AssetStudioModCLI'},
                'blender': {'primary_executable': 'bin/blender'},
            }))
            base_defaults = config.load_defaults()
            defaults = config.load_defaults(override)
            self.assertEqual(defaults['tools']['assetstudio_executable'], str((td / 'bin/AssetStudioModCLI').resolve()))
            self.assertEqual(defaults['blender']['primary_executable'], str((td / 'bin/blender').resolve()))
            # Unspecified values remain packaged defaults.
            self.assertEqual(defaults['unity']['target_version'], '2022.3.22f1')
            self.assertEqual(defaults['blender']['secondary_executable'],
                             base_defaults['blender']['secondary_executable'])
            self.assertTrue(Path(defaults['tools']['shader_template_dir']).is_dir())

    @requires_fixtures
    def test_env_xdg_cli_precedence_and_invalid_override_errors(self):
        with tempfile.TemporaryDirectory(prefix='p29_prec_') as td:
            td = Path(td)
            env_override = td / 'env_defaults.json'
            env_override.write_text(json.dumps({'tools': {'assetstudio_executable': str(td / 'env-as')}}))
            xdg = td / 'xdg'
            (xdg / 'character_pipeline').mkdir(parents=True)
            xdg_override = xdg / 'character_pipeline/defaults.json'
            xdg_override.write_text(json.dumps({'unity': {'target_version': '2099.1.1'}}))
            cli_override = td / 'cli_defaults.json'
            cli_override.write_text(json.dumps({'tools': {'assetstudio_executable': str(td / 'cli-as')}}))

            with mock.patch.dict(os.environ, self._env(XDG_CONFIG_HOME=str(xdg)), clear=True):
                defaults = config.load_defaults()
                self.assertEqual(defaults['unity']['target_version'], '2099.1.1')
            with mock.patch.dict(os.environ, self._env(XDG_CONFIG_HOME=str(xdg),
                                                       **{config.DEFAULTS_ENV: str(env_override)}), clear=True):
                defaults = config.load_defaults()
                self.assertEqual(defaults['tools']['assetstudio_executable'], str((td / 'env-as').resolve()))
                # Env override file replaces the XDG file (explicit > env > XDG).
                self.assertEqual(defaults['unity']['target_version'], '2022.3.22f1')
                # Explicit path wins over env.
                explicit = config.load_defaults(cli_override)
                self.assertEqual(explicit['tools']['assetstudio_executable'], str((td / 'cli-as').resolve()))
            with mock.patch.dict(os.environ, self._env(**{config.DEFAULTS_ENV: str(env_override)}), clear=True):
                cfg_path = td / 'cfg.json'
                cfg_path.write_text(json.dumps(_minimal_raw_config()))
                loaded = config.load_config(cfg_path)
                self.assertEqual(loaded['tools']['assetstudio_executable'], str((td / 'env-as').resolve()))
                # Per-config values override defaults overrides.
                raw = _minimal_raw_config()
                raw['blender']['primary_executable'] = str(td / 'cfg-blender')
                raw['blender']['secondary_executable'] = str(td / 'cfg-blender-2')
                cfg2 = td / 'cfg2.json'
                cfg2.write_text(json.dumps(raw))
                loaded2 = config.load_config(cfg2)
                self.assertEqual(loaded2['blender']['primary_executable'], str(td / 'cfg-blender'))

            # CLI --defaults applies override file for the command only.
            raw_cfg = td / 'cfg_minimal.json'
            raw_cfg.write_text(json.dumps(_minimal_raw_config()))
            inherited_before = os.environ.get(config.DEFAULTS_ENV)
            out = io.StringIO()
            with mock.patch.dict(os.environ, self._env(XDG_CONFIG_HOME=str(td / 'empty_xdg')), clear=True):
                with contextlib.redirect_stdout(out):
                    rc = cli.main(['--defaults', str(cli_override), 'plan', '--config', str(raw_cfg)])
            self.assertEqual(rc, 0)
            self.assertIsNone(os.environ.get(config.DEFAULTS_ENV))
            if inherited_before is not None:
                os.environ[config.DEFAULTS_ENV] = inherited_before
            plan = json.loads(out.getvalue())
            self.assertEqual(plan['plans'][0]['tools']['assetstudio'], str((td / 'cli-as').resolve()))

            bad = td / 'bad.json'
            bad.write_text('{not valid')
            with self.assertRaisesRegex(config.ConfigValidationError, 'not valid JSON'):
                config.load_defaults(bad)
            unknown = td / 'unknown.json'
            unknown.write_text(json.dumps({'unknown_section': {}}))
            with self.assertRaisesRegex(config.ConfigValidationError, 'unknown top-level keys'):
                config.load_defaults(unknown)
            missing = td / 'missing.json'
            with self.assertRaisesRegex(config.ConfigValidationError, 'not found'):
                config.load_defaults(missing)


class WheelPackagingTests(unittest.TestCase):
    @requires_fixtures
    def test_wheel_contains_resources_and_installed_cli_loads_defaults_and_overrides(self):
        with tempfile.TemporaryDirectory(prefix='p29_wheel_') as td:
            td = Path(td)
            project = td / 'project'
            project.mkdir()
            shutil.copy2(PIPELINE_DIR / 'pyproject.toml', project / 'pyproject.toml')
            shutil.copytree(
                PIPELINE_DIR / 'src', project / 'src',
                ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo'))
            dist = td / 'dist'
            env = dict(os.environ, PIP_NO_INDEX='1', PYTHONDONTWRITEBYTECODE='1')
            env.pop(config.DEFAULTS_ENV, None)
            build = subprocess.run(
                [sys.executable, '-m', 'pip', 'wheel', str(project), '--no-deps',
                 '--no-build-isolation', '-w', str(dist)],
                capture_output=True, text=True, env=env, timeout=180)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            wheels = sorted(dist.glob('character_pipeline-*.whl'))
            self.assertEqual(len(wheels), 1, wheels)
            wheel = wheels[0]
            with zipfile.ZipFile(wheel) as zf:
                names = set(zf.namelist())
                for rel in ('character_pipeline/resources/defaults.json',
                            'character_pipeline/resources/templates/blender/build_prototype.py',
                            'character_pipeline/resources/templates/blender/integration/common.py',
                            'character_pipeline/resources/templates/cs/controller.cs.tmpl',
                            'character_pipeline/resources/templates/shaders/shader_registry.json',
                            'character_pipeline/resources/templates/shared/runtime/CharacterPrototypeController.cs',
                            'character_pipeline/resources/templates/shared/avatar_setup/AvatarSetupAutomation.cs',
                            'character_pipeline/resources/templates/shared/editor/CharacterAvatarSetupBridge.cs',
                            'character_pipeline/resources/templates/unity/PrototypeScene.unity.tmpl',
                            'character_pipeline/resources/templates/unity_project/.gitignore',
                            'character_pipeline/resources/templates/unity_project/ProjectSettings/ProjectVersion.txt',
                            'character_pipeline/_vendor/__init__.py',
                            'character_pipeline/_vendor/unity_bundle_inspector/__init__.py',
                            'character_pipeline/_vendor/unity_bundle_inspector/__main__.py',
                            'character_pipeline/_vendor/unity_bundle_inspector/cli.py',
                            'character_pipeline/_vendor/unity_bundle_inspector/core.py',
                            'character_pipeline/_vendor/unity_bundle_inspector/lz4.py',
                            'character_pipeline/core/inspector_runtime.py'):
                    self.assertIn(rel, names)
                ctrl = zf.read('character_pipeline/resources/templates/shared/runtime/CharacterPrototypeController.cs')
                self.assertIn(b'class __CONTROLLER__', ctrl)
                eps = [n for n in names if n.endswith('.dist-info/entry_points.txt')]
                self.assertEqual(len(eps), 1, names)
                self.assertIn('character_pipeline = character_pipeline.cli:main', zf.read(eps[0]).decode())
                self.assertFalse(any('__pycache__' in n or n.endswith('.pyc') for n in names))

            site = td / 'site'
            install = subprocess.run(
                [sys.executable, '-m', 'pip', 'install', '--no-deps', '--target', str(site), str(wheel)],
                capture_output=True, text=True, env=env, timeout=180)
            self.assertEqual(install.returncode, 0, install.stdout + install.stderr)
            run_dir = td / 'run'
            run_dir.mkdir()
            (td / 'empty_xdg').mkdir()
            installed_env = {k: v for k, v in os.environ.items()
                             if k not in ('PYTHONPATH', config.DEFAULTS_ENV)}
            installed_env.update({'PYTHONPATH': str(site), 'PYTHONDONTWRITEBYTECODE': '1',
                                  'XDG_CONFIG_HOME': str(td / 'empty_xdg')})
            probe = subprocess.run(
                [sys.executable, '-B', '-c', (
                    'import json; from pathlib import Path; '
                    'from character_pipeline.configuration import config; from character_pipeline.shared import shared_project; from character_pipeline.core import util; '
                    'd=config.load_defaults(); '
                    'files, manifest = shared_project.build_shared_payload(); '
                    'print(json.dumps({"root": str(util.ROOT), "repo_root": str(util.REPO_ROOT), '
                    '"defaults": str(config.DEFAULTS_PATH), "shader_dir": d["tools"]["shader_template_dir"], '
                    '"payload": len(files)}))')],
                cwd=run_dir, env=installed_env, capture_output=True, text=True, timeout=60)
            self.assertEqual(probe.returncode, 0, probe.stdout + probe.stderr)
            info = json.loads(probe.stdout.strip().splitlines()[-1])
            self.assertEqual(info['repo_root'], 'None')
            self.assertEqual(Path(info['root']), run_dir.resolve())
            self.assertTrue(Path(info['defaults']).is_relative_to(site.resolve()))
            self.assertTrue(Path(info['shader_dir']).is_relative_to(site.resolve()))
            self.assertGreater(info['payload'], 20)
            version = subprocess.run(
                [sys.executable, '-B', '-m', 'character_pipeline', '--version'],
                cwd=run_dir, env=installed_env, capture_output=True, text=True, timeout=60)
            self.assertEqual(version.returncode, 0, version.stdout + version.stderr)
            inspector_version = subprocess.run(
                [sys.executable, '-B', '-m', 'character_pipeline._vendor.unity_bundle_inspector', '--version'],
                cwd=run_dir, env=installed_env, capture_output=True, text=True, timeout=60)
            self.assertEqual(inspector_version.returncode, 0,
                             inspector_version.stdout + inspector_version.stderr)
            self.assertIn('unity_bundle_inspector 1.0.0', inspector_version.stdout)

            raw = _minimal_raw_config()
            raw['source']['source_root'] = str((ROOT / raw['source']['source_root']).resolve())
            raw['source']['shared_shader_root'] = str((ROOT / raw['source']['shared_shader_root']).resolve())
            cfg_path = run_dir / 'config.json'
            cfg_path.write_text(json.dumps(raw))
            override = run_dir / 'my_defaults.json'
            override.write_text(json.dumps({
                'tools': {'assetstudio_executable': 'mybin/assetstudio'},
                'blender': {'primary_executable': 'mybin/blender'},
            }))
            plan_env = dict(installed_env, **{config.DEFAULTS_ENV: str(override)})
            plan = subprocess.run(
                [sys.executable, '-B', '-m', 'character_pipeline', 'plan', '--config', str(cfg_path)],
                cwd=run_dir, env=plan_env, capture_output=True, text=True, timeout=60)
            self.assertEqual(plan.returncode, 0, plan.stdout + plan.stderr)
            payload = json.loads(plan.stdout)
            tools = payload['plans'][0]['tools']
            self.assertEqual(tools['assetstudio'], str((run_dir / 'mybin/assetstudio').resolve()))
            self.assertEqual(tools['blender_primary'], str((run_dir / 'mybin/blender').resolve()))


class CorruptManifestStrictnessTests(unittest.TestCase):
    def _project(self, td: Path):
        proj = td / 'project'
        (proj / 'Pipeline/costumes').mkdir(parents=True)
        (proj / 'Pipeline/migration').mkdir(parents=True)
        (proj / 'Pipeline/shared_project.json').write_text(json.dumps({
            'schema_version': 1, 'shared_payload': {}, 'project_files': {},
            'shared_payload_digest': '', 'shared_payload_version': 'm14-shared-v1'}))
        return proj

    def test_corrupt_and_invalid_costume_manifests_and_migrations_raise_integrity_errors(self):
        with tempfile.TemporaryDirectory(prefix='p29_corrupt_') as td:
            td = Path(td)
            proj = self._project(td)
            bad = proj / 'Pipeline/costumes/broken.json'
            bad.write_text('{not valid json')
            with self.assertRaises(SP.SharedProjectError) as ctx:
                SP._read_manifests(proj)
            self.assertEqual(ctx.exception.details['code'], 'CORRUPT_COSTUME_MANIFEST')
            self.assertEqual(ctx.exception.details['path'], 'Pipeline/costumes/broken.json')
            self.assertIn('Pipeline/costumes/broken.json', str(ctx.exception))
            with self.assertRaises(SP.SharedProjectError) as val_ctx:
                SP.shared_validate(proj)
            self.assertEqual(val_ctx.exception.details['code'], 'CORRUPT_COSTUME_MANIFEST')

            bad.write_text(json.dumps({'shared_id': 'other_id'}))
            with self.assertRaises(SP.SharedProjectError) as mismatch:
                SP._read_manifests(proj)
            self.assertEqual(mismatch.exception.details['code'], 'INVALID_COSTUME_MANIFEST')
            self.assertEqual(mismatch.exception.details['reason'], 'filename_mismatch')
            bad.write_text(json.dumps({}))
            with self.assertRaises(SP.SharedProjectError) as missing_id:
                SP._read_manifests(proj)
            self.assertEqual(missing_id.exception.details['code'], 'INVALID_COSTUME_MANIFEST')
            self.assertEqual(missing_id.exception.details['reason'], 'missing_id')
            bad.unlink()

            bad_mig = proj / 'Pipeline/migration/broken.json'
            bad_mig.write_text('[]')
            with self.assertRaises(SP.SharedProjectError) as mig:
                SP._read_migrations(proj)
            self.assertEqual(mig.exception.details['code'], 'INVALID_MIGRATION_MANIFEST')
            bad_mig.write_text('{not valid json')
            with self.assertRaises(SP.SharedProjectError) as mig2:
                SP._read_migrations(proj)
            self.assertEqual(mig2.exception.details['code'], 'CORRUPT_MIGRATION_MANIFEST')

            (proj / 'Pipeline/shared_project.json').write_text('{not valid json')
            with self.assertRaises(SP.SharedProjectError) as shared_ctx:
                SP.shared_validate(proj)
            self.assertEqual(shared_ctx.exception.details['code'], 'CORRUPT_SHARED_MANIFEST')
            self.assertIn('Pipeline/shared_project.json', str(shared_ctx.exception))

    def test_analysis_and_verifier_json_parse_errors_report_bundle_and_file_path(self):
        with tempfile.TemporaryDirectory(prefix='p29_parse_') as td:
            td = Path(td)
            cfg = {
                'tools': {'assetstudio_executable': 'AssetStudio', 'dotnet_root': '/usr/lib/dotnet'},
                'source': {},
            }
            ctx = StageContext(cfg, td / 'run', td / 'cache',
                               work_profile=WORK_PROFILE_CANDIDATE_ASSETS,
                               source_snapshot_seeded=True)
            write_json(ctx.stage_dir('01_discovery') / 'discovery.json', {
                'bundles': [{'group': 'character', 'bundle_file': 'bundle.unity3d'}],
            })
            dump_dir = ctx.stage_dir('02_analysis') / 'dumps/character/bundle'
            dump_dir.mkdir(parents=True)
            bad_json = dump_dir / 'bad@1.json'
            bad_json.write_text('{not valid json')
            with self.assertRaises(RuntimeError) as analysis_ctx:
                analysis_stage.run(ctx)
            message = str(analysis_ctx.exception)
            self.assertIn('bundle.unity3d', message)
            self.assertIn(str(bad_json), message)

            source = td / 'Character' / 'Costume'
            source.mkdir(parents=True)
            (source / 'bundle.unity3d').write_bytes(b'payload')
            dumps = td / 'dumps'
            (dumps / 'bundle').mkdir(parents=True)
            (dumps / 'bundle/bad@1.json').write_text('{not valid json')
            extracted = td / 'extracted'
            extracted.mkdir()
            shared = td / 'shared'
            shared.mkdir()
            draft = {
                'source': {'expected_bundles': ['bundle.unity3d'],
                           'expected_shared_shader_bundles': 0,
                           'expected_total_bundles': 1,
                           'ignored_bundles': {}, 'bundle_roles': {'bundle.unity3d': 'head_geometry'}},
                'costume': {'costume_id': 'costume'},
                'geometry': {'bundle_stems': {}},
            }
            with self.assertRaises(InitConfigError) as verify_ctx:
                verify_draft_independent(draft, source_abs=source, extracted_root=extracted,
                                         dumps_root=dumps, shared_shader_dir=shared)
            message = str(verify_ctx.exception)
            self.assertIn('bundle.unity3d', message)
            self.assertIn(str(dumps / 'bundle/bad@1.json'), message)

    def test_source_geom_ref_id_rejects_malformed_values(self):
        self.assertEqual(G.ref_id(None), 0)
        self.assertEqual(G.ref_id({'m_PathID': 0}), 0)
        self.assertEqual(G.ref_id({'m_PathID': 123}), 123)
        self.assertEqual(G.ref_id({'m_PathID': '456'}), 456)
        self.assertEqual(G.ref_id({}), 0)
        for bad in ({'m_PathID': 'not-an-int'}, {'m_PathID': 1.5}, {'m_PathID': True},
                    {'m_PathID': []}, []):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    G.ref_id(bad)


if __name__ == '__main__':
    unittest.main()
