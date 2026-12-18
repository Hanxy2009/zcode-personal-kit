#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ZCode Stop hook：双模型验收闸门。

行为：
- 若当前工作区有 active 的 .zcode/acceptance/pending.json，且没有**通过校验**的
  PASS/SKIPPED verdict，在模型试图结束回合时输出 {"decision":"block","reason":"..."}。
- 校验链：verdict 的 task_id/nonce/criteria_file_sha256 必须与 pending 一致；
  criteria 文件开工后被改动则直接阻断。用于防"改判据凑 PASS / 复用旧 verdict / 随手伪造"。
- 只阻断一次（stop_hook_active 为真即放行），避免与内置 3 次上限叠加成循环。
- 不再按"最后一句是问号/取消措辞"放行：需要问用户时，在 continuation 里问；
  取消任务必须显式调用 `acceptance.py cancel`（留审计）。
- 任何异常一律 fail-open（exit 0，不输出），绝不因为闸门 bug 卡住会话。
- 日志写 ~/.zcode/hooks/acceptance_gate.log（JSONL），stdout 只写合法 JSON。

已知边界：同一 OS 用户下的执行进程理论上仍可伪造 nonce/verdict。本闸门是
"防误 + 留痕 + 提高伪造成本"，不是对抗性安全边界。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time

HOME = os.path.expanduser("~")
LOG_PATH = os.path.join(HOME, ".zcode", "hooks", "acceptance_gate.log")
STATE_REL = os.path.join(".zcode", "acceptance")
PENDING = "pending.json"
MAX_PARENT = 4
MAX_LOG_BYTES = 2 * 1024 * 1024


