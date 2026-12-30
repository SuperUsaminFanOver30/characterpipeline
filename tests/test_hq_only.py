import contextlib
import copy
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.configuration.config import validate_config, load_config, is_hq_only, find_unresolved_human_review
from character_pipeline.cli import main as cli_main
from character_pipeline.configuration.config_generator import InitConfigError, _expected_bundle_names, _bundle_role, derive_draft_from_dumps, verify_draft_independent


class M12HqOnlyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_dir = FIXTURES / 'runs/m12_riina'
        cls.source = FIXTURES / 'models/Tada Riina/Dear My Music'
        if not ((cls.run_dir / 'stages/01_discovery/extracted/character').is_dir()
                and (cls.run_dir / 'stages/02_analysis/dumps/character').is_dir()):
            raise unittest.SkipTest('M12 HQ_ONLY fresh dump fixture not present')
        cls.extracted = cls.run_dir / 'stages/01_discovery/extracted/character'
        cls.dumps = cls.run_dir / 'stages/02_analysis/dumps/character'
        cls.shared = FIXTURES / 'source_roots/shared_shaders'
        cls.hashes = {}
        for p in sorted(cls.source.glob('*.unity3d')):
            cls.hashes[p.name] = {
                'size_bytes': p.stat().st_size,
                'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
                'relative_path': p.relative_to(ROOT).as_posix(),
            }
        cls.draft, cls.report = derive_draft_from_dumps(
            source_abs=cls.source, extracted_root=cls.extracted, dumps_root=cls.dumps,
            shared_shader_dir=cls.shared,
            shared_shader_count=len(list(cls.shared.rglob('*.unity3d'))),
            bundle_hashes=cls.hashes, work_dir_note='unit-test fixture',
            variant_profile='hq-only')

    def test_standard_template_still_requires_base_bundles(self):
        standard = _expected_bundle_names('0178', '2705')
        hq_only = _expected_bundle_names('0178', '2705', 'hq-only')
        self.assertEqual(len(standard), 11)
        self.assertIn('3d_md_body2705.unity3d', standard)
        self.assertIn('3d_tx_body2705.unity3d', standard)
        self.assertEqual(len(hq_only), 9)
        self.assertNotIn('3d_md_body2705.unity3d', hq_only)
        self.assertNotIn('3d_tx_body2705.unity3d', hq_only)
        self.assertEqual(_bundle_role('3d_chara_head_0178_2705.unity3d', '0178', '2705'),
                         'head_geometry_animation_materials_textures_base')
        self.assertEqual(_bundle_role('3d_chara_head_0178_2705.unity3d', '0178', '2705', 'hq-only'),
                         'head_animation_clips_only')
        with self.assertRaisesRegex(InitConfigError, 'does not match one unambiguous standard costume template'):
            derive_draft_from_dumps(
                source_abs=self.source, extracted_root=self.extracted, dumps_root=self.dumps,
                shared_shader_dir=self.shared,
                shared_shader_count=len(list(self.shared.rglob('*.unity3d'))),
                bundle_hashes=self.hashes, work_dir_note='unit-test fixture')

    def test_hq_only_profile_and_scope(self):
        d = self.draft
        e = self.report['effective_config']
        self.assertEqual(d['source']['variant_profile'], 'hq-only')
        self.assertEqual(d['source']['variants'], {'hq': 'HQ'})
        self.assertEqual(len(e['source']['expected_bundles']), 9)
        self.assertEqual(d['source']['bundle_roles']['3d_chara_head_0178_2705.unity3d'],
                         'head_animation_clips_only')
        self.assertEqual(d['run_name'], 'tada_riina_dear_my_music_hq_only')
        self.assertTrue(d['run_name'].endswith('_hq_only'))
        self.assertEqual(set(e['geometry']['variant_prefixes']), {'hq'})
        self.assertEqual(set(d['geometry']['armature_names']), {'hq'})
        self.assertEqual(set(d['geometry']['bundle_stems']), {'body_hq', 'head_hq'})
        self.assertEqual(e['geometry']['expected_source_mesh_occurrences'], 3)
        self.assertEqual(e['geometry']['expected_total_vertices'], 11721)
        self.assertEqual(e['geometry']['expected_raw_triangles'], 12996)
        self.assertEqual(e['materials']['expected_material_occurrences'], 5)
        self.assertEqual(e['materials']['expected_texture_occurrences'], 9)
        self.assertEqual(e['materials']['expected_unique_texture_names'], 9)
        # No fabricated/borrowed Base names or prefab paths.
        self.assertNotIn('model_fbx_base', e['names'])
        self.assertNotIn('model_resource_base', e['names'])
        self.assertEqual(set(e['names']['prefab_paths']), {'HQ'})
        self.assertNotIn('Base', e['names']['prefab_paths'])
        # M13 derived fields are populated from asset_prefix instead of stored in the draft.
        self.assertNotIn('prefab_paths', d['names'])
        self.assertNotIn('variant_prefixes', d['geometry'])
        self.assertEqual(e['names']['assets_root'], 'Assets/TadaRiinaDearMyMusic')
        self.assertEqual(e['unity']['scene_path'], 'Assets/TadaRiinaDearMyMusic/Scenes/TadaRiinaDearMyMusicPrototype.unity')
        # Base head clips remain as clips; both clip-bearing bundles present, counts verified from source.
        self.assertEqual(d['animation']['head_bundles'],
                         ['3d_chara_head_0178_2705', '3d_chara_head_0178_2705_hq'])
        self.assertEqual(d['animation']['expected_occurrences'], 116)
        self.assertEqual(d['animation']['expected_unique_clips'], 58)
        self.assertEqual(d['animation']['expected_target_paths'], 41)
        validate_config(self.report['effective_config'])
        self.assertTrue(is_hq_only(self.report['effective_config']))

    def test_override_declared_with_source_unset_and_inferred_binding(self):
        overrides = self.draft['materials']['texture_overrides']
        by_prop = {o['property']: o for o in overrides}
        self.assertEqual(len(overrides), 2)
        self.assertEqual(by_prop['_MainTex']['texture_name'], 'tx_chr0178_2705_cheek_C')
        self.assertEqual(by_prop['_MainTexAlpha']['texture_name'], 'tx_chr0178_2705_cheek_A')
        for o in overrides:
            self.assertEqual(o['variant'], 'hq')
            self.assertEqual(o['material'], 'mt_chr0178_2705_cheek')
            self.assertEqual(o['binding_state'], 'INFERRED')
            self.assertEqual(o['source_binding_state'], 'SOURCE_UNSET')
            self.assertIn('__REQUIRES_HUMAN_REVIEW_', o['reason'])
        self.assertTrue(self.report['override_suggestions_review']['requires_human_review'])
        cheek = next(m for m in self.draft['materials']['material_plan']
                     if m['name'] == 'mt_chr0178_2705_cheek')
        for b in cheek['texture_bindings']:
            self.assertEqual(b['binding_state'], 'INFERRED')
            self.assertEqual(b['source_binding_state'], 'SOURCE_UNSET')
            self.assertTrue(b['required'])
        # Source state still derives from fresh dump m_TexEnvs PathID 0.
        self.assertIn('_MainTex', {b['property'] for b in cheek['texture_bindings']})

    def test_hq_only_textures_referenced_only_and_unused_listed(self):
        plan_names = {t['name'] for t in self.draft['materials']['texture_plan']}
        self.assertIn('tx_chr0178_2705_cheek_C', plan_names)
        self.assertIn('tx_chr0178_2705_cheek_A', plan_names)
        self.assertNotIn('tx_chr0178_2705_obj_multi', plan_names)
        self.assertNotIn('tx_chr0178_2705_obj_spec', plan_names)
        self.assertEqual(len(plan_names), 9)
        unused = self.report['texture_plan_unused']
        self.assertEqual(unused['unused_unique_texture_names'],
                         ['tx_chr0178_2705_obj_multi', 'tx_chr0178_2705_obj_spec'])
        self.assertEqual({x['name'] for x in unused['base_head_textures_not_used']},
                         {'tx_chr0178_2705_cheek_A', 'tx_chr0178_2705_cheek_C'})
        self.assertEqual(unused['base_only_unique_texture_names'], [])
        # Base head textures are not source_bundle of included plan entries.
        for t in self.draft['materials']['texture_plan']:
            self.assertNotEqual(t['source_bundle'], '3d_chara_head_0178_2705')

    def test_report_labels_provenance_and_independent_verifier(self):
        self.assertEqual(self.report['variant_profile'], 'hq-only')
        self.assertEqual(self.report['variant_profile_label'], 'HQ_ONLY')
        self.assertIn('HQ_ONLY', self.report['coverage'])
        self.assertFalse(self.report['draft_ready'])
        unresolved = self.report['unresolved_human_review_fields']
        paths = {u['path'] for u in unresolved}
        self.assertIn('materials.texture_overrides[0].reason', paths)
        self.assertIn('materials.texture_overrides[1].reason', paths)
        eff = self.report['effective_config']
        self.assertEqual(self.report['provenance']['/source/variant_profile']['origin'], 'cli_option')
        self.assertTrue(any(k.startswith('/materials/texture_overrides/') for k in self.report['provenance']))
        self.assertEqual(self.report['provenance']['/materials/texture_overrides/0/binding_state']['value'], 'INFERRED')
        self.assertEqual(config_from_report_matches(self.draft, self.report), True)
        ver = verify_draft_independent(eff, source_abs=self.source, extracted_root=self.extracted,
                                       dumps_root=self.dumps, shared_shader_dir=self.shared)
        self.assertEqual(ver['status'], 'PASSED')
        self.assertEqual(len(ver['checks']), 13)

    def test_cheek_override_suggestion_blocks_plan_and_run_until_approved(self):
        # Fresh init-config-derived draft: suggestion placeholder blocks plan readiness/run.
        with tempfile.TemporaryDirectory() as td:
            draft_path = Path(td) / 'suggested.draft.json'
            draft_path.write_text(json.dumps(self.draft))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli_main(['plan', '--config', str(draft_path)])
            self.assertEqual(rc, 0)
            plan = json.loads(out.getvalue())
            self.assertFalse(plan['config_ready'])
            self.assertEqual(plan['readiness'], 'NOT_READY')
            self.assertIn('NOT READY', plan['readiness_message'])
            unresolved_paths = {u['path'] for u in plan['plans'][0]['unresolved_human_review_fields']}
            self.assertIn('materials.texture_overrides[0].reason', unresolved_paths)
            self.assertIn('materials.texture_overrides[1].reason', unresolved_paths)
            outdir = Path(td) / 'run_output'
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                rc = cli_main(['run', '--config', str(draft_path), '--output', str(outdir)])
            self.assertEqual(rc, 2)
            self.assertIn('unresolved human-review placeholder values', err.getvalue())
            self.assertFalse(outdir.exists())
            # Human approval = remove/replace the placeholder marker; then plan is READY.
            approved = copy.deepcopy(self.draft)
            for ov in approved['materials']['texture_overrides']:
                ov['reason'] = 'Human-approved costume HQ-head cheek texture override.'
            approved_path = Path(td) / 'approved.draft.json'
            approved_path.write_text(json.dumps(approved))
            out2 = io.StringIO()
            with contextlib.redirect_stdout(out2):
                rc = cli_main(['plan', '--config', str(approved_path)])
            self.assertEqual(rc, 0)
            plan2 = json.loads(out2.getvalue())
            self.assertTrue(plan2['config_ready'])
            self.assertEqual(plan2['readiness'], 'READY')
        # Existing M12 config keeps the approved concrete override and stays runnable/ready.
        existing = FIXTURES / 'configs/riina_hq_only.json'
        if not existing.exists():
            self.fail('existing approved M12 config missing')
        raw = json.loads(existing.read_text())
        overrides = {o['property']: o for o in raw['materials']['texture_overrides']}
        self.assertEqual(overrides['_MainTex']['texture_name'], 'tx_chr0178_2705_cheek_C')
        self.assertEqual(overrides['_MainTexAlpha']['texture_name'], 'tx_chr0178_2705_cheek_A')
        self.assertNotIn('__REQUIRES_HUMAN_REVIEW_', json.dumps(raw))
        loaded = load_config(existing)
        self.assertEqual(find_unresolved_human_review(loaded), [])
        out3 = io.StringIO()
        with contextlib.redirect_stdout(out3):
            rc = cli_main(['plan', '--config', str(existing)])
        self.assertEqual(rc, 0)
        plan3 = json.loads(out3.getvalue())
        self.assertTrue(plan3['config_ready'])
        self.assertEqual(plan3['readiness'], 'READY')

    def test_schema_rejects_inconsistent_override_or_profile(self):
        bad = copy.deepcopy(self.report['effective_config'])
        bad['materials']['texture_overrides'][0]['source_binding_state'] = 'SOURCE_SET'
        with self.assertRaisesRegex(ValueError, 'SOURCE_UNSET'):
            validate_config(bad)
        bad2 = copy.deepcopy(self.report['effective_config'])
        bad2['source']['variant_profile'] = 'standard'
        bad2['names']['model_fbx_base'] = 'Assets/TadaRiina/Resources/Models/TadaRiina_Integrated_Base.fbx'
        bad2['names']['model_resource_base'] = 'Models/TadaRiina_Integrated_Base'
        bad2['names']['prefab_paths']['Base'] = 'Assets/TadaRiina/Prefabs/TadaRiina_Base.prefab'
        with self.assertRaisesRegex(ValueError, 'source.variants must be exactly'):
            validate_config(bad2)
        bad3 = copy.deepcopy(self.report['effective_config'])
        bad3['names']['model_fbx_base'] = 'Assets/Invented/Base.fbx'
        with self.assertRaisesRegex(ValueError, 'must not declare Base'):
            validate_config(bad3)

    def test_hq_only_run_validation_labels_and_base_checks_not_applicable(self):
        sv_path = self.run_dir / 'stages/08_validation/static_validation.json'
        if not sv_path.exists():
            self.skipTest('M12 HQ_ONLY validation output not present')
        sv = json.loads(sv_path.read_text())
        self.assertEqual(sv['status'], 'PASSED')
        self.assertEqual((sv['passed'], sv['total']), (13, 13))
        self.assertEqual(sv['variant_profile_label'], 'HQ_ONLY')
        self.assertTrue(sv['not_applicable_checks'])
        self.assertTrue(all(x['status'] == 'NOT_APPLICABLE' for x in sv['not_applicable_checks']))
        self.assertIn('NOT_APPLICABLE', sv['status_definitions'])
        self.assertEqual(sv['texture_binding_validation']['source_unset_slot_count'], 0)
        inferred = sv['texture_binding_validation']['inferred_binding_slots']
        self.assertEqual({x['binding_state'] for x in inferred}, {'INFERRED'})
        self.assertEqual({x['source_binding_state'] for x in inferred}, {'SOURCE_UNSET'})
        # Generated Unity project: HQ_ONLY only, Base checks listed NOT_APPLICABLE, cheek mat bound.
        proj = self.run_dir / 'unity_project/Assets/TadaRiina'
        self.assertTrue((proj / 'Prefabs/TadaRiina_HQ.prefab').exists())
        self.assertFalse((proj / 'Prefabs/TadaRiina_Base.prefab').exists())
        readme = (self.run_dir / 'unity_project/README.md').read_text()
        self.assertIn('HQ_ONLY', readme)
        self.assertIn('not full Base + HQ coverage', readme)
        vt = (proj / 'Editor/CharacterEditorValidator.cs').read_text()
        self.assertIn('base_variant_checks', vt)
        self.assertIn('NOT_APPLICABLE', vt)
        self.assertIn('INFERRED', vt)
        sb = (proj / 'Editor/TadaRiinaSceneBuilder.cs').read_text()
        self.assertNotIn('BuildPrototypeSceneBase', sb)
        mat = (proj / 'Resources/Materials/HQ/mt_chr0178_2705_cheek.mat').read_text()
        self.assertNotIn('m_Texture: {fileID: 0}', mat)
        mapping = json.loads((proj / 'Resources/MaterialSlotMapping.json').read_text())
        self.assertEqual([v['variant'] for v in mapping['variants']], ['HQ'])
        cheek_slot = next(s for v in mapping['variants'] for s in v['slots']
                          if s['material'] == 'mt_chr0178_2705_cheek')
        tb = {b['property']: b for b in cheek_slot['textureBindings']}
        self.assertEqual(tb['_MainTex']['bindingState'], 'INFERRED')
        self.assertEqual(tb['_MainTex']['sourceBindingState'], 'SOURCE_UNSET')
        self.assertEqual(tb['_MainTex']['textureName'], 'tx_chr0178_2705_cheek_C')
        self.assertEqual(tb['_MainTexAlpha']['textureName'], 'tx_chr0178_2705_cheek_A')
        # Only referenced textures copied into Unity project.
        tex_names = {p.name for p in (proj / 'Resources/Textures').glob('*.png')}
        self.assertNotIn('tx_chr0178_2705_obj_multi.png', tex_names)
        self.assertNotIn('tx_chr0178_2705_obj_spec.png', tex_names)
        self.assertEqual(len(tex_names), 9)


def config_from_report_matches(draft, report):
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'draft.json'
        p.write_text(json.dumps(draft))
        loaded = load_config(p)
        return {k: v for k, v in loaded.items() if not k.startswith('_')} == report['effective_config']

    def test_cli_variant_profile_option(self):
        from character_pipeline.cli import build_parser
        p = build_parser()
        a = p.parse_args(['manual', 'init-config', '--source', 's', '--output', 'o', '--variant-profile', 'hq-only'])
        self.assertEqual(a.variant_profile, 'hq-only')
        b = p.parse_args(['manual', 'init-config', '--source', 's', '--output', 'o'])
        self.assertEqual(b.variant_profile, 'standard')


if __name__ == '__main__':
    unittest.main()
