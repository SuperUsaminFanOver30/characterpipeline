from __future__ import annotations
import atexit, functools, hashlib, json, os, re, shlex, shutil, signal, subprocess, sys, tempfile, time, uuid
from importlib import resources as importlib_resources
from pathlib import Path

IS_WINDOWS = os.name == 'nt'


def _windows_extended_path_str(path_str: str) -> str:
    r"""Return a Windows extended-length path string (\\?\...) for long-path APIs."""
    s = str(path_str)
    if s.startswith('\\\\?\\') or s.startswith('\\\\.\\'):
        return s
    if s.startswith('\\\\'):
        return '\\\\?\\UNC\\' + s.lstrip('\\')
    return '\\\\?\\' + s


def extended_path(path) -> str:
    """Normalize a path for OS calls, using Windows extended-length prefix when needed."""
    s = os.fspath(path)
    if not IS_WINDOWS:
        return s
    if s.startswith('\\\\?\\') or s.startswith('\\\\.\\'):
        return s
    if not os.path.isabs(s):
        s = os.path.abspath(s)
    return _windows_extended_path_str(s)


def path_for_io(path) -> Path:
    """Return a Path suitable for Python file APIs (extended prefix for long Windows paths)."""
    p = Path(path)
    if IS_WINDOWS and len(str(p)) >= 240:
        return Path(extended_path(p))
    return p


def read_text_path(path, encoding: str = 'utf-8') -> str:
    return path_for_io(path).read_text(encoding=encoding)


def write_text_path(path, text: str, encoding: str = 'utf-8') -> None:
    path_for_io(path).write_text(text, encoding=encoding)


def remove_tree(path, *, ignore_errors: bool = False) -> None:
    shutil.rmtree(extended_path(path), ignore_errors=ignore_errors)


def cleanup_tempdir(obj) -> None:
    """Best-effort cleanup of a TemporaryDirectory without masking active errors."""
    if obj is None:
        return
    try:
        remove_tree(obj.name, ignore_errors=True)
    except Exception:
        pass
    try:
        obj.cleanup()
    except Exception:
        pass

def _detect_repo_root() -> Path | None:
    here = Path(__file__).resolve()
    # Historical source checkout layout: <repo>/tools/character_pipeline/...
    for parent in here.parents:
        marker = parent / 'tools' / 'character_pipeline' / 'pyproject.toml'
        if marker.is_file() and (parent / 'tools' / 'character_pipeline' / 'src' / 'character_pipeline').is_dir():
            return parent
    # Standalone copied/extracted project layout: <root>/pyproject.toml + <root>/src/character_pipeline.
    for parent in here.parents:
        marker = parent / 'pyproject.toml'
        if marker.is_file() and (parent / 'src' / 'character_pipeline').is_dir():
            return parent
    return None

REPO_ROOT = _detect_repo_root()
# Source checkouts keep the historical repository-root base; installed packages
# fall back to the invocation directory rather than a bogus parents[4] prefix.
ROOT = REPO_ROOT or Path.cwd().resolve()
DEFAULT_WORKSPACE_REL = 'workspace'
WORKSPACE_ENV = 'CHARACTER_PIPELINE_WORKSPACE'
PACKAGE_NAME = (__package__ or 'character_pipeline').split('.', 1)[0]
_RESOURCE_EXTRACT_ROOT: Path | None = None


def package_resource(*parts):
    """Return an importlib.resources Traversable under the package resources dir."""
    node = importlib_resources.files(PACKAGE_NAME).joinpath('resources')
    for part in parts:
        for item in str(part).replace('\\', '/').split('/'):
            if item:
                node = node.joinpath(item)
    return node


def resource_text(*parts, encoding: str = 'utf-8') -> str:
    return package_resource(*parts).read_text(encoding=encoding)


def resource_bytes(*parts) -> bytes:
    return package_resource(*parts).read_bytes()


