#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""gemini-4-hydrogen（氢）多模态审听/看图（<upstream> 性价比分组）。

用途：双模型验收的音频首选耳、视觉感知备选。氢不可用时返回
HYDROGEN_UNAVAILABLE（退出码 3），调用方应自动降级 qwen3.8-omni-flash。

密钥顺序：EIGHTSTOKEN_API_KEY -> ~/.config/wky/<upstream>_key.txt -> ~/.config/<upstream>_max/api_key
注意：max 分组 key 只有 Claude/GPT 系，没有 gemini；要真用氢必须提供性价比分组 key。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

ENDPOINT = "https://api.<upstream>.com/v1/chat/completions"
MODELS_ENDPOINT = "https://api.<upstream>.com/v1/models"
DEFAULT_MODEL = "gemini-4-hydrogen"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="gemini-4-hydrogen 多模态审听/看图")
    p.add_argument("--prompt", default="")
    p.add_argument("--prompt-file", default="")
    p.add_argument("--text", default="")
    p.add_argument("--image", action="append", default=[])
    p.add_argument("--audio", action="append", default=[])
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--endpoint", default=ENDPOINT)
    p.add_argument("--max-tokens", type=int, default=2048)
    p.add_argument("--temperature", type=float, default=0.0)
    p.add_argument("--timeout", type=float, default=120.0)
    p.add_argument("--json", action="store_true")
    p.add_argument("--text-only", action="store_true",
                   help="纯文本咨询（艺术设计方向/方案），不需要图片或音频")
    p.add_argument("--list-models", action="store_true",
                   help="只查当前 key 分组的模型列表（诊断氢是否可用），不需要 prompt/media")
    return p


def _gemini_models(key: str) -> list[str]:
    status, raw = C.get_json(MODELS_ENDPOINT, key)
    if status != 200:
        return []
    try:
        data = json.loads(raw).get("data") or []
        return sorted(m.get("id", "") for m in data if "gemini" in str(m.get("id", "")).lower())
    except Exception:
        return []


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    prompt = args.prompt
    if args.prompt_file:
        with open(args.prompt_file, encoding="utf-8") as f:
            prompt = f.read().strip()

    key = C.load_key(
        ["EIGHTSTOKEN_API_KEY", "STOKEN_API_KEY"],
        ["~/.config/wky/<upstream>_key.txt", "~/.config/<upstream>_max/api_key"],
    )
    if not key:
        return C.emit({
            "ok": False,
            "error": "EIGHTSTOKEN_KEY_MISSING",
            "detail": "设置 EIGHTSTOKEN_API_KEY 或写入 ~/.config/wky/<upstream>_key.txt",
        }, args.json, 2)

    if args.list_models:
        status, raw = C.get_json(MODELS_ENDPOINT, key)
        try:
            data = json.loads(raw).get("data") or []
        except Exception:
            data = []
        ids = sorted(str(m.get("id", "")) for m in data)
        gems = [i for i in ids if "gemini" in i.lower()]
        return C.emit({
            "ok": status == 200,
            "status": status,
            "key_fp": hashlib.sha256(key.encode()).hexdigest()[:10],
            "total": len(ids),
            "gemini": gems,
            "has_hydrogen": "gemini-4-hydrogen" in ids,
            "detail": "" if status == 200 else raw[:500],
        }, args.json, 0 if status == 200 else 3)

    if not prompt:
        return C.emit({"ok": False, "error": "PROMPT_REQUIRED"}, args.json, 2)
    if not args.text_only and not args.image and not args.audio:
        return C.emit({"ok": False, "error": "NO_MEDIA", "detail": "至少给 --image/--audio，或显式 --text-only"}, args.json, 2)

    try:
        messages = C.build_messages(prompt, args.image, args.audio, args.text)
    except Exception as e:
        return C.emit({"ok": False, "error": "MEDIA_PREP_FAILED", "detail": repr(e)}, args.json, 3)

    body = {
        "model": args.model,
        "messages": messages,
        "max_tokens": args.max_tokens,
        "temperature": args.temperature,
    }
    status, raw, dt = C.post_json(args.endpoint, key, body, timeout=args.timeout)
    content = C.extract_content(raw) if status == 200 else ""

    if status == 404 and "model_not_found" in raw:
        models = _gemini_models(key)
        return C.emit({
            "ok": False,
            "error": "HYDROGEN_UNAVAILABLE",
            "status": status,
            "latency_s": round(dt, 2),
            "detail": "当前 <upstream> key 的分组未配置 gemini-4-hydrogen",
            "gemini_models": models,
            "hint": "提供性价比分组 key（EIGHTSTOKEN_API_KEY 或 ~/.config/wky/<upstream>_key.txt）；否则降级 qwen3.8-omni-flash",
        }, args.json, 3)

    if status == 400 and any(k in raw.lower() for k in ("audio", "only raster image", "unsupported content")):
        return C.emit({
            "ok": False,
            "error": "HYDROGEN_AUDIO_UNSUPPORTED",
            "status": status,
            "detail": raw[:800],
            "hint": "该 key/通道的音频输入被上游拒绝；降级 qwen3.8-omni-flash",
        }, args.json, 4)

    if status != 200 or not content:
        return C.emit({
            "ok": False,
            "error": "HYDROGEN_HTTP_ERROR" if status != 200 else "EMPTY_CONTENT",
            "model": args.model,
            "status": status,
            "latency_s": round(dt, 2),
            "detail": raw[:1200],
        }, args.json, 5)

    return C.emit({
        "ok": True,
        "model": args.model,
        "endpoint": args.endpoint,
        "status": status,
        "latency_s": round(dt, 2),
        "content": content,
        "usage": C.usage_of(raw),
        "note": "usage 的 audio_tokens 字段不保证准确；真听证据仍以内容描述与真值探针为准",
    }, args.json, 0)


if __name__ == "__main__":
    raise SystemExit(main())
