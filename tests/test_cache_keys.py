import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.core import fingerprint as FP
from character_pipeline.shared import shared_project as SP
from character_pipeline import runner as runner_mod
from character_pipeline.configuration.config import load_config


class ToolHashCacheTests(unittest.TestCase):
    def test_metadata_keyed_binary_hash_cache_and_dotnet_version_cache(self):
        with tempfile.TemporaryDirectory(prefix='p16_cache_') as td:
            td = Path(td)
            binary = td / 'tool.bin'
            binary.write_bytes(b'v1')
            cache_path = td / 'ws/cache/tool_hash_cache.json'
            calls = []
            orig_sha = FP.sha256_file

            def counting_sha(path):
                calls.append(str(path))
                return orig_sha(path)

            cache = FP.ToolHashCache(path=cache_path)
            with mock.patch.object(FP, 'sha256_file', side_effect=counting_sha):
                h1 = cache.sha256_file(binary)
                h2 = cache.sha256_file(binary)
                self.assertEqual(h1, h2)
                self.assertEqual(len(calls), 1)
                cache.save()
                cache2 = FP.ToolHashCache(path=cache_path)
                self.assertEqual(cache2.sha256_file(binary), h1)
                self.assertEqual(len(calls), 1)
                binary.write_bytes(b'v2-longer-content')
                h3 = cache2.sha256_file(binary)
                self.assertNotEqual(h3, h1)
                self.assertEqual(len(calls), 2)

            fake_dotnet = td / 'dotnet'
            fake_dotnet.write_text('#!/bin/sh\necho 9.9.0\n', encoding='utf-8')
            fake_dotnet.chmod(0o755)
            dotnet_cache = FP.ToolHashCache(path=td / 'ws2/cache/tool_hash_cache.json')
            run_calls = []

            def fake_run(*args, **kwargs):
                run_calls.append(args)
                return SimpleNamespace(returncode=0, stdout='9.9.0\n', stderr='')

            with mock.patch.object(FP.subprocess, 'run', side_effect=fake_run):
                self.assertEqual(dotnet_cache.dotnet_version(fake_dotnet), '9.9.0')
                self.assertEqual(dotnet_cache.dotnet_version(fake_dotnet), '9.9.0')
                self.assertEqual(len(run_calls), 1)
                dotnet_cache.save()
                cache3 = FP.ToolHashCache(path=dotnet_cache.path)
                self.assertEqual(cache3.dotnet_version(fake_dotnet), '9.9.0')
                self.assertEqual(len(run_calls), 1)
                st = fake_dotnet.stat()
                os.utime(fake_dotnet, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
                self.assertEqual(cache3.dotnet_version(fake_dotnet), '9.9.0')
                self.assertEqual(len(run_calls), 2)


class FingerprintAndManifestTests(unittest.TestCase):
    def _minimal_tools(self, td: Path):
        as_dir = td / 'AssetStudio'
        as_dir.mkdir(parents=True)
        exe = as_dir / 'AssetStudioModCLI'
        exe.write_bytes(b'assetstudio-exe')
        dll = as_dir / 'AssetStudio.dll'
        dll.write_bytes(b'dll-v1')
        dotnet_root = td / 'dotnet'
        dotnet_root.mkdir(parents=True)
        dotnet_exe = dotnet_root / ('dotnet.exe' if os.name == 'nt' else 'dotnet')
        dotnet_exe.write_text('#!/bin/sh\necho 10.0.0\n', encoding='utf-8')
        if os.name != 'nt':
            dotnet_exe.chmod(0o755)
        blender = td / 'blender_primary'
        blender.write_bytes(b'blender-primary')
        blender_secondary = td / 'blender_secondary'
        blender_secondary.write_bytes(b'blender-secondary')
        shader_dir = td / 'shaders'
        shader_dir.mkdir()
        (shader_dir / 'Test.shader').write_text('Shader "Test" {}\n', encoding='utf-8')
        cs_dir = td / 'cs'
        cs_dir.mkdir()
        (cs_dir / 'Test.cs.tmpl').write_text('// v1\n', encoding='utf-8')
        cfg = {
            '_path': None,
            'tools': {
                'assetstudio_executable': str(exe),
                'dotnet_root': str(dotnet_root),
                'shader_template_dir': str(shader_dir),
                'cs_template_dir': str(cs_dir),
            },
            'blender': {
                'primary_executable': str(blender),
                'secondary_executable': str(blender_secondary),
            },
        }
        return cfg, exe, dll, dotnet_exe, blender, blender_secondary, shader_dir, cs_dir

    def test_tool_identities_cover_assetstudio_dll_dotnet_blender_and_omit_secondary(self):
        with tempfile.TemporaryDirectory(prefix='p16_tools_') as td:
            td = Path(td)
            cfg, exe, dll, dotnet_exe, blender, blender_secondary, shader_dir, cs_dir = self._minimal_tools(td)
            cache_path = td / 'cache/tool_hash_cache.json'

            def ids():
                return FP.tool_identities(cfg, cache=FP.ToolHashCache(path=cache_path))

            first = ids()
            self.assertEqual(set(first), {
                'assetstudio', 'dotnet', 'blender_primary', 'unity_bundle_inspector',
                'blender_geometry_templates', 'shader_templates', 'cs_templates',
            })
            self.assertNotIn('blender_secondary', first)

            blender_secondary.write_bytes(b'changed-secondary')
            self.assertEqual(ids(), first)

            dll.write_bytes(b'dll-v2-changed')
            after_dll = ids()
            self.assertNotEqual(after_dll['assetstudio'], first['assetstudio'])
            self.assertEqual(after_dll['blender_primary'], first['blender_primary'])

            blender.write_bytes(b'blender-primary-v2')
            self.assertNotEqual(ids()['blender_primary'], first['blender_primary'])

            dotnet_exe.write_text('#!/bin/sh\necho 11.0.0\n', encoding='utf-8')
            self.assertNotEqual(ids()['dotnet'], first['dotnet'])

            (shader_dir / 'Test.shader').write_text('Shader "Test" { /* v2 */ }\n', encoding='utf-8')
            self.assertNotEqual(ids()['shader_templates'], first['shader_templates'])
            (cs_dir / 'Test.cs.tmpl').write_text('// v2\n', encoding='utf-8')
            self.assertNotEqual(ids()['cs_templates'], first['cs_templates'])

    def test_source_manifest_hashes_imported_and_shared_but_not_ignored_content(self):
        with tempfile.TemporaryDirectory(prefix='p16_manifest_') as td:
            td = Path(td)
            source_root = td / 'src'
            shared_root = td / 'shared'
            source_root.mkdir()
            shared_root.mkdir()
            (source_root / 'imported.unity3d').write_bytes(b'imported-v1')
            (source_root / 'ignored.unity3d').write_bytes(b'ignored-v1')
            (shared_root / 'shader.unity3d').write_bytes(b'shader-v1')
            cfg = {
                'source': {
                    'source_root': 'src', 'shared_shader_root': 'shared',
                    'expected_bundles': ['imported.unity3d'],
                    'ignored_bundles': {'ignored.unity3d': 'ignored_particle_bundle'},
                }
            }
            manifest = FP.build_source_manifest(cfg, root=td)
            self.assertEqual(sorted(manifest.input_hashes()),
                             ['shared/shader.unity3d', 'src/imported.unity3d'])
            self.assertEqual(manifest.ignored_bundles_present, {'ignored.unity3d': True})
            base = manifest.digest()
            (source_root / 'ignored.unity3d').write_bytes(b'ignored-content-changed')
            self.assertEqual(FP.build_source_manifest(cfg, root=td).digest(), base)
            (source_root / 'ignored.unity3d').unlink()
            self.assertNotEqual(FP.build_source_manifest(cfg, root=td).digest(), base)
            (source_root / 'imported.unity3d').write_bytes(b'imported-v2')
            self.assertNotEqual(FP.build_source_manifest(cfg, root=td).digest(), base)
            (source_root / 'imported.unity3d').write_bytes(b'imported-v1')
            (shared_root / 'shader.unity3d').write_bytes(b'shader-v2')
            self.assertNotEqual(FP.build_source_manifest(cfg, root=td).digest(), base)

    def test_compute_fingerprint_uses_manifest_cached_tools_and_no_secondary(self):
        with tempfile.TemporaryDirectory(prefix='p16_runner_') as td:
            td = Path(td)
            cfg, exe, dll, dotnet_exe, blender, blender_secondary, shader_dir, cs_dir = self._minimal_tools(td)
            source_root = td / 'src'
            source_root.mkdir()
            (source_root / 'imported.unity3d').write_bytes(b'imported-v1')
            (source_root / 'ignored.unity3d').write_bytes(b'ignored-v1')
            shared_root = td / 'shared'
            shared_root.mkdir()
            (shared_root / 'shader.unity3d').write_bytes(b'shader-v1')
            cfg['source'] = {
                'source_root': str(source_root),
                'shared_shader_root': str(shared_root),
                'expected_bundles': ['imported.unity3d'],
                'ignored_bundles': {'ignored.unity3d': 'ignored_particle_bundle'},
            }
            old_ws = os.environ.get('CHARACTER_PIPELINE_WORKSPACE')
            os.environ['CHARACTER_PIPELINE_WORKSPACE'] = str(td / 'ws')
            try:
                fp1 = runner_mod.compute_fingerprint(cfg)
                self.assertNotIn('blender_secondary', fp1['tool_hashes'])
                self.assertFalse(any(k.endswith('ignored.unity3d') for k in fp1['input_hashes']))
                self.assertTrue(any(k.endswith('imported.unity3d') for k in fp1['input_hashes']))
                (source_root / 'ignored.unity3d').write_bytes(b'ignored-v2')
                fp2 = runner_mod.compute_fingerprint(cfg)
                self.assertEqual(fp2['fingerprint'], fp1['fingerprint'])
                (source_root / 'imported.unity3d').write_bytes(b'imported-v2')
                fp3 = runner_mod.compute_fingerprint(cfg)
                self.assertNotEqual(fp3['fingerprint'], fp1['fingerprint'])
                manifest = FP.build_source_manifest(cfg)
                with mock.patch.object(runner_mod, 'build_source_manifest',
                                       side_effect=AssertionError('manifest should be provided')):
                    fp4 = runner_mod.compute_fingerprint(cfg, source_manifest=manifest)
                self.assertEqual(fp4['input_hashes'], manifest.input_hashes())
            finally:
                if old_ws is None:
                    os.environ.pop('CHARACTER_PIPELINE_WORKSPACE', None)
                else:
                    os.environ['CHARACTER_PIPELINE_WORKSPACE'] = old_ws


@requires_fixtures
class StageCacheTests(unittest.TestCase):
    def _cfg_and_dirs(self, td: Path):
        cfg = load_config(FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json')
        as_dir = td / 'AssetStudio'
        as_dir.mkdir(parents=True)
        exe = as_dir / 'AssetStudioModCLI'
        exe.write_bytes(b'assetstudio-exe')
        (as_dir / 'AssetStudio.dll').write_bytes(b'dll-v1')
        dotnet_root = td / 'dotnet'
        dotnet_root.mkdir(parents=True)
        dotnet_exe = dotnet_root / ('dotnet.exe' if os.name == 'nt' else 'dotnet')
        dotnet_exe.write_text('#!/bin/sh\necho 10.0.0\n', encoding='utf-8')
        if os.name != 'nt':
            dotnet_exe.chmod(0o755)
        blender = td / 'blender_primary'
        blender.write_bytes(b'blender-primary')
        second_blender = td / 'blender_secondary'
        second_blender.write_bytes(b'blender-secondary')
        shader_dir = td / 'shaders'
        shutil.copytree(TEMPLATES_ROOT / 'shaders', shader_dir)
        cs_dir = td / 'cs'
        shutil.copytree(TEMPLATES_ROOT / 'cs', cs_dir)
        cfg['tools'] = dict(cfg['tools'])
        cfg['tools']['assetstudio_executable'] = str(exe)
        cfg['tools']['dotnet_root'] = str(dotnet_root)
        cfg['tools']['shader_template_dir'] = str(shader_dir)
        cfg['tools']['cs_template_dir'] = str(cs_dir)
        cfg['blender'] = dict(cfg['blender'])
        cfg['blender']['primary_executable'] = str(blender)
        cfg['blender']['secondary_executable'] = str(second_blender)
        return cfg, as_dir, blender, shader_dir

    def _fake_stage_factory(self, calls):
        def factory(sid):
            def run(ctx):
                calls.append(sid)
                for rel in SP._stage_required_artifacts(ctx.cfg, sid):
                    p = ctx.cache_dir / rel
                    if rel.endswith('proposed_unity') or '/dumps/character/' in rel:
                        p.mkdir(parents=True, exist_ok=True)
                        (p / 'artifact.json').write_text(json.dumps({'stage': sid}) + '\n', encoding='utf-8')
                    else:
                        p.parent.mkdir(parents=True, exist_ok=True)
                        p.write_text(f'{sid}\n', encoding='utf-8')
            return SimpleNamespace(run=run)
        return factory

    def test_per_stage_keys_artifact_checks_and_partial_invalidation(self):
        with tempfile.TemporaryDirectory(prefix='p16_stagecache_') as td:
            td = Path(td)
            cfg, as_dir, blender, shader_dir = self._cfg_and_dirs(td)
            old_ws = os.environ.get('CHARACTER_PIPELINE_WORKSPACE')
            os.environ['CHARACTER_PIPELINE_WORKSPACE'] = str(td / 'ws')
            try:
                work = td / 'work'
                calls = []
                with mock.patch('character_pipeline.runner._stage_module',
                                side_effect=self._fake_stage_factory(calls)):
                    first = SP._prepare_work(cfg, work, reuse=True)
                    self.assertFalse(first['cache_hit'])
                    self.assertEqual(calls, list(SP.CANDIDATE_WORK_STAGES))
                    marker = json.loads((work / 'stages_cache.json').read_text())
                    self.assertEqual(marker['schema_version'], SP.WORK_CACHE_SCHEMA_VERSION)
                    self.assertEqual(set(marker['stage_keys']), set(SP.CANDIDATE_WORK_STAGES))
                    self.assertEqual(set(marker['artifacts']), set(SP.CANDIDATE_WORK_STAGES))
                    self.assertTrue(all(marker['artifacts'][sid] for sid in SP.CANDIDATE_WORK_STAGES))

                    calls.clear()
                    hit = SP._prepare_work(cfg, work, reuse=True)
                    self.assertTrue(hit['cache_hit'])
                    self.assertEqual(calls, [])

                    # Missing artifact -> only the owning stage reruns.
                    (work / 'stages/04_materials/materials.json').unlink()
                    calls.clear()
                    rep = SP._prepare_work(cfg, work, reuse=True)
                    self.assertFalse(rep['cache_hit'])
                    self.assertEqual(calls, ['04_materials'])

                    # Failed stage status -> only that stage reruns.
                    (work / 'stages/03_geometry/status.json').write_text(
                        json.dumps({'stage': '03_geometry', 'status': 'FAILED'}) + '\n')
                    calls.clear()
                    rep = SP._prepare_work(cfg, work, reuse=True)
                    self.assertFalse(rep['cache_hit'])
                    self.assertEqual(calls, ['03_geometry'])

                    # Animation config change invalidates only stage 05.
                    cfg_anim = copy.deepcopy(cfg)
                    cfg_anim['animation']['guid_prefix'] += ':changed'
                    calls.clear()
                    rep = SP._prepare_work(cfg_anim, work, reuse=True)
                    self.assertNotEqual(rep['cache_key'], first['cache_key'])
                    self.assertEqual(calls, ['05_animation'])
                    calls.clear()
                    SP._prepare_work(cfg, work, reuse=True)
                    self.assertEqual(calls, ['05_animation'])

                    # Shader template change invalidates only stage 04.
                    (shader_dir / 'UnlitTexture.shader').write_text(
                        (shader_dir / 'UnlitTexture.shader').read_text() + '\n// changed\n')
                    calls.clear()
                    SP._prepare_work(cfg, work, reuse=True)
                    self.assertEqual(calls, ['04_materials'])

                    # AssetStudio DLL change invalidates stages 02/03/04; stage 01/05 stay valid.
                    (as_dir / 'AssetStudio.dll').write_bytes(b'dll-v2')
                    calls.clear()
                    SP._prepare_work(cfg, work, reuse=True)
                    self.assertEqual(calls, ['02_analysis', '03_geometry', '04_materials'])

                    # Primary Blender change invalidates only stage 03.
                    blender.write_bytes(b'blender-primary-v2')
                    calls.clear()
                    SP._prepare_work(cfg, work, reuse=True)
                    self.assertEqual(calls, ['03_geometry'])
            finally:
                if old_ws is None:
                    os.environ.pop('CHARACTER_PIPELINE_WORKSPACE', None)
                else:
                    os.environ['CHARACTER_PIPELINE_WORKSPACE'] = old_ws


if __name__ == '__main__':
    unittest.main()
