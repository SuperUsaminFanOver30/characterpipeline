#!/usr/bin/env python3
"""Run the character_pipeline unittest suite with a printed skip summary.

Works on Linux and Windows from any checkout layout; fixture-dependent tests skip
cleanly when local tests/fixtures data is absent (see tests/fixtures/README.md).
"""
from __future__ import annotations

import sys
import unittest
from collections import Counter
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parents[1]
TESTS_DIR = PIPELINE_DIR / 'tests'
for path in (str(TESTS_DIR), str(PIPELINE_DIR / 'src')):
    if path not in sys.path:
        sys.path.insert(0, path)


def main() -> int:
    suite = unittest.defaultTestLoader.discover(
        str(TESTS_DIR), pattern='test_*.py', top_level_dir=str(TESTS_DIR))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.skipped:
        print(f'\nSKIPPED ({len(result.skipped)}):')
        counts = Counter(reason for _test, reason in result.skipped)
        for reason, count in sorted(counts.items()):
            print(f'  {count}x {reason}')
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
