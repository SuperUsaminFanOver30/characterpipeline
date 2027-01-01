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
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures, repo_rel, fixture_rel)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))
from character_pipeline.cli import main as cli_main
from character_pipeline.configuration.config import BUNDLED_UNITY_TEMPLATE_PROJECT, LEGACY_UNITY_TEMPLATE_PROJECT, find_unresolved_human_review, load_config, load_defaults, merge_config, normalize_config, resolve_unity_template_project, validate_config
from character_pipeline.configuration.config_generator import derive_draft_from_dumps


def _hashes_for(source: Path):
    out = {}
    for p in sorted(source.glob('*.unity3d')):
        out[p.name] = {
            'size_bytes': p.stat().st_size,
            'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
            'relative_path': p.relative_to(ROOT).as_posix(),
        }
    return out


def _derive(source_rel, run_rel, profile='standard'):
    source = ROOT / source_rel
    run = ROOT / run_rel
    extracted = run / 'stages/01_discovery/extracted/character'
    dumps = run / 'stages/02_analysis/dumps/character'
    if not (extracted.is_dir() and dumps.is_dir()):
        raise unittest.SkipTest(f'fresh dump fixture not present: {run_rel}')
    shared = FIXTURES / 'source_roots/shared_shaders'
    return derive_draft_from_dumps(
        source_abs=source, extracted_root=extracted, dumps_root=dumps,
        shared_shader_dir=shared,
        shared_shader_count=len(list(shared.rglob('*.unity3d'))),
        bundle_hashes=_hashes_for(source), work_dir_note='M13 unit-test fixture',
        variant_profile=profile)


