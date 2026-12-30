"""Read-only workspace cache reporting and explicit opt-in pruning."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from character_pipeline.core.errors import CliUsageError, ToolExecutionError
from character_pipeline.core.util import workspace_root, extended_path, remove_tree


CACHE_ENTRY_SCHEMA_VERSION = 1
_RESERVED_TOP_LEVEL = {'shared_validation', 'tool_hash_cache.json'}


def _usage(path: Path) -> dict:
    """Return apparent size (st_size) and allocated bytes (st_blocks*512)."""
    apparent = 0
    allocated = 0
    files = 0
    dirs = 0
    stack = [Path(path)]
    while stack:
        current = stack.pop()
        current_os = extended_path(current)
        try:
            st = os.lstat(current_os)
        except OSError as exc:
            raise ToolExecutionError(f'failed to stat cache path {current}: {exc}') from exc
        if os.path.islink(current_os) or os.path.isfile(current_os):
            apparent += int(st.st_size)
            allocated += int(getattr(st, 'st_blocks', 0)) * 512
            files += 1
            continue
        dirs += 1
        try:
            with os.scandir(current_os) as scan:
                names = sorted((entry.name for entry in scan))
        except OSError as exc:
            raise ToolExecutionError(f'failed to list cache path {current}: {exc}') from exc
        for name in names:
            stack.append(current / name)
    return {'apparent_bytes': apparent, 'allocated_bytes': allocated,
            'file_count': files, 'dir_count': dirs}


def _entry(cache_root: Path, path: Path, *, kind: str, costume_id=None, run_id=None,
           prunable: bool = True) -> dict:
    usage = _usage(path)
    return {
        'path': path.relative_to(cache_root).as_posix(),
        'kind': kind,
        'costume_id': costume_id,
        'run_id': run_id,
        'prunable': bool(prunable),
        **usage,
    }


def cache_info(workspace=None) -> dict:
    """Return a read-only inventory of workspace cache entries and sizes."""
    ws = Path(workspace_root(workspace))
    cache_root = ws / 'cache'
    entries = []
    if os.path.isdir(extended_path(cache_root)):
        for top in sorted((cache_root / name for name in os.listdir(extended_path(cache_root))), key=lambda p: p.name):
            if top.name == 'tool_hash_cache.json' and os.path.isfile(extended_path(top)):
                entries.append(_entry(cache_root, top, kind='tool_hash_cache', prunable=True))
                continue
            if top.name == 'shared_validation' and os.path.isdir(extended_path(top)) and not os.path.islink(extended_path(top)):
                entries.append(_entry(cache_root, top, kind='shared_validation_cache', prunable=True))
                continue
            if top.name in _RESERVED_TOP_LEVEL:
                entries.append(_entry(cache_root, top, kind='other', prunable=False))
                continue
            if not os.path.isdir(extended_path(top)) or os.path.islink(extended_path(top)):
                entries.append(_entry(cache_root, top, kind='other', prunable=False))
                continue
            for child in sorted((top / name for name in os.listdir(extended_path(top))), key=lambda p: p.name):
                rel = child.relative_to(cache_root).as_posix()
                if os.path.isdir(extended_path(child)) and not os.path.islink(extended_path(child)) and child.name.startswith('.'):
                    entries.append(_entry(cache_root, child, kind='staging', costume_id=top.name,
                                          run_id=child.name, prunable=True))
                    continue
                entries.append(_entry(cache_root, child, kind='work_cache', costume_id=top.name,
                                      run_id=child.name if os.path.isdir(extended_path(child)) else None, prunable=True))
    entries.sort(key=lambda e: e['path'])
    by_kind = {}
    for e in entries:
        slot = by_kind.setdefault(e['kind'], {'entries': 0, 'apparent_bytes': 0,
                                              'allocated_bytes': 0, 'file_count': 0})
        slot['entries'] += 1
        slot['apparent_bytes'] += e['apparent_bytes']
        slot['allocated_bytes'] += e['allocated_bytes']
        slot['file_count'] += e['file_count']
    return {
        'schema_version': CACHE_ENTRY_SCHEMA_VERSION,
        'operation': 'cache-info',
        'workspace': str(ws),
        'cache_root': str(cache_root),
        'exists': cache_root.is_dir(),
        'entry_count': len(entries),
        'apparent_bytes': sum(e['apparent_bytes'] for e in entries),
        'allocated_bytes': sum(e['allocated_bytes'] for e in entries),
        'file_count': sum(e['file_count'] for e in entries),
        'by_kind': {k: by_kind[k] for k in sorted(by_kind)},
        'entries': entries,
    }


def _select(entries: list[dict], *, costume_id: str | None, run_id: str | None) -> list[dict]:
    out = []
    for e in entries:
        if not e.get('prunable'):
            continue
        if costume_id is not None and e.get('costume_id') != costume_id:
            continue
        if run_id is not None and e.get('run_id') != run_id:
            continue
        out.append(e)
    return out


def cache_prune(workspace=None, *, apply: bool = False, costume_id: str | None = None,
                run_id: str | None = None) -> dict:
    """Report or delete selected regenerable workspace cache entries.

    Dry-run is the default; deletion requires apply=True (CLI --apply).
    """
    ws = Path(workspace_root(workspace))
    cache_root = ws / 'cache'
    if os.path.islink(extended_path(cache_root)):
        raise CliUsageError(f'refusing to prune cache root symlink: {cache_root}')
    info = cache_info(workspace)
    candidates = _select(info['entries'], costume_id=costume_id, run_id=run_id)
    deleted = []
    freed_apparent = 0
    freed_allocated = 0
    if apply:
        cache_resolved = cache_root.resolve()
        for e in candidates:
            target = cache_root / e['path']
            if not (target == cache_root or cache_root in target.parents):
                raise ToolExecutionError(f'refusing cache prune outside cache root: {target}')
            try:
                target_os = extended_path(target)
                if os.path.isdir(target_os) and not os.path.islink(target_os):
                    remove_tree(target)
                elif os.path.exists(target_os) or os.path.islink(target_os):
                    os.unlink(target_os)
                deleted.append(e['path'])
                freed_apparent += e['apparent_bytes']
                freed_allocated += e['allocated_bytes']
            except OSError as exc:
                raise ToolExecutionError(f'failed to delete cache path {target}: {exc}') from exc
        # Remove empty per-costume parent directories, but never the cache root itself.
        if os.path.isdir(extended_path(cache_root)):
            for parent in sorted((cache_root / name for name in os.listdir(extended_path(cache_root))
                                  if os.path.isdir(extended_path(cache_root / name))
                                  and not os.path.islink(extended_path(cache_root / name))),
                                 key=lambda p: p.name):
                try:
                    if not os.listdir(extended_path(parent)):
                        os.rmdir(extended_path(parent))
                except OSError:
                    pass
    dry_run = not apply
    candidates_public = [
        {k: e[k] for k in ('path', 'kind', 'costume_id', 'run_id', 'apparent_bytes',
                           'allocated_bytes', 'file_count')}
        for e in candidates
    ]
    return {
        'schema_version': CACHE_ENTRY_SCHEMA_VERSION,
        'operation': 'cache-prune',
        'dry_run': dry_run,
        'mode': 'DRY_RUN' if dry_run else 'APPLY',
        'workspace': str(ws),
        'cache_root': str(cache_root),
        'filters': {'costume_id': costume_id, 'run_id': run_id},
        'candidate_count': len(candidates),
        'reclaimable_apparent_bytes': sum(e['apparent_bytes'] for e in candidates),
        'reclaimable_allocated_bytes': sum(e['allocated_bytes'] for e in candidates),
        'candidates': candidates_public,
        'deleted': deleted,
        'deleted_count': len(deleted),
        'freed_apparent_bytes': freed_apparent,
        'freed_allocated_bytes': freed_allocated,
        'status': 'DRY_RUN' if dry_run else 'PASSED',
    }