def log(record: dict) -> None:
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > MAX_LOG_BYTES:
            try:
                os.replace(LOG_PATH, LOG_PATH + ".1")
            except OSError:
                pass
        record["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


def find_pending(cwd: str) -> str | None:
    cur = os.path.abspath(cwd or os.getcwd())
    for _ in range(MAX_PARENT + 1):
        p = os.path.join(cur, STATE_REL, PENDING)
        if os.path.exists(p):
            return p
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return None


def load(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def is_expired(pending: dict) -> bool:
    raw = pending.get("expires_at")
    if not raw:
        return False
    try:
        from datetime import datetime
        return datetime.fromisoformat(raw) < datetime.now().astimezone()
    except Exception:
        return False


def _sha256(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def criteria_ok(pending: dict) -> tuple[bool, str]:
    expected = pending.get("criteria_file_sha256") or ""
    if not expected:
        return True, "legacy_no_hash"
    path = pending.get("criteria_path") or ""
    if not path or not os.path.exists(path):
        return False, "criteria_missing"
    try:
        actual = _sha256(path)
    except Exception:
        return False, "criteria_unreadable"
    return (actual == expected), ("ok" if actual == expected else "criteria_tampered")


def verdict_valid(pending: dict, v: dict | None) -> tuple[bool, str]:
    if not v:
        return False, "no_verdict"
    if v.get("task_id") != pending.get("task_id"):
        return False, "task_mismatch"
    nonce = pending.get("nonce") or ""
    if nonce and v.get("nonce") != nonce:
        return False, "nonce_mismatch"
    cf = pending.get("criteria_file_sha256") or ""
    if cf and v.get("criteria_file_sha256") != cf:
        return False, "criteria_hash_mismatch"
    verdict = v.get("verdict")
    if verdict not in ("PASS", "SKIPPED"):
        return False, "verdict_" + str(verdict)
    if verdict == "PASS":
        rh = v.get("report_sha256") or ""
        if not rh:
            return False, "no_report_hash"
        rp = v.get("report_path") or ""
        if not rp:
            return False, "no_report_path"
        if not os.path.isabs(rp):
            rp = os.path.join(pending.get("cwd") or os.getcwd(), rp)
        try:
            if _sha256(rp) != rh:
                return False, "report_tampered"
        except Exception:
            return False, "report_missing"

        # kind 回执绑定：视觉/音频/艺术验收必须真的跑过
        kind = pending.get("kind") or "general"
        need = []
        if kind in ("visual", "visual+audio", "art"):
            need.append("visual_report")
        if kind in ("audio", "visual+audio"):
            need.append("audio_report")
        if kind == "art":
            need += ["hydrogen_report", "design_decision"]
        for k in need:
            h = v.get(k + "_sha256") or ""
            p = v.get(k + "_path") or ""
            if not h:
                return False, k + "_missing"
            if not p:
                return False, k + "_path_missing"
            if not os.path.isabs(p):
                p = os.path.join(pending.get("cwd") or os.getcwd(), p)
            try:
                if _sha256(p) != h:
                    return False, k + "_tampered"
            except Exception:
                return False, k + "_missing"
    else:
        # SKIPPED 必须有失败原因 + 可复核证据
        if not v.get("fallback_reason"):
            return False, "skip_reason_missing"
        eh = v.get("evidence_sha256") or ""
        ep = v.get("evidence_path") or ""
        if not eh:
            return False, "skip_evidence_missing"
        if not ep:
            return False, "skip_evidence_path_missing"
        if not os.path.isabs(ep):
            ep = os.path.join(pending.get("cwd") or os.getcwd(), ep)
        try:
            if _sha256(ep) != eh:
                return False, "skip_evidence_tampered"
        except Exception:
            return False, "skip_evidence_missing"
    return True, "ok"


def verdict_path(pending_path: str, task_id: str) -> str:
    return os.path.join(os.path.dirname(pending_path), task_id + ".verdict.json")


def build_reason(pending: dict, skill_script: str, cause: str) -> str:
    tid = pending.get("task_id", "?")
    task = pending.get("task", "未命名任务")
    kind = pending.get("kind", "general")
    nonce = pending.get("nonce", "")
    criteria = (pending.get("criteria") or "").replace("\n", "；")[:160]
    extra = ""
    if kind == "art":
        extra = "艺术设计：finish 还需 --visual-report（omni）+ --hydrogen-report + --design-decision；氢出方向/复验，opus 选稿，deepseek 终验。"
    elif kind in ("visual", "visual+audio"):
        extra = "视觉任务：finish 还需 --visual-report（omni 视觉验收 JSON）。"
    elif kind == "audio":
        extra = "音频任务：finish 还需 --audio-report（氢/omni 审听 JSON）。"
    return (
        "任务「%s」未通过验收闸门（task_id=%s，类型=%s，nonce=%s）。原因：%s\n"
        "按 skill dual-model-acceptance §3 执行：\n"
        "1) 调 verifier-deepseek 做 clean-context 独立验收；%s"
        "验收员原始 JSON 必须带 \"nonce\":\"%s\"。\n"
        "2) 把原始报告写到 .zcode/acceptance/%s.report.md（含 nonce 与 verdict），再收口：\n"
        "   python \"%s\" finish --task-id %s --verdict PASS --report .zcode/acceptance/%s.report.md\n"
        "3) 通道不可用才用 --verdict SKIPPED --fallback-reason \"<原因>\" 并告知用户。\n"
        "判据：%s\n"
        "禁止改判据文件、删 pending 或伪造 verdict；需要问用户时在 continuation 里问，不能直接收尾。"
        % (task, tid, kind, nonce, cause, extra, nonce, tid, skill_script, tid, tid,
           criteria or "未登记")
    )


def emit_block(reason: str) -> None:
    out = json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False)
    sys.stdout.buffer.write(out.encode("utf-8"))
    sys.stdout.buffer.flush()


def main() -> int:
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    data = json.loads(raw) if raw.strip() else {}
    cwd = data.get("cwd") or os.getcwd()
    session_id = data.get("session_id", "")
    agent_type = data.get("agent_type") or ""
    active = bool(data.get("stop_hook_active"))

    # 子代理回合不做验收闸门：否则验收员/咨询代理会被主会话的 pending 卡住。
    # 只对带 agent_type 的真实子代理会话跳过；测试脚本直接调用（无 agent_type）不受影响。
    if session_id.startswith("sess_subagent_") and agent_type:
        log({"action": "skip", "reason": "subagent", "agent_type": agent_type,
             "session": session_id})
        return 0

    p = find_pending(cwd)
    if not p:
        return 0
    pending = load(p)
    if not pending:
        log({"action": "skip", "reason": "pending_unreadable", "path": p, "session": session_id})
        return 0

    tid = pending.get("task_id", "")
    status = pending.get("status", "pending")
    if status == "cancelled":
        log({"action": "skip", "reason": "cancelled", "task_id": tid, "session": session_id})
        return 0
    if is_expired(pending):
        log({"action": "skip", "reason": "expired", "task_id": tid, "session": session_id})
        return 0
    pending_sid = pending.get("session_id") or ""
    if pending_sid and session_id and pending_sid != session_id:
        log({"action": "skip", "reason": "other_session", "task_id": tid,
             "pending_session": pending_sid, "session": session_id})
        return 0
    if active:
        log({"action": "skip", "reason": "stop_hook_active", "task_id": tid, "session": session_id})
        return 0

    ok, why = criteria_ok(pending)
    if not ok:
        reason = build_reason(pending, os.path.join(
            HOME, ".zcode", "skills", "dual-model-acceptance", "scripts", "acceptance.py"
        ), why)
        emit_block(reason)
        log({"action": "block", "reason": why, "task_id": tid, "session": session_id, "cwd": cwd})
        return 0

    vp = verdict_path(p, tid)
    v = load(vp) if os.path.exists(vp) else None
    valid, vwhy = verdict_valid(pending, v)
    if valid:
        log({"action": "skip", "reason": "verdict_" + str(v.get("verdict")),
             "task_id": tid, "session": session_id})
        return 0

    skill_script = os.path.join(HOME, ".zcode", "skills", "dual-model-acceptance", "scripts", "acceptance.py")
    reason = build_reason(pending, skill_script, vwhy)
    emit_block(reason)
    log({
        "action": "block",
        "reason": vwhy,
        "task_id": tid,
        "session": session_id,
        "status": status,
        "has_verdict": bool(v),
        "verdict": (v or {}).get("verdict"),
        "cwd": cwd,
    })
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as e:
        log({"action": "error", "detail": repr(e)})
        raise SystemExit(0)
