"""Writes a real but untrained GGUF model, small enough to run anywhere in a second."""
from __future__ import annotations

import random
import struct
from pathlib import Path

_TYPES = {int: 4, float: 6, bool: 7, str: 8}  # uint32, float32, bool, string


def _text(value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def _scalar(value) -> bytes:
    if isinstance(value, str):
        return _text(value)
    return struct.pack({int: "<I", float: "<f", bool: "<?"}[type(value)], value)


def _entry(key: str, value) -> bytes:
    if isinstance(value, list):
        kind = 5 if isinstance(value[0], int) else _TYPES[type(value[0])]  # Token types are int32.
        return _text(key) + struct.pack("<IIQ", 9, kind, len(value)) + b"".join(map(_scalar, value))
    return _text(key) + struct.pack("<I", _TYPES[type(value)]) + _scalar(value)


def write_gguf(path: Path, metadata: dict, tensors: dict[str, tuple[int, ...]] | None = None) -> Path:
    tensors = tensors or {"token_embd.weight": (1,)}
    path.parent.mkdir(parents=True, exist_ok=True)
    data, infos, rng = bytearray(), b"", random.Random(7)
    for name, shape in tensors.items():
        data.extend(b"\0" * (-len(data) % 32))
        infos += _text(name) + struct.pack(f"<I{len(shape)}QIQ", len(shape), *shape, 0, len(data))
        count = 1
        for size in shape:
            count *= size
        data.extend(struct.pack(f"<{count}f", *(rng.uniform(-0.1, 0.1) for _ in range(count))))
    head = struct.pack("<4sIQQ", b"GGUF", 3, len(tensors), len(metadata))
    head += b"".join(_entry(*item) for item in metadata.items()) + infos
    path.write_bytes(head + b"\0" * (-len(head) % 32) + data)
    return path


def tiny_model(path: Path, *, context: int = 2048, **extra) -> Path:
    """A llama model that answers with random letters."""
    width, vocabulary = 32, 259
    tokens = ["<unk>", "<s>", "</s>"] + [f"<0x{byte:02X}>" for byte in range(256)]
    metadata = {
        "general.architecture": "llama",
        "general.name": "Tiny",
        "llama.context_length": context,
        "llama.embedding_length": width,
        "llama.block_count": 1,
        "llama.feed_forward_length": 64,
        "llama.attention.head_count": 2,
        "llama.attention.layer_norm_rms_epsilon": 1e-5,
        "llama.rope.dimension_count": 16,
        "tokenizer.ggml.model": "llama",
        "tokenizer.ggml.tokens": tokens,
        "tokenizer.ggml.scores": [0.0] * vocabulary,
        "tokenizer.ggml.token_type": [2, 3, 3] + [6] * 256,
        "tokenizer.ggml.bos_token_id": 1,
        "tokenizer.ggml.eos_token_id": 2,
        "tokenizer.ggml.add_bos_token": True,
        "tokenizer.chat_template": "{% for m in messages %}{{ m.role }}: {{ m.content }}\n{% endfor %}",
        **extra,
    }
    return write_gguf(path, metadata, {
        "token_embd.weight": (width, vocabulary),
        "output_norm.weight": (width,),
        "output.weight": (width, vocabulary),
        "blk.0.attn_norm.weight": (width,),
        "blk.0.attn_q.weight": (width, width),
        "blk.0.attn_k.weight": (width, width),
        "blk.0.attn_v.weight": (width, width),
        "blk.0.attn_output.weight": (width, width),
        "blk.0.ffn_norm.weight": (width,),
        "blk.0.ffn_gate.weight": (width, 64),
        "blk.0.ffn_down.weight": (64, width),
        "blk.0.ffn_up.weight": (width, 64),
    })