class M13ConfigCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.standard_draft, cls.standard_report = _derive(
            fixture_rel('models/Takamori Aiko/Reception Of Smiles'),
            fixture_rel('runs/m10_aiko'), 'standard')
        cls.hq_draft, cls.hq_report = _derive(
            fixture_rel('models/Tada Riina/Dear My Music'),
            fixture_rel('runs/m12_riina'), 'hq-only')

    def _load_raw(self, raw):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'config.json'
            p.write_text(json.dumps(raw))
            return load_config(p)

    def test_defaults_have_one_source_and_bundled_unity_template(self):
        raw = json.loads((PIPELINE_DIR / 'src/character_pipeline/resources/defaults.json').read_text())
        self.assertEqual(raw['names']['namespace'], 'CharacterPipeline')
        self.assertNotIn('controller_namespace', raw['unity'])
        self.assertNotIn('template_project', raw['unity'])
        self.assertNotIn('blender_primary', raw['tools'])
        self.assertNotIn('blender_secondary', raw['tools'])
        self.assertEqual(raw['tools']['unity_project_template'], 'templates/unity_project')
        bundled = ROOT / BUNDLED_UNITY_TEMPLATE_PROJECT
        self.assertTrue((bundled / 'ProjectSettings/ProjectVersion.txt').is_file())
        self.assertTrue((bundled / 'Packages/manifest.json').is_file())
        self.assertTrue((bundled / '.gitignore').is_file())
        self.assertEqual(len([p for p in bundled.rglob('*') if p.is_file()]), 13)
        defaults = load_defaults()
        self.assertEqual(defaults['names']['namespace'], 'CharacterPipeline')
        # Legacy configs retain their explicit values, but runtime resolves the template alias to the bundled copy.
        legacy = load_config(FIXTURES / 'configs/legacy/kamiya_nao_gust_of_passion.json')
        self.assertEqual(legacy['tools']['unity_project_template'], LEGACY_UNITY_TEMPLATE_PROJECT)
        self.assertEqual(resolve_unity_template_project(legacy), bundled)

    def test_existing_configs_preserve_guid_seeds_namespace_and_variant_prefixes(self):
        expected = {
            'kamiya_nao_gust_of_passion.json': ('GoP_Base', 'GoP_HQ', 'm8-kamiya-nao-gust:animation:'),
            'abe_nana_usamin_the_secret.json': ('AbeNana_Base', 'AbeNana_HQ', 'm7-abe-nana-usamin:animation:'),
            'moroboshi_kirari_happy_happy_wonderland.json': ('MoroboshiKirari_Base', 'MoroboshiKirari_HQ', 'm9-moroboshi-kirari-happy:animation:'),
            'takamori_aiko_reception_of_smiles.json': ('TakamoriAiko_Base', 'TakamoriAiko_HQ', 'm10-takamori-aiko-reception:animation:'),
        }
        for name, (base_pref, hq_pref, anim_seed) in expected.items():
            path = FIXTURES / 'configs/legacy' / name
            raw = json.loads(path.read_text())
            loaded = load_config(path)
            clean = {k: v for k, v in loaded.items() if not k.startswith('_')}
            expected = copy.deepcopy(raw)
            expected.setdefault('tools', {})['unity_executable'] = load_defaults()['tools']['unity_executable']
            self.assertEqual(clean, expected, name)
            self.assertEqual(loaded['geometry']['variant_prefixes'], {'base': base_pref, 'hq': hq_pref})
            self.assertEqual(loaded['animation']['guid_prefix'], anim_seed)
            self.assertEqual(loaded['names']['namespace'], 'M8Prototype')
            self.assertEqual(loaded['unity']['controller_namespace'], 'M8Prototype')
            self.assertEqual(resolve_unity_template_project(loaded), ROOT / BUNDLED_UNITY_TEMPLATE_PROJECT)
        m12 = FIXTURES / 'configs/riina_hq_only.json'
        legacy_m12 = load_config(m12)
        self.assertEqual(legacy_m12['names']['namespace'], 'M8Prototype')
        self.assertEqual(legacy_m12['unity']['controller_namespace'], 'M8Prototype')
        self.assertEqual(legacy_m12['geometry']['variant_prefixes'], {'hq': 'TadaRiina_HQ'})
        self.assertEqual(legacy_m12['animation']['guid_prefix'], 'm11-tada-riina-dear-my-music:animation:')
        self.assertEqual(resolve_unity_template_project(legacy_m12), ROOT / BUNDLED_UNITY_TEMPLATE_PROJECT)
        self.assertNotIn('__REQUIRES_HUMAN_REVIEW_', json.dumps(legacy_m12))
        self.assertEqual(find_unresolved_human_review(legacy_m12), [])

    def test_new_drafts_are_minimal_derive_names_paths_classes_and_use_neutral_namespace(self):
        for draft, report, prefix, choices_count, is_hq in (
                (self.standard_draft, self.standard_report, 'TakamoriAikoReceptionOfSmiles', 14, False),
                (self.hq_draft, self.hq_report, 'TadaRiinaDearMyMusic', 11, True)):
            eff = report['effective_config']
            self.assertEqual(set(draft['names']),
                             {'asset_prefix', 'controller_guid_prefix', 'pose_guid_prefix'})
            self.assertNotIn('tools', draft)
            self.assertNotIn('unity', draft)
            self.assertNotIn('namespace', draft['names'])
            self.assertNotIn('shader_template_set', draft['names'])
            self.assertIn('shader_template_set', draft['materials'])
            self.assertNotIn('animation_guid_prefix', draft['names'])
            self.assertIn('guid_prefix', draft['animation'])
            self.assertNotIn('variant_prefixes', draft['geometry'])
            self.assertNotIn('prefab_paths', draft['names'])
            self.assertNotIn('expected_bundles', draft['source'])
            self.assertNotIn('expected_total_bundles', draft['source'])
            for key in ('expected_material_occurrences', 'expected_unique_material_names',
                        'expected_unique_texture_names', 'texture_bundles',
                        'texture_export_asset_count_expected', 'shader_names_used'):
                self.assertNotIn(key, draft['materials'])
            # Effective config fills derived values from asset_prefix.
            self.assertEqual(eff['names']['assets_root'], f'Assets/{prefix}')
            self.assertEqual(eff['names']['controller_class'], f'{prefix}PrototypeController')
            self.assertEqual(eff['names']['builder_class'], f'{prefix}SceneBuilder')
            self.assertEqual(eff['names']['scene_asset_path'],
                             f'Assets/{prefix}/Scenes/{prefix}Prototype.unity')
            self.assertEqual(eff['names']['scene_root_name'], f'{prefix}_PrototypeRoot')
            self.assertEqual(eff['names']['model_resource_hq'], f'Models/{prefix}_Integrated_HQ')
            self.assertEqual(eff['names']['model_fbx_hq'],
                             f'Assets/{prefix}/Resources/Models/{prefix}_Integrated_HQ.fbx')
            self.assertEqual(eff['unity']['controller_script'],
                             f'Assets/{prefix}/Scripts/{prefix}PrototypeController.cs')
            self.assertEqual(eff['unity']['scene_builder'],
                             f'Assets/{prefix}/Editor/{prefix}SceneBuilder.cs')
            self.assertEqual(eff['geometry']['variant_prefixes'].get('hq'), f'{prefix}_HQ')
            self.assertEqual(eff['names']['shader_template_set'], eff['materials']['shader_template_set'])
            self.assertEqual(eff['names']['animation_guid_prefix'], eff['animation']['guid_prefix'])
            self.assertEqual(eff['unity']['forbidden_tokens'], eff['validation']['forbidden_tokens'])
            # Neutral namespace only for new projects.
            self.assertEqual(eff['names']['namespace'], 'CharacterPipeline')
            self.assertEqual(eff['unity']['controller_namespace'], 'CharacterPipeline')
            self.assertEqual(eff['tools']['unity_project_template'], str((ROOT / BUNDLED_UNITY_TEMPLATE_PROJECT).resolve()))
            if is_hq:
                self.assertNotIn('model_resource_base', eff['names'])
                self.assertNotIn('model_fbx_base', eff['names'])
                self.assertEqual(set(eff['names']['prefab_paths']), {'HQ'})
                self.assertEqual(eff['geometry']['variant_prefixes'], {'hq': f'{prefix}_HQ'})
                self.assertEqual(len(eff['source']['expected_bundles']), 9)
                self.assertEqual(eff['source']['expected_total_bundles'], 19)
            else:
                self.assertEqual(set(eff['names']['prefab_paths']), {'Base', 'HQ'})
                self.assertEqual(set(eff['geometry']['variant_prefixes']), {'base', 'hq'})
                self.assertEqual(eff['names']['model_resource_base'], f'Models/{prefix}_Integrated_Base')
                self.assertEqual(len(eff['source']['expected_bundles']), 11)
                self.assertEqual(eff['source']['expected_total_bundles'], 21)
            self.assertEqual(len(report['human_choices']), choices_count)
            self.assertEqual(set(report['provenance']), {p for p, _ in _flatten(eff)})
            self.assertFalse([p for p, rec in report['provenance'].items() if rec['origin'] == 'unknown'])
            loaded = self._load_raw(draft)
            clean = {k: v for k, v in loaded.items() if not k.startswith('_')}
            self.assertEqual(clean, eff)
            self.assertEqual(merge_config(draft, load_defaults()), eff)
            validate_config(clean)

    def test_forbidden_tokens_are_optional_and_default_empty(self):
        base = json.loads((FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json').read_text())
        for cfg in (base,):
            cfg['validation'].pop('forbidden_tokens', None)
            cfg['unity'].pop('forbidden_tokens', None)
        eff = merge_config(base, load_defaults())
        self.assertEqual(eff['validation']['forbidden_tokens'], [])
        self.assertEqual(eff['unity']['forbidden_tokens'], [])
        validate_config(eff)

    def test_duplicate_disagreements_are_rejected(self):
        base = json.loads((FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json').read_text())
        cases = []
        d = copy.deepcopy(base); d['unity']['controller_namespace'] = 'OtherNamespace'; cases.append(('names.namespace', d))
        d = copy.deepcopy(base); d['names']['shader_template_set'] = 'character_neutral_v2'; cases.append(('shader_template_set', d))
        d = copy.deepcopy(base); d['names']['animation_guid_prefix'] = 'wrong:animation:'; cases.append(('animation_guid_prefix', d))
        d = copy.deepcopy(base); d['tools']['blender_primary'] = '/wrong/blender'; cases.append(('blender_primary', d))
        d = copy.deepcopy(base); d['tools']['blender_secondary'] = '/wrong/blender2'; cases.append(('blender_secondary', d))
        d = copy.deepcopy(base); d['unity']['template_project'] = 'wrong/template'; cases.append(('unity_project_template', d))
        d = copy.deepcopy(base); d['validation']['forbidden_tokens'] = ['OnlyOneToken']; cases.append(('forbidden_tokens', d))
        d = copy.deepcopy(base); d['source']['expected_total_bundles'] += 1; cases.append(('expected_total_bundles', d))
        d = copy.deepcopy(base); d['source']['expected_bundles'] = d['source']['expected_bundles'][:-1]; cases.append(('expected_bundles', d))
        d = copy.deepcopy(base); d['materials']['expected_material_occurrences'] += 1; cases.append(('expected_material_occurrences', d))
        d = copy.deepcopy(base); d['materials']['expected_unique_material_names'] += 1; cases.append(('expected_unique_material_names', d))
        d = copy.deepcopy(base); d['materials']['shader_names_used'] = d['materials']['shader_names_used'][:-1]; cases.append(('shader_names_used', d))
        d = copy.deepcopy(base); d['materials']['expected_unique_texture_names'] += 1; cases.append(('expected_unique_texture_names', d))
        d = copy.deepcopy(base); d['materials']['texture_bundles'] = d['materials']['texture_bundles'][:-1]; cases.append(('texture_bundles', d))
        d = copy.deepcopy(base); d['materials']['texture_export_asset_count_expected'] += 1; cases.append(('texture_export_asset_count_expected', d))
        for label, raw in cases:
            with self.subTest(case=label):
                with self.assertRaisesRegex(ValueError, 'conflicting duplicate config values'):
                    self._load_raw(raw)
        # Direct validate_config also rejects a tampered inherited alias.
        good = {k: v for k, v in self._load_raw(base).items() if not k.startswith('_')}
        bad = copy.deepcopy(good); bad['unity']['assets_root'] = 'Assets/WrongRoot'
        with self.assertRaisesRegex(ValueError, 'conflicting duplicate config values'):
            validate_config(bad)

    def test_explicit_names_paths_classes_and_legacy_prefix_overrides_allowed(self):
        raw = copy.deepcopy(self.standard_draft)
        raw['names']['assets_root'] = 'Assets/CustomRoot'
        raw['names']['controller_class'] = 'CustomController'
        raw['names']['builder_class'] = 'CustomBuilder'
        raw['names']['prefab_paths'] = {'HQ': 'Assets/CustomRoot/HQCustom.prefab'}
        raw['names']['pose_guid_prefix'] = 'legacy-seed:pose'
        raw['geometry']['variant_prefixes'] = {'base': 'Legacy_Base', 'hq': 'Legacy_HQ'}
        raw['names']['shader_template_set'] = 'character_neutral_v1'
        del raw['materials']['shader_template_set']
        loaded = self._load_raw(raw)
        self.assertEqual(loaded['names']['assets_root'], 'Assets/CustomRoot')
        self.assertEqual(loaded['unity']['assets_root'], 'Assets/CustomRoot')
        self.assertEqual(loaded['unity']['resources_root'], 'Assets/CustomRoot/Resources')
        self.assertEqual(loaded['unity']['prefab_folder'], 'Assets/CustomRoot/Prefabs')
        self.assertEqual(loaded['unity']['controller_class'], 'CustomController')
        self.assertEqual(loaded['unity']['controller_script'],
                         'Assets/CustomRoot/Scripts/CustomController.cs')
        self.assertEqual(loaded['unity']['scene_builder'],
                         'Assets/CustomRoot/Editor/CustomBuilder.cs')
        self.assertEqual(loaded['names']['prefab_paths']['HQ'], 'Assets/CustomRoot/HQCustom.prefab')
        self.assertEqual(loaded['names']['prefab_paths']['Base'],
                         f"Assets/CustomRoot/Prefabs/{raw['names']['asset_prefix']}_Base.prefab")
        self.assertEqual(loaded['names']['pose_guid_prefix'], 'legacy-seed:pose')
        self.assertEqual(loaded['geometry']['variant_prefixes'],
                         {'base': 'Legacy_Base', 'hq': 'Legacy_HQ'})
        self.assertEqual(loaded['materials']['shader_template_set'], 'character_neutral_v1')
        self.assertEqual(loaded['names']['shader_template_set'], 'character_neutral_v1')
        validate_config({k: v for k, v in loaded.items() if not k.startswith('_')})
        # Supplying both aliases with different values is rejected.
        bad = copy.deepcopy(raw)
        bad['unity'] = {'assets_root': 'Assets/OtherRoot'}
        with self.assertRaisesRegex(ValueError, 'conflicting duplicate config values'):
            self._load_raw(bad)

    def test_inferred_override_still_requires_approval_while_existing_approved_stays_ready(self):
        self.assertFalse(self.hq_report['draft_ready'])
        unresolved = self.hq_report.get('unresolved_human_review_fields', [])
        paths = {u['path'] for u in unresolved}
        self.assertIn('materials.texture_overrides[0].reason', paths)
        self.assertIn('materials.texture_overrides[1].reason', paths)
        self.assertIn('__REQUIRES_HUMAN_REVIEW_', self.hq_draft['materials']['texture_overrides'][0]['reason'])
        self.assertTrue(self.hq_report['override_suggestions_review']['requires_human_review'])
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'new_hq_only.json'
            p.write_text(json.dumps(self.hq_draft))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli_main(['plan', '--config', str(p)]), 0)
            plan = json.loads(out.getvalue())
            self.assertFalse(plan['config_ready'])
            self.assertEqual(plan['readiness'], 'NOT_READY')
            outdir = Path(td) / 'run_out'
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(cli_main(['run', '--config', str(p), '--output', str(outdir)]), 2)
            self.assertIn('unresolved human-review placeholder values', err.getvalue())
            self.assertFalse(outdir.exists())
        existing = FIXTURES / 'configs/riina_hq_only.json'
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli_main(['plan', '--config', str(existing)]), 0)
        self.assertEqual(json.loads(out.getvalue())['readiness'], 'READY')


def _flatten(value, parts=()):
    if isinstance(value, dict):
        for k in value:
            if str(k).startswith('_'):
                continue
            yield from _flatten(value[k], parts + (k,))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _flatten(item, parts + (i,))
    else:
        escaped = [str(p).replace('~', '~0').replace('/', '~1') for p in parts]
        yield '/' + '/'.join(escaped), value


if __name__ == '__main__':
    unittest.main()
