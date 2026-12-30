"""Shared payload definitions, GUIDs and folder manifest helpers."""
from __future__ import annotations

import re
from pathlib import Path

from character_pipeline.add.unity_emit import CGINC_META, CS_META, FOLDER_META, NATIVE_META, SHADER_META, render_shared_controller_cs
from character_pipeline.core.util import ROOT, json_hash, read_json, resolve_config_path, resolve_user_path, stable_guid, write_text
from character_pipeline.shared.shared_common import DEFAULT_SHARED_TEMPLATES, SHARED_CODE_ROOT, SHARED_MANIFEST, SHARED_NAMESPACE, SHARED_PAYLOAD_VERSION, SharedProjectError, _fail, _sha_bytes

def shared_costume_id(cfg: dict) -> str:
    # The schema has no shared_id override keys; the ID is always derived from
    # character/costume slugs (stable when Base is toggled) to keep ownership explicit.
    explicit = f"{cfg['character']['slug']}_{cfg['costume']['slug']}".replace('-', '_')
    if not re.fullmatch(r'[a-z0-9_]+', explicit):
        _fail(f'invalid shared costume id {explicit!r}: must match [a-z0-9_]+')
    if explicit.startswith('characterpipeline') or explicit in {'assets', 'characters'}:
        _fail(f'reserved shared costume id: {explicit}')
    return explicit

def resolve_variants(cfg: dict) -> dict:
    available = list((cfg.get('source') or {}).get('variants', {}).keys())
    profile = (cfg.get('source') or {}).get('variant_profile') or 'standard'
    explicit = (cfg.get('source') or {}).get('enabled_variants')
    if profile == 'hq-only':
        if explicit is not None and (set(explicit) - {'hq'}):
            _fail("Base source is absent (HQ_ONLY profile); source.enabled_variants cannot include Base")
        enabled = ['hq']
    else:
        enabled = list(explicit) if explicit is not None else ['hq']
        if 'hq' not in enabled:
            _fail('source.enabled_variants must keep hq enabled')
        unknown = sorted(set(enabled) - set(available))
        if unknown:
            _fail(f'source.enabled_variants references unavailable variants: {unknown}')
        enabled = [v for v in ('hq', 'base') if v in enabled]
    states = {}
    for variant in ('hq', 'base'):
        if variant not in available:
            if variant == 'base':
                states[variant] = {'source_available': False, 'enabled': False, 'state': 'HQ_ONLY'}
            continue
        is_enabled = variant in enabled
        state = 'ENABLED' if is_enabled else ('BASE_DISABLED' if variant == 'base' else 'DISABLED')
        states[variant] = {'source_available': True, 'enabled': is_enabled, 'state': state}
    if profile == 'hq-only' or 'base' not in available:
        label = 'HQ_ONLY'
    elif 'base' in enabled:
        label = 'STANDARD'
    else:
        label = 'BASE_DISABLED'
    return {
        'available_variants': [v for v in ('base', 'hq') if v in available],
        'active_variants': enabled,
        'variant_states': states,
        'variant_profile': profile,
        'variant_profile_label': label,
        'base_variant_status': states.get('base', {}).get('state', 'HQ_ONLY'),
    }

def shared_file_guid(rel: str) -> str:
    return stable_guid('m14-shared-payload:v1', rel)


def costume_guid(costume_id: str, rel: str) -> str:
    return stable_guid(f'm14-shared:{costume_id}:v1', rel)


def folder_guid(costume_id: str | None, rel: str) -> str:
    seed = 'm14-shared-folder:v1' if costume_id is None else f'm14-shared:{costume_id}:folder:v1'
    return stable_guid(seed, rel)

def build_shared_payload(templates_root: Path | None = None) -> tuple[dict, dict]:
    """Return (files rel -> {content bytes, kind}, manifest shared_payload entries)."""
    if templates_root is None:
        from character_pipeline.configuration.config import load_defaults
        d = load_defaults()
        root = resolve_config_path(d['tools']['shader_template_dir'], legacy_root=ROOT).parent
    else:
        root = resolve_user_path(templates_root)
    files = {}
    manifest = {}

    def add(rel: str, content, kind: str, *, guid: str | None = None, meta_tmpl: str | None = None):
        data = content.encode('utf-8') if isinstance(content, str) else bytes(content)
        if guid is None:
            guid = shared_file_guid(rel)
        files[rel] = {'content': data, 'kind': kind, 'guid': None}
        manifest[rel] = {'sha256': _sha_bytes(data), 'kind': kind, 'guid': None}
        if meta_tmpl is not None:
            mrel = rel + '.meta'
            mdata = meta_tmpl.format(guid=guid).encode('utf-8')
            files[mrel] = {'content': mdata, 'kind': 'meta', 'guid': guid, 'asset_kind': kind}
            manifest[mrel] = {'sha256': _sha_bytes(mdata), 'kind': 'meta', 'guid': guid, 'asset_kind': kind}

    shared_src = root / 'shared'
    for subdir, rel_dir, kind in (
            ('runtime', f'{SHARED_CODE_ROOT}/Runtime', 'code'),
            ('editor', f'{SHARED_CODE_ROOT}/Editor', 'editor_code')):
        d = shared_src / subdir
        if not d.is_dir():
            _fail(f'shared templates missing {subdir}: {d}')
        for p in sorted(d.glob('*.cs')):
            content = p.read_text(encoding='utf-8')
            if p.name == 'CharacterPrototypeController.cs':
                content = render_shared_controller_cs(content)
            add(f'{rel_dir}/{p.name}', content, kind, meta_tmpl=CS_META)
    shaders_src = root / 'shaders'
    if not shaders_src.is_dir():
        _fail(f'shared shader templates missing: {shaders_src}')
    for p in sorted(shaders_src.iterdir()):
        if not p.is_file() or p.suffix not in ('.shader', '.cginc'):
            continue
        tmpl = SHADER_META if p.suffix == '.shader' else CGINC_META
        add(f'{SHARED_CODE_ROOT}/Shaders/{p.name}', p.read_text(encoding='utf-8'), 'shader',
            meta_tmpl=tmpl)
    proto = root / 'unity/PrototypeGround.mat'
    if not proto.is_file():
        _fail(f'shared prototype ground template missing: {proto}')
    add(f'{SHARED_CODE_ROOT}/Resources/CharacterPipeline/PrototypeGround.mat', proto.read_bytes(), 'prototype',
        meta_tmpl=NATIVE_META)
    return files, manifest

def _shared_payload_digest(manifest_entries: dict) -> str:
    return json_hash(manifest_entries)

def _write_folder_metas(project: Path, under: Path, *, costume_id: str | None = None, only_missing=False):
    if not under.exists():
        return
    dirs = [under] + sorted([p for p in under.rglob('*') if p.is_dir()])
    for d in dirs:
        if d.name == 'Assets':
            continue
        rel = d.relative_to(project).as_posix()
        mp = Path(str(d) + '.meta')
        if only_missing and mp.exists():
            continue
        g = folder_guid(costume_id, rel)
        write_text(mp, FOLDER_META.format(guid=g))


def _clean_editor_build_settings(project: Path):
    write_text(project / 'ProjectSettings/EditorBuildSettings.asset', """%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1045 &1
EditorBuildSettings:
  m_ObjectHideFlags: 0
  serializedVersion: 2
  m_Scenes: []
  m_configObjects: {}
""")