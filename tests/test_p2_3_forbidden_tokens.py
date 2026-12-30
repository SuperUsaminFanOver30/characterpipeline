import itertools
import shutil
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _test_support import (ROOT, FIXTURES_DIR, SRC_DIR, TMP_ROOT, TEMPLATES_ROOT, PIPELINE_DIR, PIPELINE_REL, REPO_ROOT, requires_fixtures)
FIXTURES = FIXTURES_DIR
ABE_CFG = FIXTURES / 'configs/legacy/abe_nana_usamin_the_secret.json'
ABE_RUN = FIXTURES / 'runs/m08_abe'
sys.path.insert(0, str(SRC_DIR))

from character_pipeline.configuration.config import load_config
from character_pipeline.stages import validation as V
from character_pipeline.core.util import ForbiddenTokenMatcher, compile_forbidden_token_matcher, contains_forbidden_token


class ForbiddenTokenDifferentialTests(unittest.TestCase):
    def test_single_token_exhaustive_ascii_and_unicode_boundaries(self):
        tokens = [
            '100485', 'Kamiya', 'Shin', 'a', 'aB', 'A', 'A1', '_x', 'foo.bar',
            'é', '中', '²', '\u0661\u0662', 'ab_cd',
        ]
        boundary_chars = [
            '', 'a', 'Z', '0', '9', '_', '.', ' ', '-', '/',
            'é', 'É', '中', '²', '½', '\u0301',
        ]
        checks = 0
        for token in tokens:
            matcher = ForbiddenTokenMatcher([token])
            for left in boundary_chars:
                for right in boundary_chars:
                    text = left + token + right
                    expected = contains_forbidden_token(text, token)
                    self.assertEqual(matcher.matches_any(text), expected,
                                     f'matches_any mismatch token={token!r} text={text!r}')
                    self.assertEqual(matcher.matching_tokens(text),
                                     [token] if expected else [],
                                     f'matching_tokens mismatch token={token!r} text={text!r}')
                    checks += 1
        self.assertGreater(checks, 3000)

    def test_multi_token_exhaustive_short_strings_and_duplicates(self):
        tokens = ['a', 'aB', 'A', 'AB', '1', '12', 'a1', 'b', 'é', '²', '']
        matcher = compile_forbidden_token_matcher(tokens)
        alphabet = ['a', 'B', '1', '_', '.', 'é', '中', '²', ' ']
        checks = 0
        strings = ['']
        for length in range(1, 4):
            strings.extend(''.join(chars) for chars in itertools.product(alphabet, repeat=length))
        for text in strings:
            expected = [token for token in tokens if contains_forbidden_token(text, token)]
            self.assertEqual(matcher.matching_tokens(text), expected, repr(text))
            self.assertEqual(matcher.matches_any(text), bool(expected), repr(text))
            checks += 1
        self.assertGreater(checks, 700)
        # Duplicate tokens preserve input list multiplicity; empty token never matches.
        dup = compile_forbidden_token_matcher(['a', 'a', ''])
        self.assertEqual(dup.matching_tokens('a'), ['a', 'a'])
        self.assertEqual(dup.matching_tokens(''), [])
        self.assertFalse(compile_forbidden_token_matcher([]).matches_any('anything'))

    def test_overlapping_token_trie_checks_all_candidates_at_match_position(self):
        # Regex alternation picks the longer literal 'aB', but shorter 'a' is a
        # valid CamelCase boundary occurrence at the same start position.
        matcher = compile_forbidden_token_matcher(['a', 'aB'])
        self.assertEqual(matcher.matching_tokens('aBc'), ['a'])
        self.assertEqual(matcher.matching_tokens('-aBc'), ['a'])
        self.assertFalse(compile_forbidden_token_matcher(['a']).matches_any('Ba'))

    def test_compiled_matcher_cache_identity(self):
        m1 = compile_forbidden_token_matcher(['Kamiya', '100485'])
        m2 = compile_forbidden_token_matcher(['Kamiya', '100485'])
        self.assertIs(m1, m2)


class ValidationSnapshotTests(unittest.TestCase):
    @requires_fixtures
    def test_validate_project_reads_validator_text_once_via_snapshot(self):
        self.assertTrue((ABE_RUN / 'unity_project').is_dir())
        cfg = load_config(ABE_CFG)
        with tempfile.TemporaryDirectory(prefix='p23_val_') as td:
            td = Path(td)
            proj = td / 'unity_project'
            shutil.copytree(ABE_RUN / 'unity_project', proj)
            validator = proj / 'Assets/AbeNana/Editor/CharacterEditorValidator.cs'
            counts = Counter()
            original_read_text = Path.read_text

            def counting_read_text(path_obj, *args, **kwargs):
                counts[path_obj] += 1
                return original_read_text(path_obj, *args, **kwargs)

            with mock.patch.object(Path, 'read_text', autospec=True, side_effect=counting_read_text):
                result = V.validate_project(
                    cfg, td,
                    stage4_dir=ABE_RUN / 'stages/04_materials',
                    stage3_dir=ABE_RUN / 'stages/03_geometry',
                    stage5_dir=ABE_RUN / 'stages/05_animation')
            self.assertEqual(result['status'], 'PASSED',
                             [c for c in result['checks'] if c['status'] != 'PASSED'])
            self.assertEqual(counts[validator], 1)


if __name__ == '__main__':
    unittest.main()
