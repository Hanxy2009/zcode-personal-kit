#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ZCode SessionStart hook: 按当前会话模型注入对应的「执行契约」补丁。

设计要点
1. 只在 SessionStart 触发：ZCode 七个 hook 事件的触发点里，只有 SessionStart 的
   上下文带 `model`（providerId/modelId）。
2. 输出走 additionalContext（meta_user / current_turn），落在缓存前缀之后，
   不会让几十万 token 的 stable+history 前缀缓存失效。
3. 子代理（agent_type 非空，如 zcode-dev-qwen38）跳过：agent profile 自带
   完整 systemPrompt，再注入会重复。
4. 任何异常一律静默放行（exit 0、无输出），绝不让 hook 卡住或阻断会话。
5. 未知模型默认不注入；需要兜底时加 --fallback generic。

用法：
    python model_prompt_patch.py [--packs <dir>] [--fallback <pack>] [--only qwen,minimax]
"""
import argparse
import io
import json
import os
import re
import sys

HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.abspath(__file__))
CANDIDATE_PACK_DIRS = [
    os.path.join(HOME, ".zcode", "model-packs"),
    os.path.join(os.path.dirname(HERE), "packs"),
]

RULES = [
    (re.compile(r"qwen3\.8|qwen3-8|qwen4|qwen-4", re.I), "qwen38"),
    (re.compile(r"minimax.*m?3\.1|minimax-m3\.1|m3\.1-flash", re.I), "minimax-m31flash"),
]

MAX_PACK_CHARS = 12000


def parse_args(argv):
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--packs", default=None)
    p.add_argument("--fallback", default="")
    p.add_argument("--only", default="")
    try:
        return p.parse_args(argv)
    except SystemExit:
        return argparse.Namespace(packs=None, fallback="", only="")


def resolve_packs_dir(explicit):
    if explicit:
        return explicit
    for d in CANDIDATE_PACK_DIRS:
        if os.path.isdir(d):
            return d
    return CANDIDATE_PACK_DIRS[0]


def read_pack(packs_dir, name):
    with io.open(os.path.join(packs_dir, name + ".md"), "r", encoding="utf-8") as fh:
        text = fh.read().strip()
    return text[:MAX_PACK_CHARS]


def pick_pack(model, packs_dir, fallback, only):
    allowed = [x.strip() for x in only.split(",") if x.strip()]
    for rx, name in RULES:
        if rx.search(model):
            if allowed and name not in allowed:
                return ""
            return read_pack(packs_dir, name)
    if fallback:
        return read_pack(packs_dir, fallback)
    return ""


def main():
    args = parse_args(sys.argv[1:])
    raw = sys.stdin.buffer.read().decode("utf-8", "replace").strip()
    if not raw:
        return
    data = json.loads(raw)
    if not isinstance(data, dict):
        return
    if (data.get("hook_event_name") or "SessionStart") != "SessionStart":
        return
    if str(data.get("agent_type") or "").strip():
        return  # 子代理自带 systemPrompt，跳过

    model = str(data.get("model") or "")
    if not model:
        return

    pack = pick_pack(model, resolve_packs_dir(args.packs), args.fallback, args.only)
    if not pack:
        return

    payload = {"hookEventName": "SessionStart", "additionalContext": pack}
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
