#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""qwen3.8-omni-flash 多模态审听/看图（DashScope 兼容端点）。

用途：双模型验收的视觉/音频感知层。只输出模型描述，不替 agent 做最终判定。
用法：
  python omni_review.py --prompt "审听这段配音" --audio take.wav --json
  python omni_review.py --prompt "检查这张海报" --image poster.png --json
  python omni_review.py --prompt "对比三帧" --image a.png --image b.png --image c.png --json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

ENDPOINT = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
DEFAULT_MODEL = "qwen3.8-omni-flash"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="qwen3.8-omni-flash 多模态审听/看图")
    p.add_argument("--prompt", default="")
    p.add_argument("--prompt-file", default="")
    p.add_argument("--text", default="", help="附加上下文（事实/判据），不计入 prompt")
    p.add_argument("--image", action="append", default=[])
    p.add_argument("--audio", action="append", default=[])
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--endpoint", default=ENDPOINT)
    p.add_argument("--max-tokens", type=int, default=4096,
                   help="omni 的 reasoning 会吃 token；5s 音频实测约 1.4K，长音频建议分块并适当加大")
    p.add_argument("--temperature", type=float, default=0.0)
    p.add_argument("--timeout", type=float, default=120.0)
    p.add_argument("--retries", type=int, default=1)
    p.add_argument("--json", action="store_true")
    return p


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
    if not prompt:
        return C.emit({"ok": False, "error": "PROMPT_REQUIRED"}, args.json, 2)
    if not args.image and not args.audio:
        return C.emit({"ok": False, "error": "NO_MEDIA", "detail": "至少给 --image 或 --audio"}, args.json, 2)

    key = C.load_key(["DASHSCOPE_API_KEY"], ["~/.config/dashscope/api_key"])
    if not key:
        return C.emit({
            "ok": False,
            "error": "DASHSCOPE_KEY_MISSING",
            "detail": "设置 DASHSCOPE_API_KEY 或写入 ~/.config/dashscope/api_key",
        }, args.json, 2)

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

    last = None
    for attempt in range(max(1, args.retries + 1)):
        status, raw, dt = C.post_json(args.endpoint, key, body, timeout=args.timeout)
        content = C.extract_content(raw) if status == 200 else ""
        last = {
            "ok": bool(content),
            "model": args.model,
            "endpoint": args.endpoint,
            "status": status,
            "latency_s": round(dt, 2),
            "attempt": attempt + 1,
            "content": content,
            "usage": C.usage_of(raw),
        }
        if content:
            return C.emit(last, args.json, 0)
        # 空内容/HTTP 错误：保留最后一次错误详情
        last["error"] = "EMPTY_CONTENT" if status == 200 else "HTTP_ERROR"
        last["detail"] = raw[:1200]
        if status in (401, 403, 404):
            break

    return C.emit(last or {"ok": False, "error": "NO_ATTEMPT"}, args.json, 4)


if __name__ == "__main__":
    raise SystemExit(main())
