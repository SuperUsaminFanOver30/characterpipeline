"""Geometry and rig helper derivations from AssetStudio dump records."""
from __future__ import annotations

from pathlib import Path

from character_pipeline.configuration.cg_common import _fail
from character_pipeline.source import source_geom as G

def _mesh_index_stats(mesh_data: dict, *, bundle_file: str, mesh_name: str):
    try:
        stats = G.index_stats(mesh_data)
    except ValueError as exc:
        msg = str(exc)
        if msg == 'mesh has no encoded index buffer':
            msg = 'has no encoded index buffer'
        elif msg == 'invalid index buffer length':
            msg = 'has invalid index buffer length'
        _fail(f'mesh {mesh_name} in {bundle_file} {msg}')
    return {'index_count': stats['index_count'], 'raw_triangles': stats['raw_triangles'],
            'duplicate_extra_face_count': stats['duplicate_extra_face_count'],
            'unique_triangles': stats['unique_triangles']}

def _mesh_stats(bundle_stem: str, mesh_rec: dict, *, context: G.SourceContext | None = None,
                extracted_root: Path | None = None, dumps_root: Path | None = None):
    md = mesh_rec['data']
    mesh_name = md.get('m_Name')
    if not mesh_name:
        _fail(f'unnamed mesh asset in {bundle_stem} @{mesh_rec["path_id"]}')
    vd = md.get('m_VertexData') or {}
    if 'm_VertexCount' not in vd:
        _fail(f'mesh {mesh_name} in {bundle_stem} lacks m_VertexData.m_VertexCount')
    vertex_count = int(vd.get('m_VertexCount'))
    idx = _mesh_index_stats(md, bundle_file=bundle_stem + '.unity3d', mesh_name=mesh_name)
    if context is None:
        if extracted_root is None or dumps_root is None:
            raise ValueError('_mesh_stats requires context or extracted_root/dumps_root')
        context = G.SourceContext(dumps_root, extracted_root)
    weights = G.decode_blend_weights(bundle_stem, md, context) or []
    if vertex_count and not weights:
        _fail(f'mesh {mesh_name} in {bundle_stem} has no decodable blend weights')
    max_influences = max((sum(1 for w in row if abs(float(w)) > 1e-8) for row in weights), default=0)
    shapes = md.get('m_Shapes') or {}
    shape_keys = len(shapes.get('channels', []) or [])
    return {
        'vertices': vertex_count,
        'raw_triangles': idx['raw_triangles'],
        'duplicate_extra_face_count': idx['duplicate_extra_face_count'],
        'unique_triangles': idx['unique_triangles'],
        'max_influences': max_influences,
        'shape_keys': shape_keys,
        'mesh_json_path_id': mesh_rec['path_id'],
    }