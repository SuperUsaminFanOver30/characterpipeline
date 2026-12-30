# Local test fixtures

`tests/fixtures/` is intentionally not committed: it contains trimmed/derived game assets, downloaded sample
bundles, prebuilt work caches, and shared-project artifacts used by integration/regression suites. A fresh clone
has only this README, so fixture-dependent tests are annotated with `requires_fixtures` and skip cleanly; the
hermetic unit tests still run.

To populate fixtures for the full suite, copy or restore the fixture tree expected by the tests:

- `configs/legacy/*.json`, `configs/riina_hq_only.json`, `configs/black_forest.json`
- `models/<Character>/<Costume>/*.unity3d`
- `source_roots/shared_shaders/*.unity3d`
- `work/<costume>/stages/...` prebuilt stage caches
- `runs/m08_abe`, `runs/m10_aiko`, `runs/m12_riina`, `runs/m81_*` generated project fixtures
- `shared_project/` and `m15/` shared/export fixture projects

Local machine instructions used during development: keep the fixture tree ignored by git and never write into
`tests/fixtures/` from a test (copy it to a temporary directory first). Run the portable/hermetic suite with:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python -B -m unittest discover -s tests -v
```

Use `python -B -m unittest discover -s tests -v` (or `py -3 -B -m unittest discover -s tests -v` on Windows)
to see the per-test skip reasons; fixture-dependent tests report `fixture data missing` when the tree is absent.
