import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures, make_fake_tool_paths)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.configuration.config import load_config
from character_pipeline.configuration import config_generator as CG
from character_pipeline.shared import shared_project as SP
from character_pipeline import runner as runner_mod
from character_pipeline.add.costume import _clip_names_from_report
from character_pipeline.stages import discovery as discovery_stage, analysis as analysis_stage


class SourceSnapshotTests(unittest.TestCase):
    def test_clip_names_from_report_uses_provenance_sources_without_dump_scan(self):
        report = {
            'provenance_sources': {
                'clip:head_hq:clipB@20': {'bundle': 'head_hq.unity3d', 'asset_name': 'clipB'},
                'clip:head:clipA@10': {'bundle': 'head.unity3d', 'asset_name': 'clipA'},
                'clip:head:clipB@21': {'bundle': 'head.unity3d', 'asset_name': 'clipB'},
                'bundle:head': {'bundle': 'head.unity3d'},
            }
        }
        self.assertEqual(_clip_names_from_report(report), ['clipA', 'clipB'])
        self.assertEqual(_clip_names_from_report({}), [])
        self.assertEqual(_clip_names_from_report(None), [])

    def test_stage_cache_extraction_uses_single_inspect_extract_and_canonical_paths(self):
        with tempfile.TemporaryDirectory(prefix='p13_extract_') as td:
            td = Path(td)
            source_abs = td / 'char_src'; source_abs.mkdir()
            (source_abs / 'b1.unity3d').write_bytes(b'payload')
            shared = td / 'shared'; shared.mkdir()
            work = td / 'work'
            calls = []

            def fake_run_command(cmd, **kwargs):
                calls.append(([str(x) for x in cmd], kwargs))
                scmd = [str(x) for x in cmd]
                if any('unity_bundle_inspector' in x for x in scmd):
                    mode = scmd[3]
                    jpath = Path(scmd[scmd.index('--json') + 1])
                    if mode == 'extract':
                        outdir = Path(scmd[scmd.index('--output') + 1])
                        outdir.mkdir(parents=True, exist_ok=True)
                        (outdir / 'b1.unity3d').write_bytes(b'extracted')
                    jpath.write_text(json.dumps({'summary': {'all_passed': True}}))
                elif '-m' in scmd and scmd[scmd.index('-m') + 1] == 'jsonDump':
                    outdir = Path(scmd[scmd.index('-o') + 1])
                    outdir.mkdir(parents=True, exist_ok=True)
                    (outdir / 'asset@1.json').write_text('{}\n')
                else:
                    raise AssertionError(f'unexpected command: {scmd}')
                log_path = kwargs.get('log_path')
                if log_path is not None:
                    Path(log_path).parent.mkdir(parents=True, exist_ok=True)
                    Path(log_path).write_text('log\n')
                return {'exit_code': 0, 'stdout': '', 'stderr': ''}

            tools = make_fake_tool_paths(td / 'fake_tools')
            with mock.patch.object(CG, 'run_command', side_effect=fake_run_command):
                extracted, dumps = CG._prepare_extraction_and_dumps(
                    source_abs, work, shared, tools,
                    bundle_names=['b1.unity3d'], layout=CG.WORK_LAYOUT_STAGE_CACHE)

            self.assertEqual(extracted, work / 'stages/01_discovery/extracted/character')
            self.assertEqual(dumps, work / 'stages/02_analysis/dumps/character')
            modes = []
            for scmd, _ in calls:
                if any('unity_bundle_inspector' in x for x in scmd):
                    modes.append(scmd[3])
            self.assertEqual(modes, ['inspect', 'extract'])
            json_dumps = [c for c, _ in calls if '-m' in c and c[c.index('-m') + 1] == 'jsonDump']
            self.assertEqual(len(json_dumps), 1)
            self.assertTrue((work / 'stages/01_discovery/inspect_character.json').is_file())
            self.assertTrue((work / 'stages/01_discovery/extract_character.json').is_file())
            self.assertTrue((work / 'logs/01_discovery/inspect_character.log').is_file())
            self.assertTrue((work / 'logs/01_discovery/extract_character.log').is_file())
            self.assertTrue((work / 'logs/02_analysis/dump_character_b1.log').is_file())
            self.assertTrue((work / 'stages/02_analysis/dumps/character/b1/asset@1.json').is_file())
            self.assertFalse((work / 'extracted_character').exists())
            self.assertFalse((work / 'dumps_character').exists())

    @requires_fixtures
    def test_source_snapshot_marker_and_prepare_work_reuse_without_stage_01_02_subprocesses(self):
        cfg_path = FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json'
        cfg = load_config(cfg_path)
        expected = sorted(cfg['source']['expected_bundles'])
        with tempfile.TemporaryDirectory(prefix='p13_seeded_work_') as td:
            work = Path(td) / 'work'
            stage01 = work / 'stages/01_discovery'
            stage02 = work / 'stages/02_analysis'
            (stage01 / 'extracted/character').mkdir(parents=True)
            (stage02 / 'dumps/character').mkdir(parents=True)
            for name in expected:
                (stage01 / 'extracted/character' / name).write_bytes(b'extracted')
                d = stage02 / 'dumps/character' / Path(name).stem
                d.mkdir(parents=True)
                (d / 'asset@1.json').write_text('{}\n')
            (stage01 / 'inspect_character.json').write_text(json.dumps({'summary': {'all_passed': True}}))
            (stage01 / 'extract_character.json').write_text(json.dumps({'summary': {'all_passed': True}}))
            marker = SP.source_snapshot_manifest(
                ROOT / cfg['source']['source_root'], expected,
                variant_profile=cfg['source'].get('variant_profile') or 'standard')
            (work / SP.SOURCE_SNAPSHOT_FILENAME).write_text(json.dumps(marker))

            ran = []
            def stage_factory(sid):
                if sid == '01_discovery':
                    return discovery_stage
                if sid == '02_analysis':
                    return analysis_stage
                def run(ctx):
                    ran.append(sid)
                    for rel in SP._stage_required_artifacts(ctx.cfg, sid):
                        p = ctx.cache_dir / rel
                        if rel.endswith('proposed_unity'):
                            p.mkdir(parents=True, exist_ok=True)
                            (p / 'artifact.json').write_text('{}\n')
                        else:
                            p.parent.mkdir(parents=True, exist_ok=True)
                            p.write_text(f'{sid}\n')
                return SimpleNamespace(run=run)

            with mock.patch('character_pipeline.runner._stage_module', side_effect=stage_factory), \
                 mock.patch.object(discovery_stage, 'run_command',
                                   side_effect=AssertionError('seeded stage 01 must not run subprocesses')), \
                 mock.patch.object(analysis_stage, 'run_command',
                                   side_effect=AssertionError('seeded stage 02 must not run subprocesses')):
                result = SP._prepare_work(cfg, work, reuse=True)
                cached = SP._prepare_work(cfg, work, reuse=True)

            self.assertFalse(result['cache_hit'])
            self.assertTrue(cached['cache_hit'])
            self.assertEqual(ran, ['03_geometry', '04_materials', '05_animation'])
            self.assertTrue((work / SP.SOURCE_SNAPSHOT_FILENAME).is_file())
            self.assertTrue((stage01 / 'discovery.json').is_file())
            self.assertTrue((stage02 / 'analysis.json').is_file())
            self.assertFalse((stage01 / 'extracted/shaders').exists())
            self.assertFalse((stage02 / 'dumps/shaders').exists())
            marker_data = json.loads((work / 'stages_cache.json').read_text())
            self.assertEqual(marker_data['cache_key'], SP._work_cache_key(cfg))

    def test_promote_source_snapshot_rewrites_raw_and_json_escaped_windows_paths(self):
        from character_pipeline.shared.shared_work_cache import _rewrite_embedded_paths
        old = r'C:\Users\Test\Desktop\staging\init_work'
        new = r'C:\Users\Test\Desktop\final_work'
        report = json.dumps({'results': [{'output_path': old + r'\stages\01_discovery\x.unity3d'}]})
        rewritten = _rewrite_embedded_paths(report, old, new)
        self.assertNotIn(json.dumps(old)[1:-1], rewritten)
        self.assertEqual(json.loads(rewritten)['results'][0]['output_path'],
                         new + r'\stages\01_discovery\x.unity3d')
        log = f'COMMAND: inspect {old}/stages\n'
        self.assertEqual(_rewrite_embedded_paths(log, old, new),
                         f'COMMAND: inspect {new}/stages\n')

    def test_promote_source_snapshot_moves_contents_rewrites_paths_and_replaces_old_cache(self):
        with tempfile.TemporaryDirectory(prefix='p13_promote_') as td:
            td = Path(td)
            final = td / 'work_final'
            final.mkdir()
            (final / 'old_stale.txt').write_text('stale\n')
            staging = td / 'staging_parent' / 'init_work'
            report_path = staging / 'stages/01_discovery/extract_character.json'
            report_path.parent.mkdir(parents=True)
            report_path.write_text(json.dumps({
                'command': 'extract',
                'results': [{'output_path': str(staging / 'stages/01_discovery/extracted/character/b1.unity3d')}],
            }) + '\n')
            log_path = staging / 'logs/01_discovery/inspect_character.log'
            log_path.parent.mkdir(parents=True)
            log_path.write_text(f'COMMAND: inspect {staging}/stages/01_discovery\n')
            dump_path = staging / 'stages/02_analysis/dumps/character/b1/asset@1.json'
            dump_path.parent.mkdir(parents=True)
            dump_path.write_text('{}\n')
            (staging / SP.SOURCE_SNAPSHOT_FILENAME).write_text('{}\n')

            SP.promote_source_snapshot(staging, final)

            self.assertFalse(staging.exists())
            self.assertFalse((final / 'old_stale.txt').exists())
            self.assertTrue((final / SP.SOURCE_SNAPSHOT_FILENAME).is_file())
            self.assertTrue((final / 'stages/02_analysis/dumps/character/b1/asset@1.json').is_file())
            rewritten_report = (final / 'stages/01_discovery/extract_character.json').read_text()
            report_data = json.loads(rewritten_report)
            rewritten_path = report_data['results'][0]['output_path']
            self.assertIn(str(final), rewritten_path)
            self.assertNotIn(str(staging), rewritten_path)
            self.assertNotIn(json.dumps(str(staging))[1:-1], rewritten_report)
            self.assertNotIn(str(staging), rewritten_report)
            rewritten_log = (final / 'logs/01_discovery/inspect_character.log').read_text()
            self.assertIn(str(final), rewritten_log)
            self.assertNotIn(str(staging), rewritten_log)


if __name__ == '__main__':
    unittest.main()
