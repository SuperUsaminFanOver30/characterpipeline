"""Generic source JSON dump parsing helpers for character animation analysis."""
import base64, collections, glob, hashlib, json, math, re, struct, sys
from pathlib import Path
from character_pipeline.source.asset_classifier import classify_asset
from character_pipeline.core.util import ROOT, extended_path, read_text_path, path_for_io


class SourceContext:
    """Explicit roots for one source-analysis task (dump JSON and extracted bundles)."""

    def __init__(self, dump_root, bundle_root=None):
        self.dump_root = Path(dump_root).resolve()
        self.bundle_root = Path(bundle_root).resolve() if bundle_root is not None else None

    def dump_dir(self, stem: str) -> Path:
        return self.dump_root / stem

    def bundle_file(self, stem: str) -> Path:
        if self.bundle_root is None:
            raise ValueError('SourceContext.bundle_root is required for raw bundle decoding')
        return self.bundle_root / (stem + '.unity3d')

def sha256_bytes(b): return hashlib.sha256(b).hexdigest()
def sha256_file(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for c in iter(lambda:f.read(1<<20),b''): h.update(c)
    return h.hexdigest()
def ref_id(v):
    if isinstance(v, dict):
        if 'm_PathID' not in v:
            return 0
        v = v['m_PathID']
    if v is None:
        return 0
    if isinstance(v, bool):
        raise ValueError(f'invalid m_PathID value: {v!r}')
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        try:
            return int(v)
        except ValueError as exc:
            raise ValueError(f'invalid m_PathID value: {v!r}') from exc
    raise ValueError(f'invalid m_PathID value type {type(v).__name__}: {v!r}')

def asset_type(d):
    return classify_asset(d)

def bundle_from_records(stem, dump_dir, records):
    by_type = collections.defaultdict(list)
    for r in records.values(): by_type[r['type']].append(r)
    for v in by_type.values(): v.sort(key=lambda r: (r['data'].get('m_Name') or '', r['path_id']))
    return {'stem': stem, 'dump_dir': str(dump_dir), 'records': records, 'by_type': dict(by_type)}


def load_bundle(stem, context=None):
    ctx = context or SourceContext(ROOT, ROOT)
    dump = ctx.dump_dir(stem)
    records = {}
    for f in sorted(dump.rglob('*.json')):
        m = re.search(r'@(-?\d+)\.json$', f.name)
        if not m: continue
        pid = int(m.group(1))
        d = json.loads(read_text_path(f, encoding='utf-8'))
        records[pid] = {'path_id': pid, 'type': asset_type(d), 'data': d, 'json_path': str(f),
                        'rel_path': str(f.relative_to(dump))}
    return bundle_from_records(stem, dump, records)


class BundleIndex:
    """Task-scoped bundle cache; each bundle's JSON dump is loaded at most once."""

    def __init__(self, context):
        if not isinstance(context, SourceContext):
            context = SourceContext(context)
        self.context = context
        self._bundles = {}
        self.load_count = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.clear()
        return False

    def load_bundle(self, stem):
        key = str(stem)
        if key not in self._bundles:
            self._bundles[key] = load_bundle(key, context=self.context)
            self.load_count += 1
        return self._bundles[key]

    def register_bundle(self, stem, records, dump_dir=None):
        key = str(stem)
        dump_path = Path(dump_dir) if dump_dir is not None else self.context.dump_dir(key)
        bundle = bundle_from_records(key, dump_path, records)
        self._bundles[key] = bundle
        return bundle

    def get(self, stem):
        return self._bundles.get(str(stem))

    def __contains__(self, stem):
        return str(stem) in self._bundles

    def __len__(self):
        return len(self._bundles)

    def loaded_stems(self):
        return sorted(self._bundles)

    def release(self, stem):
        return self._bundles.pop(str(stem), None) is not None

    def clear(self):
        self._bundles.clear()

def gname(recs, pid):
    r = recs.get(pid)
    return r['data'].get('m_Name') if r and r['type'] == 'GameObject' else None
def tname(recs, pid):
    r = recs.get(pid)
    if not r or r['type'] != 'Transform': return None
    return gname(recs, ref_id(r['data'].get('m_GameObject'))) or f'Transform@{pid}'

def vec(v): return [float(v.get(k, 0.0)) for k in ('x','y','z')]
def quat_xyzw(v): return [float(v.get(k, 0.0)) for k in ('x','y','z')] + [float(v.get('w', 1.0))]
def local_transform(recs, pid):
    d = recs[pid]['data']
    return {'position': vec(d['m_LocalPosition']), 'rotation_xyzw': quat_xyzw(d['m_LocalRotation']), 'scale': vec(d['m_LocalScale'])}

def _parse_unityfs_header_bytes(b):
    i = 8
    ver = int.from_bytes(b[i:i+4], 'big'); i += 4
    e = b.index(0, i); uni = b[i:e].decode('utf-8','replace'); i = e+1
    e = b.index(0, i); rev = b[i:e].decode('utf-8','replace'); i = e+1
    size = int.from_bytes(b[i:i+8], 'big'); i += 8
    cs = int.from_bytes(b[i:i+4], 'big'); i += 4
    us = int.from_bytes(b[i:i+4], 'big'); i += 4
    fl = int.from_bytes(b[i:i+4], 'big'); i += 4
    aligned = (i + 15)//16*16 if ver >= 7 else i
    ds = aligned + cs
    if fl & 0x200: ds = (ds + 15)//16*16
    return {'unityfs_version': ver, 'unity_version': uni, 'unity_revision': rev,
            'declared_size': size, 'compressed_blocks_info_size': cs, 'uncompressed_blocks_info_size': us,
            'archive_flags': fl, 'block_data_start': ds}


def parse_unityfs_header(path):
    with path_for_io(path).open('rb') as fh:
        return _parse_unityfs_header_bytes(fh.read(512))

BP = {0:4,1:2,2:1,3:1,4:4,5:4,6:2,7:2,8:1,9:1,10:4,11:4,12:1,13:1}
def decode_components(raw, fmt, dim):
    if fmt == 0: return list(struct.unpack('<' + 'f'*dim, raw))
    if fmt == 1: return list(struct.unpack('<' + 'e'*dim, raw))
    if fmt in (10, 11): return list(struct.unpack('<' + 'I'*dim, raw))
    if fmt in (6, 7): return list(struct.unpack('<' + ('H' if fmt == 6 else 'h')*dim, raw))
    if fmt in (2, 3, 8, 9, 12, 13): return list(struct.unpack('<' + 'B'*dim, raw))
    if fmt in (4, 5): return list(struct.unpack('<' + ('I' if fmt == 4 else 'i')*dim, raw))
    raise ValueError(f'unsupported vertex format {fmt}')

def stream_layout(channels, nv):
    streams = collections.defaultdict(list)
    for idx, c in enumerate(channels):
        if c.get('dimension', 0): streams[int(c['stream'])].append((idx, c))
    starts = {}; cur = 0
    for s in sorted(streams):
        stride = max(int(c['offset']) + int(c['dimension'])*BP[int(c['format'])] for _, c in streams[s])
        starts[s] = {'start_offset': cur, 'stride': stride, 'length': nv*stride, 'padded_length': (nv*stride + 15)//16*16}
        cur += (nv*stride + 15)//16*16
    return starts, cur

def decode_channel(buf, base, stride, offset, fmt, dim, nv):
    bpc = BP[fmt]; size = bpc*dim; out = []
    for i in range(nv):
        pos = base + i*stride + offset
        out.append(decode_components(buf[pos:pos+size], fmt, dim))
    return out

def _read_mesh_vertex_block(stem, mesh_data, context=None):
    ctx = context or SourceContext(ROOT, ROOT)
    unwrapped = ctx.bundle_file(stem)
    vd = mesh_data['m_VertexData']
    nv = int(vd['m_VertexCount'])
    channels = vd.get('m_Channels', [])
    declared = vd.get('m_DataSize', {})
    offset = int(declared.get('Offset', 0)); size = int(declared.get('Size', 0))
    stream_data = mesh_data.get('m_StreamData') or {}
    starts, total = stream_layout(channels, nv)
    with path_for_io(unwrapped).open('rb') as fh:
        header = _parse_unityfs_header_bytes(fh.read(512))
        base = header['block_data_start'] + offset
        if base < 0 or size < 0:
            buf = b''
        else:
            fh.seek(base)
            buf = fh.read(size)
    return {'unwrapped': unwrapped, 'header': header, 'nv': nv, 'channels': channels,
            'declared': declared, 'offset': offset, 'size': size, 'stream_data': stream_data,
            'starts': starts, 'total': total, 'base': base, 'buf': buf}


def _decode_vertex_channel(block, idx):
    channels = block['channels']
    if idx >= len(channels):
        return None
    c = channels[idx]
    if not c.get('dimension', 0):
        return None
    st = block['starts'][int(c['stream'])]
    return decode_channel(block['buf'], st['start_offset'], st['stride'], int(c['offset']),
                          int(c['format']), int(c['dimension']), block['nv'])


def decode_blend_weights(stem, mesh_data, context=None):
    """Decode only vertex channel 12 (blend weights) using targeted file reads."""
    block = _read_mesh_vertex_block(stem, mesh_data, context=context)
    return _decode_vertex_channel(block, 12)


def _decode_index_buffer(mesh_data, *, strict=False):
    ib = mesh_data.get('m_IndexBuffer')
    fmt = 'H' if mesh_data.get('m_IndexFormat', 0) == 0 else 'I'
    sz = 2 if fmt == 'H' else 4
    if not isinstance(ib, str) or not ib:
        if strict:
            raise ValueError('mesh has no encoded index buffer')
        return fmt, b'', [], [], [], collections.Counter()
    idx_raw = base64.b64decode(ib)
    if len(idx_raw) % sz:
        if strict:
            raise ValueError('invalid index buffer length')
        idx_raw = b''
    indices = list(struct.unpack('<' + fmt * (len(idx_raw) // sz), idx_raw)) if idx_raw else []
    if strict and len(indices) % 3:
        raise ValueError('index count is not a multiple of 3')
    tris = ([[indices[i], indices[i + 1], indices[i + 2]] for i in range(0, len(indices), 3)]
            if strict else
            [[indices[i], indices[i + 1], indices[i + 2]] for i in range(0, len(indices) - 2, 3)])
    tri_sets = [tuple(sorted(t)) for t in tris]
    counts = collections.Counter(tri_sets)
    return fmt, idx_raw, indices, tris, tri_sets, counts


def index_stats(mesh_data):
    """Return mesh index-buffer counts/hashes without retaining triangle lists."""
    fmt, idx_raw, indices, tris, tri_sets, counts = _decode_index_buffer(mesh_data, strict=True)
    return {
        'format': fmt, 'index_count': len(indices), 'triangle_count_raw': len(tris),
        'raw_triangles': len(tris), 'unique_triangles': len(counts),
        'decoded_bytes': len(idx_raw), 'index_buffer_sha256': sha256_bytes(idx_raw),
        'duplicate_face_group_count': sum(1 for v in counts.values() if v > 1),
        'duplicate_extra_face_count': sum(v - 1 for v in counts.values() if v > 1),
        'unique_triangle_count': len(counts),
    }


def decode_mesh_raw(stem, mesh_data, context=None):
    block = _read_mesh_vertex_block(stem, mesh_data, context=context)
    channels = block['channels']; nv = block['nv']; buf = block['buf']
    out = {'vertex_count': nv, 'declared_offset': block['offset'], 'declared_size': block['size'],
           'layout_total_size': block['total'], 'layout_size_matches': block['total'] == block['size'],
           'stream_data': block['stream_data'],
           'raw_vertex_buffer_sha256': sha256_bytes(buf) if len(buf) == block['size'] else None,
           'unwrapped_file_offset': block['base'], 'active_channels': []}
    for idx, c in enumerate(channels):
        if c.get('dimension', 0):
            out['active_channels'].append({'index': idx, 'stream': int(c['stream']), 'offset': int(c['offset']),
                                           'format': int(c['format']), 'dimension': int(c['dimension'])})
    out['positions'] = _decode_vertex_channel(block, 0)
    out['normals'] = _decode_vertex_channel(block, 1)
    out['tangents'] = _decode_vertex_channel(block, 2)
    out['colors_rgba_bytes'] = _decode_vertex_channel(block, 3)
    out['uv0'] = _decode_vertex_channel(block, 4)
    out['blend_weights'] = _decode_vertex_channel(block, 12)
    out['blend_indices'] = _decode_vertex_channel(block, 13)
    fmt, idx_raw, indices, tris, tri_sets, counts = _decode_index_buffer(mesh_data, strict=False)
    out['index_buffer'] = {
        'format': fmt, 'index_count': len(indices), 'triangle_count_raw': len(tris),
        'decoded_bytes': len(idx_raw), 'index_buffer_sha256': sha256_bytes(idx_raw),
        'duplicate_face_group_count': sum(1 for v in counts.values() if v > 1),
        'duplicate_extra_face_count': sum(v - 1 for v in counts.values() if v > 1),
        'unique_triangle_count': len(counts),
        'unique_triangle_set_sha256': sha256_bytes(json.dumps(sorted(set(tri_sets))).encode()),
        'triangles': tris, 'indices': indices,
    }
    return out

def bind_pose_matrices(mesh_data):
    """Deprecated compatibility helper; retained for external callers."""
    out = []
    for M in mesh_data.get('m_BindPose', []) or []:
        if isinstance(M, dict) and 'e00' in M:
            out.append([[float(M.get(f'e{r}{c}', 0.0)) for c in range(4)] for r in range(4)])
    return out

def shape_key_summary(mesh_data):
    """Deprecated compatibility helper; retained for external callers."""
    shapes = mesh_data.get('m_Shapes', {}) or {}
    return {'m_Shapes_vertices': len(shapes.get('vertices', []) or []),
            'm_Shapes_shapes': len(shapes.get('shapes', []) or []),
            'm_Shapes_channels': len(shapes.get('channels', []) or []),
            'm_Shapes_fullWeights': len(shapes.get('fullWeights', []) or [])}

def rig_from_smr(recs, smr_rec):
    d = smr_rec['data']
    roots = {ref_id(a['data'].get('m_GameObject')) for a in recs.values() if a['type'] == 'Animator'}
    bone_pids = [ref_id(x) for x in d.get('m_Bones', []) if ref_id(x)]
    direct_names = [tname(recs, pid) for pid in bone_pids]
    # include ancestors, stopping at Animator root/prefab root
    included = list(bone_pids); seen = set(bone_pids)
    for pid in list(bone_pids):
        cur = pid
        while True:
            r = recs.get(cur)
            if not r or r['type'] != 'Transform': break
            parent = ref_id(r['data'].get('m_Father'))
            if not parent or parent not in recs or recs[parent]['type'] != 'Transform': break
            pgo = ref_id(recs[parent]['data'].get('m_GameObject'))
            if pgo in roots: break
            if parent not in seen:
                seen.add(parent); included.append(parent)
            cur = parent
    nodes = {}
    for pid in included:
        rec = recs.get(pid)
        if not rec or rec['type'] != 'Transform': continue
        name = tname(recs, pid)
        parent_pid = ref_id(rec['data'].get('m_Father'))
        parent_name = None
        if parent_pid and parent_pid in recs and recs[parent_pid]['type'] == 'Transform':
            pgo = ref_id(recs[parent_pid]['data'].get('m_GameObject'))
            if pgo not in roots: parent_name = tname(recs, parent_pid)
        nodes[name] = {'name': name, 'parent': parent_name, 'transform_path_id': pid,
                       'local_transform': local_transform(recs, pid)}
    # if duplicate names existed nodes overwritten; check duplicates
    dup = collections.Counter(tname(recs, pid) for pid in included)
    return {
        'renderer_name': gname(recs, ref_id(d.get('m_GameObject'))),
        'renderer_path_id': smr_rec['path_id'],
        'mesh_path_id': ref_id(d['m_Mesh']),
        'direct_bone_pids': bone_pids, 'direct_bone_names': direct_names,
        'direct_bone_count': len(bone_pids),
        'bones': nodes, 'bone_count': len(nodes),
        'roots': sorted(n for n, v in nodes.items() if not v['parent']),
        'parent_map': {n: v['parent'] for n, v in sorted(nodes.items())},
        'duplicate_name_count': sum(1 for v in dup.values() if v > 1),
    }

def hierarchy_snapshot(recs):
    """Deprecated compatibility helper; retained for external callers."""
    roots = []
    for pid, r in recs.items():
        if r['type'] == 'Transform' and ref_id(r['data'].get('m_Father')) == 0:
            go = ref_id(r['data'].get('m_GameObject'))
            roots.append({'transform_path_id': pid, 'name': tname(recs, pid),
                          'game_object_components': len((recs.get(go)['data'].get('m_Component', []) if go in recs else []))})
    return sorted(roots, key=lambda x: x['name'] or '')

# ---- matrix / quat helpers ----
def mm(a, b): return [[sum(a[i][k]*b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
def inv4(m):
    """Deprecated compatibility helper; retained for external callers."""
    n = 4; a = [row[:] + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(m)]
    for i in range(n):
        piv = max(range(i, n), key=lambda r: abs(a[r][i])); a[i], a[piv] = a[piv], a[i]
        p = a[i][i]; a[i] = [v/p for v in a[i]]
        for r in range(n):
            if r != i:
                f = a[r][i]
                if f: a[r] = [a[r][c] - f*a[i][c] for c in range(2*n)]
    return [row[n:] for row in a]

def mat_to_trs(m):
    """Deprecated compatibility helper; retained for external callers."""
    p = [m[i][3] for i in range(3)]
    s = [math.sqrt(sum(m[i][j]**2 for i in range(3))) for j in range(3)]
    r = [[m[i][j]/s[j] for j in range(3)] for i in range(3)]
    tr = r[0][0]+r[1][1]+r[2][2]
    if tr > 0:
        u = math.sqrt(tr+1)*2; w = .25*u; x = (r[2][1]-r[1][2])/u; y = (r[0][2]-r[2][0])/u; z = (r[1][0]-r[0][1])/u
    elif r[0][0] > r[1][1] and r[0][0] > r[2][2]:
        u = math.sqrt(1+r[0][0]-r[1][1]-r[2][2])*2; w = (r[2][1]-r[1][2])/u; x = .25*u; y = (r[0][1]+r[1][0])/u; z = (r[0][2]+r[2][0])/u
    elif r[1][1] > r[2][2]:
        u = math.sqrt(1+r[1][1]-r[0][0]-r[2][2])*2; w = (r[0][2]-r[2][0])/u; x = (r[0][1]+r[1][0])/u; y = .25*u; z = (r[1][2]+r[2][1])/u
    else:
        u = math.sqrt(1+r[2][2]-r[0][0]-r[1][1])*2; w = (r[1][0]-r[0][1])/u; x = (r[0][2]+r[2][0])/u; y = (r[1][2]+r[2][1])/u; z = .25*u
    return p, qnorm([x, y, z, w]), s

def qnorm(q):
    l = math.sqrt(sum(v*v for v in q))
    return [v/l for v in q] if l else [0.0, 0.0, 0.0, 1.0]
def qangle_deg(a, b):
    """Deprecated compatibility helper; retained for external callers."""
    a = qnorm(a); b = qnorm(b)
    d = abs(sum(x*y for x, y in zip(a, b))); d = max(-1.0, min(1.0, d))
    return math.degrees(2.0*math.acos(d))

def unity_quat_to_blender(q):
    """Deprecated compatibility helper; retained for external callers."""
    # S=diag(-1,1,1): R'=S R S -> quaternion (x,-y,-z,w) (matches scripts/m2_animation_data.py)
    x, y, z, w = q
    return qnorm([x, -y, -z, w])
