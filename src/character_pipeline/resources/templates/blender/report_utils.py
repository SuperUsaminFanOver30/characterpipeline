"""Deterministic report serialization helpers shared by M8.1 Blender templates."""
from __future__ import annotations


def canonical_export_settings(export_kwargs: dict) -> dict:
    """Serialize Blender export kwargs deterministically across Python hash seeds.

    Sets/frozensets are emitted as sorted lists (e.g. object_types -> ['ARMATURE', 'MESH']);
    lists/tuples are preserved; primitive types pass through; other objects stringify.
    """
    out = {}
    for key in sorted(export_kwargs):
        value = export_kwargs[key]
        if isinstance(value, (set, frozenset)):
            out[key] = sorted(value, key=lambda x: str(x))
        elif isinstance(value, (list, tuple)):
            out[key] = [str(x) if not isinstance(x, (str, int, float, bool, type(None))) else x for x in value]
        elif isinstance(value, (str, int, float, bool)) or value is None:
            out[key] = value
        else:
            out[key] = str(value)
    return out
