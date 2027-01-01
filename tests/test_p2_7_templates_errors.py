import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))

from character_pipeline import cli
from character_pipeline.add import unity_emit as UE
from character_pipeline.configuration.config import load_config
from character_pipeline.core.errors import CliUsageError, ConfigValidationError, PipelineError, PipelineStageError, SourceAnalysisError, ToolExecutionError, ValidationFailedError, cli_exit_code
from character_pipeline.add.costume import M15Error
from character_pipeline.runner import run_pipeline
from character_pipeline.shared.shared_project import SharedProjectError


class CSharpTemplateTokenTests(unittest.TestCase):
    def _tokens(self, prefix='AbeNana'):
        return {
            '__NAMESPACE__': 'M8Prototype', '__CONTROLLER__': f'{prefix}PrototypeController',
            '__BUILDER__': f'{prefix}SceneBuilder', '__PREFIX__': prefix,
            '__SCENE_ROOT__': f'{prefix}_PrototypeRoot',
            '__SCENE_PATH__': f'Assets/{prefix}/Scenes/{prefix}Prototype.unity',
            '__BASE_SCENE_PATH__': f'Assets/{prefix}/Scenes/{prefix}Prototype_Base.unity',
            '__GROUND_ASSET_PATH__': f'Assets/{prefix}/Resources/Materials/PrototypeGround.mat',
            '__MAPPING_ASSET_PATH__': f'Assets/{prefix}/Resources/MaterialSlotMapping.json',
            '__MODEL_ASSET_PREFIX__': f'Assets/{prefix}/Resources/Models/{prefix}_Integrated_',
            '__REPRESENTATIVE_CLIPS_CS__': '                "clip1"',
            '__FACIAL_POSE_ASSET_PATH__': f'Assets/{prefix}/Resources/Animations/facial_pose_data.json',
            '__ROOT_BONE__': 'Position', '__MODEL_RESOURCE_HQ__': f'Models/{prefix}_Integrated_HQ',
            '__CONTROLLER_GUID__': '0' * 32, '__REPRESENTATIVE_CLIP_LINES__': '  - clip1',
        }

    def test_profile_tokens_match_golden_standard_and_hq_only_cs_bytes(self):
        base = TEMPLATES_ROOT / 'cs'
        cfg = {'names': {'asset_prefix': 'AbeNana', 'builder_class': 'AbeNanaSceneBuilder'}}
        expected = {
            ('CharacterMaterialSlotMap.cs.tmpl', 'standard'): '6356156a4980bc9513bac305395f6c37912eae242a71ba191003a3d21a18abbb',
            ('CharacterMaterialSlotMap.cs.tmpl', 'hq_only'): 'ebc2f9d6973e91ff34f69a659fdc27e712b16d05b5f3c1ebb9a10541b2998e41',
            ('CharacterSceneBuilder.cs.tmpl', 'standard'): 'e4012b87259a7c3b7dad0e9e5b445c63ce35269956b46f189cfc7540d07114f1',
            ('CharacterSceneBuilder.cs.tmpl', 'hq_only'): 'dd65ae949a3ebd377f0d9707ba7b7d3cf30d5710d33e7d2b5210d61e6c2801ee',
            ('CharacterEditorValidator.cs.tmpl', 'standard'): 'b8f66699acfd5b81b068ecb7235ada05cd34d3c0621ff79f06bb934c70f93466',
            ('CharacterEditorValidator.cs.tmpl', 'hq_only'): '156c167e99421376c0ac13d80da096ff3241fa48ac159882cc41d2b1aa9359c2',
        }
        for tmpl in ('CharacterMaterialSlotMap.cs.tmpl', 'CharacterSceneBuilder.cs.tmpl',
                     'CharacterEditorValidator.cs.tmpl'):
            raw = (base / tmpl).read_text()
            for profile, hq in (('standard', False), ('hq_only', True)):
                text = raw
                for token, value in self._tokens().items():
                    text = text.replace(token, value)
                text = UE.apply_cs_profile_tokens(text, tmpl, cfg, hq_only=hq)
                self.assertNotIn('__PROFILE_', text, (tmpl, profile))
                self.assertNotIn('__CS_', text, (tmpl, profile))
                self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), expected[(tmpl, profile)],
                                 (tmpl, profile))
        # Legacy brittle string-patch helper is gone from stage 07.
        from character_pipeline.stages import unity as unity_stage
        self.assertFalse(hasattr(unity_stage, '_hq_only_cs_adjust'))

    def test_missing_profile_tokens_fail_clearly_for_hq_only(self):
        cfg = {'names': {'asset_prefix': 'X', 'builder_class': 'XSceneBuilder'}}
        with tempfile.TemporaryDirectory(prefix='p27_tok_') as td:
            p = Path(td) / 'old.cs.tmpl'
            p.write_text('namespace __NAMESPACE__ {}\n')
            raw = p.read_text().replace('__NAMESPACE__', 'Ns')
            self.assertEqual(UE.apply_cs_profile_tokens(raw, 'CharacterSceneBuilder.cs.tmpl', cfg, hq_only=False), raw)
            with self.assertRaisesRegex(ValueError, 'missing __PROFILE_BASE_SCENE_METHOD__ token'):
                UE.apply_cs_profile_tokens(raw, 'CharacterSceneBuilder.cs.tmpl', cfg, hq_only=True)