def resource_path(*parts) -> Path:
    """Return a real filesystem path for packaged resources loaded via importlib.resources."""
    global _RESOURCE_EXTRACT_ROOT
    node = package_resource(*parts)
    if isinstance(node, Path):
        return Path(node).resolve()
    # Zip-based importers expose Traversables rather than Paths; materialize once.
    if _RESOURCE_EXTRACT_ROOT is None:
        root = Path(tempfile.mkdtemp(prefix='character_pipeline_resources_'))
        atexit.register(shutil.rmtree, root, ignore_errors=True)
        def _copy_tree(src, dst):
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
                for child in src.iterdir():
                    _copy_tree(child, dst / child.name)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(src.read_bytes())
        _copy_tree(package_resource(), root)
        _RESOURCE_EXTRACT_ROOT = root
    return (_RESOURCE_EXTRACT_ROOT / Path(*[part for p in parts for part in str(p).split('/') if part])).resolve()


def resources_root() -> Path:
    return resource_path()


def templates_root() -> Path:
    return resource_path('templates')


def pipeline_source_dir() -> Path:
    if REPO_ROOT is not None:
        candidate = REPO_ROOT / 'tools' / 'character_pipeline'
        if (candidate / 'pyproject.toml').is_file() and (candidate / 'src' / 'character_pipeline').is_dir():
            return candidate
        if (REPO_ROOT / 'pyproject.toml').is_file() and (REPO_ROOT / 'src' / 'character_pipeline').is_dir():
            return REPO_ROOT
    return Path(__file__).resolve().parents[1]

def workspace_root(override=None) -> Path:
    """Resolve the configurable workspace root.

    Priority: explicit override > CHARACTER_PIPELINE_WORKSPACE env > <repo>/workspace.
    User-supplied relative paths resolve against the caller's cwd; the built-in
    default remains repository-root relative.
    """
    if override is not None and str(override) != '':
        return resolve_user_path(override)
    env = os.environ.get(WORKSPACE_ENV)
    if env:
        return resolve_user_path(env)
    return (ROOT / DEFAULT_WORKSPACE_REL).resolve()

def ensure_workspace(root: Path, *subdirs) -> Path:
    root = Path(root)
    for sub in ('configs', 'projects', 'runs', 'cache', 'research', 'history') + tuple(subdirs):
        if sub:
            (root / sub).mkdir(parents=True, exist_ok=True)
    return root

def resolve_user_path(path) -> Path:
    """Resolve a user-supplied path against the caller's current working directory.

    Built-in defaults and stored config/template paths are resolved by
    resolve_config_path; CLI/user arguments use this helper.
    """
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    return p.resolve()


def _config_file_path(config_path) -> Path | None:
    if config_path is None:
        return None
    p = Path(config_path).expanduser()
    if not p.is_absolute():
        p = ROOT / p
    return p.resolve()


def _path_with_windows_exe(path: Path) -> Path:
    if IS_WINDOWS and not path.suffix and path.suffix.lower() != '.exe':
        return path.with_name(path.name + '.exe')
    return path


def _candidate_variants(path: Path) -> list[Path]:
    out = [path]
    exe = _path_with_windows_exe(path)
    if exe != path:
        out.append(exe)
    return out


