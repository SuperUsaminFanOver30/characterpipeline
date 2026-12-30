"""Variant-aware binding policy for approved source-unset ColorBlend `_MainTex` slots.

Only CharaTexColorBlend body `_ble`/`_ble_hq` materials are covered. The policy
resolves the material's model variant from its bundle, requires the matching
variant texture (`tx_body<costume>[_hq]`), verifies unique existence, costume
identity, and decoded UV0 bounds within [0, 1], and never falls back across
variants. Missing/ambiguous/incompatible candidates fail with REQUIRES_REVIEW.
"""
from __future__ import annotations

import math
import re

REQUIRES_REVIEW = 'REQUIRES_REVIEW'
COLORBLEND_SHADER = 'Cygames/3DLive/Chara/CharaTexColorBlend'
POLICY_ID = 'chara_tex_colorblend_body_ble_maintex_variant_aware_v1'
POLICY_PROPERTY = '_MainTex'
POLICY_UNSET_PROPERTIES = ('_OutlineTex', '_ControlMap')
POLICY_MATERIAL_RE = re.compile(r'^mt_body(?P<costume_id>[0-9]+)_ble(?P<variant_suffix>_hq)?$')
UV_EPSILON = 1e-6


class TextureBindingReviewRequired(ValueError):
    """Raised when an unset texture binding cannot be approved automatically."""


def _review(message: str):
    raise TextureBindingReviewRequired(f'{REQUIRES_REVIEW}: {message}')


def material_variant_for_bundle_stem(bundle_stem: str) -> str:
    return 'hq' if str(bundle_stem).endswith('_hq') else 'base'


def variant_suffix(variant: str) -> str:
    if variant == 'hq':
        return '_hq'
    if variant == 'base':
        return ''
    _review(f'unknown material variant {variant!r}')


def is_policy_shader(shader_name: str | None) -> bool:
    return shader_name == COLORBLEND_SHADER


def is_policy_material_name(material_name: str | None) -> bool:
    return bool(POLICY_MATERIAL_RE.fullmatch(str(material_name or '')))


def expected_policy_texture_name(material_name: str, variant: str, *, costume_id: str | None = None) -> str | None:
    """Return the exact same-variant texture name, or None if not a policy material.

    Raises REQUIRES_REVIEW when the material name, bundle variant, or target
    costume conflicts with the approved policy.
    """
    m = POLICY_MATERIAL_RE.fullmatch(str(material_name or ''))
    if not m:
        return None
    suffix = m.group('variant_suffix') or ''
    material_variant = 'hq' if suffix == '_hq' else 'base'
    if variant not in ('base', 'hq'):
        _review(f'material {material_name}: unknown bundle variant {variant!r}')
    if material_variant != variant:
        _review(
            f'material {material_name}: name variant {material_variant} conflicts with bundle variant {variant}; '
            'no cross-variant binding is allowed')
    if costume_id is not None and m.group('costume_id') != str(costume_id):
        _review(
            f'material {material_name}: embedded costume id {m.group("costume_id")} does not match '
            f'target costume {costume_id}')
    return f"tx_body{m.group('costume_id')}{variant_suffix(variant)}"


