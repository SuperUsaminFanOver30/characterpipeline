"""Cross-process advisory project locks and target-state fingerprints."""
from __future__ import annotations

import errno
import hashlib
import json
import os
import socket
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

if os.name == 'nt':
    import msvcrt
    _LOCK_BACKEND = 'msvcrt'
elif os.name == 'posix':
    import fcntl
    _LOCK_BACKEND = 'flock'
else:
    _LOCK_BACKEND = None

from character_pipeline.core.util import ROOT, sha256_file, json_hash, workspace_root
from character_pipeline.core.errors import ToolExecutionError

LOCK_SCHEMA_VERSION = 1
UNITY_IGNORED_STATE_DIRS = {
    'Library', 'Temp', 'Logs', 'UserSettings', 'obj', '.git',
    'MemoryCaptures', 'Recordings', '.vs',
}


class ProjectLockError(ToolExecutionError):
    def __init__(self, message, *, target=None, lock_path=None, operation=None, holder=None):
        super().__init__(message)
        self.target = target
        self.lock_path = lock_path
        self.operation = operation
        self.holder = holder


def lock_path_for(target, workspace=None) -> Path:
    """Persistent lock path outside the target project (never drift-tracked)."""
    resolved = str(Path(target).resolve())
    digest = hashlib.sha256(resolved.encode('utf-8')).hexdigest()
    return workspace_root(workspace) / 'locks' / f'{digest}.lock'


def _read_holder(lock_path: Path):
    try:
        data = json.loads(lock_path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _is_lock_busy(exc: OSError) -> bool:
    if isinstance(exc, BlockingIOError):
        return True
    if getattr(exc, 'winerror', None) in (33, 36):
        return True
    code = getattr(exc, 'errno', None)
    busy_codes = {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK}
    if hasattr(errno, 'EDEADLK'):
        busy_codes.add(errno.EDEADLK)
    return code in busy_codes


LOCK_BYTE_OFFSET = 4096


def _try_acquire_lock(fd: int) -> None:
    if _LOCK_BACKEND == 'flock':
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    elif _LOCK_BACKEND == 'msvcrt':
        # Lock a reserved byte far beyond the JSON metadata so Windows byte-range
        # locking cannot hide the metadata from readers while the lock is held.
        os.lseek(fd, LOCK_BYTE_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        raise ProjectLockError(
            'project locking is unsupported on this platform '
            f'(os.name={os.name!r}; need POSIX fcntl.flock or Windows msvcrt.locking)')


def _release_lock(fd: int) -> None:
    if _LOCK_BACKEND == 'flock':
        fcntl.flock(fd, fcntl.LOCK_UN)
    elif _LOCK_BACKEND == 'msvcrt':
        os.lseek(fd, LOCK_BYTE_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


@contextmanager
def project_lock(target, operation, *, workspace=None, timeout: float = 0.0):
    """Hold an exclusive advisory flock for target for the duration of the block.

    Lock files are persistent and never unlinked: unlinking a flock-ed file lets
    another process recreate a new inode while old holders still reference the old one.
    """
    resolved = Path(target).resolve()
    if _LOCK_BACKEND is None:
        _try_acquire_lock(-1)
    lock_path = lock_path_for(resolved, workspace=workspace)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o644)
    acquired = False
    deadline = time.monotonic() + max(0.0, float(timeout))
    try:
        while True:
            try:
                _try_acquire_lock(fd)
                acquired = True
                break
            except ProjectLockError:
                raise
            except OSError as exc:
                if not _is_lock_busy(exc):
                    raise
                if time.monotonic() >= deadline:
                    holder = _read_holder(lock_path)
                    detail = ''
                    if holder:
                        detail = (f" (pid={holder.get('pid')}, host={holder.get('host')}, "
                                  f"operation={holder.get('operation')})")
                    raise ProjectLockError(
                        f'project busy: {resolved} is locked by another character_pipeline process'
                        f'{detail}; close the other operation and retry.',
                        target=str(resolved), lock_path=str(lock_path),
                        operation=operation, holder=holder)
                time.sleep(0.05)
        metadata = {
            'schema_version': LOCK_SCHEMA_VERSION,
            'pid': os.getpid(),
            'host': socket.gethostname(),
            'operation': operation,
            'target': str(resolved),
            'acquired_at': datetime.now(timezone.utc).isoformat(),
        }
        payload = json.dumps(metadata, sort_keys=True).encode('utf-8') + b'\n'
        os.lseek(fd, 0, os.SEEK_SET)
        view = memoryview(payload)
        written = 0
        while written < len(payload):
            written += os.write(fd, view[written:])
        os.ftruncate(fd, len(payload))
        os.fsync(fd)
        yield metadata
    finally:
        if acquired:
            try:
                _release_lock(fd)
            except OSError:
                pass
        os.close(fd)


def target_state_digest(root: Path, *, ignore_top_dirs=None, ignore_prefixes=(), ignore_suffixes=('.tmp',)) -> str:
    """Content digest of target files used to detect changes during precompute."""
    root = Path(root).resolve()
    ignore_top = set(ignore_top_dirs or ())
    prefixes = tuple(str(p).strip('/') for p in ignore_prefixes if p)
    suffixes = tuple(ignore_suffixes)
    entries = []
    if root.is_dir():
        for p in sorted(root.rglob('*')):
            if not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            parts = rel.split('/')
            if parts and parts[0] in ignore_top:
                continue
            if any(rel == pref or rel.startswith(pref + '/') for pref in prefixes):
                continue
            if any(rel.endswith(suffix) for suffix in suffixes):
                continue
            entries.append({'path': rel, 'size': p.stat().st_size, 'sha256': sha256_file(p)})
    return json_hash({'schema_version': 1, 'root': str(root), 'files': entries})