def resolve_config_path(path_value, *, config_path=None, base_dir=None,
                        legacy_root: Path | None = ROOT) -> Path:
    """Resolve a tool/template path from a config.

    Absolute paths are returned unchanged (on Windows an extensionless existing
    sibling with ``.exe`` is selected). Relative paths are resolved against the
    config file's directory first (or explicit base_dir), never assuming the
    repository root. Historical configs that stored repository-root-relative
    paths still fall back to legacy_root when the config-relative path does not
    exist; the legacy root AssetStudioModCli symlink path also maps to
    tools/AssetStudioModCli when present.
    """
    raw = str(path_value)
    p = Path(raw).expanduser()
    if p.is_absolute():
        for variant in _candidate_variants(p):
            if variant.exists():
                return variant.resolve()
        return p.resolve()
    bases = []
    if base_dir is not None:
        bases.append(Path(base_dir).resolve())
    cfp = _config_file_path(config_path)
    if cfp is not None:
        bases.append(cfp.parent)
    candidates = []
    for base in bases:
        for variant in _candidate_variants(base / p):
            cand = variant.resolve()
            candidates.append(cand)
            if cand.exists():
                return cand
    legacy_bases = []
    if legacy_root is not None:
        legacy_bases.append(Path(legacy_root).resolve())
    # Historical repository-root-relative AssetStudio path compatibility.
    if p.parts and p.parts[0] == 'AssetStudioModCli':
        for root in legacy_bases:
            for variant in _candidate_variants(root / 'tools' / p):
                alias = variant.resolve()
                candidates.append(alias)
                if alias.exists():
                    return alias
    for root in legacy_bases:
        for variant in _candidate_variants(root / p):
            cand = variant.resolve()
            candidates.append(cand)
            if cand.exists():
                return cand
    # Packaged templates moved under character_pipeline/resources/templates; keep
    # historical repo-relative config paths working in installed wheels.
    packaged_parts = None
    if len(p.parts) >= 4 and p.parts[:3] == ('tools', 'character_pipeline', 'templates'):
        packaged_parts = p.parts[3:]
    elif p.parts and p.parts[0] == 'templates':
        packaged_parts = p.parts[1:]
    if packaged_parts:
        packaged = resource_path('templates', *packaged_parts)
        candidates.append(packaged)
        if packaged.exists():
            return packaged
    # Self-contained fallback: the default shared shader root ('shaders') may not
    # exist in a standalone/local checkout without game data. Reference the packaged
    # shader template directory rather than failing on a missing config-provided path.
    if p.as_posix() in ('shaders', './shaders'):
        packaged_templates = resource_path('templates', 'shaders')
        candidates.append(packaged_templates)
        if packaged_templates.is_dir():
            return packaged_templates
    # Bare executable names may be supplied by the user's PATH (for example a
    # relative/override 'blender' or 'AssetStudioModCLI' config value).
    if len(p.parts) == 1:
        for which_name in ([raw, raw + '.exe'] if IS_WINDOWS and not p.suffix else [raw]):
            found = shutil.which(which_name)
            if found:
                resolved = Path(found).resolve()
                if resolved not in candidates:
                    candidates.append(resolved)
                return resolved
    if candidates:
        return candidates[0]
    return (Path.cwd() / p).resolve()


def assetstudio_env(cfg: dict) -> dict:
    """Environment for AssetStudio: DOTNET_ROOT plus POSIX-only LD_PRELOAD."""
    tools = cfg.get('tools') or {}
    env = {'DOTNET_ROOT': str(resolve_config_path(tools.get('dotnet_root', ''),
                                                   config_path=cfg.get('_path'), legacy_root=ROOT))}
    preload = tools.get('fbx_zlib_preload')
    if not IS_WINDOWS and isinstance(preload, str) and preload.strip():
        env['LD_PRELOAD'] = str(resolve_config_path(preload, config_path=cfg.get('_path'),
                                                    legacy_root=ROOT))
    return env


def resolve_config_source_root(cfg: dict, key: str = 'source_root') -> Path:
    """Resolve cfg['source'][key] against the config location, then repo/cwd root.

    Source roots may be absolute, config-relative, or legacy repository-root
    relative. Relative paths never assume a fixed '<repo>/tools/character_pipeline'
    layout.
    """
    value = cfg['source'][key]
    return resolve_config_path(value, config_path=cfg.get('_path'), legacy_root=ROOT)


def resolve_tool_path(cfg: dict, key: str, *, section: str = 'tools') -> Path:
    """Resolve cfg[section][key] using the config file as the relative base.

    Deprecated compatibility helper; retained for external callers.
    """
    value = cfg[section][key]
    return resolve_config_path(value, config_path=cfg.get('_path'))

def source_bundle_files(source_root: Path) -> list[Path]:
    """Return only .unity3d source bundles directly under a costume source root.

    Deprecated compatibility helper; retained for external callers.
    """
    root = Path(source_root)
    if root.is_file():
        return [root] if root.suffix == '.unity3d' else []
    if not root.is_dir():
        return []
    return sorted(root.glob('*.unity3d'), key=lambda p: p.name)


def source_ignored_files(source_root: Path) -> list[str]:
    """List non-.unity3d files that source scanning deliberately ignores."""
    root = Path(source_root)
    if not root.is_dir():
        return []
    return sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob('*')
        if p.is_file() and p.suffix != '.unity3d'
    )


