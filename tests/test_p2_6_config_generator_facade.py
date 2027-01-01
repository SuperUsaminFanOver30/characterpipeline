import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures, repo_rel, fixture_rel)
FIXTURES = FIXTURES_DIR
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.configuration import cg_common, init_config as init_config_module, policy_defaults, provenance
from character_pipeline.source import derive_animation, derive_draft, derive_geometry, derive_materials, prepare_source, source_profiles, verify_draft
from character_pipeline.configuration import config_generator as CG


class ConfigGeneratorFacadeTests(unittest.TestCase):
    def test_facade_reexports_internal_symbols_and_public_entrypoints(self):
        self.assertIs(CG.InitConfigError, cg_common.InitConfigError)
        self.assertIs(CG._fail, cg_common._fail)
        self.assertIs(CG._slug, cg_common._slug)
        self.assertIs(CG._Provenance, provenance._Provenance)
        self.assertIs(CG._flatten_paths, provenance._flatten_paths)
        self.assertIs(CG._get_pointer, provenance._get_pointer)
        self.assertIs(CG.derive_forbidden_tokens_for_target,
                      policy_defaults.derive_forbidden_tokens_for_target)
        self.assertIs(CG._parse_head_identity, source_profiles._parse_head_identity)
        self.assertIs(CG.plan_source_bundle_set, source_profiles.plan_source_bundle_set)
        self.assertIs(CG._validate_roles_against_content,
                      source_profiles._validate_roles_against_content)
        self.assertIs(CG._mesh_stats, derive_geometry._mesh_stats)
        self.assertIs(CG._material_texture_bindings, derive_materials._material_texture_bindings)
        self.assertIs(CG._select_template_set, derive_materials._select_template_set)
        self.assertIs(CG._animator_name, derive_animation._animator_name)
        self.assertIs(CG._common_path_prefix, derive_animation._common_path_prefix)
        self.assertIs(CG.derive_draft_from_dumps, derive_draft.derive_draft_from_dumps)
        self.assertIs(CG.verify_draft_independent, verify_draft.verify_draft_independent)
        self.assertEqual(CG.WORK_LAYOUT_INIT, prepare_source.WORK_LAYOUT_INIT)
        self.assertEqual(CG.WORK_LAYOUT_STAGE_CACHE, prepare_source.WORK_LAYOUT_STAGE_CACHE)
        # Public wrappers keep the legacy signatures/names while delegating internally.
        self.assertTrue(callable(CG.init_config))
        self.assertTrue(callable(CG._prepare_extraction_and_dumps))
        self.assertIsNot(CG.init_config, init_config_module.init_config)
        self.assertIsNot(CG._prepare_extraction_and_dumps,
                         prepare_source._prepare_extraction_and_dumps)
        self.assertTrue(hasattr(CG, 'run_command'))
        for name in ('InitConfigError', '_parse_head_identity', '_expected_bundle_names',
                     '_bundle_role', '_ignored_bundle_role', 'plan_source_bundle_set',
                     '_mesh_index_stats', '_mesh_stats', '_animator_name',
                     '_material_texture_bindings', '_select_template_set', '_common_path_prefix',
                     '_Provenance', '_validate_roles_against_content', 'derive_draft_from_dumps',
                     'verify_draft_independent', 'init_config', '_prepare_extraction_and_dumps',
                     'derive_forbidden_tokens_for_target', '_flatten_paths', '_pointer_present',
                     '_strip_equal_to_defaults', '_get_pointer', 'WORK_LAYOUT_INIT',
                     'WORK_LAYOUT_STAGE_CACHE'):
            self.assertTrue(hasattr(CG, name), name)

    def test_derive_golden_hashes_unchanged_after_split(self):
        cases = (
            ('standard', fixture_rel('models/Takamori Aiko/Reception Of Smiles'),
             fixture_rel('runs/m10_aiko'), 'standard',
             '54fe0c95e7f9a2dcebc30ed6c26965f11a35bdc974b0f3898304874bde137598',
             '9278f906d9ed4cd840ab657b5600849244a4817d07d55f6bf1535c8a70b0c81c'),
            ('hq_only', fixture_rel('models/Tada Riina/Dear My Music'),
             fixture_rel('runs/m12_riina'), 'hq-only',
             '6376dca76a3954a50147808ec50c69bdd0976eb4564d834f9d2f48d36065fa39',
             '55aa918b2e012ab033a350e0c1490892571be8b84ba4882ec940357492d34b04'),
        )
        for label, source_rel, run_rel, profile, draft_hash, report_hash in cases:
            with self.subTest(label=label):
                source = ROOT / source_rel
                run = ROOT / run_rel
                extracted = run / 'stages/01_discovery/extracted/character'
                dumps = run / 'stages/02_analysis/dumps/character'
                if not (extracted.is_dir() and dumps.is_dir()):
                    self.skipTest(f'fresh dump fixture not present: {run_rel}')
                bundle_hashes = {
                    p.name: {'size_bytes': p.stat().st_size,
                             'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
                             'relative_path': p.relative_to(ROOT).as_posix()}
                    for p in sorted(source.glob('*.unity3d'))
                }
                shared = FIXTURES / 'source_roots/shared_shaders'
                draft, report = CG.derive_draft_from_dumps(
                    source_abs=source, extracted_root=extracted, dumps_root=dumps,
                    shared_shader_dir=shared,
                    shared_shader_count=len(list(shared.rglob('*.unity3d'))),
                    bundle_hashes=bundle_hashes, work_dir_note='M13 unit-test fixture',
                    variant_profile=profile)
                self.assertEqual(hashlib.sha256(json.dumps(draft, sort_keys=True, ensure_ascii=False).encode()).hexdigest(), draft_hash)
                self.assertEqual(hashlib.sha256(json.dumps(report, sort_keys=True, ensure_ascii=False).encode()).hexdigest(), report_hash)


if __name__ == '__main__':
    unittest.main()
