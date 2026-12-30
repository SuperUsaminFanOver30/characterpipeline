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

from character_pipeline.runner import StageContext
from character_pipeline.configuration import config_generator as CG
from character_pipeline.add.costume import M15Error, add_costume, _execute_export
from character_pipeline.add import assets as E
from character_pipeline.stages import discovery


class TempPlacementTests(unittest.TestCase):
    def test_stage01_selection_uses_stage_fs_and_hardlinks(self):
        with tempfile.TemporaryDirectory(prefix='p1_sel01_') as td:
            td = Path(td)
            char_root = td / 'char_src'; char_root.mkdir()
            (char_root / 'b1.unity3d').write_bytes(b'char bundle payload')
            (char_root / 'card.json').write_text('{}')
            shader_root = td / 'shaders'; shader_root.mkdir()
            (shader_root / 's1.unity3d').write_bytes(b'shader bundle payload')
            cfg = {
                'run_name': 'p1_test', '_path': 'p1_test.json',
                'source': {
                    'source_root': str(char_root), 'shared_shader_root': str(shader_root),
                    'expected_bundles': ['b1.unity3d'], 'expected_shared_shader_bundles': 1,
                    'expected_total_bundles': 2, 'bundle_roles': {'b1.unity3d': 'test_role'},
                },
            }
            cache_dir = td / 'cache'; run_dir = td / 'runs'
            ctx = StageContext(cfg, run_dir, cache_dir)
            sd = cache_dir / 'stages/01_discovery'
            sd.mkdir(parents=True)
            seen = {}

            def fake_run_command(cmd, **kwargs):
                mode = cmd[3]
                jpath = Path(cmd[cmd.index('--json') + 1])
                if mode == 'inspect':
                    jpath.write_text(json.dumps({'summary': {'all_passed': True}}))
                else:
                    input_root = Path(cmd[4])
                    if (input_root / 'b1.unity3d').exists():
                        seen['char_input_root'] = input_root
                        src = char_root / 'b1.unity3d'
                        link = input_root / 'b1.unity3d'
                        seen['is_hardlink'] = (link.stat().st_ino == src.stat().st_ino and link.stat().st_dev == src.stat().st_dev)
                    outdir = Path(cmd[cmd.index('--output') + 1])
                    outdir.mkdir(parents=True, exist_ok=True)
                    (outdir / 'dummy.txt').write_text('x')
                    jpath.write_text(json.dumps({'summary': {'all_passed': True}}))
                return {'exit_code': 0, 'stdout': '', 'stderr': ''}

            with mock.patch.object(discovery, 'run_command', side_effect=fake_run_command):
                res = discovery.run(ctx)

            self.assertEqual(res['status'], 'PASSED')
            self.assertIn('char_input_root', seen)
            self.assertTrue(seen['char_input_root'].is_relative_to(sd), seen['char_input_root'])
            self.assertTrue(seen.get('is_hardlink'), 'selection bundle should be a hardlink on same filesystem')
            self.assertEqual(list(sd.glob('stage01_select_*')), [], 'selection temp dirs must be cleaned')

    def test_init_prepare_extraction_selection_uses_work_dir(self):
        with tempfile.TemporaryDirectory(prefix='p1_sel_init_') as td:
            td = Path(td)
            source_abs = td / 'src'; source_abs.mkdir()
            (source_abs / 'keep.unity3d').write_bytes(b'bundle bytes')
            (source_abs / 'card.json').write_text('{}')
            work_dir = td / 'work'
            shared = td / 'shared'; shared.mkdir()
            seen = {}

            def fake_run_command(cmd, **kwargs):
                if '-m' in cmd and cmd[cmd.index('-m') + 1] == 'jsonDump':
                    outdir = Path(cmd[cmd.index('-o') + 1])
                    outdir.mkdir(parents=True, exist_ok=True)
                    (outdir / 'asset@1.json').write_text('{}')
                    return {'exit_code': 0, 'stdout': '', 'stderr': ''}
                input_root = Path(cmd[4])
                seen['input_root'] = input_root
                src = source_abs / 'keep.unity3d'
                link = input_root / 'keep.unity3d'
                seen['is_hardlink'] = (link.stat().st_ino == src.stat().st_ino and link.stat().st_dev == src.stat().st_dev)
                outdir = Path(cmd[cmd.index('--output') + 1])
                outdir.mkdir(parents=True, exist_ok=True)
                (outdir / 'keep.unity3d').write_bytes(b'extracted')
                return {'exit_code': 0, 'stdout': '', 'stderr': ''}

            tools = make_fake_tool_paths(td / 'fake_tools')
            with mock.patch.object(CG, 'run_command', side_effect=fake_run_command):
                CG._prepare_extraction_and_dumps(source_abs, work_dir, shared, tools)

            self.assertTrue(seen['input_root'].is_relative_to(work_dir), seen['input_root'])
            self.assertTrue(seen.get('is_hardlink'))
            self.assertEqual(list(work_dir.glob('character_pipeline_select_*')), [])

    @requires_fixtures
    def test_init_config_transient_work_dir_uses_output_fs_and_cleans_up(self):
        hq_cfg = json.loads((FIXTURES / 'configs/riina_hq_only.json').read_text())
        bundle_names = sorted(hq_cfg['source']['bundle_roles'].keys())
        with tempfile.TemporaryDirectory(prefix='p1_init_tmp_') as td:
            td = Path(td)
            source_abs = td / 'Character' / 'Costume'
            source_abs.mkdir(parents=True)
            for name in bundle_names:
                (source_abs / name).write_bytes(b'x')
            shared = td / 'shaders'; shared.mkdir()
            for i in range(10):
                (shared / f's{i}.unity3d').write_bytes(b'x')
            out_dir = td / 'out_configs'
            output_path = out_dir / 'draft.json'
            seen = {}

            def stop_prepare(source, work_dir, *args, **kwargs):
                seen['wd'] = Path(work_dir)
                raise RuntimeError('stop_after_workdir')

            with mock.patch.object(CG, '_prepare_extraction_and_dumps', side_effect=stop_prepare):
                with self.assertRaisesRegex(RuntimeError, 'stop_after_workdir'):
                    CG.init_config(str(source_abs), str(output_path), report=str(out_dir / 'report.json'),
                                   work_dir=None, shared_shader_root=str(shared), variant_profile='hq-only')

            self.assertIn('wd', seen)
            self.assertEqual(seen['wd'].parent, out_dir.resolve())
            self.assertFalse(seen['wd'].exists(), 'transient work dir must be removed')
            self.assertFalse(output_path.exists())

    def test_add_init_temp_work_dir_uses_cache_or_explicit_work_dir_and_cleans_up(self):
        with tempfile.TemporaryDirectory(prefix='p1_add_tmp_') as td:
            td = Path(td)
            source = td / 'src'; source.mkdir()
            profile_info = {'source': source.resolve(), 'profile': 'standard', 'ignored_files': []}
            target = td / 'proj'  # non-existent shared target passes initial shape checks

            for use_work_dir in (False, True):
                ws = td / f'ws_{use_work_dir}'
                explicit_work = td / f'explicit_work_{use_work_dir}'
                expected_parent = (explicit_work if use_work_dir else ws / 'cache').resolve()
                recorded = []

                def fake_init(source_arg, output_arg, *, report=None, work_dir=None, **kwargs):
                    tdir = Path(work_dir).parent
                    recorded.append(tdir)
                    # Temp dir must be a direct child of the expected cache/work parent.
                    self.assertEqual(tdir.parent, expected_parent)
                    raise RuntimeError('stop_add_init')

                with mock.patch('character_pipeline.add.costume.detect_profile', return_value=profile_info), \
                     mock.patch('character_pipeline.add.costume.init_config', side_effect=fake_init):
                    with self.assertRaisesRegex(RuntimeError, 'stop_add_init'):
                        add_costume(source, project=target, config_out=td / f'cfg_{use_work_dir}' / 'approved.json',
                                    work_dir=explicit_work if use_work_dir else None,
                                    workspace=ws, dry_run=False, yes=True)

                self.assertEqual(len(recorded), 1)
                self.assertEqual(recorded[0].parent, expected_parent)
                self.assertFalse(recorded[0].exists())
                self.assertFalse(expected_parent.exists(), 'empty non-preexisting temp parent removed')

    def _export_args(self, td, target):
        variants = {
            'active_variants': ['hq'], 'variant_profile_label': 'BASE_DISABLED',
            'base_variant_status': 'BASE_DISABLED', 'variant_states': {},
        }
        return dict(
            target=target, cfg={'source': {}}, shared_id='c_test', variants=variants, profile='standard',
            source_path=td, config_path=td / 'cfg.json', reused=True, decisions={}, approvals=[],
            warnings=[], pipeline_info={'pipeline': 'built-in'}, preflight={},
            overwrite=True, approve_shader_upgrade=False, work_dir=td / 'work',
            workspace=td / 'ws', run_id='r1',
        )

    def test_export_backup_same_fs_as_target_and_cleaned_on_success_and_rollback(self):
        for succeed in (True, False):
            with self.subTest(succeed=succeed):
                with tempfile.TemporaryDirectory(prefix='p1_backup_') as td:
                    td = Path(td)
                    target = td / 'export_proj'; target.mkdir()
                    shared_id = 'c_test'
                    old_file = target / E.EXPORT_ROOT / shared_id / 'Models/old.fbx'
                    old_file.parent.mkdir(parents=True)
                    old_file.write_bytes(b'original-bytes')
                    candidate = {
                        'files': {f'{E.EXPORT_ROOT}/{shared_id}/Models/new.fbx': {'content': b'new-bytes'}},
                        'models': {}, 'materials': {}, 'textures': {}, 'animations': [],
                    }
                    backups = []
                    real_mkdtemp = tempfile.mkdtemp

                    def wrapped_mkdtemp(*args, **kwargs):
                        p = Path(real_mkdtemp(*args, **kwargs))
                        backups.append(p)
                        return str(p)

                    def fake_validate(t, **kwargs):
                        # Backup must exist on target filesystem and hold the pre-write bytes.
                        self.assertTrue(backups and backups[-1].is_dir())
                        self.assertEqual(backups[-1].stat().st_dev, target.stat().st_dev)
                        self.assertEqual((backups[-1] / 'costume/Models/old.fbx').read_bytes(), b'original-bytes')
                        return {'status': 'PASSED' if succeed else 'FAILED', 'issues': [] if succeed else ['injected']}

                    args = self._export_args(td, target)
                    with mock.patch('character_pipeline.add.costume._prepare_work', return_value={'cache_hit': False}), \
                         mock.patch('character_pipeline.add.costume.E.needed_shared_shader_files', return_value={}), \
                         mock.patch('character_pipeline.add.costume.E.inspect_shared_shader_folder', return_value={'actions': [], 'conflicts': []}), \
                         mock.patch('character_pipeline.add.costume.E.build_export_candidate', return_value=candidate), \
                         mock.patch('character_pipeline.add.costume.E.validate_exported_project', side_effect=fake_validate), \
                         mock.patch('character_pipeline.add.costume.tempfile.mkdtemp', side_effect=wrapped_mkdtemp):
                        if succeed:
                            out = _execute_export(**args)
                            self.assertEqual(out['status'], 'PASSED')
                        else:
                            with self.assertRaises(M15Error):
                                _execute_export(**args)

                    self.assertEqual(len(backups), 1)
                    self.assertEqual(backups[0].parent, target.resolve().parent)
                    self.assertFalse(backups[0].is_relative_to(target.resolve()))
                    self.assertFalse(backups[0].exists(), 'backup dir must always be removed')
                    # No leftover hidden backup dirs in parent directory
                    self.assertEqual([p for p in target.parent.iterdir() if '.m15_export_backup_' in p.name], [])
                    if succeed:
                        self.assertFalse(old_file.exists())
                    else:
                        self.assertEqual(old_file.read_bytes(), b'original-bytes')


if __name__ == '__main__':
    unittest.main()