def source_needs_clean_selection(source_root: Path, bundle_names) -> bool:
    """True when the source root contains anything besides the selected bundles."""
    root = Path(source_root)
    names = sorted(bundle_names)
    all_bundles = sorted(p.name for p in root.glob('*.unity3d'))
    all_entries = sorted(p.name for p in root.iterdir())
    return names != all_bundles or all_entries != all_bundles


def prepare_selected_source(source_root: Path, bundle_names, selection_dir: Path) -> Path:
    """Return a directory containing only the selected .unity3d source bundles.

    If all bundles are selected and the source root contains no other files or
    directories, the original source root is returned unchanged (read-only).
    Otherwise hardlinks (or copies as fallback) are placed in the caller-provided
    selection directory so non-bundle files (for example card.json) and ignored
    bundles are never passed to AssetStudio/inspector directory extraction.
    """
    root = Path(source_root)
    names = sorted(bundle_names)
    if not source_needs_clean_selection(root, names):
        return root
    selection_dir = Path(selection_dir)
    if selection_dir.exists():
        remove_tree(selection_dir)
    selection_dir.mkdir(parents=True)
    for name in names:
        src = root / name
        dst = selection_dir / name
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
    return selection_dir

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path_for_io(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

READ_RETRY_ATTEMPTS = 40
READ_RETRY_BACKOFF_SECONDS = 0.01

ATOMIC_REPLACE_ATTEMPTS = 50
ATOMIC_REPLACE_BACKOFF_SECONDS = 0.01


def _retry_sleep(attempt: int, base_seconds: float, cap: float = 0.1) -> None:
    # Small deterministic jitter avoids lock-step retries under contention.
    jitter = (uuid.uuid4().int % 1000) / 1000.0
    time.sleep(min(base_seconds * (attempt + 1), cap) * (0.75 + 0.25 * jitter))


def read_json(path: Path):
    raw_path = Path(path)
    for attempt in range(READ_RETRY_ATTEMPTS):
        try:
            return json.loads(read_text_path(raw_path, encoding="utf-8-sig"))
        except OSError as exc:
            if attempt + 1 >= READ_RETRY_ATTEMPTS or not _is_replace_retryable(exc):
                raise
            _retry_sleep(attempt, READ_RETRY_BACKOFF_SECONDS)


def _is_replace_retryable(exc: BaseException) -> bool:
    if not isinstance(exc, OSError):
        return False
    if getattr(exc, 'winerror', None) in (5, 32):
        return True
    return isinstance(exc, PermissionError)


def write_bytes_atomic(path: Path, data: bytes) -> None:
    path = Path(path); path_for_io(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp')
    try:
        with open(extended_path(tmp), 'wb') as fh:
            fh.write(data)
        for attempt in range(ATOMIC_REPLACE_ATTEMPTS):
            try:
                os.replace(extended_path(tmp), extended_path(path))
                break
            except OSError as exc:
                if attempt + 1 >= ATOMIC_REPLACE_ATTEMPTS or not _is_replace_retryable(exc):
                    raise
                _retry_sleep(attempt, ATOMIC_REPLACE_BACKOFF_SECONDS)
    finally:
        try:
            os.unlink(extended_path(tmp))
        except OSError:
            pass


def write_json(path: Path, value, *, sort_keys=True) -> None:
    text = json.dumps(value, indent=2, sort_keys=sort_keys, ensure_ascii=False) + "\n"
    write_bytes_atomic(path, text.encode("utf-8"))

def write_text(path: Path, text: str) -> None:
    path = Path(path); path_for_io(path).parent.mkdir(parents=True, exist_ok=True)
    write_text_path(path, text, encoding="utf-8")

def stable_guid(seed: str, name: str) -> str:
    return hashlib.md5(f"{seed}::{name}".encode("utf-8")).hexdigest()

SUBPROCESS_OUTPUT_TAIL_BYTES = 64 * 1024
SUBPROCESS_MAX_WARNING_LINES = 1000
WARNING_LINE_RE = re.compile(r'\[(Warning|Error|Fatal)\]')
ANSI_ESCAPE_RE = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')
SPOOL_UNLINK_ATTEMPTS = 20
SPOOL_UNLINK_BACKOFF_SECONDS = 0.05
MAX_WARNING_LINE_CHARS = 4096


def strip_ansi_escapes(text: str) -> str:
    return ANSI_ESCAPE_RE.sub('', text)


def _normalize_captured_line(text: str, *, truncate: bool = False) -> str:
    cleaned = strip_ansi_escapes(text).replace('\x00', '')
    if truncate and len(cleaned) > MAX_WARNING_LINE_CHARS:
        cleaned = cleaned[-MAX_WARNING_LINE_CHARS:]
    return cleaned


def extract_warning_lines(result: dict) -> list[str]:
    """Return warning/error lines from a run_command result (bounded-tail fallback)."""
    if 'warning_lines' in result:
        return list(result.get('warning_lines') or [])
    text = (result.get('stdout') or '') + '\n' + (result.get('stderr') or '')
    out = []
    for ln in text.splitlines():
        cleaned = _normalize_captured_line(ln, truncate=True).strip()
        if WARNING_LINE_RE.search(cleaned):
            out.append(cleaned)
    return out


def _read_spool_summary(spool, *, tail_limit: int = SUBPROCESS_OUTPUT_TAIL_BYTES,
                        max_warnings: int = SUBPROCESS_MAX_WARNING_LINES) -> tuple[str, list[str]]:
    """Read a captured output spool once: bounded tail plus full-stream warning matches.

    ANSI escapes are stripped and ``\r`` progress updates are treated as logical
    line boundaries so a warning/error line cannot absorb the whole progress stream.
    """
    spool.flush()
    spool.seek(0)
    tail = bytearray()
    warnings = []
    line_buf = b''
    line_limit = 64 * 1024
    while True:
        chunk = spool.read(1 << 16)
        if not chunk:
            break
        tail.extend(chunk)
        if len(tail) > tail_limit:
            del tail[:len(tail) - tail_limit]
        data = line_buf + chunk
        lines = re.split(rb'[\r\n]', data)
        line_buf = lines.pop()
        if len(line_buf) > line_limit:
            line_buf = line_buf[-line_limit:]
        if len(warnings) < max_warnings:
            for raw in lines:
                if len(warnings) >= max_warnings:
                    break
                if not raw:
                    continue
                text = _normalize_captured_line(raw.decode('utf-8', errors='replace'), truncate=True)
                if WARNING_LINE_RE.search(text):
                    warnings.append(text)
    if line_buf and len(warnings) < max_warnings:
        text = _normalize_captured_line(line_buf.decode('utf-8', errors='replace'), truncate=True)
        if WARNING_LINE_RE.search(text):
            warnings.append(text)
    tail_text = strip_ansi_escapes(tail.decode('utf-8', errors='replace'))
    tail_text = tail_text.replace('\r\n', '\n').replace('\r', '\n')
    return tail_text, warnings


def _kill_process_group(proc) -> None:
    if os.name == 'posix':
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    elif os.name == 'nt':
        try:
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=10, check=False, creationflags=flags)
        except Exception:
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=10)
    except Exception:
        pass


