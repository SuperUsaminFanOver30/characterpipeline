"""Config value provenance tracking and JSON pointer helpers."""
from __future__ import annotations

import copy

_OMIT = object()

def _pointer_present(obj, pointer: str) -> bool:
    cur = obj
    for raw in pointer.split('/')[1:]:
        part = raw.replace('~1', '/').replace('~0', '~')
        if isinstance(cur, dict):
            if part not in cur:
                return False
            cur = cur[part]
        elif isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except Exception:
                return False
        else:
            return False
    return True

def _strip_equal_to_defaults(value, default):
    if isinstance(value, dict) and isinstance(default, dict):
        out = {}
        for k, v in value.items():
            if k in default:
                stripped = _strip_equal_to_defaults(v, default[k])
                if stripped is not _OMIT:
                    out[k] = stripped
            else:
                out[k] = copy.deepcopy(v)
        if not out and default:
            return _OMIT
        return out
    if value == default:
        return _OMIT
    return copy.deepcopy(value)

def _json_pointer(parts) -> str:
    escaped = [str(p).replace('~', '~0').replace('/', '~1') for p in parts]
    return '/' + '/'.join(escaped)

def _flatten_paths(value, parts=()):
    """Yield (json_pointer, value) for every leaf of the generated config."""
    if isinstance(value, dict):
        for k in value:
            yield from _flatten_paths(value[k], parts + (k,))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _flatten_paths(item, parts + (i,))
    else:
        yield _json_pointer(parts), value

class _Provenance:
    """Tracks value origins by JSON pointer prefix; leaf records inherit nearest prefix."""

    def __init__(self):
        self.records = {}
        self.sources = {}

    def add_source(self, key: str, *, bundle: str | None = None, bundle_sha256: str | None = None,
                   asset_name: str | None = None, asset_path_id: int | None = None,
                   dump_json_rel_path: str | None = None, extra=None):
        rec = {'key': key}
        if bundle is not None: rec['bundle'] = bundle
        if bundle_sha256 is not None: rec['bundle_sha256'] = bundle_sha256
        if asset_name is not None: rec['asset_name'] = asset_name
        if asset_path_id is not None: rec['asset_path_id'] = asset_path_id
        if dump_json_rel_path is not None: rec['dump_json_rel_path'] = dump_json_rel_path
        if extra: rec.update(extra)
        self.sources[key] = rec
        return key

    def record(self, path, value, origin: str, *, method: str, sources=None,
               requires_review: bool = False, rule: str | None = None):
        rec = {
            'origin': origin,
            'value': value,
            'method': method,
        }
        if sources:
            rec['evidence'] = list(sources)
        if rule:
            rec['rule'] = rule
        if requires_review:
            rec['requires_review'] = True
        self.records[path] = rec

    def _nearest(self, pointer: str):
        if pointer in self.records:
            return pointer
        parts = [p for p in pointer.split('/')[1:]]
        for i in range(len(parts), -1, -1):
            cand = _json_pointer(parts[:i])
            if cand in self.records:
                return cand
        return '/'

    def leaf_provenance(self, config: dict) -> dict:
        out = {}
        for pointer, value in _flatten_paths(config):
            rec = self._nearest(pointer)
            src = self.records.get(rec)
            if src is None:
                out[pointer] = {'origin': 'unknown', 'value': value, 'method': 'unrecorded'}
            else:
                item = {
                    'origin': src['origin'],
                    'method': src.get('method'),
                    'value': value,
                }
                if src.get('evidence'):
                    item['evidence'] = src['evidence']
                if src.get('rule'):
                    item['rule'] = src['rule']
                if src.get('requires_review'):
                    item['requires_review'] = True
                if rec != pointer:
                    item['scope'] = rec
                out[pointer] = item
        return out

def _get_pointer(obj, pointer: str):
    cur = obj
    for part in pointer.split('/')[1:]:
        part = part.replace('~1', '/').replace('~0', '~')
        if isinstance(cur, list):
            cur = cur[int(part)]
        else:
            cur = cur[part]
    return cur