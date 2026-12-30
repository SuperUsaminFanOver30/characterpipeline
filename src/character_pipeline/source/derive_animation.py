"""Animation helper derivations from source bundle records."""
from __future__ import annotations

from character_pipeline.configuration.cg_common import _fail
from character_pipeline.source import source_geom as G

def _animator_name(bundle: dict, bundle_file: str) -> str:
    animators = bundle['by_type'].get('Animator', [])
    if len(animators) != 1:
        _fail(f'cannot derive armature name from {bundle_file}: expected exactly 1 Animator, found {len(animators)}')
    go = animators[0]['data'].get('m_GameObject') or {}
    name = G.gname(bundle['records'], G.ref_id(go))
    if not name:
        _fail(f'cannot derive Animator GameObject name in {bundle_file}')
    return name.strip()

def _common_path_prefix(paths: list[str]) -> str:
    if not paths:
        _fail('cannot derive animation source path prefix: no target paths')
    split = [p.split('/') for p in paths]
    common = []
    for segs in zip(*split):
        if len(set(segs)) == 1:
            common.append(segs[0])
        else:
            break
    if not common:
        _fail('cannot derive animation source path prefix: target paths have no common root')
    return '/'.join(common) + '/'