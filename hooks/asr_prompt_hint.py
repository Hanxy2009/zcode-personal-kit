#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ZCode UserPromptSubmit hook: 语音输入(ASR)同音词提示（只注入提示，不改写 prompt）。

设计：
1. 读 stdin JSON 的 prompt，按词表做精确变体匹配（词表由人工+语料证据维护）。
2. 仅在命中且通过上下文门控时输出 hookSpecificOutput.additionalContext；
   无命中/异常一律静默 exit 0，不阻断会话、不增加显著延迟。
3. 不修改用户原文，不执行任何替换；最终判断交给主模型（高置信可直接按规范词理解，
   中置信需结合上下文，涉及不可逆/物理操作/凭据仍须确认）。
4. 词表：~/.zcode/skills/asr-homophone-lexicon/references/homophone_table.json
"""
from __future__ import annotations
import json
import os
import re
import sys

HOME = os.path.expanduser("~")
LEXICON = os.path.join(HOME, ".zcode", "skills", "asr-homophone-lexicon", "references", "homophone_table.json")
MAX_HINTS = 6

# 词表缺失时的最小兜底（仅最高频专名）
FALLBACK = {
    "entries": [
        {"canonical": "<nas-device>", "variants": ["<nas-variant>", "<nas-variant-2>", "<nas-variant>", "<nas-variant>", "<nas-variant>"], "confidence": "high", "category": "专名/设备"},
        {"canonical": "<local-llm>", "variants": ["千文四", "千文字"], "confidence": "high", "category": "专名/模型"},
        {"canonical": "闲时任务", "variants": ["显示任务", "现实任务", "显示人物", "现实人物"],
         "confidence": "medium", "category": "功能/ZCode",
         "require_any": r"(闲时|限时任务|zcode|ZCode|offpeak|算力|token|派发|调用|开发|任务|agent)",
         "exclude": r"(实时显示任务|显示任务进展)"},
    ]
}


def load_lexicon():
    try:
        with open(LEXICON, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("entries"), list):
            return data["entries"]
    except Exception:
        pass
    return FALLBACK["entries"]


def emit(text):
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": text,
        }
    }
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()


def main():
    raw = sys.stdin.buffer.read()
    if not raw.strip():
        return
    data = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(data, dict):
        return
    prompt = data.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return
    if len(prompt) > 30000:  # 极端长文跳过，防超时
        return

    entries = load_lexicon()
    hints = []
    seen = set()
    matched_long = []
    for e in entries:
        if not isinstance(e, dict) or not e.get("hook_hint", True):
            continue
        canonical = str(e.get("canonical") or "").strip()
        variants = e.get("variants") or []
        if not canonical or not variants:
            continue
        req = e.get("require_any") or ""
        if req:
            try:
                if not re.search(req, prompt):
                    continue
            except re.error:
                continue
        excl = e.get("exclude") or ""
        if excl:
            try:
                if re.search(excl, prompt):
                    continue
            except re.error:
                pass
        for wrong in sorted(variants, key=len, reverse=True):
            wrong = str(wrong)
            if not wrong or wrong == canonical or wrong in seen:
                continue
            if wrong not in prompt:
                continue
            if any(wrong in longer for longer in matched_long):
                continue
            # 对纯 ASCII 短变体要求词边界，避免 CRI 命中 TRANSCRIPT 这类误报
            if wrong.isascii():
                if not re.search(r"(?<![A-Za-z])" + re.escape(wrong) + r"(?![A-Za-z])", prompt):
                    continue
            seen.add(wrong)
            matched_long.append(wrong)
            conf = {"high": "高", "medium": "中", "low": "低"}.get(str(e.get("confidence")), "中")
            cat = str(e.get("category") or "")
            auto = "可直接按规范词理解" if e.get("auto_apply") else "需结合上下文判断，勿盲改原意"
            hints.append(f"- “{wrong}” → 疑似“{canonical}”（{conf}置信，{cat}；{auto}）")
            if len(hints) >= MAX_HINTS:
                break
        if len(hints) >= MAX_HINTS:
            break

    if not hints:
        return
    ctx = (
        "[ASR同音词提示] 你的提示词检测到疑似语音识别同音/近音错词（本提示由本机词表自动检测，"
        "仅辅助理解，不改写原文、路径、命令、代码、数字、URL 或凭据）：\n"
        + "\n".join(hints)
        + "\n处理规则：高置信且低风险时按规范词理解；中置信结合上下文；若歧义会实质改变执行、"
        "涉及不可逆/花钱/物理操作/凭据，先用一句话向用户确认。完整词表：skill asr-homophone-lexicon。"
    )
    emit(ctx)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
