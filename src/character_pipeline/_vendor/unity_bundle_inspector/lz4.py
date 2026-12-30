"""Pure-Python, bounds-checked LZ4 raw block decoder.

This module intentionally has no external dependencies.  It only decodes a raw
LZ4 block (the format stored after the 16-byte wrapper header).  It never
allocates an output buffer based solely on an untrusted declared size: output
is built incrementally and is bounded by ``expected_size`` / ``max_output_size``.

The decoder raises :class:`LZ4DecodeError` for malformed, truncated, or
over-large streams.
"""

from __future__ import annotations

from typing import Optional

DEFAULT_MAX_OUTPUT_SIZE = 256 * 1024 * 1024  # 256 MiB safety ceiling


class LZ4DecodeError(ValueError):
    """Raised when an LZ4 block cannot be decoded safely."""


class LZ4SizeMismatchError(LZ4DecodeError):
    """Raised when decoded length disagrees with the declared expected size."""


def decompress_block(
    src: bytes | bytearray | memoryview,
    expected_size: Optional[int] = None,
    max_output_size: Optional[int] = None,
) -> bytes:
    """Decode one raw LZ4 block.

    Parameters
    ----------
    src:
        Raw compressed LZ4 block bytes.
    expected_size:
        If provided, the decoded length must equal this value exactly.
    max_output_size:
        Absolute output ceiling.  When ``expected_size`` is given the effective
        ceiling is ``min(expected_size, max_output_size)``; otherwise
        ``max_output_size`` (or :data:`DEFAULT_MAX_OUTPUT_SIZE`) is used.
        This prevents unbounded memory growth from hostile input.
    """
    if not isinstance(src, (bytes, bytearray, memoryview)):
        raise TypeError("src must be bytes-like")
    src = memoryview(src)
    n = len(src)

    if expected_size is not None:
        if not isinstance(expected_size, int) or isinstance(expected_size, bool) or expected_size < 0:
            raise LZ4DecodeError("expected_size must be a non-negative integer")
        limit = expected_size
        if max_output_size is not None:
            if max_output_size < 0:
                raise LZ4DecodeError("max_output_size must be non-negative")
            limit = min(limit, max_output_size)
    else:
        if max_output_size is None:
            limit = DEFAULT_MAX_OUTPUT_SIZE
        elif max_output_size < 0:
            raise LZ4DecodeError("max_output_size must be non-negative")
        else:
            limit = max_output_size

    out = bytearray()
    pos = 0

    while pos < n:
        token = src[pos]
        pos += 1

        # Literal length
        literal_length = token >> 4
        if literal_length == 15:
            while True:
                if pos >= n:
                    raise LZ4DecodeError("truncated literal length")
                b = src[pos]
                pos += 1
                literal_length += b
                if b != 255:
                    break

        # Literals
        if literal_length:
            if literal_length > n - pos:
                raise LZ4DecodeError(
                    f"truncated literals: need {literal_length}, have {n - pos}"
                )
            if len(out) + literal_length > limit:
                overflow = (
                    LZ4SizeMismatchError
                    if expected_size is not None
                    else LZ4DecodeError
                )
                raise overflow(
                    f"decoded output exceeds declared size/limit {limit} while copying literals"
                )
            out.extend(src[pos : pos + literal_length])
            pos += literal_length

        if pos == n:
            # Final sequence may end immediately after literals.
            break

        # Match offset (little-endian uint16)
        if pos + 2 > n:
            raise LZ4DecodeError("truncated match offset")
        offset = int(src[pos]) | (int(src[pos + 1]) << 8)
        pos += 2
        if offset == 0:
            raise LZ4DecodeError("invalid match offset 0")
        if offset > len(out):
            raise LZ4DecodeError(
                f"match offset {offset} exceeds decoded length {len(out)}"
            )

        # Match length
        match_length = token & 0x0F
        if match_length == 15:
            while True:
                if pos >= n:
                    raise LZ4DecodeError("truncated match length")
                b = src[pos]
                pos += 1
                match_length += b
                if b != 255:
                    break
        match_length += 4  # MINMATCH

        if len(out) + match_length > limit:
            overflow = (
                LZ4SizeMismatchError
                if expected_size is not None
                else LZ4DecodeError
            )
            raise overflow(
                f"decoded output exceeds declared size/limit {limit} while copying match"
            )

        start = len(out) - offset
        if offset >= match_length:
            out.extend(out[start : start + match_length])
        else:
            # Overlapping copy (e.g. offset=1 repeats the last byte).
            for i in range(match_length):
                out.append(out[start + i])

    if expected_size is not None and len(out) != expected_size:
        raise LZ4SizeMismatchError(
            f"decoded size {len(out)} does not match expected size {expected_size}"
        )
    return bytes(out)
