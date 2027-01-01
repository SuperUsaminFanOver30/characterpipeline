import contextlib
import copy
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures, expected_default_assetstudio)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.configuration.config_generator import InitConfigError, _parse_head_identity, _expected_bundle_names, _bundle_role, _validate_roles_against_content, _material_texture_bindings, _select_template_set, _Provenance, derive_draft_from_dumps, verify_draft_independent, init_config, derive_forbidden_tokens_for_target
from character_pipeline.configuration import config as config_mod
from character_pipeline.configuration.config import find_unresolved_human_review
from character_pipeline.cli import main as cli_main


class InitConfigAmbiguityTests(unittest.TestCase):
    def test_identity_rejects_multiple_head_ids(self):
        with self.assertRaisesRegex(InitConfigError, 'ambiguous character/costume IDs'):
            _parse_head_identity(['3d_chara_head_0100_1000.unity3d', '3d_chara_head_0200_2000.unity3d'])

    def test_identity_missing_head_fails(self):
        with self.assertRaisesRegex(InitConfigError, 'cannot derive character/costume IDs'):
            _parse_head_identity(['3d_md_body1000.unity3d'])

    def test_identity_valid(self):
        self.assertEqual(_parse_head_identity(['3d_chara_head_0235_3610.unity3d', '3d_chara_head_0235_3610_hq.unity3d']), ('0235', '3610'))

    def test_optional_bundle_roles_recognized_and_unknown_fails_not_guessed(self):
        self.assertEqual(_bundle_role('3d_particle_2105.unity3d', '0178', '2105'), 'ignored_particle_bundle')
        self.assertEqual(_bundle_role('3d_stage_2009.unity3d', '0174', '2009'), 'ignored_stage_bundle')
        self.assertEqual(_bundle_role('3d_stage_2009_hq.unity3d', '0174', '2009'), 'ignored_stage_bundle')
        with self.assertRaisesRegex(InitConfigError, 'unsupported/unknown source bundle'):
            _bundle_role('3d_particle_9999.unity3d', '0178', '2105')
        with self.assertRaisesRegex(InitConfigError, 'unsupported/unknown source bundle'):
            _bundle_role('3d_unknown_2105.unity3d', '0178', '2105')

    def test_role_content_mismatch_fails(self):
        prov = _Provenance()
        bundles = {'3d_chara_body_3610': {'records': {1: {'type': 'Mesh'}}}}
        hashes = {'3d_chara_body_3610.unity3d': {'sha256': '0' * 64}}
        with self.assertRaisesRegex(InitConfigError, 'expected metadata/cloth stub'):
            _validate_roles_against_content({'3d_chara_body_3610.unity3d': 'collision_cloth_metadata_stub'}, bundles, prov, hashes)

    def test_unresolved_material_texture_fails(self):
        prov = _Provenance()
        md = {'m_Name': 'mat', 'm_SavedProperties': {'m_TexEnvs': [
            {'Key': '_MainTex', 'Value': {'m_Texture': {'m_PathID': 12345}}}]}}
        with self.assertRaisesRegex(InitConfigError, 'unresolved texture PathID'):
            _material_texture_bindings({'path_id': 1, 'data': md}, {}, 'bundle', {}, prov)

    def test_ambiguous_texture_name_for_pid_fails(self):
        prov = _Provenance()
        md = {'m_Name': 'mat', 'm_SavedProperties': {'m_TexEnvs': [
            {'Key': '_MainTex', 'Value': {'m_Texture': {'m_PathID': 55}}}]}}
        entries = {55: [{'name': 'texA', 'stem': 'b', 'bundle': 'b.unity3d', 'path_id': 55, 'rel_path': 'a.json'},
                        {'name': 'texB', 'stem': 'b', 'bundle': 'b.unity3d', 'path_id': 55, 'rel_path': 'b.json'}]}
        with self.assertRaisesRegex(InitConfigError, 'ambiguous names'):
            _material_texture_bindings({'path_id': 1, 'data': md}, {}, 'bundle', entries, prov)

    def test_material_unset_and_resolved_binding_semantics(self):
        prov = _Provenance()
        md = {'m_Name': 'mat', 'm_SavedProperties': {'m_TexEnvs': [
            {'Key': '_ControlMap', 'Value': {'m_Texture': {'m_PathID': 0}}},
            {'Key': '_MainTex', 'Value': {'m_Texture': {'m_PathID': 55}}}]}}
        entries = {55: [{'name': 'texA', 'stem': 'b', 'bundle': 'b.unity3d', 'path_id': 55, 'rel_path': 'a.json'}]}
        out = _material_texture_bindings({'path_id': 1, 'data': md}, {}, 'bundle', entries, prov)
        self.assertEqual(out[0]['binding_state'], 'unset_or_default_texture')
        self.assertFalse(out[0]['required'])
        self.assertIsNone(out[0]['texture_name'])
        self.assertEqual(out[1]['binding_state'], 'resolved')
        self.assertTrue(out[1]['required'])
        self.assertEqual(out[1]['texture_name'], 'texA')

    def test_unknown_shader_template_fails(self):
        prov = _Provenance()
        with self.assertRaisesRegex(InitConfigError, 'no set covering source shader names'):
            _select_template_set(['Cygames/Not/ARealShader'], TEMPLATES_ROOT / 'shaders', prov)

    def test_registry_set_selection_v1_vs_v2(self):
        prov = _Provenance()
        base = ['Cygames/3DLive/Chara/CharaDefault', 'Cygames/3DLive/Chara/CharaDefaultNoOutLine', 'Unlit/Texture']
        self.assertEqual(_select_template_set(base, TEMPLATES_ROOT / 'shaders', prov)[0], 'character_neutral_v1')
        self.assertEqual(_select_template_set(base + ['Cygames/3DLive/Chara/CharaTexLuminous'],
                                              TEMPLATES_ROOT / 'shaders', prov)[0], 'character_neutral_v2')


