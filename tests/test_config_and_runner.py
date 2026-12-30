import json, shutil, tempfile, unittest
from pathlib import Path
from unittest import mock
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.configuration.config import load_config, validate_config
from character_pipeline.runner import run_pipeline
from character_pipeline.stages.discovery import discover_source
from character_pipeline.cli import main

CFG = FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json'

@requires_fixtures
class ConfigAndRunnerTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads(CFG.read_text())
        self.tmp = Path(tempfile.mkdtemp(prefix='m8_test_'))
    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
    def _write(self, data):
        p = self.tmp / 'config.json'; p.write_text(json.dumps(data)); return p
    def test_valid_configs_load(self):
        for name in ('kamiya_nao_gust_of_passion.json', 'abe_nana_usamin_the_secret.json'):
            cfg = load_config(FIXTURES / 'configs/legacy' / name)
            self.assertEqual(cfg['schema_version'], 1)
            self.assertEqual(len(cfg['materials']['renderer_plan']), 6)
    def test_unknown_key_rejected(self):
        d = json.loads(json.dumps(self.cfg)); d['unexpected_character_specific_thing'] = True
        with self.assertRaisesRegex(ValueError, 'unknown keys'):
            load_config(self._write(d))
    def test_missing_required_value_rejected(self):
        d = json.loads(json.dumps(self.cfg)); d['animation']['expected_unique_clips'] = None
        with self.assertRaisesRegex(ValueError, 'empty/None'):
            load_config(self._write(d))
    def test_ambiguous_material_slot_rejected(self):
        d = json.loads(json.dumps(self.cfg)); d['materials']['renderer_plan'][0]['slots'][0]['material_name'] = 'does_not_exist'
        with self.assertRaisesRegex(ValueError, 'unmapped material'):
            load_config(self._write(d))
    def test_discover_source_readonly(self):
        info = discover_source(ROOT / self.cfg['source']['source_root'])
        self.assertEqual(info['bundle_count'], 11)
        self.assertTrue(all(len(x['sha256']) == 64 for x in info['bundles']))
    def test_plan_does_not_write(self):
        out = self.tmp / 'never_created'
        rc = main(['plan', '--config', str(CFG)])
        self.assertEqual(rc, 0)
        self.assertFalse(out.exists())
    def test_refuse_existing_output_without_flag(self):
        out = self.tmp / 'existing'; out.mkdir(); (out / 'x').write_text('x')
        with self.assertRaisesRegex(RuntimeError, 'already exists'):
            run_pipeline(str(CFG), out, quiet=True)
    def test_resume_refuses_fingerprint_mismatch(self):
        out = self.tmp / 'resume'; out.mkdir()
        (out / 'run_manifest.json').write_text(json.dumps({'fingerprint': 'stale', 'stages': []}))
        with self.assertRaisesRegex(RuntimeError, 'hashes differ'):
            run_pipeline(str(CFG), out, resume=True, quiet=True)
    def test_batch_continues_after_invalid_config(self):
        outroot = self.tmp / 'batch'
        # two invalid configs: batch must attempt both and record both failures
        bad1 = self.tmp / 'bad1.json'; bad2 = self.tmp / 'bad2.json'
        bad1.write_text('{'); bad2.write_text(json.dumps({**self.cfg, 'unknown': 1}))
        rc = main(['batch', '--configs', str(bad1), str(bad2), '--output-root', str(outroot)])
        self.assertEqual(rc, 1)
        summary = json.loads((outroot / 'batch_summary.json').read_text())
        self.assertEqual(len(summary['runs']), 2)
        self.assertTrue(all(r['status'] == 'FAILED' for r in summary['runs']))

if __name__ == '__main__':
    unittest.main()
