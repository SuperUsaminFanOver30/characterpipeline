"""Deterministic source manifests, tool identities, and cached binary hashing."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from character_pipeline.core.util import ROOT, read_json, write_json, sha256_file, json_hash, workspace_root, resolve_config_path, resource_path, pipeline_source_dir
from character_pipeline.core.inspector_runtime import inspector_package_dir, inspector_source_files

TOOL_HASH_CACHE_SCHEMA_VERSION = 1
SOURCE_MANIFEST_SCHEMA_VERSION = 1


class ToolHashCache:
    """Workspace-local cache of immutable tool hashes keyed by file metadata."""

    def __init__(self, workspace=None, path=None):
        self.path = Path(path) if path is not None else workspace_root(workspace) / 'cache' / 'tool_hash_cache.json'
        self.entries = {}
        self._dirty = False
        if self.path.is_file():
            try:
                data = read_json(self.path)
                if (isinstance(data, dict)
                        and data.get('schema_version') == TOOL_HASH_CACHE_SCHEMA_VERSION
                        and isinstance(data.get('entries'), dict)):
                    self.entries = data['entries']
            except Exception:
                self.entries = {}

    @staticmethod
    def _metadata(path: Path) -> dict:
        st = Path(path).stat()
        return {'st_dev': int(st.st_dev), 'st_ino': int(st.st_ino),
                'st_size': int(st.st_size), 'st_mtime_ns': int(st.st_mtime_ns)}

    def sha256_file(self, path) -> str:
        p = Path(path)
        if not p.is_file():
            return f'MISSING:{p}'
        key = str(p.resolve())
        try:
            meta = self._metadata(p)
        except OSError:
            return f'MISSING:{p}'
        entry = self.entries.get(key)
        if (isinstance(entry, dict)
                and all(entry.get(k) == v for k, v in meta.items())
                and isinstance(entry.get('sha256'), str)):
            return entry['sha256']
        digest = sha256_file(p)
        base = entry if isinstance(entry, dict) else {}
        base.update(meta)
        base['sha256'] = digest
        self.entries[key] = base
        self._dirty = True
        return digest

    def dotnet_version(self, path: Path) -> str:
        p = Path(path)
        if not p.is_file():
            return f'MISSING:{p}'
        key = str(p.resolve())
        try:
            meta = self._metadata(p)
        except OSError:
            return f'MISSING:{p}'
        entry = self.entries.get(key)
        if (isinstance(entry, dict)
                and all(entry.get(k) == v for k, v in meta.items())
                and isinstance(entry.get('version'), str)):
            return entry['version']
        try:
            cp = subprocess.run([str(p), '--version'], capture_output=True, text=True, timeout=30, check=False)
            version = cp.stdout.strip() if cp.returncode == 0 else f'ERROR:{cp.returncode}'
        except Exception as exc:
            version = f'ERROR:{type(exc).__name__}'
        base = entry if isinstance(entry, dict) else {}
        base.update(meta)
        base['version'] = version
        self.entries[key] = base
        self._dirty = True
        return version

    def save(self):
        if not self._dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json(self.path, {'schema_version': TOOL_HASH_CACHE_SCHEMA_VERSION,
                               'entries': self.entries})
        self._dirty = False


def _rel_to_root(path: Path, root: Path = ROOT) -> str:
    p = Path(path).resolve()
    try:
        return p.relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(p)


def file_group_hash(paths) -> str:
    entries = []
    for p in sorted((Path(x) for x in paths), key=lambda item: _rel_to_root(item)):
        if p.is_file():
            entries.append({'path': _rel_to_root(p), 'sha256': sha256_file(p)})
    return json_hash(entries)


class SourceManifest:
    """Imported-bundle content manifest plus separate ignored-bundle presence."""

    def __init__(self, source_root: str, shared_shader_root: str,
                 imported_bundles: dict, shared_shader_bundles: dict,
                 ignored_bundles_present: dict):
        self.source_root = source_root
        self.shared_shader_root = shared_shader_root
        self.imported_bundles = imported_bundles
        self.shared_shader_bundles = shared_shader_bundles
        self.ignored_bundles_present = ignored_bundles_present

    def to_dict(self) -> dict:
        return {
            'schema_version': SOURCE_MANIFEST_SCHEMA_VERSION,
            'source_root': self.source_root,
            'shared_shader_root': self.shared_shader_root,
            'imported_bundles': self.imported_bundles,
            'shared_shader_bundles': self.shared_shader_bundles,
            'ignored_bundles_present': self.ignored_bundles_present,
        }

    def digest(self) -> str:
        return json_hash(self.to_dict())

    def input_hashes(self) -> dict:
        out = {}
        for rec in list(self.imported_bundles.values()) + list(self.shared_shader_bundles.values()):
            if 'sha256' in rec:
                out[rec['relative_path']] = rec['sha256']
        return {k: out[k] for k in sorted(out)}


def build_source_manifest(cfg: dict, *, root: Path = ROOT) -> SourceManifest:
    source_rel = cfg['source']['source_root']
    source_root = resolve_config_path(source_rel, config_path=cfg.get('_path'), legacy_root=root).resolve()
    expected = sorted(cfg['source'].get('expected_bundles')
                      or (cfg['source'].get('bundle_roles') or {}).keys())
    imported = {}
    for name in expected:
        p = source_root / name
        if p.is_file():
            imported[name] = {'relative_path': _rel_to_root(p, root),
                              'size_bytes': p.stat().st_size,
                              'sha256': sha256_file(p)}
        else:
            imported[name] = {'relative_path': _rel_to_root(p, root), 'missing': True}
    shared_rel = cfg['source']['shared_shader_root']
    shared_root = resolve_config_path(shared_rel, config_path=cfg.get('_path'), legacy_root=root).resolve()
    shared = {}
    for p in sorted(shared_root.rglob('*.unity3d')):
        name = p.relative_to(shared_root).as_posix()
        shared[name] = {'relative_path': _rel_to_root(p, root),
                        'size_bytes': p.stat().st_size,
                        'sha256': sha256_file(p)}
    ignored_presence = {
        name: (source_root / name).is_file()
        for name in sorted((cfg['source'].get('ignored_bundles') or {}).keys())
    }
    return SourceManifest(_rel_to_root(source_root, root), _rel_to_root(shared_root, root),
                          imported, shared, ignored_presence)


def _pipeline_code_files(code_dir: Path) -> list[Path]:
    base = Path(code_dir)
    files = []
    src_dir = base / 'src'
    if src_dir.is_dir():
        files.extend(src_dir.rglob('*.py'))
        # Packaged resources live under src/character_pipeline/resources/templates.
        resource_templates = src_dir / 'character_pipeline' / 'resources' / 'templates'
        files.extend(p for p in resource_templates.rglob('*') if p.is_file())
        legacy_templates = base / 'templates'
        if legacy_templates.is_dir() and not legacy_templates.is_symlink():
            files.extend(p for p in legacy_templates.rglob('*') if p.is_file())
    else:
        # Installed package directory (no enclosing project root).
        files.extend(base.rglob('*.py'))
        resource_templates = base / 'resources' / 'templates'
        files.extend(p for p in resource_templates.rglob('*') if p.is_file())
    return [p for p in files
            if p.is_file() and '__pycache__' not in p.parts and p.suffix not in ('.pyc', '.pyo')]


_NON_RUNTIME_BLENDER_TEMPLATE_RELS = {
    'blender/integration/integration_validator.py',
    'blender/integration/material_reconstruction.py',
    'blender/integration/rendering.py',
}


def _is_non_runtime_template(rel: str) -> bool:
    marker = 'resources/templates/'
    if marker in rel:
        rel = rel.split(marker, 1)[1]
    elif rel.startswith('templates/'):
        rel = rel[len('templates/'):]
    return rel in _NON_RUNTIME_BLENDER_TEMPLATE_RELS


def pipeline_code_hashes(code_dir: Path) -> dict:
    base = Path(code_dir)
    code = {}
    for p in sorted(set(_pipeline_code_files(base))):
        try:
            rel = p.relative_to(base).as_posix()
        except ValueError:
            rel = p.as_posix()
        if _is_non_runtime_template(rel):
            continue
        code[rel] = sha256_file(p)
    return code


def pipeline_code_digest(code_dir: Path | None = None) -> str:
    return json_hash(pipeline_code_hashes(Path(code_dir) if code_dir is not None else pipeline_source_dir()))


def inspector_identity() -> str:
    """Hash the bundled inspector package shipped inside character_pipeline."""
    root = inspector_package_dir()
    entries = [
        {'path': p.relative_to(root).as_posix(), 'sha256': sha256_file(p)}
        for p in inspector_source_files()
    ]
    return json_hash(entries)


def blender_geometry_templates_hash() -> str:
    root = resource_path('templates/blender')
    files = [
        root / 'blender_combined_import.py',
        root / 'combine_character.py',
        root / 'blender_import_combine.py',
        root / 'validate_integrated_fbx.py',
        root / 'report_utils.py',
    ]
    files += list((root / 'integration').rglob('*.py'))
    return file_group_hash(files)


def shader_templates_hash(cfg: dict) -> str:
    root = resolve_config_path(cfg['tools']['shader_template_dir'],
                               config_path=cfg.get('_path'), legacy_root=ROOT)
    return file_group_hash(root.rglob('*'))


def cs_templates_hash(cfg: dict) -> str:
    root = resolve_config_path(cfg['tools']['cs_template_dir'],
                               config_path=cfg.get('_path'), legacy_root=ROOT)
    return file_group_hash(root.rglob('*'))


def assetstudio_identity(cfg: dict, cache: ToolHashCache) -> str:
    exe = resolve_config_path(cfg['tools']['assetstudio_executable'],
                              config_path=cfg.get('_path'), legacy_root=ROOT)
    if not exe.is_file():
        return f'MISSING:{cfg["tools"]["assetstudio_executable"]}'
    files = {}
    for p in sorted(exe.parent.iterdir(), key=lambda item: item.name):
        if p.is_file():
            files[p.name] = cache.sha256_file(p)
    return json_hash({'executable': exe.name, 'files': files})


def dotnet_identity(cfg: dict, cache: ToolHashCache) -> str:
    root = resolve_config_path(cfg['tools']['dotnet_root'],
                               config_path=cfg.get('_path'), legacy_root=ROOT)
    exe = root / ('dotnet.exe' if os.name == 'nt' else 'dotnet')
    if not exe.is_file():
        return f'MISSING:{root}'
    return json_hash({
        'root': _rel_to_root(root),
        'executable_sha256': cache.sha256_file(exe),
        'version': cache.dotnet_version(exe),
    })


def blender_primary_identity(cfg: dict, cache: ToolHashCache) -> str:
    p = resolve_config_path(cfg['blender']['primary_executable'],
                            config_path=cfg.get('_path'), legacy_root=ROOT)
    return cache.sha256_file(p) if p.is_file() else f'MISSING:{p}'


def tool_identities(cfg: dict, *, cache: ToolHashCache | None = None,
                    include_pipeline_code: bool = False, save: bool = True) -> dict:
    own_cache = cache is None
    cache = cache or ToolHashCache()
    result = {
        'assetstudio': assetstudio_identity(cfg, cache),
        'dotnet': dotnet_identity(cfg, cache),
        'blender_primary': blender_primary_identity(cfg, cache),
        'unity_bundle_inspector': inspector_identity(),
        'blender_geometry_templates': blender_geometry_templates_hash(),
        'shader_templates': shader_templates_hash(cfg),
        'cs_templates': cs_templates_hash(cfg),
    }
    if include_pipeline_code:
        result['pipeline_code'] = pipeline_code_digest()
    if save and (own_cache or cache._dirty):
        cache.save()
    return result
