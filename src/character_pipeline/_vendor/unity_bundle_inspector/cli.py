"""Command-line interface for unity_bundle_inspector."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

from . import __version__, TOOL_NAME
from . import core


def _same_resolved_path(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return a.absolute() == b.absolute()


def _reject_report_path_matching_source(report_path: str, pairs: list[tuple[Path, str]]) -> int:
    """Refuse a --json report path that resolves to any input source file.

    --overwrite applies only to reports/payload outputs, never to source files.
    This check runs before inspection/extraction so a rejected report path has
    no side effects and cannot corrupt an input bundle.
    """
    candidate = Path(report_path)
    for source_path, _ in pairs:
        if _same_resolved_path(candidate, Path(source_path)):
            print(
                f"ERROR: report path resolves to an input source file: {report_path} "
                "(refusing to overwrite source)",
                file=sys.stderr,
            )
            return 2
    return 0


def _write_report(path: Path, report: dict[str, Any], overwrite: bool) -> int:
    try:
        if path.exists() and not overwrite:
            print(
                f"ERROR: report path exists: {path} (pass --overwrite to replace)",
                file=sys.stderr,
            )
            return 2
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        if overwrite:
            path.write_text(text, encoding="utf-8")
        else:
            with path.open("x", encoding="utf-8") as fh:
                fh.write(text)
    except OSError as exc:
        print(f"ERROR: could not write report {path}: {exc}", file=sys.stderr)
        return 2
    return 0


def _print_summary(report: dict[str, Any]) -> None:
    for r in report["results"]:
        extra = r.get("output_path") or ""
        status = r.get("processing_status", "")
        det = r.get("detected_format", "")
        err = r.get("error") or r.get("extraction_error")
        err_suffix = f" error={err['code']}" if err else ""
        print(f"{status}\t{det}\t{r.get('relative_path')}{err_suffix}" + (f"\t-> {extra}" if extra else ""))
    s = report["summary"]
    print(
        f"SUMMARY total={s['total']} passed={s['passed']} failed={s['failed']} "
        f"status_counts={json.dumps(s['status_counts'], sort_keys=True)}"
    )


def _run_inspect(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    try:
        pairs = core.collect_input_files(input_path, args.recursive)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.json:
        rc = _reject_report_path_matching_source(args.json, pairs)
        if rc:
            return rc
    results = [
        core.inspect_file(path, relative_path=rel)
        for path, rel in pairs
    ]
    report = core.build_report("inspect", args.input, args.recursive, results)
    _print_summary(report)
    if args.json:
        rc = _write_report(Path(args.json), report, args.overwrite)
        if rc:
            return rc
    return 0 if report["summary"]["all_passed"] else 1


def _run_extract(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    output_dir = Path(args.output)
    try:
        pairs = core.collect_input_files(input_path, args.recursive)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if output_dir.exists() and not output_dir.is_dir():
        print(f"ERROR: output path is not a directory: {output_dir}", file=sys.stderr)
        return 2
    if args.json:
        rc = _reject_report_path_matching_source(args.json, pairs)
        if rc:
            return rc
    results = [
        core.extract_file(
            path,
            output_dir,
            relative_path=rel,
            overwrite=args.overwrite,
        )
        for path, rel in pairs
    ]
    report = core.build_report("extract", args.input, args.recursive, results)
    _print_summary(report)
    if args.json:
        rc = _write_report(Path(args.json), report, args.overwrite)
        if rc:
            return rc
    return 0 if report["summary"]["all_passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=TOOL_NAME,
        description=(
            "Inspect and extract plain UnityFS bundles and 16-byte little-endian "
            "LZ4-wrapped UnityFS bundles without external dependencies."
        ),
    )
    parser.add_argument("--version", action="version", version=f"{TOOL_NAME} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="inspect a file or directory without writing payloads")
    p_inspect.add_argument("input", help="input bundle file or directory")
    p_inspect.add_argument(
        "--recursive",
        action="store_true",
        help="recursively process files below a directory input",
    )
    p_inspect.add_argument("--json", metavar="REPORT.json", help="write deterministic JSON report")
    p_inspect.add_argument(
        "--overwrite",
        action="store_true",
        help="opt in to overwriting an existing --json report (never affects sources)",
    )
    p_inspect.set_defaults(func=_run_inspect)

    p_extract = sub.add_parser("extract", help="inspect and extract valid bundles")
    p_extract.add_argument("input", help="input bundle file or directory")
    p_extract.add_argument(
        "--output",
        required=True,
        help="output directory (relative input layout is preserved)",
    )
    p_extract.add_argument(
        "--recursive",
        action="store_true",
        help="recursively process files below a directory input",
    )
    p_extract.add_argument(
        "--overwrite",
        action="store_true",
        help="opt in to overwriting existing extracted files/report (default: refuse collisions)",
    )
    p_extract.add_argument("--json", metavar="REPORT.json", help="write deterministic JSON report")
    p_extract.set_defaults(func=_run_extract)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