@requires_fixtures
class InitConfigOverwriteTests(unittest.TestCase):
    def test_refuses_existing_output_config_before_work(self):
        with tempfile.TemporaryDirectory() as td:
            existing = Path(td) / 'config.json'
            existing.write_text('{"sentinel": true}')
            with self.assertRaisesRegex(InitConfigError, 'refusing to overwrite existing output'):
                init_config(FIXTURES / 'models/Takamori Aiko/Reception Of Smiles', existing,
                            report=Path(td) / 'report.json')
            self.assertEqual(existing.read_text(), '{"sentinel": true}')

    def test_refuses_existing_report(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'new_config.json'
            rep = Path(td) / 'report.json'
            rep.write_text('old')
            with self.assertRaisesRegex(InitConfigError, 'refusing to overwrite existing report'):
                init_config(FIXTURES / 'models/Takamori Aiko/Reception Of Smiles', out, report=rep)
            self.assertFalse(out.exists())
            self.assertEqual(rep.read_text(), 'old')


@requires_fixtures
class InitConfigDerivationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_dir = FIXTURES / 'runs/m10_aiko'
        if not (cls.run_dir / 'stages/02_analysis/dumps/character').is_dir():
            raise unittest.SkipTest('M10 source dump fixture not present')
        cls.source = FIXTURES / 'models/Takamori Aiko/Reception Of Smiles'
        cls.extracted = cls.run_dir / 'stages/01_discovery/extracted/character'
        cls.dumps = cls.run_dir / 'stages/02_analysis/dumps/character'
        cls.shared = FIXTURES / 'source_roots/shared_shaders'
        import hashlib
        cls.hashes = {}
        for p in sorted(cls.source.glob('*.unity3d')):
            cls.hashes[p.name] = {'size_bytes': p.stat().st_size, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
                                  'relative_path': p.relative_to(ROOT).as_posix()}
        cls.draft, cls.report = derive_draft_from_dumps(
            source_abs=cls.source, extracted_root=cls.extracted, dumps_root=cls.dumps,
            shared_shader_dir=cls.shared, shared_shader_count=len(list(cls.shared.rglob('*.unity3d'))),
            bundle_hashes=cls.hashes)

    def test_derived_source_fields_match_expected_aiko_values(self):
        d = self.draft
        e = self.report['effective_config']
        self.assertEqual((d['character']['character_id'], d['costume']['costume_id']), ('0235', '3610'))
        self.assertEqual(e['geometry']['expected_total_vertices'], 20080)
        self.assertEqual(e['geometry']['expected_raw_triangles'], 23008)
        self.assertEqual(e['geometry']['expected_unique_triangles'], 23008)
        self.assertEqual(e['geometry']['max_influences'], 2)
        self.assertEqual((e['armature']['expected_body_bones'], e['armature']['expected_head_bones'], e['armature']['expected_union_bones']), (98, 66, 161))
        self.assertEqual(e['materials']['expected_material_occurrences'], 10)
        self.assertEqual(e['materials']['expected_unique_material_names'], 9)
        self.assertEqual(e['materials']['expected_texture_occurrences'], 16)
        self.assertEqual(e['materials']['expected_unique_texture_names'], 14)
        self.assertEqual(d['materials']['shader_template_set'], 'character_neutral_v1')
        self.assertNotIn('shader_template_set', d['names'])
        self.assertEqual([s['material_name'] for s in e['materials']['renderer_plan'][2]['slots']],
                         ['mt_chr0235_3610', 'mt_chr0235_3610_obj', 'mt_chr0235_3610_mayu'])
        self.assertEqual((e['animation']['expected_occurrences'], e['animation']['expected_unique_clips'],
                          e['animation']['expected_target_paths']), (116, 58, 41))
        self.assertEqual(e['source']['expected_total_bundles'], 21)
        # M13 single-source derivation: bookkeeping duplicates are omitted from the draft.
        for key in ('expected_bundles', 'expected_total_bundles'):
            self.assertNotIn(key, d['source'])
        for key in ('expected_material_occurrences', 'expected_unique_material_names',
                    'expected_unique_texture_names', 'texture_bundles', 'texture_export_asset_count_expected'):
            self.assertNotIn(key, d['materials'])
        self.assertNotIn('variant_prefixes', d['geometry'])
        self.assertNotIn('tools', d)
        self.assertNotIn('unity', d)
        self.assertEqual(e['names']['namespace'], 'CharacterPipeline')
        self.assertEqual(e['unity']['controller_namespace'], 'CharacterPipeline')

    def test_generated_draft_is_schema_valid_config(self):
        effective = self.report['effective_config']
        self.assertEqual(config_mod.validate_config(effective), effective)
        self.assertEqual(config_mod.merge_config(self.draft, config_mod.load_defaults()), effective)
        # Costume draft overrides only fields that differ from shared project defaults.
        self.assertNotIn('tools', self.draft)
        self.assertNotIn('namespace', self.draft['names'])
        self.assertNotIn('primary_executable', self.draft['blender'])
        self.assertNotIn('unity', self.draft)
        self.assertEqual(set(self.draft['names']),
                         {'asset_prefix', 'controller_guid_prefix', 'pose_guid_prefix'})
        self.assertTrue(self.report['draft_ready'])
        self.assertTrue(config_mod.DEFAULTS_PATH.is_file())

    def test_provenance_covers_every_generated_leaf_and_lists_human_choices(self):
        from character_pipeline.configuration.config_generator import _flatten_paths
        effective = self.report['effective_config']
        eff_leaves = {p for p, _ in _flatten_paths(effective)}
        draft_leaves = {p for p, _ in _flatten_paths(self.draft)}
        self.assertTrue(eff_leaves)
        self.assertTrue(draft_leaves <= eff_leaves)
        self.assertEqual(set(self.report['provenance']), eff_leaves)
        for p, rec in self.report['provenance'].items():
            self.assertIn('origin', rec, p)
            self.assertIn('method', rec, p)
            self.assertTrue(rec['method'], p)
        self.assertEqual(self.report['provenance']['/tools/assetstudio_executable']['origin'], 'shared_defaults')
        self.assertTrue(self.report['human_choices'])
        hc_paths = {h['path'] for h in self.report['human_choices']}
        self.assertIn('/animation/representative_clips', hc_paths)
        self.assertIn('/armature/attachment_bone', hc_paths)
        self.assertNotIn('/tools', hc_paths)
        self.assertNotIn('/unity/target_version', hc_paths)
        self.assertNotIn('/validation/forbidden_tokens', hc_paths)
        # Forbidden tokens are optional and empty by default (no placeholder blocking).
        review = self.report['forbidden_tokens_review']
        self.assertEqual(review['tokens'], [])
        self.assertFalse(review['review_required'])
        self.assertFalse(review['placeholder_used'])
        self.assertEqual(self.draft['validation']['forbidden_tokens'], [])
        self.assertEqual(self.report['effective_config']['validation']['forbidden_tokens'], [])
        self.assertEqual(self.report['effective_config']['unity']['forbidden_tokens'], [])
        self.assertNotIn('__REQUIRES_HUMAN_REVIEW', json.dumps(self.report['effective_config']))
        # source-derived values must carry source/derived origin, not human_choice
        self.assertIn(self.report['provenance']['/geometry/expected_total_vertices']['origin'], ('derived', 'source'))
        self.assertIn(self.report['provenance']['/materials/material_plan/0/source_path_id']['origin'], ('source', 'derived'))

    def test_forbidden_tokens_derived_exclude_target_and_include_other_characters(self):
        tokens, origins = derive_forbidden_tokens_for_target({'name': 'Takamori Aiko', 'slug': 'takamori-aiko', 'character_id': '0235'})
        self.assertTrue(tokens)
        self.assertIn('Kamiya', tokens)
        self.assertIn('AbeNana', tokens)
        self.assertIn('Moroboshi', tokens)
        self.assertNotIn('Takamori', tokens)
        self.assertNotIn('Aiko', tokens)
        self.assertTrue(all(t in origins for t in tokens))
        self.assertIn('config:kamiya_nao_gust_of_passion.json', origins['Kamiya'])
        self.assertNotIn('__REQUIRES_HUMAN_REVIEW', json.dumps(tokens))

    def test_independent_verifier_passes_and_detects_tampering(self):
        effective = self.report['effective_config']
        ver = verify_draft_independent(effective, source_abs=self.source, extracted_root=self.extracted,
                                       dumps_root=self.dumps, shared_shader_dir=self.shared)
        self.assertEqual(ver['status'], 'PASSED')
        self.assertGreaterEqual(len(ver['checks']), 10)
        bad = copy.deepcopy(effective)
        bad['geometry']['expected_total_vertices'] += 1
        with self.assertRaisesRegex(InitConfigError, 'independent source verification failed'):
            verify_draft_independent(bad, source_abs=self.source, extracted_root=self.extracted,
                                     dumps_root=self.dumps, shared_shader_dir=self.shared)
        bad2 = copy.deepcopy(effective)
        bad2['animation']['expected_occurrences'] += 2
        with self.assertRaisesRegex(InitConfigError, 'independent source verification failed'):
            verify_draft_independent(bad2, source_abs=self.source, extracted_root=self.extracted,
                                     dumps_root=self.dumps, shared_shader_dir=self.shared)

    def test_streaming_verifier_detects_raw_index_tos_and_json_tampering(self):
        import base64
        with tempfile.TemporaryDirectory(prefix='p15_verify_mut_') as td:
            dumps_copy = Path(td) / 'dumps'
            shutil.copytree(self.dumps, dumps_copy)

            def verify():
                return verify_draft_independent(
                    self.report['effective_config'], source_abs=self.source,
                    extracted_root=self.extracted, dumps_root=dumps_copy,
                    shared_shader_dir=self.shared)

            self.assertEqual(verify()['status'], 'PASSED')
            # Corrupt a mesh index buffer in the copied raw dump.
            mesh_file = None
            mesh_data = None
            for p in sorted(dumps_copy.rglob('*.json')):
                try:
                    d = json.loads(p.read_text(encoding='utf-8'))
                except Exception:
                    continue
                if isinstance(d, dict) and 'm_IndexBuffer' in d and 'm_VertexData' in d:
                    mesh_file, mesh_data = p, d
                    break
            self.assertIsNotNone(mesh_file)
            original_mesh = mesh_file.read_text(encoding='utf-8')
            bad_mesh = copy.deepcopy(mesh_data)
            bad_mesh['m_IndexBuffer'] = base64.b64encode(b'\x00').decode('ascii')
            mesh_file.write_text(json.dumps(bad_mesh), encoding='utf-8')
            with self.assertRaises(InitConfigError):
                verify()
            mesh_file.write_text(original_mesh, encoding='utf-8')

            # Corrupt one Avatar TOS value so base/HQ TOS conflict.
            avatar_file = None
            avatar_data = None
            for p in sorted(dumps_copy.rglob('*.json')):
                try:
                    d = json.loads(p.read_text(encoding='utf-8'))
                except Exception:
                    continue
                if isinstance(d, dict) and d.get('m_TOS'):
                    avatar_file, avatar_data = p, d
                    break
            self.assertIsNotNone(avatar_file)
            original_avatar = avatar_file.read_text(encoding='utf-8')
            bad_avatar = copy.deepcopy(avatar_data)
            bad_avatar['m_TOS'][0]['Value'] = str(bad_avatar['m_TOS'][0]['Value']) + 'Tampered'
            avatar_file.write_text(json.dumps(bad_avatar), encoding='utf-8')
            with self.assertRaises(ValueError):
                verify()
            avatar_file.write_text(original_avatar, encoding='utf-8')

            # Corrupt a raw material JSON file (malformed JSON is skipped and counts mismatch).
            material_file = None
            for p in sorted(dumps_copy.rglob('*.json')):
                try:
                    d = json.loads(p.read_text(encoding='utf-8'))
                except Exception:
                    continue
                if isinstance(d, dict) and 'm_SavedProperties' in d and 'm_Shader' in d:
                    material_file = p
                    break
            self.assertIsNotNone(material_file)
            original_material = material_file.read_text(encoding='utf-8')
            material_file.write_text('{not valid json', encoding='utf-8')
            with self.assertRaises(InitConfigError):
                verify()
            material_file.write_text(original_material, encoding='utf-8')
            self.assertEqual(verify()['status'], 'PASSED')

    def test_minimal_draft_loads_with_defaults_and_preview_poses_not_missing(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / 'draft.json'
            cfg_path.write_text(json.dumps(self.draft))
            loaded = config_mod.load_config(cfg_path)
            self.assertEqual({k: v for k, v in loaded.items() if not k.startswith('_')}, self.report['effective_config'])
            self.assertEqual(loaded['tools']['assetstudio_executable'], expected_default_assetstudio())
            self.assertEqual(loaded['unity']['target_version'], '2022.3.22f1')
            self.assertEqual(loaded['blender']['preview_resolution'], 512)

    def test_shared_shader_bundles_are_optional_zero_count(self):
        with tempfile.TemporaryDirectory(prefix='p_init_noshader_') as td:
            empty_shared = Path(td) / 'no_shaders'
            empty_shared.mkdir()
            draft, report = derive_draft_from_dumps(
                source_abs=self.source, extracted_root=self.extracted, dumps_root=self.dumps,
                shared_shader_dir=empty_shared, shared_shader_count=0,
                bundle_hashes=self.hashes)
            self.assertEqual(draft['source']['expected_shared_shader_bundles'], 0)
            self.assertEqual(report['effective_config']['source']['expected_shared_shader_bundles'], 0)
            self.assertEqual(report['effective_config']['source']['expected_total_bundles'],
                             len(draft['source']['bundle_roles']))
            config_mod.validate_config(report['effective_config'])
            ver = verify_draft_independent(
                report['effective_config'], source_abs=self.source,
                extracted_root=self.extracted, dumps_root=self.dumps,
                shared_shader_dir=empty_shared)
            self.assertEqual(ver['status'], 'PASSED')

    def test_packaged_shared_shader_root_uses_stable_templates_marker(self):
        packaged = config_mod.resource_path('templates', 'shaders')
        draft, report = derive_draft_from_dumps(
            source_abs=self.source, extracted_root=self.extracted, dumps_root=self.dumps,
            shared_shader_dir=packaged, shared_shader_count=0,
            bundle_hashes=self.hashes)
        self.assertEqual(draft['source']['shared_shader_root'], 'templates/shaders')
        self.assertEqual(report['effective_config']['source']['shared_shader_root'], 'templates/shaders')
        self.assertEqual(report['source']['shared_shader_root'], 'templates/shaders')

    def test_empty_forbidden_tokens_override_is_explicit_and_valid(self):
        draft, report = derive_draft_from_dumps(
            source_abs=self.source, extracted_root=self.extracted, dumps_root=self.dumps,
            shared_shader_dir=self.shared, shared_shader_count=0,
            bundle_hashes=self.hashes, forbidden_tokens=[])
        self.assertEqual(draft['validation']['forbidden_tokens'], [])
        self.assertEqual(report['effective_config']['validation']['forbidden_tokens'], [])
        self.assertEqual(report['forbidden_tokens_review']['tokens'], [])
        self.assertFalse(report['forbidden_tokens_review']['placeholder_used'])
        self.assertFalse(find_unresolved_human_review(report['effective_config']))
        config_mod.validate_config(report['effective_config'])

    def test_forbidden_tokens_override_clears_placeholder_and_marks_origin(self):
        draft, report = derive_draft_from_dumps(
            source_abs=self.source, extracted_root=self.extracted, dumps_root=self.dumps,
            shared_shader_dir=self.shared, shared_shader_count=0,
            bundle_hashes=self.hashes,
            forbidden_tokens=['KamiyaNao', 'TakamoriAiko', 'KamiyaNao'])
        self.assertEqual(draft['validation']['forbidden_tokens'], ['KamiyaNao', 'TakamoriAiko'])
        self.assertEqual(report['effective_config']['validation']['forbidden_tokens'],
                         ['KamiyaNao', 'TakamoriAiko'])
        review = report['forbidden_tokens_review']
        self.assertFalse(review['placeholder_used'])
        self.assertEqual(review['tokens'], ['KamiyaNao', 'TakamoriAiko'])
        self.assertEqual(review['origins']['KamiyaNao'], ['cli_forbidden_token'])
        self.assertFalse(find_unresolved_human_review(report['effective_config']))
        config_mod.validate_config(report['effective_config'])

    def test_ambiguous_bundle_fixture_fails_before_guessing(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / 'Character' / 'Costume'
            src.mkdir(parents=True)
            (src / '3d_chara_head_0100_1000.unity3d').write_bytes(b'x')
            (src / '3d_chara_head_0200_2000.unity3d').write_bytes(b'x')
            with self.assertRaisesRegex(InitConfigError, 'ambiguous character/costume IDs'):
                derive_draft_from_dumps(source_abs=src, extracted_root=Path(td) / 'ext', dumps_root=Path(td) / 'dumps',
                                        shared_shader_dir=self.shared, shared_shader_count=1, bundle_hashes={})


class DefaultsAndReadinessTests(unittest.TestCase):
    def test_shared_defaults_file_contains_project_wide_choices(self):
        defaults = config_mod.load_defaults()
        self.assertIn('tools', defaults)
        self.assertIn('blender', defaults)
        self.assertIn('unity', defaults)
        self.assertIn('camera', defaults['unity'])
        self.assertIn('assetstudio_executable', defaults['tools'])
        self.assertEqual(defaults['blender']['render_previews'], True)
        self.assertEqual(defaults['unity']['target_version'], '2022.3.22f1')

    @requires_fixtures
    def test_existing_configs_merge_unchanged(self):
        for p in sorted((FIXTURES / 'configs/legacy').glob('*.json')):
            raw = json.loads(p.read_text())
            expected = copy.deepcopy(raw)
            expected.setdefault('tools', {})['unity_executable'] = config_mod.load_defaults()['tools']['unity_executable']
            loaded = config_mod.load_config(p)
            self.assertEqual({k: v for k, v in loaded.items() if not k.startswith('_')}, expected, p.name)

    def _unresolved_config(self, td):
        base = json.loads((FIXTURES / 'configs/legacy/takamori_aiko_reception_of_smiles.json').read_text())
        placeholder = ['__REQUIRES_HUMAN_REVIEW_FORBIDDEN_TOKENS__']
        base['validation']['forbidden_tokens'] = placeholder
        base['unity']['forbidden_tokens'] = list(placeholder)
        p = Path(td) / 'unresolved_config.json'
        p.write_text(json.dumps(base))
        return p

    @requires_fixtures
    def test_plan_reports_not_ready_for_unresolved_human_review(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._unresolved_config(td)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli_main(['plan', '--config', str(p)])
            self.assertEqual(rc, 0)
            data = json.loads(out.getvalue())
            self.assertFalse(data['config_ready'])
            self.assertEqual(data['readiness'], 'NOT_READY')
            self.assertIn('NOT READY', data['readiness_message'])
            plan = data['plans'][0]
            self.assertFalse(plan['config_ready'])
            self.assertEqual(plan['readiness'], 'NOT_READY')
            paths = {u['path'] for u in plan['unresolved_human_review_fields']}
            self.assertIn('validation.forbidden_tokens[0]', paths)

    @requires_fixtures
    def test_plan_reports_ready_for_resolved_config(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'ready.json'
            p.write_text(json.dumps(json.loads((FIXTURES / 'configs/legacy/takamori_aiko_reception_of_smiles.json').read_text())))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli_main(['plan', '--config', str(p)])
            self.assertEqual(rc, 0)
            data = json.loads(out.getvalue())
            self.assertTrue(data['config_ready'])
            self.assertEqual(data['readiness'], 'READY')

    @requires_fixtures
    def test_run_rejects_unresolved_human_review_before_creating_output(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._unresolved_config(td)
            outdir = Path(td) / 'run_output'
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = cli_main(['run', '--config', str(p), '--output', str(outdir)])
            self.assertEqual(rc, 2)
            self.assertIn('unresolved human-review placeholder values', err.getvalue())
            self.assertFalse(outdir.exists())

    @requires_fixtures
    def test_batch_marks_unresolved_config_failed_without_running(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._unresolved_config(td)
            outroot = Path(td) / 'batch'
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli_main(['batch', '--configs', str(p), '--output-root', str(outroot)])
            self.assertEqual(rc, 1)
            summary = json.loads((outroot / 'batch_summary.json').read_text())
            self.assertEqual(summary['batch_status'], 'FAILED')
            self.assertIn('unresolved human-review placeholder values', summary['runs'][0]['error'])
            self.assertFalse((outroot / 'takamori_aiko_reception_of_smiles').exists())


if __name__ == '__main__':
    unittest.main()