class ExceptionExitCodeTests(unittest.TestCase):
    def test_exception_hierarchy_and_exit_code_mapping(self):
        self.assertTrue(issubclass(ConfigValidationError, ValueError))
        self.assertTrue(issubclass(ConfigValidationError, RuntimeError))
        self.assertTrue(issubclass(CliUsageError, ValueError))
        self.assertTrue(issubclass(M15Error, PipelineError))
        self.assertTrue(issubclass(SharedProjectError, PipelineError))
        self.assertTrue(issubclass(SourceAnalysisError, PipelineError))
        self.assertTrue(issubclass(ToolExecutionError, PipelineError))
        self.assertTrue(issubclass(PipelineStageError, PipelineError))
        self.assertTrue(issubclass(ValidationFailedError, PipelineError))
        self.assertEqual(cli_exit_code(ConfigValidationError('bad config')), 2)
        self.assertEqual(cli_exit_code(CliUsageError('bad usage')), 2)
        self.assertEqual(cli_exit_code(SourceAnalysisError('ambiguous')), 1)
        self.assertEqual(cli_exit_code(M15Error('blocked')), 1)
        self.assertEqual(cli_exit_code(SharedProjectError('shared fail')), 1)
        self.assertEqual(cli_exit_code(PipelineStageError('stage fail')), 1)
        self.assertEqual(cli_exit_code(ValidationFailedError('validation fail')), 1)
        self.assertEqual(cli_exit_code(RuntimeError('unexpected')), 1)

    def test_global_defaults_and_json_errors_work_before_or_after_subcommand(self):
        import contextlib, io
        with tempfile.TemporaryDirectory(prefix='p27_opts_') as td:
            td = Path(td)
            override = td / 'defaults.json'
            override.write_text(json.dumps({'unity': {'target_version': '2099.1.1'}}), encoding='utf-8')
            for argv in (['--json-errors', 'discover', str(td / 'missing')],
                         ['discover', '--json-errors', str(td / 'missing')]):
                out = io.StringIO(); err = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    rc = cli.main(argv)
                self.assertEqual(rc, 2)
                payload = json.loads(out.getvalue())
                self.assertEqual(payload['status'], 'FAILED')
                self.assertEqual(payload['command'], 'discover')
                self.assertEqual(payload['exit_code'], 2)
                self.assertEqual(err.getvalue(), '')
            for argv in (['--defaults', str(override), 'plan', '--config', str(td / 'missing.json')],
                         ['plan', '--defaults', str(override), '--config', str(td / 'missing.json')]):
                out = io.StringIO(); err = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    rc = cli.main(argv)
                self.assertEqual(rc, 2)
                self.assertIn('config not found', err.getvalue())
            parser = cli.build_parser()
            for argv in (['--workspace', str(td / 'ws'), 'manual', 'init-config', '--source', 'x'],
                         ['manual', 'init-config', '--source', 'x', '--workspace', str(td / 'ws')],
                         ['manual', '--workspace', str(td / 'ws'), 'plan', '--config', 'x'],
                         ['manual', 'discover', 'x', '--workspace', str(td / 'ws')]):
                args = parser.parse_args(argv)
                self.assertEqual(args.workspace, str(td / 'ws'), argv)

    def test_shared_unity_commands_pass_cli_override_or_none_for_config_default(self):
        import contextlib, io
        with tempfile.TemporaryDirectory(prefix='p27_unity_cli_') as td:
            unity = Path(td) / 'Unity.exe'
            unity.write_bytes(b'unity')
            with mock.patch('character_pipeline.shared.shared_project.shared_avatar_setup',
                            return_value={'status': 'PLAN'}) as setup_mock, \
                 mock.patch('character_pipeline.shared.shared_project.shared_prefab_migrate',
                            return_value={'status': 'PLAN'}) as migrate_mock:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(['manual', 'shared-avatar-setup', '--project', td]), 0)
                self.assertIsNone(setup_mock.call_args.kwargs['unity'])
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(['manual', 'shared-avatar-setup', '--project', td,
                                               '--unity', str(unity)]), 0)
                self.assertEqual(setup_mock.call_args.kwargs['unity'], unity.resolve())
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(['manual', 'shared-prefab-migrate', '--project', td,
                                               '--apply']), 0)
                self.assertIsNone(migrate_mock.call_args.kwargs['unity'])
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(['manual', 'shared-prefab-migrate', '--project', td,
                                               '--apply', '--unity', str(unity)]), 0)
                self.assertEqual(migrate_mock.call_args.kwargs['unity'], unity.resolve())

    def test_forbidden_token_option_is_available_on_config_generating_commands(self):
        parser = cli.build_parser()
        choices = parser._subparsers._group_actions[0].choices
        manual_choices = choices['manual']._subparsers._group_actions[0].choices
        for label, sp in (('add', choices['add']), ('init-config', manual_choices['init-config'])):
            opt_strings = {opt for action in sp._actions for opt in action.option_strings}
            self.assertIn('--forbidden-token', opt_strings, label)

    def test_cli_help_documents_exit_codes_and_init_config_help_defaults_precedence(self):
        parser = cli.build_parser()
        help_text = parser.format_help()
        self.assertIn('Exit codes:', help_text)
        self.assertIn('--json-errors', help_text)
        choices = parser._subparsers._group_actions[0].choices
        manual_choices = choices['manual']._subparsers._group_actions[0].choices
        sp = manual_choices['init-config']
        args = sp.parse_args(['--source', 'x'])
        choices_help = sp.format_help()
        self.assertIn('source.shared_shader_root', choices_help)
        self.assertIn('CHARACTER_PIPELINE_WORKSPACE', manual_choices['run'].format_help())
        self.assertTrue(args.source == 'x')

    def test_manual_subcommand_groups_secondary_commands_and_legacy_aliases_still_route(self):
        parser = cli.build_parser()
        top = parser._subparsers._group_actions[0].choices
        self.assertEqual(list(top), ['add', 'doctor', 'cache-info', 'cache-prune', 'manual'])
        manual = top['manual']._subparsers._group_actions[0].choices
        self.assertEqual(list(manual), [
            'discover', 'plan', 'batch', 'validate', 'init-config', 'run',
            'shared-init', 'shared-sync', 'shared-plan', 'shared-remove',
            'shared-validate', 'shared-upgrade', 'shared-prefab-migrate',
            'shared-avatar-setup',
        ])
        args = parser.parse_args(['manual', 'run', '--config', 'x', '--workspace', 'ws'])
        self.assertEqual((args.command, args.config, args.workspace), ('run', 'x', 'ws'))
        self.assertEqual(cli._normalize_legacy_argv(['--workspace', 'ws', 'run', '--config', 'x']),
                         ['--workspace', 'ws', 'manual', 'run', '--config', 'x'])
        self.assertEqual(cli._normalize_legacy_argv(['manual', 'run']), ['manual', 'run'])
        with mock.patch('character_pipeline.cli.cmd_plan', return_value=0) as plan_mock:
            self.assertEqual(cli.main(['manual', 'plan', '--config', 'x']), 0)
            self.assertEqual(cli.main(['plan', '--config', 'x']), 0)
            self.assertEqual(plan_mock.call_count, 2)

    def test_cli_exit_codes_for_config_pipeline_shared_and_add_errors(self):
        with tempfile.TemporaryDirectory(prefix='p27_cli_') as td:
            td = Path(td)
            bad_cfg = td / 'bad.json'
            bad_cfg.write_text('{')
            import contextlib, io
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(['plan', '--config', str(bad_cfg)]), 2)
            # Pipeline stage failure -> 1, while config validation failure -> 2.
            with mock.patch('character_pipeline.cli.run_pipeline',
                            side_effect=PipelineStageError('stage exploded')):
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(cli.main(['run', '--config', str(bad_cfg)]), 1)
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(['run', '--config', str(bad_cfg)]), 2)
            # SharedProjectError -> 1.
            empty = td / 'empty_project'
            empty.mkdir()
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(['shared-validate', '--project', str(empty)]), 1)
            # M15Error keeps structured blocker JSON with --json-errors and exits 1.
            out = io.StringIO()
            err = io.StringIO()
            with mock.patch('character_pipeline.add.costume.add_costume',
                            side_effect=M15Error('blocked', blockers=[{'code': 'TEST_BLOCKER'}])):
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(cli.main(['--json-errors', 'add', 'source', '--dry-run']), 1)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload['status'], 'FAILED')
            self.assertEqual(payload['command'], 'add')
            self.assertEqual(payload['code'], 'M15Error')
            self.assertEqual(payload['exit_code'], 1)
            self.assertEqual(payload['blockers'], [{'code': 'TEST_BLOCKER'}])
            self.assertEqual(err.getvalue(), '')
            # Default error output is plain stderr only (no duplicate JSON on stdout).
            out = io.StringIO(); err = io.StringIO()
            with mock.patch('character_pipeline.add.costume.add_costume',
                            side_effect=M15Error('blocked', blockers=[{'code': 'TEST_BLOCKER'}])):
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(cli.main(['add', 'source', '--dry-run']), 1)
            self.assertEqual(out.getvalue(), '')
            self.assertIn('add failed: blocked', err.getvalue())
            self.assertEqual(err.getvalue().count('add failed:'), 1)
            # Invalid library usage raises typed usage error; source analysis failure exits 1.
            with self.assertRaises(CliUsageError):
                run_pipeline(FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json',
                             scheduler='invalid', quiet=True)
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(['init-config', '--source', str(td / 'missing_source')]), 1)


if __name__ == '__main__':
    unittest.main()
