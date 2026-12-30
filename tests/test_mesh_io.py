import base64
import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.source import source_geom as G


class _TrackedFile:
    def __init__(self, fh, read_sizes, seek_positions):
        self._fh = fh
        self._read_sizes = read_sizes
        self._seek_positions = seek_positions

    def read(self, size=-1):
        self._read_sizes.append(size)
        return self._fh.read(size)

    def seek(self, offset, whence=0):
        self._seek_positions.append((offset, whence))
        return self._fh.seek(offset, whence)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self._fh.close()
        return False


class MeshIOTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_dir = FIXTURES / 'runs/m10_aiko'
        cls.extracted = cls.run_dir / 'stages/01_discovery/extracted/character'
        cls.dumps = cls.run_dir / 'stages/02_analysis/dumps/character'
        if not (cls.extracted.is_dir() and cls.dumps.is_dir()):
            raise unittest.SkipTest('M10 source dump fixture not present')
        cls.ctx = G.SourceContext(cls.dumps, cls.extracted)
        cls.stem = '3d_md_body3610_hq'
        cls.bundle = G.load_bundle(cls.stem, context=cls.ctx)
        meshes = cls.bundle['by_type'].get('Mesh', [])
        cls.mesh = next(r for r in meshes if r['data'].get('m_Name') == 'M_Body')
        cls.md = cls.mesh['data']

    def test_parse_header_reads_only_512_bytes(self):
        bundle_path = self.extracted / f'{self.stem}.unity3d'
        read_sizes = []
        orig_open = Path.open

        def tracking_open(self, *args, **kwargs):
            fh = orig_open(self, *args, **kwargs)
            if self.resolve() == bundle_path.resolve():
                return _TrackedFile(fh, read_sizes, [])
            return fh

        with mock.patch.object(Path, 'open', tracking_open):
            header = G.parse_unityfs_header(bundle_path)
        self.assertGreater(header['block_data_start'], 0)
        self.assertEqual(read_sizes, [512])

    def test_decode_blend_weights_and_index_stats_match_full_decode_with_targeted_reads(self):
        raw = G.decode_mesh_raw(self.stem, self.md, self.ctx)
        weights = G.decode_blend_weights(self.stem, self.md, self.ctx)
        self.assertEqual(weights, raw['blend_weights'])
        stats = G.index_stats(self.md)
        for key in ('format', 'index_count', 'triangle_count_raw', 'decoded_bytes',
                    'index_buffer_sha256', 'duplicate_face_group_count',
                    'duplicate_extra_face_count', 'unique_triangle_count'):
            self.assertEqual(stats[key], raw['index_buffer'][key], key)
        self.assertEqual(stats['raw_triangles'], raw['index_buffer']['triangle_count_raw'])
        self.assertEqual(stats['unique_triangles'], raw['index_buffer']['unique_triangle_count'])

        bundle_path = self.extracted / f'{self.stem}.unity3d'
        read_sizes = []
        seek_positions = []
        orig_open = Path.open

        def tracking_open(self, *args, **kwargs):
            fh = orig_open(self, *args, **kwargs)
            if self.resolve() == bundle_path.resolve():
                return _TrackedFile(fh, read_sizes, seek_positions)
            return fh

        declared_size = int(self.md['m_VertexData']['m_DataSize']['Size'])
        with mock.patch.object(Path, 'open', tracking_open):
            weights2 = G.decode_blend_weights(self.stem, self.md, self.ctx)
        self.assertEqual(weights2, weights)
        self.assertEqual(read_sizes[0], 512)
        self.assertTrue(all(n != -1 for n in read_sizes), read_sizes)
        self.assertIn(declared_size, read_sizes)
        self.assertTrue(any(offset > 0 for offset, _ in seek_positions), seek_positions)

    def test_index_stats_rejects_missing_truncated_and_misaligned_index_buffers(self):
        bad = copy.deepcopy(self.md)
        bad.pop('m_IndexBuffer', None)
        with self.assertRaisesRegex(ValueError, 'no encoded index buffer'):
            G.index_stats(bad)
        bad = copy.deepcopy(self.md)
        bad['m_IndexBuffer'] = base64.b64encode(b'\x00').decode('ascii')
        with self.assertRaisesRegex(ValueError, 'invalid index buffer length'):
            G.index_stats(bad)
        bad = copy.deepcopy(self.md)
        bad['m_IndexFormat'] = 0
        bad['m_IndexBuffer'] = base64.b64encode(b'\x00\x00').decode('ascii')
        with self.assertRaisesRegex(ValueError, 'not a multiple of 3'):
            G.index_stats(bad)


if __name__ == '__main__':
    unittest.main()
