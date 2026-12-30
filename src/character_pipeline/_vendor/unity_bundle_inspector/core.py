"""Core detection, validation, inspection and extraction logic."""

from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path
from typing import Any, Optional

from . import __version__, TOOL_NAME, lz4

# ---------------------------------------------------------------------------
# Format constants
# ---------------------------------------------------------------------------
WRAPPER_MAGIC = 100
WRAPPER_VERSION = 1
WRAPPER_HEADER_SIZE = 16
WRAPPER_MAGIC_BYTES = struct.pack("<I", WRAPPER_MAGIC)

UNITYFS_SIGNATURE = b"UnityFS\x00"  # "UnityFS" + null terminator (8 bytes)
SUPPORTED_UNITYFS_VERSIONS = (6, 7, 8, 9)

# Status vocabulary requested for detected_format / failure classification.
STATUS_WRAPPED = "WRAPPED_UNITYFS"
STATUS_PLAIN = "PLAIN_UNITYFS"
STATUS_UNKNOWN = "UNKNOWN_FORMAT"
STATUS_INVALID_WRAPPER = "INVALID_WRAPPER"
STATUS_DECOMPRESSION_FAILED = "DECOMPRESSION_FAILED"
STATUS_INVALID_UNITYFS = "INVALID_UNITYFS"

VALID_FORMATS = (STATUS_WRAPPED, STATUS_PLAIN)
ALL_FORMATS = (
    STATUS_WRAPPED,
    STATUS_PLAIN,
    STATUS_UNKNOWN,
    STATUS_INVALID_WRAPPER,
    STATUS_DECOMPRESSION_FAILED,
    STATUS_INVALID_UNITYFS,
)
PROCESSING_PASSED = "PASSED"
PROCESSING_FAILED = "FAILED"

