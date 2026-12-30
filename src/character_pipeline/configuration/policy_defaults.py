"""Policy default derivation (forbidden tokens) for generated config drafts."""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from character_pipeline.configuration.cg_common import _slug
from character_pipeline.core.util import ROOT, pipeline_source_dir, read_json

STOPWORDS = {'the', 'with', 'from', 'and', 'for', 'of', 'in', 'on', 'to', 'over'}

def derive_forbidden_tokens_for_target(target_character: dict, *, models_root: Path | None = None,
                                       configs_root: Path | None = None) -> tuple[list[str], dict]:
    """Derive reviewable forbidden tokens from all other known characters.

    Known characters come from models/<Character>/<Costume> source folders (names,
    IDs parsed from bundle names, asset-path prefixes) and any existing configs for
    those characters (their own identifiers, not their forbidden-token lists).
    The target character itself is always excluded.
    """
    models_root = Path(models_root) if models_root is not None else ROOT / 'models'
    configs_root = Path(configs_root) if configs_root is not None else pipeline_source_dir() / 'configs'
    target_name = target_character.get('name') or ''
    target_slug = target_character.get('slug') or _slug(target_name) if target_name else ''
    target_id = str(target_character.get('character_id') or '')
    tokens = set()
    origins = defaultdict(list)

    def add(token, origin):
        if not isinstance(token, str):
            return
        token = token.strip()
        if not token or len(token) < 3:
            return
        if origin not in origins[token]:
            origins[token].append(origin)
        tokens.add(token)

    def add_name_tokens(name, origin, *, first_word_only=False):
        if not name:
            return
        add(name, origin)
        compact = re.sub(r'[^A-Za-z0-9]', '', name)
        if compact:
            add(compact, origin)
        slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')
        if slug:
            add(slug, origin)
        words = [w for w in re.findall(r'[A-Za-z0-9]+', name) if len(w) >= 4 and w.lower() not in STOPWORDS]
        if first_word_only:
            words = words[:1]
        for word in words:
            add(word, origin)

    def add_id_tokens(char_id: str, costume_id: str, origin: str):
        if char_id and costume_id:
            add(f'{char_id}_{costume_id}', origin)
        if char_id:
            for pat in ('an_chr', 'mt_chr', 'tx_chr'):
                add(pat + char_id, origin)
        if costume_id:
            for pat in ('mt_body', 'tx_body'):
                add(pat + costume_id, origin)

    other_characters = {}
    # Discover other characters/costumes from source model folders.
    if models_root.is_dir():
        try:
            char_dirs = sorted([d for d in models_root.iterdir() if d.is_dir()], key=lambda p: p.name)
        except OSError:
            char_dirs = []
        for char_dir in char_dirs:
            other_slug = _slug(char_dir.name)
            if (char_dir.name == target_name or other_slug == target_slug or
                    (target_id and char_dir.name == target_id)):
                continue
            origin_char = f'model_character:{char_dir.name}'
            add_name_tokens(char_dir.name, origin_char)
            char_info = other_characters.setdefault(char_dir.name, {'costumes': {}, 'configs': []})
            try:
                costume_dirs = sorted([d for d in char_dir.iterdir() if d.is_dir()], key=lambda p: p.name)
            except OSError:
                costume_dirs = []
            for costume_dir in costume_dirs:
                origin_costume = f'model_costume:{char_dir.name}/{costume_dir.name}'
                add_name_tokens(costume_dir.name, origin_costume, first_word_only=True)
                char_info['costumes'][costume_dir.name] = str(costume_dir)
                char_ids = set(); costume_ids = set()
                try:
                    bundles = sorted(costume_dir.glob('*.unity3d'))
                except OSError:
                    bundles = []
                for b in bundles:
                    m = re.match(r'^3d_chara_head_(\d+)_(\d+)(?:_hq)?\.unity3d$', b.name)
                    if m:
                        char_ids.add(m.group(1)); costume_ids.add(m.group(2))
                    m2 = re.match(r'^3d_(?:md|tx)_body(\d+)', b.name)
                    if m2:
                        costume_ids.add(m2.group(1))
                if len(char_ids) == 1 and len(costume_ids) == 1:
                    add_id_tokens(next(iter(char_ids)), next(iter(costume_ids)), origin_costume)
                elif costume_ids:
                    # ambiguous IDs are left out of token derivation rather than guessed
                    pass
    # Existing configs for other known characters/costumes (own identifiers only).
    if configs_root.is_dir():
        for cfg_path in sorted(configs_root.glob('*.json')):
            if cfg_path.name == 'defaults.json':
                continue
            try:
                c = read_json(cfg_path)
            except Exception:
                continue
            if not isinstance(c, dict) or 'character' not in c or 'costume' not in c:
                continue
            ch = c.get('character') or {}; co = c.get('costume') or {}
            ch_slug = ch.get('slug') or _slug(ch.get('name') or '')
            ch_id = str(ch.get('character_id') or '')
            if ch.get('name') == target_name or ch_slug == target_slug or (target_id and ch_id == target_id):
                continue
            origin_cfg = f'config:{cfg_path.name}'
            add_name_tokens(ch.get('name'), origin_cfg)
            add_name_tokens(co.get('name'), origin_cfg, first_word_only=True)
            add_id_tokens(ch_id, str(co.get('costume_id') or ''), origin_cfg)
            names = c.get('names') or {}
            asset_prefix = names.get('asset_prefix')
            if asset_prefix:
                add(str(asset_prefix), origin_cfg)
            vp = list((c.get('geometry') or {}).get('variant_prefixes', {}).values())
            if len(vp) >= 2:
                # common prefix for legacy variant prefixes, e.g. GoP_Base/GoP_HQ -> GoP_
                pre = vp[0]
                for other in vp[1:]:
                    while pre and not other.startswith(pre):
                        pre = pre[:-1]
                if len(pre) >= 3 and pre != (str(asset_prefix) + '_' if asset_prefix else None):
                    add(pre, origin_cfg)
            ch_name = ch.get('name')
            if ch_name:
                other_characters.setdefault(ch_name, {'costumes': {}, 'configs': []})['configs'].append(cfg_path.name)
    # Never include any token that is literally equal to the target's own identifiers.
    target_tokens = set()
    if target_name:
        target_tokens.add(target_name)
        target_tokens.add(re.sub(r'[^A-Za-z0-9]', '', target_name))
        target_tokens.add(target_slug)
        for word in re.findall(r'[A-Za-z0-9]+', target_name):
            if len(word) >= 4 and word.lower() not in STOPWORDS:
                target_tokens.add(word)
    if target_id:
        target_tokens.add(target_id)
    tokens -= target_tokens
    reviewed = sorted(tokens, key=lambda s: (s.lower(), s))
    origins_out = {tok: sorted(origins[tok]) for tok in reviewed}
    return reviewed, origins_out