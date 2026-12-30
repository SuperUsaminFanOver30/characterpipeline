#!/usr/bin/env python3
"""Run combined FBX import and canonical combine sequentially in one Blender process.

Preserves the standalone blender_combined_import.py and combine_character.py interfaces
while avoiding a second Blender startup and .blend reload for each variant.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import blender_combined_import as importer
import combine_character as combiner


def main():
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument('--fbx1', required=True)
    ap.add_argument('--fbx2', required=True)
    ap.add_argument('--import-blend', required=True)
    ap.add_argument('--import-json', required=True)
    ap.add_argument('--label', required=True)
    ap.add_argument('--prefix', required=True)
    ap.add_argument('--body-name', required=True)
    ap.add_argument('--head-name', required=True)
    ap.add_argument('--attachment-bone', default='Neck')
    ap.add_argument('--out-blend', required=True)
    ap.add_argument('--out-fbx', required=True)
    ap.add_argument('--report', required=True)
    args = ap.parse_args(argv)
    importer.run_import(args.fbx1, args.fbx2, args.import_blend, args.import_json, args.label)
    combiner.run_combine(
        args.prefix, args.body_name, args.head_name, args.attachment_bone,
        out_blend=args.out_blend, out_fbx=args.out_fbx, report=args.report,
        source_blend=str(Path(args.import_blend).resolve()),
    )


if __name__ == '__main__':
    main()