# Safety bounds used before any decompression allocation.
DEFAULT_MAX_UNCOMPRESSED_SIZE = 256 * 1024 * 1024  # 256 MiB
DEFAULT_MAX_INPUT_SIZE = 512 * 1024 * 1024  # 512 MiB
UNITYFS_HEADER_SCAN_LIMIT = 512


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _error(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def parse_unityfs_header(payload_prefix: bytes, payload_size: int) -> tuple[bool, bool, dict[str, Any], Optional[dict[str, str]]]:
    """Perform a *minimal* UnityFS signature + header sanity check.

    This is deliberately not a full UnityFS serialized-file parse.  It verifies
    the signature, big-endian format version, bounded null-terminated version
    strings, fixed header fields, header length, and declared total bundle size.
    Full asset parsing is delegated to AssetStudioModCLI.

    Returns ``(identified, validated, details, error)``.
    """
    details: dict[str, Any] = {
        "signature_checked": True,
        "expected_signature": "UnityFS\\0",
        "signature_valid": False,
        "header_parsed": False,
        "validation_scope": "signature_and_minimal_header_only",
        "full_bundle_parse_performed": False,
    }
    prefix = payload_prefix or b""
    details["observed_signature_hex"] = prefix[:8].hex()
    identified = len(prefix) >= len(UNITYFS_SIGNATURE) and prefix[: len(UNITYFS_SIGNATURE)] == UNITYFS_SIGNATURE
    details["signature_valid"] = identified
    if not identified:
        return (
            False,
            False,
            details,
            _error(
                "unityfs_signature_missing",
                "payload does not start with the UnityFS\\0 signature",
            ),
        )

    # Minimum header: 8 sig + 4 version + 2 empty strings + 8 size + 12 block sizes/flags
    minimum_header = 8 + 4 + 1 + 1 + 8 + 4 + 4 + 4
    if payload_size < minimum_header or len(prefix) < minimum_header:
        return (
            True,
            False,
            details,
            _error(
                "unityfs_header_truncated",
                f"UnityFS payload too short for header: size={payload_size}",
            ),
        )

    scan = prefix[:UNITYFS_HEADER_SCAN_LIMIT]
    try:
        format_version = int.from_bytes(scan[8:12], "big")
        details["format_version"] = format_version
        if format_version not in SUPPORTED_UNITYFS_VERSIONS:
            raise ValueError(
                f"unsupported UnityFS format version {format_version}; expected one of {SUPPORTED_UNITYFS_VERSIONS}"
            )
        pos = 12

        def _read_cstr(field: str) -> str:
            nonlocal pos
            end = scan.find(b"\x00", pos)
            if end == -1:
                raise ValueError(f"unterminated {field} string in UnityFS header")
            raw = scan[pos:end]
            pos = end + 1
            return raw.decode("utf-8", "replace")

        unity_version = _read_cstr("unity_version")
        unity_revision = _read_cstr("unity_revision")
        details["unity_version"] = unity_version
        details["unity_revision"] = unity_revision

        if pos + 8 + 12 > len(scan):
            raise ValueError("UnityFS header truncated before fixed fields")
        declared_bundle_size = int.from_bytes(scan[pos : pos + 8], "big", signed=True)
        pos += 8
        compressed_blocks_info_size = int.from_bytes(scan[pos : pos + 4], "big")
        pos += 4
        uncompressed_blocks_info_size = int.from_bytes(scan[pos : pos + 4], "big")
        pos += 4
        flags = int.from_bytes(scan[pos : pos + 4], "big")
        pos += 4
        details.update(
            {
                "header_end_offset": pos,
                "declared_bundle_size": declared_bundle_size,
                "compressed_blocks_info_size": compressed_blocks_info_size,
                "uncompressed_blocks_info_size": uncompressed_blocks_info_size,
                "flags": flags,
                "flags_hex": f"0x{flags:x}",
                "bundle_size_matches_payload": declared_bundle_size == payload_size,
            }
        )
        if declared_bundle_size < 0:
            raise ValueError(f"negative declared bundle size {declared_bundle_size}")
        if compressed_blocks_info_size > payload_size or uncompressed_blocks_info_size > payload_size:
            raise ValueError("blocks-info size exceeds payload size")
        if pos > payload_size:
            raise ValueError("UnityFS header extends beyond payload")
        if declared_bundle_size != payload_size:
            raise ValueError(
                f"declared bundle size {declared_bundle_size} != actual payload size {payload_size}"
            )
    except ValueError as exc:
        details["header_error"] = str(exc)
        return True, False, details, _error("unityfs_header_invalid", str(exc))

    details["header_parsed"] = True
    return True, True, details, None


def _base_record(
    input_path: Path,
    relative_path: str,
    original_file_size: int,
    original_sha256: Optional[str],
) -> dict[str, Any]:
    return {
        "input_path": str(input_path),
        "relative_path": relative_path,
        "detected_format": STATUS_UNKNOWN,
        "valid": False,
        "processing_status": PROCESSING_FAILED,
        "inspection_status": PROCESSING_FAILED,
        "decompression_required": False,
        "decompression_attempted": False,
        "decompression_performed": False,
        "original_file_size": original_file_size,
        "original_sha256": original_sha256,
        "declared_uncompressed_size": None,
        "actual_payload_size": None,
        "payload_sha256": None,
        "wrapper_header": None,
        "unityfs_identified": False,
        "unityfs_validated": False,
        "unityfs_details": {
            "signature_checked": False,
            "signature_valid": False,
            "header_parsed": False,
            "validation_scope": "not_evaluated",
            "full_bundle_parse_performed": False,
        },
        "validation_scope": "container_format_and_unityfs_minimal_header_only",
        "full_bundle_parse_performed": False,
        "error": None,
    }


def _analyze_file(
    path: Path,
    relative_path: Optional[str] = None,
    want_payload: bool = False,
    max_uncompressed_size: int = DEFAULT_MAX_UNCOMPRESSED_SIZE,
    max_input_size: int = DEFAULT_MAX_INPUT_SIZE,
) -> tuple[dict[str, Any], Optional[bytes]]:
    """Inspect one file. Returns ``(record, payload_bytes_or_none)``.

    ``payload_bytes`` is returned for valid files when ``want_payload`` is True
    (decompressed bytes for wrapped files; raw source bytes for plain files).
    """
    path = Path(path)
    rel = relative_path if relative_path is not None else path.name
    try:
        st = path.stat()
        size = st.st_size
    except OSError as exc:
        rec = _base_record(path, rel, 0, None)
        rec["error"] = _error("file_stat_failed", f"{type(exc).__name__}: {exc}")
        return rec, None

    if size > max_input_size:
        rec = _base_record(path, rel, size, None)
        rec["error"] = _error(
            "input_size_limit_exceeded",
            f"input size {size} exceeds limit {max_input_size}",
        )
        rec["detected_format"] = STATUS_UNKNOWN
        return rec, None

    try:
        original_sha = sha256_file(path)
    except OSError as exc:
        rec = _base_record(path, rel, size, None)
        rec["error"] = _error("file_read_failed", f"{type(exc).__name__}: {exc}")
        return rec, None

    rec = _base_record(path, rel, size, original_sha)

    try:
        with path.open("rb") as fh:
            head = fh.read(WRAPPER_HEADER_SIZE)
    except OSError as exc:
        rec["error"] = _error("file_read_failed", f"{type(exc).__name__}: {exc}")
        return rec, None

    # ------------------------------------------------------------------
    # 1. Plain UnityFS candidate (checked before any wrapper/LZ4 logic)
    # ------------------------------------------------------------------
    if head.startswith(b"UnityFS") or (head and len(head) < 8 and b"UnityFS".startswith(head)):
        # Plain UnityFS: never touch the LZ4 decoder.
        rec["decompression_required"] = False
        rec["decompression_attempted"] = False
        rec["decompression_performed"] = False
        rec["declared_uncompressed_size"] = None
        try:
            with path.open("rb") as fh:
                prefix = fh.read(UNITYFS_HEADER_SCAN_LIMIT)
        except OSError as exc:
            rec["error"] = _error("file_read_failed", f"{type(exc).__name__}: {exc}")
            return rec, None
        identified, validated, details, err = parse_unityfs_header(prefix, size)
        rec["unityfs_identified"] = identified
        rec["unityfs_validated"] = validated
        rec["unityfs_details"] = details
        rec["actual_payload_size"] = size if validated else None
        if validated:
            rec["detected_format"] = STATUS_PLAIN
            rec["valid"] = True
            rec["processing_status"] = PROCESSING_PASSED
            rec["inspection_status"] = PROCESSING_PASSED
            rec["payload_sha256"] = original_sha
            payload = path.read_bytes() if want_payload else None
            return rec, payload
        rec["detected_format"] = STATUS_INVALID_UNITYFS
        rec["error"] = err
        return rec, None

    # ------------------------------------------------------------------
    # 2. Wrapper candidate: require magic=100 little-endian as first uint32
    # ------------------------------------------------------------------
    if head[:4] == WRAPPER_MAGIC_BYTES:
        rec["decompression_required"] = True
        rec["decompression_attempted"] = False
        rec["decompression_performed"] = False

        if size < WRAPPER_HEADER_SIZE:
            rec["detected_format"] = STATUS_INVALID_WRAPPER
            rec["error"] = _error(
                "truncated_wrapper_header",
                f"file size {size} is smaller than the 16-byte wrapper header",
            )
            return rec, None

        try:
            magic, declared_uncompressed, compressed_size, version = struct.unpack("<4I", head)
        except struct.error as exc:  # defensive; size check above should prevent
            rec["detected_format"] = STATUS_INVALID_WRAPPER
            rec["error"] = _error("wrapper_header_parse_failed", str(exc))
            return rec, None

        header = {
            "header_size_bytes": WRAPPER_HEADER_SIZE,
            "endianness": "little",
            "magic": magic,
            "magic_hex": " ".join(f"{b:02x}" for b in head[:4]),
            "uncompressed_size": declared_uncompressed,
            "compressed_size": compressed_size,
            "version": version,
            "compression": "raw_lz4_block",
            "payload_offset_bytes": WRAPPER_HEADER_SIZE,
            "payload_size_matches_file": (WRAPPER_HEADER_SIZE + compressed_size) == size,
            "declared_file_size": WRAPPER_HEADER_SIZE + compressed_size,
            "actual_file_size": size,
        }
        rec["wrapper_header"] = header
        rec["declared_uncompressed_size"] = declared_uncompressed

        # Header sanity checks happen BEFORE reading/decompressing payload.
        header_error: Optional[dict[str, str]] = None
        if magic != WRAPPER_MAGIC:
            header_error = _error("invalid_wrapper_magic", f"unexpected magic {magic}")
        elif version != WRAPPER_VERSION:
            header_error = _error(
                "unsupported_wrapper_version",
                f"unsupported wrapper version {version}; expected {WRAPPER_VERSION}",
            )
        elif compressed_size == 0:
            header_error = _error(
                "invalid_compressed_size", "compressed_size must be greater than zero"
            )
        elif WRAPPER_HEADER_SIZE + compressed_size != size:
            header_error = _error(
                "compressed_size_mismatch",
                (
                    f"16 + compressed_size ({16 + compressed_size}) != actual file size ({size}); "
                    "truncated file or trailing bytes"
                ),
            )
        elif declared_uncompressed == 0:
            header_error = _error(
                "invalid_uncompressed_size", "uncompressed_size must be greater than zero"
            )
        elif declared_uncompressed > max_uncompressed_size:
            header_error = _error(
                "uncompressed_size_limit_exceeded",
                (
                    f"declared uncompressed size {declared_uncompressed} exceeds "
                    f"safety limit {max_uncompressed_size}; refusing to allocate/decompress"
                ),
            )

        if header_error is not None:
            rec["detected_format"] = STATUS_INVALID_WRAPPER
            rec["error"] = header_error
            return rec, None

        try:
            with path.open("rb") as fh:
                fh.seek(WRAPPER_HEADER_SIZE)
                compressed = fh.read(compressed_size)
        except OSError as exc:
            rec["error"] = _error("file_read_failed", f"{type(exc).__name__}: {exc}")
            return rec, None
        if len(compressed) != compressed_size:
            rec["detected_format"] = STATUS_INVALID_WRAPPER
            rec["error"] = _error(
                "compressed_payload_truncated",
                f"read {len(compressed)} compressed bytes, expected {compressed_size}",
            )
            return rec, None

        rec["decompression_attempted"] = True
        try:
            # Output is bounded by declared_uncompressed and verified exactly.
            decoded = lz4.decompress_block(
                compressed,
                expected_size=declared_uncompressed,
                max_output_size=declared_uncompressed,
            )
        except lz4.LZ4SizeMismatchError as exc:
            rec["detected_format"] = STATUS_INVALID_WRAPPER
            rec["error"] = _error("uncompressed_size_mismatch", str(exc))
            return rec, None
        except lz4.LZ4DecodeError as exc:
            rec["detected_format"] = STATUS_DECOMPRESSION_FAILED
            rec["error"] = _error("lz4_decode_failed", str(exc))
            return rec, None

        if len(decoded) != declared_uncompressed:
            # Defensive: decoder enforces expected_size, but keep explicit check.
            rec["detected_format"] = STATUS_INVALID_WRAPPER
            rec["error"] = _error(
                "uncompressed_size_mismatch",
                f"decoded {len(decoded)} bytes but header declares {declared_uncompressed}",
            )
            return rec, None

        rec["decompression_performed"] = True
        rec["actual_payload_size"] = len(decoded)
        rec["payload_sha256"] = sha256_bytes(decoded)

        identified, validated, details, err = parse_unityfs_header(
            decoded[:UNITYFS_HEADER_SCAN_LIMIT], len(decoded)
        )
        rec["unityfs_identified"] = identified
        rec["unityfs_validated"] = validated
        rec["unityfs_details"] = details

        if not validated:
            rec["detected_format"] = STATUS_INVALID_UNITYFS
            rec["error"] = err
            return rec, None

        rec["detected_format"] = STATUS_WRAPPED
        rec["valid"] = True
        rec["processing_status"] = PROCESSING_PASSED
        rec["inspection_status"] = PROCESSING_PASSED
        return rec, (decoded if want_payload else None)

    # ------------------------------------------------------------------
    # 3. Unknown format
    # ------------------------------------------------------------------
    rec["detected_format"] = STATUS_UNKNOWN
    rec["error"] = _error(
        "unrecognized_format",
        "input is neither a plain UnityFS bundle nor a magic=100 LZ4 wrapper",
    )
    return rec, None


def inspect_file(
    path: Path | str,
    relative_path: Optional[str] = None,
    max_uncompressed_size: int = DEFAULT_MAX_UNCOMPRESSED_SIZE,
    max_input_size: int = DEFAULT_MAX_INPUT_SIZE,
) -> dict[str, Any]:
    rec, _ = _analyze_file(
        Path(path),
        relative_path=relative_path,
        want_payload=False,
        max_uncompressed_size=max_uncompressed_size,
        max_input_size=max_input_size,
    )
    return rec


def extract_file(
    path: Path | str,
    output_dir: Path | str,
    relative_path: Optional[str] = None,
    overwrite: bool = False,
    max_uncompressed_size: int = DEFAULT_MAX_UNCOMPRESSED_SIZE,
    max_input_size: int = DEFAULT_MAX_INPUT_SIZE,
) -> dict[str, Any]:
    """Inspect and extract one file into ``output_dir/<relative_path>``.

    Output collisions fail by default; pass ``overwrite=True`` to opt in.
    Invalid/unknown inputs never create an output file.  The source file is
    never written to (even with ``overwrite=True``).
    """
    src_path = Path(path)
    out_root = Path(output_dir)
    rel = relative_path if relative_path is not None else src_path.name

    rec, payload = _analyze_file(
        src_path,
        relative_path=rel,
        want_payload=True,
        max_uncompressed_size=max_uncompressed_size,
        max_input_size=max_input_size,
    )
    rec["extraction_status"] = "NOT_ATTEMPTED"
    rec["output_path"] = None
    rec["output_file_size"] = None
    rec["output_sha256"] = None
    rec["extraction_error"] = None

    if not rec["valid"]:
        rec["extraction_status"] = "FAILED"
        rec["extraction_error"] = _error(
            "source_not_valid",
            f"input format is {rec['detected_format']}; nothing written",
        )
        rec["processing_status"] = PROCESSING_FAILED
        return rec

    dest_path = out_root / rel
    try:
        src_resolved = src_path.resolve()
        dest_resolved = dest_path.resolve()
    except OSError:
        src_resolved = src_path.absolute()
        dest_resolved = dest_path.absolute()

    if src_resolved == dest_resolved:
        rec["extraction_status"] = "FAILED"
        rec["extraction_error"] = _error(
            "overwrite_source_forbidden",
            "refusing to write extraction output over the source file",
        )
        rec["processing_status"] = PROCESSING_FAILED
        return rec

    try:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        rec["extraction_status"] = "FAILED"
        rec["extraction_error"] = _error("output_dir_failed", f"{type(exc).__name__}: {exc}")
        rec["processing_status"] = PROCESSING_FAILED
        return rec

    if dest_path.exists() and not overwrite:
        rec["extraction_status"] = "FAILED"
        rec["extraction_error"] = _error(
            "output_exists",
            f"output path already exists: {dest_path} (use --overwrite to replace)",
        )
        rec["processing_status"] = PROCESSING_FAILED
        return rec

    try:
        if payload is not None:
            data = payload
            if overwrite:
                tmp = dest_path.with_name(dest_path.name + f".tmp-{os.getpid()}")
                with tmp.open("wb") as fh:
                    fh.write(data)
                os.replace(tmp, dest_path)
            else:
                with dest_path.open("xb") as fh:
                    fh.write(data)
            out_size = len(data)
            out_sha = sha256_bytes(data)
        else:
            # Plain UnityFS: byte-for-byte copy of the original file.
            if overwrite:
                tmp = dest_path.with_name(dest_path.name + f".tmp-{os.getpid()}")
                with src_path.open("rb") as src_fh, tmp.open("wb") as dst_fh:
                    while True:
                        chunk = src_fh.read(1024 * 1024)
                        if not chunk:
                            break
                        dst_fh.write(chunk)
                os.replace(tmp, dest_path)
            else:
                with src_path.open("rb") as src_fh, dest_path.open("xb") as dst_fh:
                    while True:
                        chunk = src_fh.read(1024 * 1024)
                        if not chunk:
                            break
                        dst_fh.write(chunk)
            out_size = rec["original_file_size"]
            out_sha = rec["payload_sha256"]
    except FileExistsError:
        rec["extraction_status"] = "FAILED"
        rec["extraction_error"] = _error(
            "output_exists",
            f"output path already exists: {dest_path} (use --overwrite to replace)",
        )
        rec["processing_status"] = PROCESSING_FAILED
        return rec
    except OSError as exc:
        rec["extraction_status"] = "FAILED"
        rec["extraction_error"] = _error("write_failed", f"{type(exc).__name__}: {exc}")
        rec["processing_status"] = PROCESSING_FAILED
        return rec

    rec["extraction_status"] = "PASSED"
    rec["output_path"] = str(dest_path)
    rec["output_file_size"] = out_size
    rec["output_sha256"] = out_sha
    rec["processing_status"] = PROCESSING_PASSED
    return rec


def collect_input_files(input_path: Path, recursive: bool) -> list[tuple[Path, str]]:
    """Return deterministic ``(path, relative_path)`` pairs for an input.

    For a single file the relative path is its basename.  For a directory,
    relative paths are posix paths relative to that directory; nested files
    are only included when ``recursive`` is True.
    """
    p = Path(input_path)
    if p.is_file():
        return [(p, p.name)]
    if p.is_dir():
        if recursive:
            files = [q for q in p.rglob("*") if q.is_file()]
        else:
            files = [q for q in p.iterdir() if q.is_file()]
        pairs = [(q, q.relative_to(p).as_posix()) for q in files]
        pairs.sort(key=lambda item: item[1])
        return pairs
    raise FileNotFoundError(f"input path does not exist: {input_path}")


def build_report(
    command: str,
    input_str: str,
    recursive: bool,
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    status_counts: dict[str, int] = {}
    for r in results:
        key = r["detected_format"]
        status_counts[key] = status_counts.get(key, 0) + 1
    passed = sum(1 for r in results if r.get("processing_status") == PROCESSING_PASSED)
    failed = len(results) - passed
    return {
        "schema_version": 1,
        "tool": {"name": TOOL_NAME, "version": __version__},
        "command": command,
        "input": input_str,
        "recursive": bool(recursive),
        "summary": {
            "total": len(results),
            "passed": passed,
            "failed": failed,
            "all_passed": failed == 0,
            "status_counts": dict(sorted(status_counts.items())),
        },
        "results": results,
    }