def resolve_policy_texture(material_name: str, shader_name: str, variant: str,
                           texture_entries: list[dict], *, costume_id: str,
                           uv_bounds: dict) -> dict:
    """Validate and resolve the single variant-matching texture for a policy material."""
    if not is_policy_shader(shader_name):
        _review(f'material {material_name}: shader {shader_name!r} is not covered by {POLICY_ID}')
    target = expected_policy_texture_name(material_name, variant, costume_id=costume_id)
    if target is None:
        _review(
            f'material {material_name}: source-unset _MainTex is not covered by approved '
            f'variant-aware ColorBlend body _ble policy {POLICY_ID}')

    matches = [entry for entry in texture_entries if entry.get('name') == target]
    if not matches:
        other_variant = target[:-3] if variant == 'hq' and target.endswith('_hq') else target + '_hq'
        other_exists = any(entry.get('name') == other_variant for entry in texture_entries)
        extra = f'; only other-variant texture {other_variant} exists' if other_exists else ''
        _review(
            f'material {material_name}: matching {variant} texture {target} is absent'
            f'{extra}; refusing cross-variant fallback')
    if len(matches) != 1:
        _review(
            f'material {material_name}: matching {variant} texture {target} is ambiguous '
            f'({len(matches)} occurrences in active bundles)')
    entry = matches[0]
    if int(entry.get('width') or 0) <= 0 or int(entry.get('height') or 0) <= 0:
        _review(
            f'material {material_name}: matching texture {target} has invalid dimensions '
            f"{entry.get('width')}x{entry.get('height')}")
    if (target.endswith('_hq')) != (variant == 'hq'):
        _review(
            f'material {material_name}: texture {target} variant does not match material variant {variant}')
    validate_uv_bounds(uv_bounds, context=f'material {material_name} texture {target}')
    return {
        'policy_id': POLICY_ID,
        'variant': variant,
        'material': material_name,
        'property': POLICY_PROPERTY,
        'texture_name': target,
        'texture_entry': entry,
        'uv_bounds': uv_bounds,
    }


def validate_uv_bounds(uv_bounds: dict, *, context: str = 'UV0') -> None:
    required = ('u_min', 'u_max', 'v_min', 'v_max')
    missing = [k for k in required if k not in uv_bounds]
    if missing:
        _review(f'{context}: missing UV0 bounds {missing}')
    values = {}
    for key in required:
        try:
            value = float(uv_bounds[key])
        except (TypeError, ValueError):
            _review(f'{context}: non-numeric UV0 bound {key}={uv_bounds[key]!r}')
        if not math.isfinite(value):
            _review(f'{context}: non-finite UV0 bound {key}={value!r}')
        values[key] = value
    if (values['u_min'] < -UV_EPSILON or values['v_min'] < -UV_EPSILON
            or values['u_max'] > 1.0 + UV_EPSILON or values['v_max'] > 1.0 + UV_EPSILON):
        _review(
            f'{context}: UV0 bounds u={values["u_min"]:.6f}..{values["u_max"]:.6f}, '
            f'v={values["v_min"]:.6f}..{values["v_max"]:.6f} fall outside [0,1]')
    if values['u_max'] - values['u_min'] <= 1e-12 or values['v_max'] - values['v_min'] <= 1e-12:
        _review(
            f'{context}: degenerate UV0 bounds u={values["u_min"]:.6f}..{values["u_max"]:.6f}, '
            f'v={values["v_min"]:.6f}..{values["v_max"]:.6f}')


def find_material_slots(renderer_items: list[dict], variant: str, material_name: str) -> list[tuple[dict, int]]:
    slots = []
    for item in renderer_items:
        if item.get('variant') != variant:
            continue
        for slot_index, name in enumerate(item.get('material_names') or []):
            if name == material_name:
                slots.append((item, slot_index))
    return slots


def uv_bounds_for_material_slot(renderer_item: dict, slot_index: int, mesh_data: dict,
                                bundle_stem: str, context) -> dict:
    """Decode raw mesh UV0 for the submesh corresponding to a material slot."""
    from character_pipeline.source import source_geom as G
    submeshes = mesh_data.get('m_SubMeshes') or []
    if slot_index < 0 or slot_index >= len(submeshes):
        _review(
            f"material slot {slot_index} on {renderer_item.get('renderer_name')} has no matching submesh "
            f"(mesh has {len(submeshes)} submeshes)")
    try:
        raw = G.decode_mesh_raw(bundle_stem, mesh_data, context=context)
    except Exception as exc:
        _review(f'failed to decode UV0 for {bundle_stem} mesh {mesh_data.get("m_Name")}: {exc}')
    uv0 = raw.get('uv0')
    if not uv0:
        _review(f'{bundle_stem} mesh {mesh_data.get("m_Name")} has no UV0 channel for material slot {slot_index}')
    sub = submeshes[slot_index]
    stride = 2 if mesh_data.get('m_IndexFormat', 0) == 0 else 4
    first_byte = int(sub.get('firstByte', 0))
    index_count = int(sub.get('indexCount', 0))
    if first_byte % stride or index_count <= 0 or index_count % 3:
        _review(f'{bundle_stem} submesh {slot_index} has invalid index range')
    start = first_byte // stride
    indices = raw['index_buffer']['indices'][start:start + index_count]
    base_vertex = int(sub.get('baseVertex', 0))
    used = sorted({int(i) + base_vertex for i in indices})
    if not used:
        _review(f'{bundle_stem} submesh {slot_index} references no vertices')
    if used[0] < 0 or used[-1] >= len(uv0):
        _review(f'{bundle_stem} submesh {slot_index} vertex index out of range')
    points = [uv0[i] for i in used]
    bounds = {
        'submesh_index': slot_index,
        'vertex_count': len(used),
        'triangle_count': index_count // 3,
        'u_min': min(float(p[0]) for p in points),
        'u_max': max(float(p[0]) for p in points),
        'v_min': min(float(p[1]) for p in points),
        'v_max': max(float(p[1]) for p in points),
    }
    validate_uv_bounds(bounds, context=f'{bundle_stem} mesh {mesh_data.get("m_Name")} submesh {slot_index}')
    return bounds


