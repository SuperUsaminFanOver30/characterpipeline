#!/usr/bin/env python3
"""M17 workspace migration: copy all M* outputs verbatim into workspace/history
and promote current configs/projects/runs/cache/research, with hash manifest and index.

Uses btrfs reflink copies (cp --reflink=always) so originals remain untouched and
physical extra space stays small. Never modifies/deletes source files.
"""
from __future__ import annotations
import hashlib, json, os, shutil, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WS = ROOT / 'workspace'
MANIFEST = WS / 'manifests' / 'migration_manifest.json'
VERIFY = WS / 'manifests' / 'verification.json'
INDEX_JSON = WS / 'index.json'
INDEX_MD = WS / 'INDEX.md'


def run(cmd):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"command failed ({r.returncode}): {' '.join(cmd)}\n{r.stdout}\n{r.stderr}")
    return r

def copy_path(src: Path, dst: Path, *, reflink=True):
    if not src.exists():
        raise FileNotFoundError(src)
    if dst.exists():
        raise FileExistsError(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = ['cp', '-a']
    if reflink:
        cmd.append('--reflink=always')
    cmd += ['--', str(src), str(dst)]
    run(cmd)

def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

def file_records(src_root: Path):
    if src_root.is_file():
        return [(src_root, str(src_root.name))]
    out = []
    for p in sorted(src_root.rglob('*')):
        if p.is_file():
            out.append((p, p.relative_to(src_root).as_posix()))
    return out

def main():
    reflink = '--no-reflink' not in sys.argv
    if WS.exists() and any(WS.iterdir()):
        raise SystemExit(f'workspace already exists and is non-empty: {WS}')
    WS.mkdir(parents=True, exist_ok=True)
    entries = []
    old_to_new = {}
    copied_operations = []

    def record_copy(src: Path, dst: Path, category: str, verify=True):
        copy_path(src, dst, reflink=reflink)
        copied_operations.append((src, dst, category))

    # 1) Verbatim history copies of every M* folder and root M2-M4 files
    for d in sorted([p for p in ROOT.iterdir() if p.is_dir() and p.name.startswith('M')], key=lambda p: p.name):
        dst = WS / 'history' / d.name
        record_copy(d, dst, 'history', verify=False)
        old_to_new[d.relative_to(ROOT).as_posix()] = {'history': dst.relative_to(ROOT).as_posix()}
    root_m_files = sorted([p for p in ROOT.iterdir() if p.is_file() and p.name.startswith('M')], key=lambda p: p.name)
    for f in root_m_files:
        mnum = f.name.split('_', 1)[0]  # M2 -> M02, M3 -> M03, M4 -> M04
        if mnum.startswith('M') and mnum[1:].isdigit():
            folder = 'M%02d' % int(mnum[1:])
        else:
            folder = 'M_OTHER'
        dst = WS / 'history' / folder / f.name
        record_copy(f, dst, 'history', verify=False)
        old_to_new[f.relative_to(ROOT).as_posix()] = {'history': dst.relative_to(ROOT).as_posix()}

    # 2) Promoted configs (verbatim copies)
    config_copies = {
        'tools/character_pipeline/configs/kamiya_nao_gust_of_passion.json': 'kamiya_nao_gust_of_passion/legacy_tools.json',
        'tools/character_pipeline/configs/abe_nana_usamin_the_secret.json': 'abe_nana_usamin_the_secret/legacy_tools.json',
        'tools/character_pipeline/configs/moroboshi_kirari_happy_happy_wonderland.json': 'moroboshi_kirari_happy_happy_wonderland/legacy_tools.json',
        'tools/character_pipeline/configs/takamori_aiko_reception_of_smiles.json': 'takamori_aiko_reception_of_smiles/legacy_tools.json',
        'M12_AUTOMATION/drafts/tada_riina_dear_my_music_hq_only.draft.json': 'tada_riina_dear_my_music/m12_hq_only.json',
        'M14_AUTOMATION/configs/takamori_aiko_reception_of_smiles_base_enabled.draft.json': 'takamori_aiko_reception_of_smiles/m14_base_enabled.json',
        'M15_AUTOMATION/export_project_m15_configs/kamiya_nao_gust_of_passion.json': 'kamiya_nao_gust_of_passion/m15_export.json',
        'M15_AUTOMATION/export_project_m15_configs/abe_nana_usamin_the_secret.json': 'abe_nana_usamin_the_secret/m15_export.json',
        'M15_AUTOMATION/export_project_m15_configs/moroboshi_kirari_happy_happy_wonderland.json': 'moroboshi_kirari_happy_happy_wonderland/m15_export.json',
        'M15_AUTOMATION/export_project_m15_configs/takamori_aiko_reception_of_smiles.json': 'takamori_aiko_reception_of_smiles/m15_export.json',
        'M15_AUTOMATION/export_project_m15_configs/tada_riina_dear_my_music.json': 'tada_riina_dear_my_music/m15_export.json',
        'M16_AUTOMATION/configs/takamori_aiko_black_forest_maiden.json': 'takamori_aiko_black_forest_maiden/m16_approved.json',
    }
    for old, rel in config_copies.items():
        src = ROOT / old; dst = WS / 'configs' / rel
        record_copy(src, dst, 'config', verify=True)
        old_to_new.setdefault(old, {})['promoted'] = [dst.relative_to(ROOT).as_posix()]

    # 3) Promoted current Unity projects
    project_copies = {
        'M14_AUTOMATION/shared_unity_project': 'projects/shared_unity_project',
        'M15_AUTOMATION/export_project': 'projects/export_project',
    }
    for old, rel in project_copies.items():
        dst = WS / rel
        record_copy(ROOT / old, dst, 'project', verify=True)
        old_to_new.setdefault(old, {})['promoted'] = [dst.relative_to(ROOT).as_posix()]

    # 4) Research
    research_copies = {
        'M5_MULTI_CHARACTER_RESEARCH': 'research/multi_character',
        'M9_AUTOMATION/shader_investigation': 'research/chara_tex_luminous',
        'M16_AUTOMATION/chara_tex_flake': 'research/chara_tex_flake',
    }
    for old, rel in research_copies.items():
        dst = WS / rel
        record_copy(ROOT / old, dst, 'research', verify=True)
        old_to_new.setdefault(old, {})['promoted'] = [dst.relative_to(ROOT).as_posix()]

    # 5) Current regenerable caches under workspace/cache/<costume>/<run_id>
    cache_copies = []
    for cid in ['amiya', 'kamiya_nao_gust_of_passion', 'abe_nana_usamin_the_secret',
                'moroboshi_kirari_happy_happy_wonderland', 'takamori_aiko_reception_of_smiles',
                'tada_riina_dear_my_music']:
        pass
    for cid in ['kamiya_nao_gust_of_passion', 'abe_nana_usamin_the_secret',
                'moroboshi_kirari_happy_happy_wonderland', 'takamori_aiko_reception_of_smiles',
                'tada_riina_dear_my_music']:
        for old_base, run_id in [('M14_AUTOMATION/work', 'm14_shared'), ('M15_AUTOMATION/work', 'm15_export')]:
            src = ROOT / old_base / cid
            if src.is_dir():
                dst = WS / 'cache' / cid / run_id
                cache_copies.append((src, dst, f'cache/{cid}/{run_id}'))
    for src_rel, cid, run_id in [
        ('M16_AUTOMATION/work/takamori_aiko_black_forest_maiden', 'takamori_aiko_black_forest_maiden', 'm16_add'),
        ('M16_AUTOMATION/work/takamori_aiko_reception_of_smiles', 'takamori_aiko_reception_of_smiles', 'm16_add'),
    ]:
        src = ROOT / src_rel
        if src.is_dir():
            cache_copies.append((src, WS / 'cache' / cid / run_id, f'cache/{cid}/{run_id}'))
    for src, dst, rel in cache_copies:
        record_copy(src, dst, 'cache', verify=True)
        old = src.relative_to(ROOT).as_posix()
        old_to_new.setdefault(old, {})['promoted'] = [dst.relative_to(ROOT).as_posix()]

    # 6) Current run reports/validation (small, curated copies)
    run_copies = []
    # M14 per-costume sync reports
    for cid in ['kamiya_nao_gust_of_passion', 'abe_nana_usamin_the_secret',
                'moroboshi_kirari_happy_happy_wonderland', 'takamori_aiko_reception_of_smiles',
                'tada_riina_dear_my_music']:
        for suffix in ('json', 'err'):
            rel = f'M14_AUTOMATION/reports/sync_{cid}.{suffix}'
            if (ROOT / rel).is_file():
                run_copies.append((rel, f'runs/{cid}/m14_shared/sync_report.{suffix}'))
    for rel, dest in [
        ('M14_AUTOMATION/reports/shared_init.json', 'runs/_shared/m14_shared/shared_init.json'),
        ('M14_AUTOMATION/reports/shared_validate_final.json', 'runs/_shared/m14_shared/shared_validate_final.json'),
        ('M14_AUTOMATION/reports/shared_validate_initial.json', 'runs/_shared/m14_shared/shared_validate_initial.json'),
        ('M14_AUTOMATION/reports/shared_upgrade_plan.json', 'runs/_shared/m14_shared/shared_upgrade_plan.json'),
        ('M14_AUTOMATION/reports/base_enable_final.json', 'runs/takamori_aiko_reception_of_smiles/m14_shared/base_enable_final.json'),
        ('M14_AUTOMATION/reports/base_enable_from_disabled.json', 'runs/takamori_aiko_reception_of_smiles/m14_shared/base_enable_from_disabled.json'),
        ('M14_AUTOMATION/reports/base_disable_from_enabled.json', 'runs/takamori_aiko_reception_of_smiles/m14_shared/base_disable_from_enabled.json'),
        ('M14_AUTOMATION/reports/readd_moroboshi_kirari_happy_happy_wonderland.json', 'runs/moroboshi_kirari_happy_happy_wonderland/m14_shared/readd.json'),
        ('M14_AUTOMATION/reports/remove_moroboshi_kirari_happy_happy_wonderland.json', 'runs/moroboshi_kirari_happy_happy_wonderland/m14_shared/remove.json'),
    ]:
        if (ROOT / rel).is_file(): run_copies.append((rel, dest))
    for cid in ['kamiya_nao_gust_of_passion', 'abe_nana_usamin_the_secret',
                'moroboshi_kirari_happy_happy_wonderland', 'takamori_aiko_reception_of_smiles',
                'tada_riina_dear_my_music']:
        for suffix in ('json', 'err'):
            rel = f'M15_AUTOMATION/reports/add_{cid}.{suffix}'
            if (ROOT / rel).is_file():
                run_copies.append((rel, f'runs/{cid}/m15_export/report.{suffix}'))
    for rel, dest in [
        ('M15_AUTOMATION/reports/add_tada_riina_dear_my_music_reexport.json', 'runs/tada_riina_dear_my_music/m15_export/reexport.json'),
        ('M15_AUTOMATION/reports/add_shared_project_smoke.json', 'runs/_shared/m15_export/shared_project_smoke.json'),
        ('M16_AUTOMATION/reports/add_takamori_aiko_black_forest_maiden.json', 'runs/takamori_aiko_black_forest_maiden/m16_add/report.json'),
        ('M16_AUTOMATION/dry_run/final/results.json', 'runs/_all/m16_dry_run/results.json'),
    ]:
        if (ROOT / rel).is_file(): run_copies.append((rel, dest))
    # validation evidence
    for rel in sorted((ROOT / 'M14_AUTOMATION/validation').glob('*')):
        if rel.is_file():
            run_copies.append((rel.relative_to(ROOT).as_posix(), f'runs/_shared/m14_validation/{rel.name}'))
    for rel in sorted((ROOT / 'M15_AUTOMATION/validation').glob('*')):
        if rel.is_file():
            run_copies.append((rel.relative_to(ROOT).as_posix(), f'runs/_shared/m15_validation/{rel.name}'))
    for rel in sorted((ROOT / 'M16_AUTOMATION/validation').glob('*')):
        if rel.is_file():
            run_copies.append((rel.relative_to(ROOT).as_posix(), f'runs/_shared/m16_validation/{rel.name}'))
    for old, new_rel in run_copies:
        src = ROOT / old; dst = WS / new_rel
        record_copy(src, dst, 'run', verify=True)
        old_to_new.setdefault(old, {})['promoted'] = [new_rel]

    # 7) Outside-M observed output/cache scratch dirs (requested by approved design)
    scratch = {
        'tools/character_pipeline/out': 'cache/external_scratch/character_pipeline_out',
        'tools/character_pipeline/out_m15_configs': 'cache/external_scratch/out_m15_configs',
        'tools/character_pipeline/out_work': 'cache/external_scratch/out_work',
        'tools/character_pipeline/outunity': 'cache/external_scratch/outunity',
        'tools/character_pipeline/outunity_m15_configs': 'cache/external_scratch/outunity_m15_configs',
        'tools/character_pipeline/outunity_m15_work': 'cache/external_scratch/outunity_m15_work',
        'tools/character_pipeline/proof_m15_configs': 'cache/external_scratch/proof_m15_configs',
        'tools/proof_work': 'cache/external_scratch/tools_proof_work',
    }
    for old, rel in scratch.items():
        src = ROOT / old
        if src.exists():
            dst = WS / rel
            record_copy(src, dst, 'external_scratch', verify=True)
            old_to_new.setdefault(old, {})['promoted'] = [rel]

    # 8) Hash manifest for every copied file + verification
    manifest_entries = []
    verified = 0
    for src, dst, category in copied_operations:
        for sp, rel in file_records(src):
            dp = dst / rel if dst.is_dir() or src.is_dir() else dst
            if not dp.is_file():
                raise RuntimeError(f'missing copied destination file: {dp}')
            h_src = sha(sp)
            h_dst = sha(dp)
            if h_src != h_dst:
                raise RuntimeError(f'hash mismatch after copy: {sp} -> {dp}')
            verified += 1
            manifest_entries.append({
                'source': sp.relative_to(ROOT).as_posix(),
                'destination': dp.relative_to(ROOT).as_posix(),
                'category': category,
                'size_bytes': dp.stat().st_size,
                'sha256': h_src,
            })
    manifest = {'schema_version': 1, 'milestone': 'M17 workspace migration',
                'root': WS.relative_to(ROOT).as_posix(), 'reflink': reflink,
                'copied_file_records': len(manifest_entries), 'entries': manifest_entries}
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    verification = {'schema_version': 1, 'status': 'PASSED', 'verified_file_copies': verified,
                    'copied_operations': len(copied_operations),
                    'all_source_and_destination_hashes_match': True,
                    'source_originals_untouched': True, 'reflink': reflink}
    VERIFY.write_text(json.dumps(verification, indent=2, sort_keys=True) + '\n')

    # 9) Index
    costumes = {
        'kamiya_nao_gust_of_passion': {'character': 'Kamiya Nao', 'costume': 'Gust of Passion', 'profile': 'standard'},
        'abe_nana_usamin_the_secret': {'character': 'Abe Nana', 'costume': 'Usamin The Secret', 'profile': 'standard'},
        'moroboshi_kirari_happy_happy_wonderland': {'character': 'Moroboshi Kirari', 'costume': 'Happy Happy☆Wonderland', 'profile': 'standard'},
        'takamori_aiko_reception_of_smiles': {'character': 'Takamori Aiko', 'costume': 'Reception Of Smiles', 'profile': 'standard'},
        'tada_riina_dear_my_music': {'character': 'Tada Riina', 'costume': 'Dear My Music', 'profile': 'hq-only'},
        'takamori_aiko_black_forest_maiden': {'character': 'Takamori Aiko', 'costume': 'Black Forest Maiden', 'profile': 'standard'},
        'kamiya_nao_over_the_rainbow': {'character': 'Kamiya Nao', 'costume': 'Over the Rainbow', 'profile': 'standard'},
        'abe_nana_romance_with_usamin': {'character': 'Abe Nana', 'costume': 'Romance With Usamin', 'profile': 'hq-only'},
        'moroboshi_kirari_shimmering_star_empress': {'character': 'Moroboshi Kirari', 'costume': 'Shimmering Star Empress', 'profile': 'standard'},
        'moroboshi_kirari_sparkling_hot_spring_beauty': {'character': 'Moroboshi Kirari', 'costume': 'Sparkling☆Hot Spring Beauty', 'profile': 'hq-only'},
        'tada_riina_wannabe_legend': {'character': 'Tada Riina', 'costume': 'Wannabe Legend', 'profile': 'standard'},
    }
    # Config references per project/costume
    config_index = {}
    for rel in sorted((WS / 'configs').rglob('*.json')):
        config_index[rel.relative_to(WS).as_posix()] = rel.relative_to(ROOT).as_posix()
    dry_run = json.loads((ROOT / 'M16_AUTOMATION/dry_run/final/results.json').read_text())
    dry_by_name = {f"{r['character']}::{r['costume']}": r for r in dry_run['results']}
    for cid, info in costumes.items():
        key = f"{info['character']}::{info['costume']}"
        d = dry_by_name.get(key)
        if d:
            info['dry_run_default_status'] = d['default_run']['status']
            info['dry_run_default_blockers'] = d['default_run']['blockers']
            info['dry_run_with_approvals_status'] = d['approved_run']['status'] if d['approved_run'] else None
            info['dry_run_error'] = d['default_run']['error']
        info['unity_checks'] = 'NOT_TESTED'
        info['visual_checks'] = 'NOT_TESTED'
    index = {
        'schema_version': 1,
        'milestone': 'M17 workspace reorganization',
        'workspace_root': WS.relative_to(ROOT).as_posix(),
        'unity_checks': 'NOT_TESTED', 'visual_checks': 'NOT_TESTED',
        'migration': {'manifest': MANIFEST.relative_to(ROOT).as_posix(),
                      'verification': VERIFY.relative_to(ROOT).as_posix(),
                      'source_originals_untouched': True,
                      'reflink': reflink,
                      'history_roots': sorted(p.name for p in (WS / 'history').iterdir() if p.is_dir()),
                      'total_copied_file_records': len(manifest_entries)},
        'projects': {
            'shared_unity_project': {'path': 'workspace/projects/shared_unity_project', 'source': 'M14_AUTOMATION/shared_unity_project',
                                     'installed_costumes': ['kamiya_nao_gust_of_passion','abe_nana_usamin_the_secret','moroboshi_kirari_happy_happy_wonderland','takamori_aiko_reception_of_smiles','tada_riina_dear_my_music']},
            'export_project': {'path': 'workspace/projects/export_project', 'source': 'M15_AUTOMATION/export_project',
                               'exported_costumes': ['kamiya_nao_gust_of_passion','abe_nana_usamin_the_secret','moroboshi_kirari_happy_happy_wonderland','takamori_aiko_reception_of_smiles','tada_riina_dear_my_music']},
        },
        'costumes': costumes,
        'configs': config_index,
        'runs': {'root': 'workspace/runs', 'entries': sorted({'/'.join(Path(v['promoted'][0]).parts[:3]) for k,v in old_to_new.items() if 'promoted' in v and v['promoted'][0].startswith('runs/')})},
        'known_blockers': [
            {'costume': 'moroboshi_kirari_shimmering_star_empress', 'code': 'MISSING_CHARA_TEX_FLAKE_TEMPLATE',
             'status': 'AWAITING_APPROVAL', 'report': 'workspace/research/chara_tex_flake/CHARA_TEX_FLAKE_REPORT.md'},
            {'costume': 'tada_riina_wannabe_legend', 'code': 'AMBIGUOUS_BASE_HQ_BODY_ARMATURE',
             'status': 'NEEDS_SEPARATE_DECISION'},
        ],
        'old_to_new': old_to_new,
    }
    INDEX_JSON.write_text(json.dumps(index, indent=2, sort_keys=True, ensure_ascii=False) + '\n')
    lines = [
        '# Workspace Index', '',
        '**Latest status of every costume and run.** Unity and visual checks remain `NOT_TESTED`.',
        '', f'- Historical roots: {len(index["migration"]["history_roots"])} verbatim copies under `workspace/history/`',
        f'- Copied file records verified: {len(manifest_entries)}',
        f'- Hash manifest: `{MANIFEST.relative_to(ROOT).as_posix()}`',
        f'- Migration verification: `{VERIFY.relative_to(ROOT).as_posix()}`',
        '', '## Costumes', '',
        '| Costume ID | Character / Costume | Profile | Default last dry-run | With approvals | Blocker / error |',
        '|---|---|---|---|---|---|',
    ]
    for cid, info in costumes.items():
        block = info['dry_run_default_blockers'] or []
        codes = ', '.join(b.get('code','') for b in block) if block else ''
        err = info.get('dry_run_error') or ''
        lines.append(f"| `{cid}` | {info['character']} / {info['costume']} | `{info['profile']}` | `{info.get('dry_run_default_status')}` | `{info.get('dry_run_with_approvals_status') or '-'}` | {codes or err} |")
    lines += ['', '## Current projects', '',
              '- `workspace/projects/shared_unity_project` — M14 shared Unity project (installed 5 costumes; unchanged)',
              '- `workspace/projects/export_project` — M15 Unity asset-export project (5 exported costumes; unchanged)',
              '', '## Current caches / research / history', '',
              '- `workspace/cache/<costume>/<run_id>/` — regenerable work caches copied with reflinks',
              '- `workspace/research/multi_character/`, `workspace/research/chara_tex_luminous/`, `workspace/research/chara_tex_flake/`',
              '- `workspace/history/M*/` + `workspace/history/M02|M03|M04/` — verbatim historical copies, no reports rewritten',
              '', '## Known blockers', '',
              '- `moroboshi_kirari_shimmering_star_empress`: CharaTexFlake template awaiting approval (investigation only).',
              '- `tada_riina_wannabe_legend`: Base/HQ body armature subset mismatch; separate decision required.',
              '- Unity Editor import/compile/runtime/playback/visual checks: `NOT_TESTED`.',
              '']
    INDEX_MD.write_text('\n'.join(lines))
    print(json.dumps({'status': 'PASSED', 'copied_records': len(manifest_entries), 'history_roots': len(index['migration']['history_roots']), 'workspace': str(WS)}, indent=2))

if __name__ == '__main__':
    main()
