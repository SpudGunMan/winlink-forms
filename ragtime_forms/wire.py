"""Compression framing for form records sent over Ragtime."""

import zlib
import json


MAGIC = b"RWFZ\x01"
MAX_DECOMPRESSED_BYTES = 1024 * 1024
COMPACT_MAGIC = b"RWFC\x01"
CONTROL_MAGIC = b"RWFP\x01"
COMPACT_REQUEST_BYTES = 32


def encode(data):
    """Return (payload, compressed), using compression only when it saves room."""
    raw = bytes(data)
    compressed = MAGIC + zlib.compress(raw, level=9)
    if len(compressed) < len(raw):
        return compressed, True
    return raw, False


def decode(data, limit=MAX_DECOMPRESSED_BYTES):
    """Decode a compressed record, passing legacy raw records through."""
    raw = bytes(data)
    if not raw.startswith(MAGIC):
        return raw, False

    stream = zlib.decompressobj()
    body = stream.decompress(raw[len(MAGIC):], limit + 1)
    if (len(body) > limit or stream.unconsumed_tail or stream.unused_data
            or not stream.eof):
        raise ValueError("compressed form exceeds the decompression limit")
    return body, True


def encode_compact(template_hash, schema_hash, variant, values, metadata=None,
                   request_id=""):
    """Encode an exact-schema value array for a matched local template."""
    body = [
        1,
        template_hash,
        schema_hash,
        int(variant),
        list(values),
        dict(metadata or {}),
        str(request_id),
    ]
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    request = str(request_id).encode("ascii")
    if len(request) != COMPACT_REQUEST_BYTES or not all(
            chr(byte) in "0123456789abcdef" for byte in request):
        raise ValueError("compact request id must be a 32-character hex value")
    return COMPACT_MAGIC + request + zlib.compress(raw, level=9)


def compact_request_id(data):
    """Recover a compact request ID even when its compressed body is bad."""
    raw = bytes(data)
    start = len(COMPACT_MAGIC)
    end = start + COMPACT_REQUEST_BYTES
    if not raw.startswith(COMPACT_MAGIC) or len(raw) < end:
        return ""
    request = raw[start:end].decode("ascii", errors="ignore")
    if len(request) == COMPACT_REQUEST_BYTES and all(
            character in "0123456789abcdef" for character in request):
        return request
    return ""


def decode_compact(data, limit=MAX_DECOMPRESSED_BYTES):
    """Decode a compact record, or return None when `data` is not one."""
    raw = bytes(data)
    if not raw.startswith(COMPACT_MAGIC):
        return None
    request_id = compact_request_id(raw)
    if not request_id:
        raise ValueError("invalid compact request id")
    stream = zlib.decompressobj()
    body = stream.decompress(
        raw[len(COMPACT_MAGIC) + COMPACT_REQUEST_BYTES:], limit + 1)
    if (len(body) > limit or stream.unconsumed_tail or stream.unused_data
            or not stream.eof):
        raise ValueError("compact form exceeds the decompression limit")
    record = json.loads(body.decode("utf-8"))
    if not isinstance(record, list) or len(record) != 7 or record[0] != 1:
        raise ValueError("invalid compact form record")
    if (not isinstance(record[1], str)
            or not isinstance(record[2], str)
            or not isinstance(record[3], int)
            or isinstance(record[3], bool)
            or not isinstance(record[4], list)
            or not isinstance(record[5], dict)
            or not isinstance(record[6], str)):
        raise ValueError("invalid compact form field types")
    if any(isinstance(value, (dict, list)) for value in record[4]):
        raise ValueError("compact values must be scalar")
    decoded = {
        "template_hash": str(record[1]),
        "schema_hash": str(record[2]),
        "variant": int(record[3]),
        "values": record[4],
        "metadata": record[5],
        "request_id": str(record[6]),
    }
    if decoded["request_id"] != request_id:
        raise ValueError("compact request id mismatch")
    return decoded


def encode_control(kind, **values):
    record = {"kind": str(kind)}
    record.update(values)
    return CONTROL_MAGIC + json.dumps(
        record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def decode_control(data):
    raw = bytes(data)
    if not raw.startswith(CONTROL_MAGIC):
        return None
    record = json.loads(raw[len(CONTROL_MAGIC):].decode("utf-8"))
    if not isinstance(record, dict) or not isinstance(record.get("kind"), str):
        raise ValueError("invalid form control record")
    return record