def suggestion_reason(material_name: str, variant: str, texture_name: str, *,
                      costume_id: str, uv_bounds: dict) -> str:
    return (
        '__REQUIRES_HUMAN_REVIEW_SUGGESTED_OVERRIDE__ SUGGESTION ONLY (not approved): '
        f'variant-aware CharaTexColorBlend body _ble policy ({POLICY_ID}): material {material_name} '
        f'belongs to the {variant} model; matching {variant} texture {texture_name} exists uniquely and '
        f'matches costume {costume_id}; decoded UV0 bounds '
        f'u={uv_bounds["u_min"]:.5f}..{uv_bounds["u_max"]:.5f}, '
        f'v={uv_bounds["v_min"]:.5f}..{uv_bounds["v_max"]:.5f} are within [0,1]; '
        '_OutlineTex/_ControlMap remain SOURCE_UNSET; no cross-variant fallback. '
        'Approve by replacing/removing this __REQUIRES_HUMAN_REVIEW_ marker in materials.texture_overrides '
        '(or --approve-inferred-binding).'
    )


def validate_material_plan_policy(material_plan: list[dict], texture_overrides: list[dict]) -> None:
    """Validate configured ColorBlend bindings against the approved variant policy."""
    overrides = texture_overrides or []
    ov_by_key = {(o.get('variant'), o.get('material'), o.get('property')): o for o in overrides}
    issues = []
    for plan in material_plan or []:
        if not is_policy_shader(plan.get('shader_name')):
            continue
        name = plan.get('name') or '<unnamed>'
        variant = plan.get('variant')
        bindings = {b.get('property'): b for b in (plan.get('texture_bindings') or [])}
        main = bindings.get(POLICY_PROPERTY)
        if main is None:
            issues.append(f'{REQUIRES_REVIEW}: material {name} has no {POLICY_PROPERTY} binding declaration')
            continue
        main_inferred = main.get('binding_state') == 'INFERRED'
        main_unset = (main.get('binding_state') == 'unset_or_default_texture'
                      and not main.get('required') and main.get('texture_name') is None)
        if not main_inferred and not main_unset:
            # Source-set MainTex on existing ColorBlend materials is unaffected.
            continue
        if not is_policy_material_name(name):
            issues.append(
                f'{REQUIRES_REVIEW}: material {name} has source-unset {POLICY_PROPERTY} but is not covered '
                f'by approved variant-aware policy {POLICY_ID}')
            continue
        try:
            expected = expected_policy_texture_name(name, variant)
        except TextureBindingReviewRequired as exc:
            issues.append(str(exc))
            continue
        if expected is None:
            issues.append(f'{REQUIRES_REVIEW}: material {name} does not resolve to an approved policy texture')
            continue
        if main_unset:
            issues.append(
                f'{REQUIRES_REVIEW}: material {name} source-unset {POLICY_PROPERTY} lacks approved inferred '
                f'binding to {expected}')
            continue
        if (main.get('source_binding_state') != 'SOURCE_UNSET' or not main.get('required')
                or main.get('texture_name') != expected):
            issues.append(
                f'{REQUIRES_REVIEW}: material {name}.{POLICY_PROPERTY} binding '
                f"{main.get('texture_name')!r} (state {main.get('source_binding_state')}, "
                f"required={main.get('required')}) does not match approved variant {variant} target {expected}")
        ov = ov_by_key.get((variant, name, POLICY_PROPERTY))
        if ov is None:
            issues.append(
                f'{REQUIRES_REVIEW}: material {name}.{POLICY_PROPERTY} inferred binding has no '
                'materials.texture_overrides declaration')
        else:
            if (ov.get('texture_name') != expected or ov.get('binding_state') != 'INFERRED'
                    or ov.get('source_binding_state') != 'SOURCE_UNSET'):
                issues.append(
                    f'{REQUIRES_REVIEW}: material {name}.{POLICY_PROPERTY} override declaration does not '
                    f'match approved variant {variant} target {expected}')
        for o in overrides:
            if (o.get('variant') == variant and o.get('material') == name
                    and o.get('property') != POLICY_PROPERTY):
                issues.append(
                    f'{REQUIRES_REVIEW}: material {name}.{o.get("property")} must remain SOURCE_UNSET under '
                    f'policy {POLICY_ID}')
        for prop in POLICY_UNSET_PROPERTIES:
            b = bindings.get(prop)
            if b is not None:
                if (b.get('binding_state') != 'unset_or_default_texture'
                        or b.get('required') or b.get('texture_name') is not None):
                    issues.append(
                        f'{REQUIRES_REVIEW}: material {name}.{prop} must remain unset under '
                        f'policy {POLICY_ID}')
    if issues:
        raise TextureBindingReviewRequired('; '.join(dict.fromkeys(issues)))


