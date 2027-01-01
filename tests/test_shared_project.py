import copy
import hashlib
import json
import re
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
from character_pipeline.shared.shared_project import SharedProjectError, _preflight_collisions, init_shared_project, shared_remove, shared_sync, shared_upgrade, shared_validate, validate_shared_project

PROJECT = FIXTURES / 'shared_project'
WORK = FIXTURES / 'work'
CFG = {
    'kamiya_nao_gust_of_passion': FIXTURES / 'configs/legacy/kamiya_nao_gust_of_passion.json',
    'abe_nana_usamin_the_secret': FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json',
    'moroboshi_kirari_happy_happy_wonderland': FIXTURES / 'configs/legacy/moroboshi_kirari_happy_happy_wonderland.json',
    'takamori_aiko_reception_of_smiles': FIXTURES / 'configs/legacy/takamori_aiko_reception_of_smiles.json',
    'takamori_aiko_reception_of_smiles_base_enabled': FIXTURES / 'configs/aiko_base_enabled.json',
    'tada_riina_dear_my_music': FIXTURES / 'configs/riina_hq_only.json',
}
COSTUMES = ['kamiya_nao_gust_of_passion', 'abe_nana_usamin_the_secret',
            'moroboshi_kirari_happy_happy_wonderland', 'takamori_aiko_reception_of_smiles',
            'tada_riina_dear_my_music']


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _snapshot(project: Path, skip_staging=True):
    out = {}
    for p in sorted(project.rglob('*')):
        if not p.is_file():
            continue
        rel = p.relative_to(project).as_posix()
        if skip_staging and (rel.startswith('Pipeline/staging/') or rel == 'Pipeline/validation/shared_validation.json'):
            continue
        out[rel] = _sha(p)
    return out


def _other_changed(before, after, cid):
    target_prefix = f'Assets/Characters/{cid}'
    target_meta = f'Assets/Characters/{cid}.meta'
    target_state = {f'Pipeline/costumes/{cid}.json', f'Pipeline/migration/{cid}.json'}
    return sorted(k for k in set(before) | set(after)
                  if not (k.startswith(target_prefix) or k == target_meta or k in target_state)
                  and k != 'Pipeline/validation/shared_validation.json'
                  and not k.startswith('Pipeline/staging/')
                  and before.get(k) != after.get(k))