def _unlink_spool(path: Path) -> None:
    p = Path(path)
    for attempt in range(SPOOL_UNLINK_ATTEMPTS):
        try:
            p.unlink()
            return
        except FileNotFoundError:
            return
        except OSError:
            if attempt + 1 >= SPOOL_UNLINK_ATTEMPTS:
                return
            time.sleep(SPOOL_UNLINK_BACKOFF_SECONDS)


def _write_command_log(log_path: Path, command: list[str], cwd: Path, *, exit_code,
                       timed_out: bool, duration: float, stdout_spool, stderr_spool,
                       spawn_error: Exception | None = None) -> None:
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    exit_label = 'TIMEOUT' if timed_out else (str(exit_code) if exit_code is not None else 'ERROR')
    header = (
        "COMMAND: " + " ".join(shlex.quote(c) for c in command) + "\n"
        f"WORKDIR: {cwd}\n"
        f"EXIT_CODE: {exit_label}\n"
        f"TIMED_OUT: {'true' if timed_out else 'false'}\n"
        f"DURATION_SECONDS: {duration:.3f}\n"
    )
    if spawn_error is not None:
        header += f"ERROR: {type(spawn_error).__name__}: {spawn_error}\n"
    with log_path.open('wb') as dst:
        dst.write((header + "\n--- STDOUT ---\n").encode('utf-8'))
        stdout_spool.flush(); stdout_spool.seek(0)
        while True:
            chunk = stdout_spool.read(1 << 16)
            if not chunk:
                break
            dst.write(chunk)
        dst.write(b"\n--- STDERR ---\n")
        stderr_spool.flush(); stderr_spool.seek(0)
        while True:
            chunk = stderr_spool.read(1 << 16)
            if not chunk:
                break
            dst.write(chunk)
        dst.write(b"\n")