def validate_stage_source_unset_maintex(*, material_name: str, variant: str, shader_name: str,
                                        source_bindings: dict, plan_bindings: list[dict],
                                        override_by_key: dict) -> str:
    """Stage-04 guard: source-unset ColorBlend MainTex must follow the approved policy."""
    if not is_policy_shader(shader_name):
        return ''
    source_main = source_bindings.get(POLICY_PROPERTY) or {}
    if source_main.get('source_binding_state') != 'SOURCE_UNSET':
        return ''
    expected = expected_policy_texture_name(material_name, variant)
    if expected is None:
        _review(
            f'material {material_name}: source-unset {POLICY_PROPERTY} is not covered by approved '
            f'variant-aware policy {POLICY_ID}')
    plan_by_prop = {b.get('property'): b for b in plan_bindings or []}
    main = plan_by_prop.get(POLICY_PROPERTY) or {}
    if (main.get('binding_state') != 'INFERRED' or main.get('texture_name') != expected
            or main.get('source_binding_state') != 'SOURCE_UNSET' or not main.get('required')):
        _review(
            f'material {material_name}.{POLICY_PROPERTY} must be INFERRED SOURCE_UNSET to matching '
            f'{variant} texture {expected}, got {main!r}')
    ov = override_by_key.get((variant, material_name, POLICY_PROPERTY))
    if ov is None or ov.get('texture_name') != expected:
        _review(f'material {material_name}.{POLICY_PROPERTY} lacks matching texture_overrides declaration for {expected}')
    for prop in POLICY_UNSET_PROPERTIES:
        src = source_bindings.get(prop) or {}
        if src.get('source_binding_state') != 'SOURCE_UNSET':
            _review(f'material {material_name}.{prop} must remain SOURCE_UNSET under policy {POLICY_ID}')
        b = plan_by_prop.get(prop)
        if b is not None and (b.get('binding_state') != 'unset_or_default_texture'
                              or b.get('required') or b.get('texture_name') is not None):
            _review(f'material {material_name}.{prop} must remain unset under policy {POLICY_ID}')
        if override_by_key.get((variant, material_name, prop)) is not None:
            _review(f'material {material_name}.{prop} must not have an override under policy {POLICY_ID}')
    return expected