class M14SharedProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (PROJECT / 'Pipeline/shared_project.json').is_file():
            raise unittest.SkipTest('M14 shared project artifact not present')
        # Keep earlier M14 artifacts read-only during tests: reuse historical work
        # stage caches and do not rewrite validation reports inside the artifact.
        from character_pipeline.shared import shared_project as _sp
        cls._sp_orig_prepare = _sp._prepare_work
        cls._sp_orig_validate = _sp.validate_shared_project
        def _readonly_prepare(cfg, work_dir, *, reuse=True):
            wd = Path(work_dir)
            marker = wd / 'stages_cache.json'
            stage_ids = ['01_discovery', '02_analysis', '03_geometry', '04_materials', '05_animation']
            if reuse and marker.is_file() and all((wd / 'stages' / sid / 'status.json').is_file() for sid in stage_ids):
                return {'cache_hit': True, 'work_dir': wd, 'cache_key': json.loads(marker.read_text()).get('cache_key')}
            return cls._sp_orig_prepare(cfg, work_dir, reuse=reuse)
        def _readonly_validate(project, *, costume_id=None, write_report=False):
            if Path(project).resolve() == PROJECT.resolve():
                write_report = False
            return cls._sp_orig_validate(project, costume_id=costume_id, write_report=write_report)
        cls._sp_orig_write_json = _sp.write_json
        def _no_artifact_stage8_write(path_obj, *args, **kwargs):
            ps = str(path_obj)
            if 'tests/fixtures/work' in ps and 'stages/08_shared_validation' in ps.replace('\\', '/'):
                return None
            return cls._sp_orig_write_json(path_obj, *args, **kwargs)
        _sp._prepare_work = _readonly_prepare
        _sp.validate_shared_project = _readonly_validate
        _sp.write_json = _no_artifact_stage8_write

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, '_sp_orig_prepare'):
            from character_pipeline.shared import shared_project as _sp
            _sp._prepare_work = cls._sp_orig_prepare
            _sp.validate_shared_project = cls._sp_orig_validate
            if hasattr(cls, '_sp_orig_write_json'):
                _sp.write_json = cls._sp_orig_write_json

    def _copy_project(self, td):
        dst = Path(td) / 'shared_project'
        shutil.copytree(PROJECT, dst)
        return dst

    def test_shared_project_five_costumes_layout_states_and_validation(self):
        rep = shared_validate(PROJECT)
        self.assertEqual(rep['status'], 'PASSED', rep.get('issues'))
        self.assertEqual(rep['installed_costumes'], sorted(COSTUMES))
        self.assertEqual(rep['passed'], rep['total'])
        states = {k: v for k, v in rep['variant_states'].items()}
        self.assertEqual(states['tada_riina_dear_my_music']['variant_profile_label'], 'HQ_ONLY')
        self.assertEqual(states['tada_riina_dear_my_music']['variant_states']['base']['state'], 'HQ_ONLY')
        self.assertEqual(states['takamori_aiko_reception_of_smiles']['variant_profile_label'], 'STANDARD')
        self.assertEqual(states['takamori_aiko_reception_of_smiles']['variant_states']['base']['state'], 'ENABLED')
        for cid in COSTUMES:
            if cid not in ('tada_riina_dear_my_music', 'takamori_aiko_reception_of_smiles'):
                self.assertEqual(states[cid]['variant_profile_label'], 'BASE_DISABLED')
                self.assertEqual(states[cid]['variant_states']['base']['state'], 'BASE_DISABLED')
        # Skipped checks never report PASSED.
        for sk in rep['skipped_checks']:
            self.assertNotEqual(sk['status'], 'PASSED')
            self.assertIn(sk['status'], ('DISABLED', 'NOT_APPLICABLE'))
        # Shared code is a single copy outside costume folders and editor tools are Editor-only.
        shared_dir = PROJECT / 'Assets/CharacterPipeline'
        self.assertTrue((shared_dir / 'Runtime/CharacterPrototypeController.cs').is_file())
        self.assertTrue((shared_dir / 'Editor/CharacterEditorValidator.cs').is_file())
        self.assertTrue((shared_dir / 'Shaders/CharacterCommon.cginc').is_file())
        for cid in COSTUMES:
            folder = PROJECT / 'Assets/Characters' / cid
            self.assertFalse(list(folder.rglob('*.cs')))
            self.assertFalse(list(folder.rglob('*.shader')))
            self.assertFalse(list(folder.rglob('*.cginc')))
            self.assertTrue((folder / 'PROVENANCE.json').is_file())
        # Debug scenes are not in builds.
        build = (PROJECT / 'ProjectSettings/EditorBuildSettings.asset').read_text()
        self.assertNotIn('Debug/Scenes', build)
        self.assertNotIn('m_Scenes:\n  - ', build)
        # Resources keys are unique and prefixed with shared_id.
        keys = {}
        for p in (PROJECT / 'Assets').rglob('*'):
            if p.is_file() and p.name != '' and '/Resources/' in p.as_posix() and not p.name.endswith('.meta'):
                key = p.as_posix().split('/Resources/', 1)[1].rsplit('.', 1)[0]
                self.assertNotIn(key, keys, key)
                keys[key] = p
                if p.is_relative_to(PROJECT / 'Assets/Characters'):
                    cid = p.relative_to(PROJECT / 'Assets/Characters').parts[0]
                    self.assertTrue(key.startswith(cid + '/'), key)
                else:
                    self.assertEqual(key, 'CharacterPipeline/PrototypeGround')
        # Migration records cover legacy M8Prototype namespace / seeds / GUID mapping.
        for cid in COSTUMES:
            mig = json.loads((PROJECT / f'Pipeline/migration/{cid}.json').read_text())
            self.assertEqual(mig['legacy_namespace'], 'M8Prototype')
            self.assertEqual(mig['shared_namespace'], 'CharacterPipeline')
            self.assertIn('controller_guid_prefix', mig['legacy_seeds'])
            self.assertGreater(mig['legacy_guid_count'], 0)
            self.assertTrue(mig['retired_legacy_guids'])
            self.assertTrue(mig['legacy_to_shared_guid_mapping'])

    def test_base_enable_then_disable_removes_only_that_costume_base_files(self):
        with tempfile.TemporaryDirectory() as td:
            proj = self._copy_project(td)
            cid = 'takamori_aiko_reception_of_smiles'
            # Final artifact has Base enabled; disable it first.
            before = _snapshot(proj)
            disabled = shared_sync(proj, CFG[cid], work_dir=WORK / cid)
            after_disabled = _snapshot(proj)
            self.assertEqual(disabled['variant_profile_label'], 'BASE_DISABLED')
            self.assertEqual(disabled['base_variant_status'], 'BASE_DISABLED')
            self.assertTrue(disabled['file_changes']['removed'])
            for rel in disabled['file_changes']['removed']:
                self.assertTrue(rel.startswith(f'Assets/Characters/{cid}/'), rel)
            self.assertEqual(_other_changed(before, after_disabled, cid), [])
            base_remaining = [p.relative_to(proj).as_posix() for p in (proj / f'Assets/Characters/{cid}').rglob('*')
                              if p.is_file() and ('Base' in p.name or '/Base/' in p.as_posix())]
            self.assertEqual(base_remaining, [])
            self.assertEqual(disabled['validation']['status'], 'PASSED')
            # Re-enable Base; only target changes.
            before_en = _snapshot(proj)
            enabled = shared_sync(proj, CFG[cid + '_base_enabled'], work_dir=WORK / cid)
            after_en = _snapshot(proj)
            self.assertEqual(enabled['variant_profile_label'], 'STANDARD')
            self.assertEqual(enabled['base_variant_status'], 'ENABLED')
            self.assertTrue(enabled['file_changes']['added'])
            for rel in enabled['file_changes']['added']:
                self.assertTrue(rel.startswith(f'Assets/Characters/{cid}/'), rel)
            self.assertEqual(_other_changed(before_en, after_en, cid), [])
            self.assertEqual(enabled['validation']['status'], 'PASSED')

    def test_remove_and_readd_one_costume_isolated(self):
        with tempfile.TemporaryDirectory() as td:
            proj = self._copy_project(td)
            cid = 'abe_nana_usamin_the_secret'
            manifest = json.loads((proj / f'Pipeline/costumes/{cid}.json').read_text())
            before = _snapshot(proj)
            removed = shared_remove(proj, cid)
            after_remove = _snapshot(proj)
            self.assertEqual(removed['status'], 'PASSED')
            self.assertFalse((proj / f'Assets/Characters/{cid}').exists())
            self.assertFalse((proj / f'Assets/Characters/{cid}.meta').exists())
            self.assertFalse((proj / f'Pipeline/costumes/{cid}.json').exists())
            self.assertEqual(_other_changed(before, after_remove, cid), [])
            self.assertEqual(removed['validation']['status'], 'PASSED')
            readd = shared_sync(proj, CFG[cid], work_dir=WORK / cid)
            after_readd = _snapshot(proj)
            self.assertEqual(readd['status'], 'PASSED')
            self.assertEqual(readd['validation']['status'], 'PASSED')
            for rel, rec in manifest['files'].items():
                if rel.endswith('/PROVENANCE.json') or 'AvatarSetupConfig_' in rel or rel.endswith('.fbx.meta'):
                    continue
                self.assertIn(rel, after_readd, rel)
                self.assertEqual(after_readd[rel], rec['sha256'], rel)
            fbx_meta_rel = f'Assets/Characters/{cid}/Resources/{cid}/Models/AbeNana_Integrated_HQ.fbx.meta'
            fbx_meta_text = (proj / fbx_meta_rel).read_text()
            self.assertIn('    isReadable: 1\n', fbx_meta_text)
            self.assertIn('    legacyComputeAllNormalsFromSmoothingGroupsWhenMeshHasBlendShapes: 1\n', fbx_meta_text)
            readd_manifest = json.loads((proj / f'Pipeline/costumes/{cid}.json').read_text())
            self.assertEqual(readd_manifest['prefab_layout_version'], 2)
            self.assertEqual(manifest['files'][f'Assets/Characters/{cid}/PROVENANCE.json']['sha256'] !=
                             readd_manifest['files'][f'Assets/Characters/{cid}/PROVENANCE.json']['sha256'], True)
            prov = json.loads((proj / f'Assets/Characters/{cid}/PROVENANCE.json').read_text())
            self.assertEqual(prov['prefab_layout_version'], 2)
            self.assertEqual(prov['prefab_build_authority'], 'unity_editor')
            cfg_rel = readd_manifest['avatar_setup_configs']['hq']
            self.assertTrue((proj / cfg_rel).is_file())
            cfg = json.loads((proj / cfg_rel).read_text())
            self.assertEqual(cfg['source_fbx_path'], f'Assets/Characters/{cid}/Resources/{cid}/Models/AbeNana_Integrated_HQ.fbx')
            self.assertEqual(cfg['target']['prefab_path'], f'Assets/Characters/{cid}/Prefabs/{cid}_HQ.prefab')
            self.assertEqual(cfg['target']['root_resolution'], 'auto_unique_child')
            self.assertEqual(_other_changed(before, after_readd, cid), [])

    def test_unity_rewrites_allowed_and_forbidden_drift_rejected_with_paths(self):
        with tempfile.TemporaryDirectory() as td:
            proj = self._copy_project(td)
            cid = 'takamori_aiko_reception_of_smiles'
            riina = 'tada_riina_dear_my_music'
            pv = proj / 'ProjectSettings/ProjectVersion.txt'
            pv.write_text(pv.read_text() + '# simulated unity rewrite\n')
            ps = proj / 'ProjectSettings/ProjectSettings.asset'
            ps.write_text(ps.read_text() + '\n# simulated rewrite\n')
            lock = proj / 'Packages/packages-lock.json'
            lock.write_text('{"dependencies": {}}\n')
            fm = proj / 'Assets/CharacterPipeline/Runtime.meta'
            fm.write_text(fm.read_text() + '# simulated folder meta rewrite\n')
            nd = proj / 'Assets/UnityGenerated'
            nd.mkdir()
            (proj / 'Assets/UnityGenerated.meta').write_text(
                'fileFormatVersion: 2\nguid: cccccccccccccccccccccccccccccccc\nfolderAsset: yes\n'
                'DefaultImporter:\n  externalObjects: {}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n')
            scene1 = proj / f'Assets/Characters/{cid}/Debug/Scenes/{cid}_HQ_Debug.unity'
            scene1.write_text(scene1.read_text() + '# simulated resave target\n')
            scene2 = proj / f'Assets/Characters/{riina}/Debug/Scenes/{riina}_HQ_Debug.unity'
            scene2.write_text(scene2.read_text() + '# simulated resave other\n')
            # VRChat Creator Companion / VPM managed files are allowed under Packages/com.vrchat.* and VPM metadata.
            vrchat_meta = 'Packages/com.vrchat.base/Runtime/VRCSDK/Plugins/UniTask/Runtime/UniTask.Threading.cs.meta'
            vrchat_cs = vrchat_meta[:-5]
            for rel, content in (
                (vrchat_cs, '// simulated VRChat SDK package file\n'),
                (vrchat_meta, 'fileFormatVersion: 2\nguid: ' + 'a' * 32 + '\n'),
                ('Packages/vpm-manifest.json', '{"dependencies": {}}\n'),
                ('Packages/.gitignore', '# VCC generated ignore file\n'),
                ('Assets/VRCSDK/SDK3/Simulated.cs', '// simulated SDK asset file\n'),
            ):
                p = proj / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content)
            manifest_json = proj / 'Packages/manifest.json'
            manifest_obj = json.loads(manifest_json.read_text())
            manifest_obj.setdefault('dependencies', {})['com.vrchat.avatars'] = '3.10.7'
            manifest_json.write_text(json.dumps(manifest_obj, indent=2) + '\n')
            # Unity/IDE generated files are ignored by the shared snapshot.
            for rel, content in (
                ('.vscode/settings.json', '{}\n'),
                ('Assembly-CSharp.csproj', '<Project />\n'),
                ('Assembly-CSharp-Editor.csproj', '<Project />\n'),
            ):
                fp = proj / rel
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(content)
            # Unity/VRChat saves may update prefab content and FBX import settings for existing costumes.
            riina_prefab = proj / f'Assets/Characters/{riina}/Prefabs/{riina}_HQ.prefab'
            riina_prefab.write_text(riina_prefab.read_text() + '# simulated Unity prefab save\n')
            riina_fbx_meta = next((proj / f'Assets/Characters/{riina}/Resources').rglob('*.fbx.meta'))
            riina_fbx_meta.write_text(riina_fbx_meta.read_text() + '# simulated VRChat import settings save\n')
            riina_mat = next((proj / f'Assets/Characters/{riina}/Resources').rglob('*.mat'))
            riina_mat.write_text(riina_mat.read_text() + '\n# simulated Unity material resave\n')
            report_rel = 'Reports/avatar_setup/context_menu/hierarchy_sample.json'
            (proj / report_rel).parent.mkdir(parents=True, exist_ok=True)
            (proj / report_rel).write_text('{}\n')
            preserved = ['ProjectSettings/ProjectVersion.txt', 'ProjectSettings/ProjectSettings.asset',
                         'Packages/packages-lock.json', 'Assets/CharacterPipeline/Runtime.meta',
                         'Assets/UnityGenerated.meta',
                         f'Assets/Characters/{cid}/Debug/Scenes/{cid}_HQ_Debug.unity',
                         f'Assets/Characters/{riina}/Debug/Scenes/{riina}_HQ_Debug.unity']
            before = {rel: _sha(proj / rel) for rel in preserved}
            res = shared_sync(proj, CFG[cid + '_base_enabled'], work_dir=WORK / cid)
            self.assertEqual(res['status'], 'PASSED')
            self.assertEqual(res['validation']['status'], 'PASSED')
            for rel in preserved:
                self.assertEqual(_sha(proj / rel), before[rel], rel)
            allowed_paths = {x['path'] for x in res['preserved_allowed_changes']}
            for rel in ('ProjectSettings/ProjectVersion.txt', 'ProjectSettings/ProjectSettings.asset',
                        'Packages/packages-lock.json', 'Assets/CharacterPipeline/Runtime.meta',
                        'Assets/UnityGenerated.meta',
                        f'Assets/Characters/{cid}/Debug/Scenes/{cid}_HQ_Debug.unity',
                        f'Assets/Characters/{riina}/Debug/Scenes/{riina}_HQ_Debug.unity',
                        riina_prefab.relative_to(proj).as_posix(),
                        riina_fbx_meta.relative_to(proj).as_posix(),
                        riina_mat.relative_to(proj).as_posix(),
                        vrchat_cs, vrchat_meta, 'Packages/vpm-manifest.json', 'Packages/.gitignore',
                        'Packages/manifest.json', 'Assets/VRCSDK/SDK3/Simulated.cs'):
                self.assertIn(rel, allowed_paths)
            allowed_categories = {x['path']: x['category'] for x in res['preserved_allowed_changes']}
            self.assertEqual(allowed_categories[riina_prefab.relative_to(proj).as_posix()], 'prefab_asset')
            self.assertEqual(allowed_categories[riina_fbx_meta.relative_to(proj).as_posix()], 'fbx_import_settings')
            self.assertEqual(allowed_categories[riina_mat.relative_to(proj).as_posix()], 'unity_material')
            self.assertEqual(shared_validate(proj)['status'], 'PASSED')
            # Any untracked Packages/** addition is allowed (Unity package manager/local packages).
            other_pkg = proj / 'Packages/com.example.other/Runtime/Thing.cs'
            other_pkg.parent.mkdir(parents=True, exist_ok=True)
            other_pkg.write_text('// local Unity package file\n')
            pkg_val = shared_validate(proj)
            self.assertEqual(pkg_val['status'], 'PASSED', pkg_val.get('forbidden_changes'))
            self.assertTrue(any(x['path'] == 'Packages/com.example.other/Runtime/Thing.cs' and
                                x['category'] == 'unity_package'
                                for x in pkg_val['allowed_unity_changes']), pkg_val['allowed_unity_changes'])
            shutil.rmtree(proj / 'Packages/com.example.other')
            # Forbidden categories must fail and list the differing paths.
            code = proj / 'Assets/CharacterPipeline/Runtime/CharacterMaterialSlotMap.cs'
            code.write_text(code.read_text() + '\n// code drift\n')
            shader = proj / 'Assets/CharacterPipeline/Shaders/UnlitTexture.shader'
            shader.write_text(shader.read_text() + '\n// shader drift\n')
            meta = next((proj / f'Assets/Characters/{cid}/Resources').rglob('*.png.meta'))
            meta.write_text(meta.read_text() + '# import change\n')
            animmeta = next((proj / f'Assets/Characters/{cid}/Resources').rglob('*.anim.meta'))
            t = animmeta.read_text()
            oldg = re.search(r'^guid: ([0-9a-f]{32})$', t, re.M).group(1)
            newg = 'f' * 32 if oldg != 'f' * 32 else 'e' * 32
            animmeta.write_text(t.replace(oldg, newg))
            expected = {'code': code.relative_to(proj).as_posix(),
                        'shader': shader.relative_to(proj).as_posix(),
                        'import_settings': meta.relative_to(proj).as_posix(),
                        'guid': animmeta.relative_to(proj).as_posix()}
            val = shared_validate(proj)
            self.assertEqual(val['status'], 'FAILED')
            for cat, path in expected.items():
                self.assertTrue(any(f['category'] == cat and f['path'] == path for f in val['forbidden_changes']),
                                (cat, path, val['forbidden_changes']))
            with self.assertRaises(SharedProjectError) as ctx:
                shared_sync(proj, CFG[cid + '_base_enabled'], work_dir=WORK / cid)
            msg = str(ctx.exception)
            for cat, path in expected.items():
                self.assertIn(f'[{cat}]', msg)
                self.assertIn(path, msg)

    def test_unity_lock_refuses_sync_remove_upgrade(self):
        with tempfile.TemporaryDirectory() as td:
            proj = self._copy_project(td)
            (proj / 'Temp').mkdir()
            (proj / 'Temp/UnityLockfile').write_text('locked')
            calls = [
                lambda: shared_sync(proj, CFG['takamori_aiko_reception_of_smiles'], work_dir=WORK / 'takamori_aiko_reception_of_smiles'),
                lambda: shared_remove(proj, 'abe_nana_usamin_the_secret'),
                lambda: shared_upgrade(proj, action='plan'),
                lambda: shared_upgrade(proj, action='apply'),
                lambda: shared_upgrade(proj, action='rollback', backup_id='upgrade-0001'),
            ]
            for fn in calls:
                with self.assertRaisesRegex(SharedProjectError, 'Unity project appears open.*Temp/UnityLockfile'):
                    fn()

    def test_avatar_setup_payload_fallback_and_transactional_init_failure(self):
        from character_pipeline.shared import shared_transactions
        from character_pipeline.shared.shared_project import build_shared_payload
        with tempfile.TemporaryDirectory(prefix='avatar_setup_fallback_') as td:
            td = Path(td)
            # Simulate an installed package missing the packaged avatar_setup template folder.
            old_templates = td / 'templates_no_avatar_setup'
            shutil.copytree(TEMPLATES_ROOT, old_templates)
            shutil.rmtree(old_templates / 'shared/avatar_setup')
            files, manifest = build_shared_payload(templates_root=old_templates)
            setup_files = [k for k in files if k.startswith('Assets/CharacterPipeline/Editor/UnityAvatarSetup/') and k.endswith('.cs')]
            self.assertEqual(len(setup_files), 9)
            self.assertIn('Assets/CharacterPipeline/Editor/UnityAvatarSetup/AvatarSetupAutomation.cs', manifest)
            # Embedded Python fallback must also work with no template dir and no repository tools directory.
            from character_pipeline.shared import shared_manifests
            from character_pipeline.shared.avatar_setup_embedded import load_embedded_avatar_setup_files
            embedded = load_embedded_avatar_setup_files()
            self.assertEqual(sorted(embedded), sorted(shared_manifests._AVATAR_SETUP_REQUIRED_FILES))
            canonical = ROOT / 'tools/unity_avatar_setup/Editor'
            if canonical.is_dir():
                for p in sorted(canonical.glob('*.cs')):
                    self.assertEqual(embedded[p.name], p.read_text(encoding='utf-8'), p.name)
            with mock.patch.object(shared_manifests, '_resolve_avatar_setup_source', return_value=None):
                embedded_files, embedded_manifest = build_shared_payload(templates_root=old_templates)
            self.assertEqual(
                sorted(k for k in embedded_files
                       if k.startswith('Assets/CharacterPipeline/Editor/UnityAvatarSetup/') and k.endswith('.cs')),
                sorted(setup_files))
            self.assertIn('Assets/CharacterPipeline/Editor/UnityAvatarSetup/AvatarSetupAutomation.cs', embedded_manifest)
            # A failed build during shared-init must not leave a partially initialized non-empty target.
            target = td / 'fresh_shared'
            with mock.patch.object(shared_transactions, 'build_shared_payload',
                                   side_effect=SharedProjectError('simulated missing template')):
                with self.assertRaisesRegex(SharedProjectError, 'simulated missing template'):
                    init_shared_project(target)
            self.assertFalse(target.exists() and any(target.iterdir()))
            # Pre-existing empty directory remains usable/empty on failure.
            empty = td / 'empty_shared'
            empty.mkdir()
            with mock.patch.object(shared_transactions, 'build_shared_payload',
                                   side_effect=SharedProjectError('simulated missing template')):
                with self.assertRaises(SharedProjectError):
                    init_shared_project(empty)
            self.assertTrue(empty.is_dir())
            self.assertEqual(list(empty.iterdir()), [])

    def test_prefab_layout_version_and_explicit_unity_owned_migration(self):
        from character_pipeline.shared.shared_project import shared_prefab_migrate
        with tempfile.TemporaryDirectory(prefix='prefab_migrate_') as td:
            td = Path(td)
            proj = self._copy_project(td)
            plan = shared_prefab_migrate(proj, action='plan')
            self.assertEqual(plan['status'], 'PLAN')
            self.assertEqual(plan['prefab_layout_version'], 2)
            self.assertTrue(plan['needs_rebuild'])
            self.assertEqual(set(plan['needs_rebuild']), set(COSTUMES))
            self.assertFalse(plan['prefabs_modified'])
            # Apply without Unity configured or supplied is refused and rewrites nothing.
            before = _snapshot(proj)
            with mock.patch('character_pipeline.shared.shared_transactions.load_defaults',
                            return_value={'tools': {}}):
                with self.assertRaisesRegex(SharedProjectError, 'requires --unity'):
                    shared_prefab_migrate(proj, action='apply')
            self.assertEqual(_snapshot(proj), before)
            # Fake Unity: modifies prefabs, returns 0. Migration updates hashes/manifests/provenance.
            fake_unity = td / 'fake_unity.py'
            fake_unity.write_text(
                "#!/usr/bin/env python3\n"
                "import pathlib, sys\n"
                "proj = pathlib.Path(sys.argv[sys.argv.index('-projectPath') + 1])\n"
                "for p in sorted((proj / 'Assets/Characters').rglob('*.prefab')):\n"
                "    p.write_text(p.read_text() + '# unity-owned-rebuild\\n')\n"
                "sys.exit(0)\n",
                encoding='utf-8')
            fake_unity.chmod(0o755)
            # No --unity argument: resolves tools.unity_executable from configured defaults.
            with mock.patch('character_pipeline.shared.shared_transactions.load_defaults',
                            return_value={'tools': {'unity_executable': str(fake_unity)}}):
                applied = shared_prefab_migrate(proj, action='apply')
            self.assertEqual(applied['status'], 'PASSED', applied)
            self.assertEqual(Path(applied['unity_command'][0]).resolve(), fake_unity.resolve())
            self.assertTrue(applied['prefabs_modified'])
            self.assertTrue(applied['updated_prefabs'])
            self.assertEqual(applied['validation']['status'], 'PASSED')
            for cid in COSTUMES:
                m = json.loads((proj / f'Pipeline/costumes/{cid}.json').read_text())
                self.assertEqual(m['prefab_layout_version'], 2)
                prov = json.loads((proj / f'Assets/Characters/{cid}/PROVENANCE.json').read_text())
                self.assertEqual(prov['prefab_layout_version'], 2)
                self.assertEqual(prov['prefab_build_authority'], 'unity_editor')
                for rel, rec in m['files'].items():
                    if rel.endswith('.prefab'):
                        self.assertEqual(_sha(proj / rel), rec['sha256'])
                self.assertTrue(any(vm_rel.endswith('.prefab') for vm_rel in applied['updated_prefabs']))
            shared = json.loads((proj / 'Pipeline/shared_project.json').read_text())
            self.assertEqual(shared['prefab_layout_version'], 2)
            current = shared_prefab_migrate(proj, action='plan')
            self.assertEqual(current['needs_rebuild'], [])
            self.assertFalse(current['unity_required'])
            # Explicit failure restores prefabs/manifests and surfaces the Unity error.
            broken_unity = td / 'broken_unity.py'
            broken_unity.write_text(
                "#!/usr/bin/env python3\n"
                "import pathlib, sys\n"
                "proj = pathlib.Path(sys.argv[sys.argv.index('-projectPath') + 1])\n"
                "for p in sorted((proj / 'Assets/Characters').rglob('*.prefab')):\n"
                "    p.write_text(p.read_text() + '# partial-broken-rebuild\\n')\n"
                "sys.exit(7)\n", encoding='utf-8')
            broken_unity.chmod(0o755)
            # Roll back one costume to layout v1 so apply has work to do.
            cid = COSTUMES[0]
            mpath = proj / f'Pipeline/costumes/{cid}.json'
            m = json.loads(mpath.read_text()); m['prefab_layout_version'] = 1; mpath.write_text(json.dumps(m, indent=2, sort_keys=True) + '\n')
            pprov = proj / f'Assets/Characters/{cid}/PROVENANCE.json'
            pv = json.loads(pprov.read_text()); pv['prefab_layout_version'] = 1; pprov.write_text(json.dumps(pv, indent=2, sort_keys=True) + '\n')
            # Reconcile manifest hashes after the synthetic downgrade so drift is clean.
            m['files'][f'Assets/Characters/{cid}/PROVENANCE.json']['sha256'] = _sha(pprov)
            mpath.write_text(json.dumps(m, indent=2, sort_keys=True) + '\n')
            # shared project manifest isn't hashed by itself.
            configured_unity = td / 'configured_unity.py'
            configured_unity.write_text(
                "#!/usr/bin/env python3\n"
                "import sys\n"
                "sys.exit(42)\n", encoding='utf-8')
            configured_unity.chmod(0o755)
            before_fail = _snapshot(proj)
            # Explicit --unity/API override wins over configured tools.unity_executable.
            with mock.patch('character_pipeline.shared.shared_transactions.load_defaults',
                            return_value={'tools': {'unity_executable': str(configured_unity)}}):
                with self.assertRaisesRegex(SharedProjectError, 'failed with exit code 7'):
                    shared_prefab_migrate(proj, action='apply', unity=broken_unity)
            self.assertEqual(_snapshot(proj), before_fail)
            self.assertNotIn('partial-broken-rebuild', (proj / f'Assets/Characters/{cid}/Prefabs/{cid}_HQ.prefab').read_text())
            self.assertNotIn('partial-broken-rebuild', (proj / f'Assets/Characters/{COSTUMES[1]}/Prefabs/{COSTUMES[1]}_HQ.prefab').read_text())

    def test_shared_payload_templates_enforce_unity_prefab_root_contract(self):
        from character_pipeline.shared.shared_project import build_shared_payload
        files, _ = build_shared_payload()
        builder = files['Assets/CharacterPipeline/Editor/CharacterPrefabBuilder.cs']['content'].decode('utf-8')
        validator = files['Assets/CharacterPipeline/Editor/CharacterEditorValidator.cs']['content'].decode('utf-8')
        for token in ('ValidatePrefabRootBinding', 'RebuildAllBatch', 'prefab_avatar_root_binding',
                      'root.GetComponent<Animator>()', 'AssetDatabase.GetAssetPath(bound)'):
            self.assertIn(token, builder + validator)
        self.assertIn('prefab_avatar_root_binding', validator)
        # Unity Avatar Setup Editor scripts are part of the shared payload and stay synced with the canonical tool.
        from character_pipeline.core.util import templates_root
        packaged_setup = templates_root() / 'shared/avatar_setup'
        canonical_setup = ROOT / 'tools/unity_avatar_setup/Editor'
        if canonical_setup.is_dir():
            self.assertEqual(
                sorted(p.name for p in packaged_setup.glob('*.cs')),
                sorted(p.name for p in canonical_setup.glob('*.cs')))
            for p in sorted(canonical_setup.glob('*.cs')):
                self.assertEqual((packaged_setup / p.name).read_bytes(), p.read_bytes(),
                                 f'packaged Unity Avatar Setup copy drifted: {p.name}')
        payload_setup = sorted(k for k in files
                               if k.startswith('Assets/CharacterPipeline/Editor/UnityAvatarSetup/') and k.endswith('.cs'))
        self.assertEqual(len(payload_setup), len(list(packaged_setup.glob('*.cs'))))
        self.assertIn('Assets/CharacterPipeline/Editor/CharacterAvatarSetupBridge.cs', files)
        bridge = files['Assets/CharacterPipeline/Editor/CharacterAvatarSetupBridge.cs']['content'].decode('utf-8')
        for token in ('UnityAvatarSetup.Editor', 'AvatarSetupAutomation.RunHumanoid',
                      'CharacterPrefabBuilder.RunRebuildAll()', 'AvatarSetupAutomation.RunVRChat',
                      'RunAllBatch', 'CharacterModelImportSettings.EnforceForFbx',
                      'CharacterVRChatPipelineManager.FindPipelineManagerType()',
                      'CharacterVRChatPipelineManager.EnsureOnPrefabRoot'):
            self.assertIn(token, bridge)
        self.assertIn('Assets/CharacterPipeline/Editor/CharacterVRChatPipelineManager.cs', files)
        self.assertNotIn('Assets/CharacterPipeline/Editor/CharacterVRChatExportProbe.cs', files)
        self.assertNotIn('Assets/CharacterPipeline/Editor/CharacterVRChatAvatarExporter.cs', files)
        pipeline_manager = files['Assets/CharacterPipeline/Editor/CharacterVRChatPipelineManager.cs']['content'].decode('utf-8')
        for token in ('VRC.SDK3.Avatars.Components.VRCPipelineManager', 'VRC.Core.PipelineManager',
                      'PrefabUtility.LoadPrefabContents', 'AddComponent(pipelineManagerType)',
                      'SaveAsPrefabAsset'):
            self.assertIn(token, pipeline_manager)
        import_settings = files['Assets/CharacterPipeline/Editor/CharacterModelImportSettings.cs']['content'].decode('utf-8')
        postprocessor = files['Assets/CharacterPipeline/Editor/CharacterModelMaterialPostprocessor.cs']['content'].decode('utf-8')
        for token in ('isReadable = true', 'legacyComputeAllNormalsFromSmoothingGroupsWhenMeshHasBlendShapes',
                      'ApplyVRChatAvatarImportSettings', 'EnforceForFbx'):
            self.assertIn(token, import_settings)
        self.assertIn('CharacterModelImportSettings.ApplyVRChatAvatarImportSettings(importer)', postprocessor)
        # New shared project manifest records the layout contract and Unity Avatar Setup feature.
        with tempfile.TemporaryDirectory(prefix='shared_init_ver_') as td:
            new_proj = Path(td) / 'new_shared'
            init_shared_project(new_proj)
            manifest = json.loads((new_proj / 'Pipeline/shared_project.json').read_text())
            self.assertEqual(manifest['prefab_layout_version'], 2)
            self.assertEqual(manifest['prefab_build_authority'], 'unity_editor')
            self.assertEqual(manifest['unity_avatar_setup_version'], '1.1.0')
            self.assertIn('unity_avatar_setup', manifest['shared_features'])
            new_manifest_deps = json.loads((new_proj / 'Packages/manifest.json').read_text())['dependencies']
            from character_pipeline.shared.shared_manifests import VRCHAT_UNITY_DEPENDENCIES
            for dep in ('com.unity.modules.physics2d', 'com.unity.modules.video',
                        'com.unity.modules.androidjni'):
                self.assertIn(dep, new_manifest_deps)
            self.assertTrue(set(VRCHAT_UNITY_DEPENDENCIES).issubset(new_manifest_deps))
            built = (new_proj / 'Assets/CharacterPipeline/Editor/CharacterPrefabBuilder.cs').read_text()
            self.assertIn('ValidatePrefabRootBinding', built)
            self.assertTrue((new_proj / 'Assets/CharacterPipeline/Editor/UnityAvatarSetup/AvatarSetupAutomation.cs').is_file())
            self.assertTrue((new_proj / 'Assets/CharacterPipeline/Editor/CharacterAvatarSetupBridge.cs').is_file())

    def test_shared_avatar_setup_plan_apply_and_rollback(self):
        from character_pipeline.shared.shared_project import shared_avatar_setup
        with tempfile.TemporaryDirectory(prefix='avatar_setup_shared_') as td:
            td = Path(td)
            proj = self._copy_project(td)
            # Old shared payload lacks Unity Avatar Setup; plan reports upgrade required and apply refuses.
            plan_old = shared_avatar_setup(proj, action='plan')
            self.assertFalse(plan_old['shared_payload_has_avatar_setup'])
            self.assertTrue(plan_old['shared_payload_install_required'])
            self.assertTrue(plan_old['missing_payload_files'])
            with self.assertRaisesRegex(SharedProjectError, 'shared-upgrade --apply'):
                shared_avatar_setup(proj, action='apply', unity=Path('/nonexistent'))
            # Install tracked Unity Avatar Setup payload explicitly.
            upgraded = shared_upgrade(proj, action='apply')
            self.assertEqual(upgraded['status'], 'PASSED', upgraded)
            plan = shared_avatar_setup(proj, action='plan')
            self.assertTrue(plan['shared_payload_has_avatar_setup'])
            self.assertTrue(plan['needs_setup'])
            self.assertEqual(set(plan['unconfigured_costumes']), set(COSTUMES))
            self.assertTrue(plan['missing_configs'])
            self.assertIn('com.unity.modules.physics2d', plan['missing_unity_dependencies'])
            self.assertIn('com.unity.modules.video', plan['missing_unity_dependencies'])
            self.assertIn('com.unity.modules.androidjni', plan['missing_unity_dependencies'])
            self.assertFalse(plan['prefabs_modified'])
            with mock.patch('character_pipeline.shared.shared_transactions.load_defaults',
                            return_value={'tools': {}}):
                with self.assertRaisesRegex(SharedProjectError, 'requires --unity'):
                    shared_avatar_setup(proj, action='apply')
            fake_unity = td / 'fake_avatar_unity.py'
            fake_unity.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, pathlib, sys\n"
                "proj = pathlib.Path(sys.argv[sys.argv.index('-projectPath') + 1])\n"
                "configs = sorted((proj / 'Assets/Characters').glob('AvatarSetupConfig_*.json')) + "
                "sorted((proj / 'Assets/Characters').glob('*/AvatarSetupConfig_*.json'))\n"
                "assert configs, 'missing AvatarSetupConfig files'\n"
                "for p in sorted((proj / 'Assets/Characters').rglob('*.fbx.meta')):\n"
                "    p.write_text(p.read_text() + '# simulated humanoid import settings\\n')\n"
                "for p in sorted((proj / 'Assets/Characters').rglob('*.prefab')):\n"
                "    p.write_text(p.read_text() + '# simulated unity avatar setup prefab\\n')\n"
                "report = {'schema_version': 1, 'operation': 'shared_avatar_setup', 'status': 'PASSED', "
                "'total': len(configs), 'humanoidPassed': len(configs), 'vrchatPassed': len(configs), "
                "'vrchatUnavailable': 0, 'failed': 0, 'rebuildStatus': 'PASSED', 'entries': []}\n"
                "out = pathlib.Path(os.environ['CHARACTER_PIPELINE_AVATAR_SETUP_REPORT'])\n"
                "out.parent.mkdir(parents=True, exist_ok=True)\n"
                "out.write_text(json.dumps(report, indent=2))\n"
                "sys.exit(0)\n", encoding='utf-8')
            fake_unity.chmod(0o755)
            before = _snapshot(proj)
            # No --unity argument: resolves tools.unity_executable from configured defaults.
            with mock.patch('character_pipeline.shared.shared_transactions.load_defaults',
                            return_value={'tools': {'unity_executable': str(fake_unity)}}):
                applied = shared_avatar_setup(proj, action='apply')
            self.assertEqual(applied['status'], 'PASSED', applied)
            self.assertEqual(Path(applied['unity_command'][0]).resolve(), fake_unity.resolve())
            self.assertEqual(applied['bridge_status'], 'PASSED')
            self.assertEqual(applied['validation']['status'], 'PASSED')
            self.assertTrue(applied['updated_prefabs'])
            self.assertTrue(applied['updated_costumes'])
            self.assertIn('com.unity.modules.physics2d', applied['unity_dependencies_added'])
            unity_deps = json.loads((proj / 'Packages/manifest.json').read_text())['dependencies']
            for dep in ('com.unity.modules.physics2d', 'com.unity.modules.video',
                        'com.unity.modules.androidjni', 'com.unity.textmeshpro',
                        'com.unity.timeline', 'com.unity.test-framework', 'com.unity.ugui'):
                self.assertIn(dep, unity_deps)
            shared_after = json.loads((proj / 'Pipeline/shared_project.json').read_text())
            self.assertEqual(shared_after['project_files']['Packages/manifest.json']['sha256'],
                             _sha(proj / 'Packages/manifest.json'))
            for cid in COSTUMES:
                m = json.loads((proj / f'Pipeline/costumes/{cid}.json').read_text())
                self.assertTrue(m['avatar_setup_configured'])
                self.assertTrue(m['avatar_setup_configs'])
                prov = json.loads((proj / f'Assets/Characters/{cid}/PROVENANCE.json').read_text())
                self.assertTrue(prov['avatar_setup_configured'])
                self.assertEqual(prov['unity_avatar_setup_version'], '1.1.0')
                for variant_key, cfg_rel in m['avatar_setup_configs'].items():
                    self.assertTrue((proj / cfg_rel).is_file())
                    cfg = json.loads((proj / cfg_rel).read_text())
                    self.assertEqual(cfg['target']['root_resolution'], 'auto_unique_child')
                    self.assertFalse(cfg['target']['avatar_root_path'])
                for rel, rec in m['files'].items():
                    if rel.endswith(('.prefab', '.prefab.meta', '.fbx.meta', '/PROVENANCE.json')):
                        self.assertEqual(_sha(proj / rel), rec['sha256'], rel)
            current = shared_avatar_setup(proj, action='plan')
            self.assertFalse(current['needs_setup'])
            self.assertFalse(current['prefabs_modified'])
            # User edits to AvatarSetupConfig*.json (and extra custom configs) are allowed and preserved.
            cid_cfg = COSTUMES[0]
            m_cfg = json.loads((proj / f'Pipeline/costumes/{cid_cfg}.json').read_text())
            cfg_path = proj / m_cfg['avatar_setup_configs']['hq']
            cfg = json.loads(cfg_path.read_text())
            cfg['target']['avatar_root_path'] = 'UserSelectedRoot'
            cfg['target']['root_resolution'] = 'explicit_path'
            cfg['view_position']['head_offset'] = [0.0, 0.11, 0.09]
            cfg_path.write_text(json.dumps(cfg, indent=2, sort_keys=True) + '\n')
            custom_cfg = proj / f'Assets/Characters/{cid_cfg}/AvatarSetupConfig_Custom.json'
            custom_cfg.write_text(json.dumps(cfg, indent=2, sort_keys=True) + '\n')
            edited_val = shared_validate(proj)
            self.assertEqual(edited_val['status'], 'PASSED', edited_val.get('forbidden_changes'))
            self.assertTrue(any(x['path'] == cfg_path.relative_to(proj).as_posix() and
                                x['category'] == 'avatar_setup_config'
                                for x in edited_val['allowed_unity_changes']), edited_val['allowed_unity_changes'])
            self.assertTrue(any(x['path'] == custom_cfg.relative_to(proj).as_posix() and
                                x['category'] == 'avatar_setup_config'
                                for x in edited_val['allowed_unity_changes']), edited_val['allowed_unity_changes'])
            plan_edited = shared_avatar_setup(proj, action='plan')
            self.assertEqual(plan_edited['invalid_configs'], [])
            # Explicit --unity/API override wins over configured tools.unity_executable.
            with mock.patch('character_pipeline.shared.shared_transactions.load_defaults',
                            return_value={'tools': {'unity_executable': str(td / 'configured_missing_unity')}}):
                forced = shared_avatar_setup(proj, action='apply', unity=fake_unity, force=True)
            self.assertEqual(forced['status'], 'PASSED', forced)
            self.assertEqual(json.loads(cfg_path.read_text())['target']['avatar_root_path'], 'UserSelectedRoot')
            # Unity failure restores all changed/created files (including configs and manifests).
            cid = COSTUMES[0]
            mpath = proj / f'Pipeline/costumes/{cid}.json'
            m = json.loads(mpath.read_text()); m['avatar_setup_configured'] = False
            mpath.write_text(json.dumps(m, indent=2, sort_keys=True) + '\n')
            before_fail = _snapshot(proj)
            broken = td / 'broken_avatar_unity.py'
            broken.write_text(
                "#!/usr/bin/env python3\n"
                "import os, pathlib, sys\n"
                "proj = pathlib.Path(sys.argv[sys.argv.index('-projectPath') + 1])\n"
                "for p in sorted((proj / 'Assets/Characters').rglob('*.prefab')):\n"
                "    p.write_text(p.read_text() + '# partial avatar setup\\n')\n"
                "out = pathlib.Path(os.environ['CHARACTER_PIPELINE_AVATAR_SETUP_REPORT'])\n"
                "out.parent.mkdir(parents=True, exist_ok=True)\n"
                "out.write_text('{\"status\": \"FAILED\"}')\n"
                "sys.exit(9)\n", encoding='utf-8')
            broken.chmod(0o755)
            with self.assertRaisesRegex(SharedProjectError, 'failed with exit code 9'):
                shared_avatar_setup(proj, action='apply', unity=broken)
            self.assertEqual(_snapshot(proj), before_fail)
            self.assertNotIn('partial avatar setup', (proj / f'Assets/Characters/{cid}/Prefabs/{cid}_HQ.prefab').read_text())

    def test_shared_upgrade_plan_apply_rollback_and_failed_validation_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            # Old/broken template fixtures derived from current templates.
            old_t = td / 'templates_old'
            broken_t = td / 'templates_broken'
            shutil.copytree(TEMPLATES_ROOT, old_t)
            ctrl_old = old_t / 'shared/runtime/CharacterPrototypeController.cs'
            ctrl_old.write_text(ctrl_old.read_text() + '\n// M14_OLD_TEST_MARKER\n')
            shutil.copytree(old_t, broken_t)
            shaders = broken_t / 'shaders/CharacterCommon.cginc'
            shaders.write_text(shaders.read_text() + '\nfixed4 _SpecColor;\n')
            proj = td / 'upgrade_project'
            init_shared_project(proj, templates_root=old_t)
            cid = 'tada_riina_dear_my_music'
            shutil.copytree(PROJECT / f'Assets/Characters/{cid}', proj / f'Assets/Characters/{cid}')
            shutil.copy2(PROJECT / f'Assets/Characters/{cid}.meta', proj / f'Assets/Characters/{cid}.meta')
            shutil.copy2(PROJECT / f'Pipeline/costumes/{cid}.json', proj / f'Pipeline/costumes/{cid}.json')
            shutil.copy2(PROJECT / f'Pipeline/migration/{cid}.json', proj / f'Pipeline/migration/{cid}.json')
            self.assertEqual(validate_shared_project(proj)['status'], 'PASSED')
            plan = shared_upgrade(proj, action='plan')
            self.assertEqual(plan['status'], 'PLAN')
            self.assertEqual(plan['installed_costumes'], [cid])
            self.assertTrue(plan['changes'])
            self.assertTrue(plan['validation_required'])
            self.assertEqual(plan['validation_scope'], 'all_installed_costumes')
            applied = shared_upgrade(proj, action='apply')
            self.assertEqual(applied['status'], 'PASSED', applied)
            self.assertTrue(applied['backup_id'].startswith('upgrade-'))
            self.assertEqual(applied['validation']['status'], 'PASSED')
            ctrl = proj / 'Assets/CharacterPipeline/Runtime/CharacterPrototypeController.cs'
            self.assertNotIn('M14_OLD_TEST_MARKER', ctrl.read_text())
            rolled = shared_upgrade(proj, action='rollback', backup_id=applied['backup_id'])
            self.assertEqual(rolled['status'], 'PASSED')
            self.assertEqual(rolled['validation']['status'], 'PASSED')
            self.assertIn('M14_OLD_TEST_MARKER', ctrl.read_text())
            before_sha = _sha(ctrl)
            failed = shared_upgrade(proj, action='apply', templates_root=broken_t)
            self.assertEqual(failed['status'], 'FAILED_ROLLED_BACK')
            self.assertTrue(failed['rolled_back'])
            self.assertTrue(failed['backup_id'].startswith('upgrade-'))
            self.assertEqual(failed['validation']['status'] if 'validation' in failed else failed['rollback_validation']['status'], 'PASSED')
            self.assertTrue(any(c['name'] == 'shared_shader_source_gates' for c in failed['failed_validation']['failed_checks']))
            self.assertEqual(_sha(ctrl), before_sha)
            self.assertIn('M14_OLD_TEST_MARKER', ctrl.read_text())

    def test_collision_preflight_detects_path_guid_name_resources_and_retired_guid(self):
        manifests = {p.stem: json.loads(p.read_text()) for p in (PROJECT / 'Pipeline/costumes').glob('*.json')}
        src = manifests['abe_nana_usamin_the_secret']
        proj = PROJECT
        # Base synthetic candidate under a new id.
        def candidate(cid):
            cand = copy.deepcopy(src)
            cand['shared_id'] = cid
            old_prefix = 'Assets/Characters/abe_nana_usamin_the_secret'
            new_prefix = f'Assets/Characters/{cid}'
            cand['files'] = {rel.replace(old_prefix, new_prefix): rec for rel, rec in src['files'].items()}
            cand['names'] = []
            cand['resources'] = []
            for rel, rec in cand['files'].items():
                if rel.endswith('.meta'):
                    rec.pop('guid', None)
            return cand
        # Clean candidate should have no collisions.
        self.assertEqual(_preflight_collisions(proj, candidate('collision_test_ok')), [])
        # Name collision with existing costume.
        cand = candidate('collision_name'); existing_name = sorted(manifests['kamiya_nao_gust_of_passion']['names'])[0]
        cand['names'] = [existing_name]
        problems = _preflight_collisions(proj, cand)
        self.assertTrue(any(p['type'] == 'name' and p['name'] == existing_name for p in problems), problems)
        # Path collision with existing costume path.
        cand = candidate('collision_path')
        existing_rel = next(iter(manifests['kamiya_nao_gust_of_passion']['files']))
        cand['files'][existing_rel] = {'sha256': '0' * 64, 'kind': 'unexpected'}
        problems = _preflight_collisions(proj, cand)
        self.assertTrue(any(p['type'] == 'path' and p['path'] == existing_rel for p in problems), problems)
        # GUID collision with existing GUID.
        cand = candidate('collision_guid')
        existing_meta = next(rel for rel in manifests['kamiya_nao_gust_of_passion']['files'] if rel.endswith('.meta'))
        existing_guid = manifests['kamiya_nao_gust_of_passion']['files'][existing_meta]['guid']
        target_meta = next(rel for rel in cand['files'] if rel.endswith('.meta'))
        cand['files'][target_meta]['guid'] = existing_guid
        problems = _preflight_collisions(proj, cand)
        self.assertTrue(any(p['type'] == 'guid' and p['guid'] == existing_guid for p in problems), problems)
        # Resources key collision.
        cand = candidate('collision_resources')
        existing_key = manifests['kamiya_nao_gust_of_passion']['resources'][0]
        cand['resources'] = [existing_key]
        problems = _preflight_collisions(proj, cand)
        self.assertTrue(any(p['type'] == 'resources' and p['key'] == existing_key for p in problems), problems)
        # Retired legacy GUID reuse.
        mig = json.loads((PROJECT / 'Pipeline/migration/abe_nana_usamin_the_secret.json').read_text())
        retired = mig['retired_legacy_guids'][0]
        cand = candidate('collision_retired')
        target_meta = next(rel for rel in cand['files'] if rel.endswith('.meta'))
        cand['files'][target_meta]['guid'] = retired
        problems = _preflight_collisions(proj, cand)
        self.assertTrue(any(p['type'] == 'guid' and p.get('guid') == retired for p in problems), problems)


if __name__ == '__main__':
    unittest.main()