def run_command(command, *, cwd: Path = ROOT, env: dict | None = None, log_path: Path | None = None, timeout: int = 1800) -> dict:
    command = [str(c) for c in command]
    env_out = os.environ.copy()
    if env:
        env_out.update(env)
    if log_path is not None:
        log_path = Path(log_path)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        spool_dir = log_path.parent
    else:
        spool_dir = None
    spool_paths = []
    def _make_spool():
        f = tempfile.NamedTemporaryFile(mode='w+b', dir=spool_dir, prefix='.cp_spool_', delete=False)
        spool_paths.append(Path(f.name))
        return f
    stdout_spool = _make_spool()
    stderr_spool = _make_spool()
    started = time.monotonic()
    proc = None
    returncode = None
    timed_out = False
    spawn_error = None
    stdout_tail = ''
    stderr_tail = ''
    warning_lines = []
    try:
        try:
            proc = subprocess.Popen(
                command, cwd=str(cwd), env=env_out, stdout=stdout_spool, stderr=stderr_spool,
                start_new_session=(os.name == 'posix'),
            )
        except Exception as exc:
            spawn_error = exc
            raise
        try:
            returncode = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_process_group(proc)
            returncode = proc.returncode
            raise
    finally:
        duration = time.monotonic() - started
        try:
            stdout_tail, stdout_warnings = _read_spool_summary(stdout_spool)
            stderr_tail, stderr_warnings = _read_spool_summary(stderr_spool)
            warning_lines = (stdout_warnings + stderr_warnings)[:SUBPROCESS_MAX_WARNING_LINES]
            if log_path is not None:
                _write_command_log(log_path, command, cwd, exit_code=returncode, timed_out=timed_out,
                                   duration=duration, stdout_spool=stdout_spool,
                                   stderr_spool=stderr_spool, spawn_error=spawn_error)
        finally:
            for spool in (stdout_spool, stderr_spool):
                try:
                    spool.close()
                except OSError:
                    pass
            for spool_path in spool_paths:
                _unlink_spool(spool_path)
    return {"command": command, "exit_code": returncode,
            "stdout": stdout_tail, "stderr": stderr_tail,
            "warning_lines": warning_lines, "timed_out": timed_out,
            "log": (log_path.relative_to(ROOT).as_posix() if log_path.is_relative_to(ROOT) else str(log_path)) if log_path else None}

def tree_manifest(root: Path, *, exclude_suffixes=(), exclude_names=(), exclude_dirs=()) -> dict:
    root = Path(root); files = {}
    if not root.exists():
        return files
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if any(f"/{d}/" in f"/{rel}" or rel.startswith(d + "/") for d in exclude_dirs):
            continue
        if p.name in exclude_names or any(rel.endswith(s) for s in exclude_suffixes):
            continue
        files[rel] = {"size": p.stat().st_size, "sha256": sha256_file(p)}
    return files

def json_hash(value) -> str:
    return sha256_bytes(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))

def tool_versions(cfg) -> dict:
    """Deprecated compatibility helper; retained for external callers."""
    return {"python": sys.version.split()[0], "blender_primary": cfg["blender"]["primary_executable"],
            "blender_secondary": cfg["blender"]["secondary_executable"],
            "assetstudio": cfg["tools"]["assetstudio_executable"]}


_ASCII_FORBIDDEN_BOUNDARY = frozenset(
    '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_.')
_TRIE_END = object()


