import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.configuration.config import load_config
from character_pipeline.add import assets as E
from character_pipeline.add.costume import M15Error, add_costume, default_config_path, detect_profile, detect_render_pipeline, _preflight_export, _preflight_shared

TARGET = FIXTURES / 'm15/export_project'
CONFIGS = FIXTURES / 'm15/configs'
REPORTS = FIXTURES / 'm15/reports'
VALIDATION = FIXTURES / 'm15/validation'
WORK = FIXTURES / 'work'
COSTUMES = {
    'kamiya_nao_gust_of_passion': FIXTURES / 'models/Kamiya Nao/Gust of Passion',
    'abe_nana_usamin_the_secret': FIXTURES / 'models/Abe Nana/Usamin The Secret',
    'moroboshi_kirari_happy_happy_wonderland': FIXTURES / 'models/Moroboshi Kirari/Happy Happy☆Wonderland',
    'takamori_aiko_reception_of_smiles': FIXTURES / 'models/Takamori Aiko/Reception Of Smiles',
    'tada_riina_dear_my_music': FIXTURES / 'models/Tada Riina/Dear My Music',
}


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _snapshot(root: Path):
    return {p.relative_to(root).as_posix(): _sha(p) for p in root.rglob('*') if p.is_file()}


class M15AddTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (TARGET / 'Assets/CharacterExports').is_dir() or not (REPORTS / 'add_kamiya_nao_gust_of_passion.json').is_file():
            raise unittest.SkipTest('M15 export artifact not present')
        # Keep earlier M15 work artifacts read-only: reuse their existing stage caches
        # even when current pipeline code hashes differ from the historical run.
        import tempfile
        cls._ws_tmp = tempfile.mkdtemp(prefix='m15_fixture_ws_')
        cls._old_ws_env = os.environ.get('CHARACTER_PIPELINE_WORKSPACE')
        os.environ['CHARACTER_PIPELINE_WORKSPACE'] = cls._ws_tmp
        from character_pipeline.shared import shared_project as _sp
        from character_pipeline.add import costume as _m15
        cls._sp_orig_prepare = _sp._prepare_work
        cls._m15_orig_prepare = _m15._prepare_work
        def _readonly_prepare(cfg, work_dir, *, reuse=True):
            wd = Path(work_dir)
            marker = wd / 'stages_cache.json'
            stage_ids = ['01_discovery', '02_analysis', '03_geometry', '04_materials', '05_animation']
            if reuse and marker.is_file() and all((wd / 'stages' / sid / 'status.json').is_file() for sid in stage_ids):
                return {'cache_hit': True, 'work_dir': wd, 'cache_key': json.loads(marker.read_text()).get('cache_key')}
            return cls._sp_orig_prepare(cfg, work_dir, reuse=reuse)
        cls._sp_orig_write_json = _sp.write_json
        def _no_artifact_stage8_write(path_obj, *args, **kwargs):
            ps = str(path_obj)
            if 'tests/fixtures/work' in ps and 'stages/08_shared_validation' in ps.replace('\\', '/'):
                return None
            return cls._sp_orig_write_json(path_obj, *args, **kwargs)
        _sp._prepare_work = _readonly_prepare
        _m15._prepare_work = _readonly_prepare
        _sp.write_json = _no_artifact_stage8_write

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, '_sp_orig_prepare'):
            from character_pipeline.shared import shared_project as _sp
            from character_pipeline.add import costume as _m15
            _sp._prepare_work = cls._sp_orig_prepare
            _m15._prepare_work = cls._m15_orig_prepare
            if hasattr(cls, '_sp_orig_write_json'):
                _sp.write_json = cls._sp_orig_write_json
        import shutil as _shutil
        if getattr(cls, '_ws_tmp', None):
            if getattr(cls, '_old_ws_env', None) is None:
                os.environ.pop('CHARACTER_PIPELINE_WORKSPACE', None)
            else:
                os.environ['CHARACTER_PIPELINE_WORKSPACE'] = cls._old_ws_env
            _shutil.rmtree(cls._ws_tmp, ignore_errors=True)

    def _copy_export_project(self, td):
        dst = Path(td) / 'export_project'
        shutil.copytree(TARGET, dst)
        return dst

    def test_export_all_five_artifact_layout_shared_shaders_fbx_and_anim(self):
        reports = {}
        for cid in COSTUMES:
            p = REPORTS / f'add_{cid}.json'
            self.assertTrue(p.is_file(), cid)
            reports[cid] = json.loads(p.read_text())
            self.assertEqual(reports[cid]['status'], 'PASSED', reports[cid].get('error'))
            self.assertEqual(reports[cid]['validation']['status'], 'PASSED')
        self.assertEqual(reports['takamori_aiko_reception_of_smiles']['variant_profile_label'], 'STANDARD')
        self.assertEqual(reports['takamori_aiko_reception_of_smiles']['base_variant_status'], 'ENABLED')
        self.assertEqual(reports['tada_riina_dear_my_music']['variant_profile_label'], 'HQ_ONLY')
        self.assertEqual(reports['tada_riina_dear_my_music']['base_variant_status'], 'HQ_ONLY')
        for cid in ('kamiya_nao_gust_of_passion', 'abe_nana_usamin_the_secret', 'moroboshi_kirari_happy_happy_wonderland'):
            self.assertEqual(reports[cid]['variant_profile_label'], 'BASE_DISABLED')
            self.assertEqual(reports[cid]['base_variant_status'], 'BASE_DISABLED')
        validation = E.validate_exported_project(TARGET)
        self.assertEqual(validation['status'], 'PASSED', validation)
        self.assertEqual(sorted(validation['exported_costumes']), sorted(COSTUMES))
        # Existing content and project settings untouched (initial snapshot).
        initial = json.loads((VALIDATION / 'export_project_initial_snapshot.json').read_text())
        for rel, h in initial.items():
            self.assertTrue((TARGET / rel).is_file(), rel)
            self.assertEqual(_sha(TARGET / rel), h, rel)
        # Only costume folders and shared shader folder receive new files.
        allowed_files = set()
        for p in (TARGET / 'Assets/CharacterExports').rglob('*'):
            if p.is_file():
                allowed_files.add(p.relative_to(TARGET).as_posix())
        for p in TARGET.rglob('*'):
            if p.is_file():
                rel = p.relative_to(TARGET).as_posix()
                if rel in initial:
                    continue
                self.assertIn(rel, allowed_files, rel)
                self.assertTrue(rel.startswith('Assets/CharacterExports/'), rel)
        # No files outside costume folders except shared shaders folder; no root costume .meta.
        for rel in allowed_files:
            if rel.startswith('Assets/CharacterExports/_Shared/Shaders/'):
                continue
            self.assertTrue(any(rel.startswith(f'Assets/CharacterExports/{cid}/') for cid in COSTUMES), rel)
        # Shared shaders once, fixed GUIDs, identical template contents.
        shared_dir = TARGET / 'Assets/CharacterExports/_Shared/Shaders'
        shader_files = sorted(p.name for p in shared_dir.iterdir() if p.is_file() and not p.name.endswith('.meta'))
        expected_files = sorted({f for cid in COSTUMES for f in reports[cid]['shared_shaders']['files']})
        self.assertEqual(shader_files, expected_files)
        for fn in shader_files:
            self.assertEqual((shared_dir / fn).read_bytes(), (TEMPLATES_ROOT / 'shaders' / fn).read_bytes(), fn)
            meta = (shared_dir / (fn + '.meta')).read_text()
            self.assertIn('guid: ' + E.shared_shader_guid(fn), meta)
        # No C#/scenes/prefabs/settings/assets or per-costume shader copies.
        for p in (TARGET / 'Assets/CharacterExports').rglob('*'):
            if not p.is_file():
                continue
            self.assertNotIn(p.suffix.lower(), ('.cs', '.unity', '.prefab', '.asset'), str(p))
            if '/Shaders/' in p.as_posix() and '_Shared' not in p.as_posix():
                self.fail(f'per-costume shader copy: {p}')
            self.assertNotEqual(p.name, 'facial_pose_data.json')
        # Aiko Base enabled, Riina HQ-only; no Base for others.
        for cid in COSTUMES:
            folder = TARGET / 'Assets/CharacterExports' / cid
            files = [p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()]
            base_files = [f for f in files if 'Base' in f or '/Base/' in f]
            if cid == 'takamori_aiko_reception_of_smiles':
                self.assertTrue(any('/Base/' in f or f.endswith('_Base.fbx') for f in files), base_files)
                self.assertTrue(any(f.endswith('_Base.fbx') for f in files), files)
            else:
                self.assertEqual(base_files, [], cid)
        # Saved approved configs outside target project; inferences already approved.
        for cid in COSTUMES:
            cfgp = CONFIGS / f'{cid}.json'
            self.assertTrue(cfgp.is_file(), str(cfgp))
            self.assertNotIn(TARGET.resolve(), cfgp.resolve().parents)
        riina_cfg = json.loads((CONFIGS / 'tada_riina_dear_my_music.json').read_text())
        for ov in riina_cfg['materials']['texture_overrides']:
            self.assertNotIn('__REQUIRES_HUMAN_REVIEW', ov['reason'])
            self.assertIn('Human-approved inferred texture binding', ov['reason'])
        aiko_cfg = json.loads((CONFIGS / 'takamori_aiko_reception_of_smiles.json').read_text())
        self.assertEqual(aiko_cfg['source']['enabled_variants'], ['hq', 'base'])
        # FBX files: externalObjects remap only, no embedding, no postprocessor/C#; body material mapped.
        for cid in COSTUMES:
            rep = reports[cid]
            self.assertTrue(rep['fbx_materials']['external_remap_only'])
            self.assertFalse(rep['fbx_materials']['embedded_textures'])
            self.assertFalse(rep['fbx_materials']['postprocessor_copied'])
            folder = TARGET / 'Assets/CharacterExports' / cid
            for fbx in folder.glob('Models/*.fbx'):
                meta = Path(str(fbx) + '.meta').read_text()
                self.assertIn('    materialImportMode: 2\n', meta)
                ext = E.V.parse_fbx_external_objects(meta)
                self.assertTrue(ext, fbx)
                material_guids = {}
                for mp in folder.glob('Materials/*/*.mat.meta'):
                    im = E._extract_guid(mp.read_text())
                    material_guids[im] = mp.with_suffix('')
                for mat_name, guid in ext.items():
                    self.assertIn(guid, material_guids, (cid, fbx, mat_name, guid))
                    self.assertTrue(material_guids[guid].is_file())
                body_names = []
                for rel, m in rep['fbx_materials']['models'].items():
                    if rel == fbx.relative_to(TARGET).as_posix():
                        body_names = m['body_material_names']
                self.assertTrue(body_names)
                for bn in body_names:
                    self.assertIn(bn, ext)
                self.assertNotIn(b'\x89PNG\r\n\x1a\n', fbx.read_bytes())
        # Anim audit: current M14 clips had no runtime curves; M15 exported clips do.
        audit = json.loads((VALIDATION / 'current_anim_curve_audit.json').read_text())
        self.assertTrue(audit['samples'])
        self.assertTrue(all(not s['has_runtime_curves'] and s['has_editor_curves'] for s in audit['samples'].values()))
        for cid in COSTUMES:
            anims = list((TARGET / 'Assets/CharacterExports' / cid / 'Animations').glob('*.anim'))
            self.assertTrue(anims)
            for a in anims[:3]:
                ar = E.parse_anim_runtime_audit(a.read_text())
                self.assertTrue(ar['has_runtime_curves'], a)
                self.assertTrue(ar['curve_paths'], a)
                self.assertEqual(ar['m_Legacy'], '0')
        # Re-export evidence keeps approvals and touches only Riina folder.
        ev = json.loads((VALIDATION / 'reexport_riina_evidence.json').read_text())
        self.assertTrue(ev['reused_approved_config'])
        self.assertTrue(ev['approved_config_unchanged'])
        self.assertTrue(ev['config_outside_target_project'])
        self.assertTrue(ev['all_changed_under_same_costume_folder'])
        self.assertFalse(ev['inferred_binding_markers_in_saved_config'])
        self.assertEqual(ev['validation_status'], 'PASSED')

    def _mock_init_to_inferred_draft(self):
        from unittest import mock
        import shutil as _shutil
        fixture_draft = FIXTURES / 'configs/riina_inferred_draft.json'
        def fake_init(source, draft_path, report=None, work_dir=None, **kwargs):
            Path(draft_path).write_text(fixture_draft.read_text())
            if report is not None:
                Path(report).write_text('{}')
            return {}
        return mock.patch('character_pipeline.add.costume.init_config', side_effect=fake_init)

    def test_dry_run_blocks_inferred_approval_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as td, self._mock_init_to_inferred_draft():
            td = Path(td)
            target = td / 'target'; (target / 'Assets').mkdir(parents=True)
            cfgp = td / 'outside_configs' / 'tada_riina.json'
            before = _snapshot(target)
            # Dry-run with no inferred approval: BLOCKED, no writes.
            rep = add_costume(COSTUMES['tada_riina_dear_my_music'], export_to=target, dry_run=True,
                              config_out=cfgp, work_dir=WORK / 'tada_riina_dear_my_music')
            self.assertEqual(rep['status'], 'BLOCKED')
            self.assertIn('INFERRED_TEXTURE_BINDING_APPROVAL_REQUIRED', [b['code'] for b in rep['blockers']])
            self.assertEqual(_snapshot(target), before)
            self.assertFalse(cfgp.exists())
            # Dry-run with exact separate approvals: PLAN, still no writes.
            rep2 = add_costume(COSTUMES['tada_riina_dear_my_music'], export_to=target, dry_run=True,
                               config_out=cfgp,
                               approve_inferred_bindings=[
                                   'mt_chr0178_2705_cheek._MainTex=tx_chr0178_2705_cheek_C',
                                   'mt_chr0178_2705_cheek._MainTexAlpha=tx_chr0178_2705_cheek_A'],
                               work_dir=WORK / 'tada_riina_dear_my_music')
            self.assertEqual(rep2['status'], 'PLAN', rep2.get('blockers'))
            self.assertEqual(_snapshot(target), before)
            self.assertFalse(cfgp.exists())
            # Actual run with --yes only (no stdin/inferred approvals) aborts without writes.
            with mock.patch('sys.stdin', mock.Mock(readline=mock.Mock(return_value=''))):
                with self.assertRaises(M15Error) as ctx:
                    add_costume(COSTUMES['tada_riina_dear_my_music'], export_to=target, yes=True,
                                config_out=cfgp, work_dir=WORK / 'tada_riina_dear_my_music')
            self.assertIn('inferred texture binding not approved', str(ctx.exception))
            self.assertEqual(_snapshot(target), before)
            self.assertFalse(cfgp.exists())

    def test_render_pipeline_override_lock_and_collisions(self):
        cfg_aiko_path = CONFIGS / 'takamori_aiko_reception_of_smiles.json'
        cfg_aiko = load_config(cfg_aiko_path)
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            target = td / 'target'; (target / 'Assets').mkdir(parents=True)
            # lockfile refusal
            (target / 'Temp').mkdir(); (target / 'Temp/UnityLockfile').write_text('locked')
            rep = add_costume(COSTUMES['takamori_aiko_reception_of_smiles'], export_to=target, dry_run=True,
                              config_out=cfg_aiko_path, work_dir=WORK / 'takamori_aiko_reception_of_smiles')
            self.assertEqual(rep['status'], 'BLOCKED')
            self.assertIn('UNITY_LOCKFILE_PRESENT', [b['code'] for b in rep['blockers']])
            (target / 'Temp/UnityLockfile').unlink()
            # URP detection refuse + explicit override warning
            (target / 'Packages').mkdir()
            (target / 'Packages/manifest.json').write_text(json.dumps({'dependencies': {'com.unity.render-pipelines.universal': '14.0.0'}}))
            self.assertEqual(detect_render_pipeline(target)['pipeline'], 'urp')
            rep = add_costume(COSTUMES['takamori_aiko_reception_of_smiles'], export_to=target, dry_run=True,
                              config_out=cfg_aiko_path, work_dir=WORK / 'takamori_aiko_reception_of_smiles')
            self.assertEqual(rep['status'], 'BLOCKED')
            self.assertIn('URP_HDRP_PROJECT', [b['code'] for b in rep['blockers']])
            rep = add_costume(COSTUMES['takamori_aiko_reception_of_smiles'], export_to=target, dry_run=True,
                              config_out=cfg_aiko_path, allow_urp_hdrp=True,
                              work_dir=WORK / 'takamori_aiko_reception_of_smiles')
            self.assertEqual(rep['status'], 'PLAN')
            self.assertIn('RENDER_PIPELINE_OVERRIDE', [w['code'] for w in rep['warnings']])
            (target / 'Packages/manifest.json').write_text(json.dumps({'dependencies': {}}))
            # HDRP also detected
            (target / 'Packages/manifest.json').write_text(json.dumps({'dependencies': {'com.unity.render-pipelines.high-definition': '14.0.0'}}))
            self.assertEqual(detect_render_pipeline(target)['pipeline'], 'hdrp')
            (target / 'Packages/manifest.json').write_text(json.dumps({'dependencies': {}}))
            # path collision via parent file + GUID collision + shader name collision + shared shader conflict
            variants = {'active_variants': ['hq', 'base']}
            shared_files = E.needed_shared_shader_files(cfg_aiko, {'hq', 'base'})
            # path collision: Assets/CharacterExports is a file
            coll_t = td / 'coll_path'; (coll_t / 'Assets').mkdir(parents=True)
            (coll_t / 'Assets/CharacterExports').write_text('file blocking directory')
            pf = _preflight_export(coll_t, cfg_aiko, 'takamori_aiko_reception_of_smiles', variants, shared_files, [], overwrite=False, approve_shader_upgrade=False)
            self.assertIn('PATH_COLLISION', [b['code'] for b in pf['blockers']])
            # GUID collision
            coll_g = td / 'coll_guid'; (coll_g / 'Assets/Other').mkdir(parents=True)
            # pick a candidate guid from actual artifact config candidate paths
            cand = E.candidate_paths_for_config(cfg_aiko, 'takamori_aiko_reception_of_smiles', variants, [])
            first_guid = sorted(cand['guids'])[0]
            (coll_g / 'Assets/Other/Blocking.txt').write_text('x')
            (coll_g / 'Assets/Other/Blocking.txt.meta').write_text(f'fileFormatVersion: 2\nguid: {first_guid}\nTextScriptImporter:\n  externalObjects: {{}}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n')
            pf = _preflight_export(coll_g, cfg_aiko, 'takamori_aiko_reception_of_smiles', variants, shared_files, [], overwrite=False, approve_shader_upgrade=False)
            self.assertIn('GUID_COLLISION', [b['code'] for b in pf['blockers']])
            # shader name collision
            coll_s = td / 'coll_shader'; (coll_s / 'Assets/Other').mkdir(parents=True)
            (coll_s / 'Assets/Other/Conflict.shader').write_text('Shader "Cygames/3DLive/Chara/Transparent2Tex" { }\n')
            pf = _preflight_export(coll_s, cfg_aiko, 'takamori_aiko_reception_of_smiles', variants, shared_files, [], overwrite=False, approve_shader_upgrade=False)
            self.assertIn('SHADER_NAME_COLLISION', [b['code'] for b in pf['blockers']])
            # shared shader content difference requires explicit upgrade approval
            coll_u = td / 'coll_shared'; (coll_u / 'Assets/CharacterExports/_Shared/Shaders').mkdir(parents=True)
            fn = 'CharacterCommon.cginc'
            (coll_u / 'Assets/CharacterExports/_Shared/Shaders' / fn).write_text('// different content\n')
            pf = _preflight_export(coll_u, cfg_aiko, 'takamori_aiko_reception_of_smiles', variants, shared_files, [], overwrite=False, approve_shader_upgrade=False)
            self.assertIn('SHARED_SHADER_UPGRADE_APPROVAL_REQUIRED', [b['code'] for b in pf['blockers']])
            pf2 = _preflight_export(coll_u, cfg_aiko, 'takamori_aiko_reception_of_smiles', variants, shared_files, [], overwrite=False, approve_shader_upgrade=True)
            self.assertNotIn('SHARED_SHADER_UPGRADE_APPROVAL_REQUIRED', [b['code'] for b in pf2['blockers']])
            self.assertIn('SHARED_SHADER_UPGRADE_APPROVED', [w['code'] for w in pf2['warnings']])
            # no overwrite without flag / overwrite allows same folder
            coll_o = td / 'coll_overwrite'; (coll_o / 'Assets/CharacterExports' / 'takamori_aiko_reception_of_smiles').mkdir(parents=True)
            pf = _preflight_export(coll_o, cfg_aiko, 'takamori_aiko_reception_of_smiles', variants, shared_files, [], overwrite=False, approve_shader_upgrade=False)
            self.assertIn('OVERWRITE_REQUIRED', [b['code'] for b in pf['blockers']])
            pf = _preflight_export(coll_o, cfg_aiko, 'takamori_aiko_reception_of_smiles', variants, shared_files, [], overwrite=True, approve_shader_upgrade=False)
            self.assertNotIn('OVERWRITE_REQUIRED', [b['code'] for b in pf['blockers']])

    def test_shared_shader_upgrade_and_validation_rollback(self):
        cfg_aiko_path = CONFIGS / 'takamori_aiko_reception_of_smiles.json'
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            proj = self._copy_export_project(td)
            shared = proj / 'Assets/CharacterExports/_Shared/Shaders/CharacterCommon.cginc'
            original_sha = _sha(shared)
            shared.write_text(shared.read_text() + '\n// differing content requiring approved upgrade\n')
            before = _snapshot(proj)
            # Without upgrade approval: refuse, no writes.
            with self.assertRaises(M15Error) as ctx:
                add_costume(COSTUMES['takamori_aiko_reception_of_smiles'], export_to=proj, overwrite=True, yes=True,
                            config_out=cfg_aiko_path, work_dir=WORK / 'takamori_aiko_reception_of_smiles')
            self.assertTrue(any(b.get('code') == 'SHARED_SHADER_UPGRADE_APPROVAL_REQUIRED' for b in ctx.exception.blockers))
            self.assertEqual(_snapshot(proj), before)
            # With approval: upgrades shared shader, validates all exported costumes, writes Aiko folder.
            rep = add_costume(COSTUMES['takamori_aiko_reception_of_smiles'], export_to=proj, overwrite=True, yes=True,
                              config_out=cfg_aiko_path, approve_shader_upgrade=True,
                              work_dir=WORK / 'takamori_aiko_reception_of_smiles')
            self.assertEqual(rep['status'], 'PASSED', rep.get('error'))
            self.assertIn('Assets/CharacterExports/_Shared/Shaders/CharacterCommon.cginc', rep['shared_shaders']['upgraded'])
            self.assertEqual(rep['validation']['status'], 'PASSED')
            self.assertEqual(sorted(rep['validation']['exported_costumes']), sorted(COSTUMES))
            self.assertEqual(_sha(shared), original_sha)
            # Validation failure rollback: corrupt existing Riina material and shared shader, then approve upgrade -> validate existing fails, rollback shared.
            proj2 = self._copy_export_project(td / 'second')
            shared2 = proj2 / 'Assets/CharacterExports/_Shared/Shaders/CharacterCommon.cginc'
            shared2.write_text(shared2.read_text() + '\n// upgrade attempt\n')
            bad_mat = next((proj2 / 'Assets/CharacterExports/tada_riina_dear_my_music/Materials').rglob('*.mat'))
            bad_mat.write_text('corrupted material without m_TexEnvs header\n')
            before2 = _snapshot(proj2)
            with self.assertRaises(M15Error) as ctx2:
                add_costume(COSTUMES['takamori_aiko_reception_of_smiles'], export_to=proj2, overwrite=True, yes=True,
                            config_out=cfg_aiko_path, approve_shader_upgrade=True,
                            work_dir=WORK / 'takamori_aiko_reception_of_smiles')
            self.assertEqual(_snapshot(proj2), before2)

    def test_add_to_new_shared_project_uses_saved_approved_config_and_runtime_anims(self):
        cfg_aiko_path = CONFIGS / 'takamori_aiko_reception_of_smiles.json'
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / 'shared_project'
            rep = add_costume(COSTUMES['takamori_aiko_reception_of_smiles'], project=target, yes=True,
                              config_out=cfg_aiko_path,
                              work_dir=WORK / 'takamori_aiko_reception_of_smiles')
            self.assertEqual(rep['status'], 'PASSED', rep.get('error'))
            self.assertEqual(rep['mode'], 'shared')
            self.assertTrue(rep['reused_approved_config'])
            self.assertEqual(rep['validation']['status'], 'PASSED')
            anim = next((target / 'Assets/Characters/takamori_aiko_reception_of_smiles/Resources/takamori_aiko_reception_of_smiles/Animations').glob('*.anim'))
            ar = E.parse_anim_runtime_audit(anim.read_text())
            self.assertTrue(ar['has_runtime_curves'])
            self.assertTrue((target / 'Pipeline/shared_project.json').is_file())


if __name__ == '__main__':
    unittest.main()
