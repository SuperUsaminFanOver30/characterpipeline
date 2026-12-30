import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT,
                           PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)

from character_pipeline.shared import shared_project as SP
from character_pipeline.core.util import resource_path, templates_root


class ValidateWorkspaceScriptSmokeTests(unittest.TestCase):
    def test_validate_workspace_script_runs_with_current_python_on_empty_workspace(self):
        script = PIPELINE_DIR / 'scripts/validate_workspace.py'
        self.assertTrue(script.is_file())
        with tempfile.TemporaryDirectory(prefix='p2_ws_smoke_') as td:
            ws = Path(td) / 'workspace'
            ws.mkdir()
            res = subprocess.run(
                [sys.executable, '-B', str(script), '--workspace', str(ws)],
                capture_output=True, text=True, timeout=120,
                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            payload = json.loads(res.stdout)
            self.assertEqual(payload['status'], 'PASSED')
            self.assertEqual(payload['shared_project']['status'], 'NOT_FOUND')

    def test_validate_workspace_script_validates_fresh_shared_project(self):
        script = PIPELINE_DIR / 'scripts/validate_workspace.py'
        with tempfile.TemporaryDirectory(prefix='p2_ws_shared_') as td:
            ws = Path(td) / 'workspace'
            rep = SP.init_shared_project(workspace=ws)
            self.assertEqual(rep['status'], 'PASSED')
            res = subprocess.run(
                [sys.executable, '-B', str(script), '--workspace', str(ws)],
                capture_output=True, text=True, timeout=120,
                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            payload = json.loads(res.stdout)
            self.assertEqual(payload['status'], 'PASSED')
            self.assertEqual(payload['shared_project']['status'], 'PASSED')
            self.assertEqual(payload['shared_project']['passed'], 9)
            self.assertEqual(payload['shared_project']['total'], 9)

    def test_validate_workspace_ignores_default_draft_and_report_artifacts(self):
        script = PIPELINE_DIR / 'scripts/validate_workspace.py'
        with tempfile.TemporaryDirectory(prefix='p2_ws_drafts_') as td:
            ws = Path(td) / 'workspace'
            costume_cfg = ws / 'configs' / 'costume_x'
            costume_cfg.mkdir(parents=True)
            (costume_cfg / 'draft.json').write_text(json.dumps({'placeholder': True}), encoding='utf-8')
            (costume_cfg / 'draft.report.json').write_text(json.dumps({'status': 'PASSED'}), encoding='utf-8')
            res = subprocess.run(
                [sys.executable, '-B', str(script), '--workspace', str(ws)],
                capture_output=True, text=True, timeout=120,
                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            payload = json.loads(res.stdout)
            self.assertEqual(payload['status'], 'PASSED')
            self.assertEqual(payload['configs'], {})

    def test_packaged_resources_do_not_depend_on_source_symlinks(self):
        resources = resource_path()
        controller = templates_root() / 'shared/runtime/CharacterPrototypeController.cs'
        self.assertTrue(controller.is_file())
        self.assertFalse(controller.is_symlink())
        self.assertTrue((resources / 'defaults.json').is_file())
        self.assertFalse((PIPELINE_DIR / 'templates').exists(), 'legacy templates symlink should be removed')
        self.assertFalse((PIPELINE_DIR / 'defaults.json').exists(), 'legacy defaults.json symlink should be removed')

    def test_fixture_readme_is_present(self):
        readme = FIXTURES_DIR / 'README.md'
        self.assertTrue(readme.is_file())
        text = readme.read_text(encoding='utf-8')
        self.assertIn('tests/fixtures', text)
        self.assertIn('requires_fixtures', text)


if __name__ == '__main__':
    unittest.main()
