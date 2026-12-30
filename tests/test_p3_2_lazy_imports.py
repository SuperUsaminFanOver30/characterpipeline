import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
SRC = PIPELINE_DIR / 'src'


def _run_python(code: str):
    env = dict(os.environ, PYTHONPATH=str(SRC), PYTHONDONTWRITEBYTECODE='1')
    env.pop('CHARACTER_PIPELINE_DEFAULTS', None)
    return subprocess.run([sys.executable, '-B', '-c', code], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=60)


class LazyImportTests(unittest.TestCase):
    def test_cli_import_and_parser_do_not_eagerly_import_config_generator_or_stages(self):
        cp = _run_python(
            'import json, sys\n'
            'import character_pipeline.cli as cli\n'
            'cli.build_parser()\n'
            'print(json.dumps({\n'
            '  "config_generator": "character_pipeline.configuration.config_generator" in sys.modules,\n'
            '  "derive_draft": "character_pipeline.source.derive_draft" in sys.modules,\n'
            '  "stages_blender": "character_pipeline.stages.blender" in sys.modules,\n'
            '  "stages_unity": "character_pipeline.stages.unity" in sys.modules,\n'
            '}))\n')
        self.assertEqual(cp.returncode, 0, cp.stderr)
        flags = json.loads(cp.stdout)
        self.assertEqual(flags, {'config_generator': False, 'derive_draft': False,
                                 'stages_blender': False, 'stages_unity': False})

    def test_init_config_command_imports_config_generator_on_demand(self):
        cp = _run_python(
            'import contextlib, io, sys\n'
            'from types import SimpleNamespace\n'
            'import character_pipeline.cli as cli\n'
            'before = "character_pipeline.configuration.config_generator" in sys.modules\n'
            'args = SimpleNamespace(source="/nonexistent/p29_source", output=None, report=None,\n'
            '                       work_dir=None, shared_shader_root=None, variant_profile="standard",\n'
            '                       workspace=None, run_id="init_config")\n'
            'with contextlib.redirect_stderr(io.StringIO()):\n'
            '    rc = cli.cmd_init_config(args)\n'
            'after = "character_pipeline.configuration.config_generator" in sys.modules\n'
            'print(before, after, rc)\n')
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(cp.stdout.strip(), 'False True 1')

    def test_stage_module_imports_only_requested_stage(self):
        cp = _run_python(
            'import sys\n'
            'from character_pipeline import runner\n'
            'mod = runner._stage_module("02_analysis")\n'
            'assert mod.__name__ == "character_pipeline.stages.analysis", mod.__name__\n'
            'loaded = {name for name in (\n'
            '    "analysis", "discovery", "geometry", "materials", "animation",\n'
            '    "blender", "unity", "validation"\n'
            ') if f"character_pipeline.stages.{name}" in sys.modules}\n'
            'print(sorted(loaded))\n'
            'try:\n'
            '    runner._stage_module("99_unknown")\n'
            'except KeyError:\n'
            '    pass\n'
            'else:\n'
            '    raise AssertionError("unknown stage must raise KeyError")\n')
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(cp.stdout.strip(), "['analysis']")


if __name__ == '__main__':
    unittest.main()
