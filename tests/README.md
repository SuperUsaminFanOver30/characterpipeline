# Character pipeline tests

The suite is designed to run from a fresh clone on Linux, macOS, and Windows using only the standard
library:

```bash
cd tools/character_pipeline
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python -B -m unittest discover -s tests -v
# or portable runner (also prints a grouped skip-reason summary):
python -B scripts/run_tests.py
```

Windows PowerShell equivalents: `py -3 -B -m unittest discover -s tests -v` (with `PYTHONPATH=src`) or
`py -3 -B scripts/run_tests.py`.

- `_test_support.py` resolves pipeline/test/fixture paths relative to `tests/` (works when checked out at
  `<repo>/tools/character_pipeline` or as a standalone pipeline directory), uses the system temp directory,
  and provides `requires_fixtures` / `requires_repo_files` skip decorators.
- `tests/fixtures/` game-derived data is local-only; only `tests/fixtures/README.md` is committed. Tests that
  need it skip with an explicit reason when it is absent. Do not write into the fixture tree from tests.
- The suite must leave `git status` clean (tests isolate workspaces in system temp, never repo-local `workspace/`). Windows CI should run both the fixture-free suite and a fixture-backed run where fixture data is available.
- Platform-specific behavior is covered by `test_locking.py`, `test_p1_windows_compat.py`,
  `test_p2_1_hygiene.py`, and `test_p2_portability.py` (project locks, defaults/BOM/JSON parsing,
  `doctor`, ANSI stripping, timeout tree kill, atomic-write retry, and workspace validator smoke tests).
