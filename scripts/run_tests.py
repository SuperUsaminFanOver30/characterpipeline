#!/usr/bin/env python3
"""Run the character_pipeline unittest suite with a printed skip summary.

Works on Linux and Windows from any checkout layout; fixture-dependent tests skip
cleanly when local tests/fixtures data is absent (see tests/fixtures/README.md).
"""
from __future__ import annotations

import argparse
import sys
import unittest
from collections import Counter
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parents[1]
TESTS_DIR = PIPELINE_DIR / 'tests'
for path in (str(TESTS_DIR), str(PIPELINE_DIR / 'src')):
    if path not in sys.path:
        sys.path.insert(0, path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Run the character_pipeline test suite')
    parser.add_argument('--quiet-skips', action='store_true',
                        help='print only the total skipped count, not grouped skip reasons')
    args = parser.parse_args(argv)
    suite = unittest.defaultTestLoader.discover(
        str(TESTS_DIR), pattern='test_*.py', top_level_dir=str(TESTS_DIR))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.skipped:
        counts = Counter(reason for _test, reason in result.skipped)
        if args.quiet_skips:
            print(f'\nSKIPPED: {len(result.skipped)} test(s)')
        else:
            print(f'\nSKIPPED ({len(result.skipped)}):')
            for reason, count in sorted(counts.items()):
                print(f'  {count}x {reason}')
        if any('fixture data missing' in reason for reason in counts):
            print('Note: fixture-dependent tests skipped because tests/fixtures/ data is absent; '
                  'see tests/fixtures/README.md for how to restore local fixtures for full coverage.')
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