def _forbidden_token_matches_at(text: str, start: int, token: str) -> bool:
    end = start + len(token)
    if text[start:end] != token:
        return False
    before = text[start - 1] if start > 0 else ''
    after = text[end] if end < len(text) else ''
    if token.isdigit():
        return not (before and before in _ASCII_FORBIDDEN_BOUNDARY) and not (
            after and after in _ASCII_FORBIDDEN_BOUNDARY)
    if before and before.isalnum():
        if not (before.islower() and token[0].isupper()):
            return False
    if after and after.isalnum():
        if not (token[-1].islower() and after.isupper()):
            return False
    return True


class ForbiddenTokenMatcher:
    """Precompiled boundary-exact matcher for a forbidden-token set.

    Keeps the exact semantics of ``contains_forbidden_token``: numeric tokens use
    explicit ASCII word/dot boundaries; other tokens use Unicode isalnum/islower/
    isupper CamelCase boundary rules, with a single combined regex search driving
    exact boundary verification through a token trie.
    """

    def __init__(self, tokens):
        self.tokens = tuple(tokens)
        self._unique = tuple(dict.fromkeys(t for t in self.tokens if t))
        self._root = {}
        for token in self._unique:
            node = self._root
            for ch in token:
                node = node.setdefault(ch, {})
            node[_TRIE_END] = token
        if self._unique:
            pattern = '|'.join(re.escape(t) for t in sorted(self._unique, key=lambda s: (-len(s), s)))
            self._pattern = re.compile(pattern)
        else:
            self._pattern = None

    def _candidates_at(self, text: str, start: int):
        node = self._root
        i = start
        n = len(text)
        while i < n:
            node = node.get(text[i])
            if node is None:
                return
            i += 1
            token = node.get(_TRIE_END)
            if token is not None:
                yield token

    def matches_any(self, text: str) -> bool:
        if self._pattern is None:
            return False
        pos = 0
        while True:
            match = self._pattern.search(text, pos)
            if match is None:
                return False
            start = match.start()
            for token in self._candidates_at(text, start):
                if _forbidden_token_matches_at(text, start, token):
                    return True
            pos = start + 1

    def matching_tokens(self, text: str) -> list[str]:
        if self._pattern is None:
            return []
        matched = set()
        pos = 0
        while True:
            match = self._pattern.search(text, pos)
            if match is None:
                break
            start = match.start()
            for token in self._candidates_at(text, start):
                if token not in matched and _forbidden_token_matches_at(text, start, token):
                    matched.add(token)
                    if len(matched) == len(self._unique):
                        break
            if len(matched) == len(self._unique):
                break
            pos = start + 1
        if not matched:
            return []
        return [token for token in self.tokens if token in matched]


@functools.lru_cache(maxsize=64)
def _compile_forbidden_tokens_cached(tokens: tuple[str, ...]) -> ForbiddenTokenMatcher:
    return ForbiddenTokenMatcher(tokens)


def compile_forbidden_token_matcher(tokens) -> ForbiddenTokenMatcher:
    return _compile_forbidden_tokens_cached(tuple(tokens))


def contains_forbidden_token(text: str, token: str) -> bool:
    """Return True if a forbidden token appears as a real token in text.

    Numeric folder-id tokens (e.g. 100485) require numeric boundaries so floats
    like 0.10048522 do not match. Alphabetic tokens require word/CamelCase
    boundaries so a token such as "Shin" does not match "Shine", while
    "Kamiya" still matches CamelCase "KamiyaNao".
    """
    if not token:
        return False
    if token.isdigit():
        return re.search(r'(?<![0-9A-Za-z_.])' + re.escape(token) + r'(?![0-9A-Za-z_.])', text) is not None
    start = 0
    while True:
        idx = text.find(token, start)
        if idx < 0:
            return False
        before = text[idx - 1] if idx > 0 else ''
        after = text[idx + len(token)] if idx + len(token) < len(text) else ''
        after_ok = True
        if after and after.isalnum():
            # Allow CamelCase continuation only when boundary is lower->Upper
            after_ok = token[-1].islower() and after.isupper()
        before_ok = True
        if before and before.isalnum():
            before_ok = before.islower() and token[0].isupper()
        if before_ok and after_ok:
            return True
        start = idx + 1
