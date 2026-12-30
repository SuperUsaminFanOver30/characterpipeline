import json, tempfile, unittest
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.core.util import stable_guid, sha256_file
from character_pipeline.stages import validation as V

class SyntheticTests(unittest.TestCase):
    def test_guid_deterministic(self):
        self.assertEqual(stable_guid('seed', 'Assets/X.mat'), stable_guid('seed', 'Assets/X.mat'))
        self.assertNotEqual(stable_guid('seed', 'Assets/X.mat'), stable_guid('seed', 'Assets/Y.mat'))
    def test_png_and_file_hash(self):
        import os
        fd, name = tempfile.mkstemp()
        os.close(fd)
        p = Path(name)
        try:
            p.write_bytes(b'abc123')
            self.assertEqual(len(sha256_file(p)), 64)
        finally:
            p.unlink(missing_ok=True)
    def test_fbx_external_objects_parser(self):
        meta = '''  externalObjects:
  - first:
      type: UnityEngine:Material
      assembly: UnityEngine.CoreModule
      name: body_mat
    second: {fileID: 2100000, guid: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa, type: 2}
  materials:
    materialImportMode: 2
'''
        self.assertEqual(V.parse_fbx_external_objects(meta), {'body_mat': 'a'*32})
    def test_shader_negative_regression_fixture_is_detected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'Bad.shader'; p.write_text('Shader "Bad" { SubShader { Pass { CGPROGRAM\nfixed4 _SpecColor;\n#pragma fragment frag\nfixed4 frag() { return 0; }\nENDCG } } }')
            r = V.check_shader_sources(Path(d))
            self.assertFalse(r['spec_color_redeclaration_free'])
            self.assertFalse(r['fragment_return_semantics_ok'])

if __name__ == '__main__':
    unittest.main()
