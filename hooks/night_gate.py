#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""night_gate.py — ZCode UserPromptSubmit hook：午夜统一调度引导（2026-12-18 v2）。

v2（2026-12-18 用户指令）：**取消 block 式拦截**，改为「专职内存调度 agent 统一调度」模式：
高峰期 23:00–01:00 所有会话先经 night-dispatcher 调度（槽位/内存预算/本地或外派），
本 hook 只做软引导——注入调度指令与实时资源/槽位状态，不拒绝任何 prompt。
01:00–08:50 仅注入轻量提醒。异常一律 fail-open。

调度 agent：子代理 night-dispatcher（主会话 @night-dispatcher 或 Agent 工具指派）；
排程/准入工具：<home>\\bin\\nightstagger\\（stagger.py / reclaim.py）；
外派：python <home>\\bin\\zongkongtai\\dispatch.py run --target any|pi|msi ...。
"""
import datetime as dt
import json
import os
import re
import sys

BASE = r"<home>\bin\nightstagger"
STATE = os.path.join(BASE, "state")
GATE_STATE = os.path.join(STATE, "night_gate_state.json")
OFF_FLAG = os.path.join(STATE, "night_gate.off")
LOG = os.path.join(BASE, "logs", "night_gate.jsonl")
POLICY = os.path.join(BASE, "policy.json")
V2_LOG = r"<home>\.zcode\v2\logs"

COUNT_RE = re.compile(r"host running agent sessions updated \(local-1\) count=(\d+)")


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def active_session_count(now):
    """从 v2 日志读最新 'host running agent sessions count=N'（当天，往前找最近的）。"""
    day = now.strftime("%Y-%m-%d")
    path = os.path.join(V2_LOG, day + ".log")
    if not os.path.exists(path):
        path = os.path.join(V2_LOG, (now - dt.timedelta(days=1)).strftime("%Y-%m-%d") + ".log")
        if not os.path.exists(path):
            return None
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
    except Exception:
        return None
    for ln in reversed(lines[-400:]):
        m = COUNT_RE.search(ln)
        if m:
            return int(m.group(1))
    return None


def emit(payload):
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()


def gate_log(rec):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def main():
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
    except Exception:
        return 0
    sid = str(data.get("session_id") or "")
    now = dt.datetime.now()
    hm = now.strftime("%H:%M")
    in_night = ("23:00" <= hm) or (hm < "08:50")
    if not in_night or os.path.exists(OFF_FLAG) or not sid:
        return 0  # 白天/禁用/无 sid：放行

    state = load_json(GATE_STATE, {"sessions": {}, "allow": []})
    sessions = state.get("sessions", {})
    allow = set(state.get("allow", []))

    # v2：统一调度模式——不再 block；注入调度 agent 指引与实时资源/槽位状态
    policy = load_json(os.path.join(BASE, "policy.json"), {})
    adm_cfg = policy.get("admission", {})
    max_sessions = int(policy.get("max_concurrent_sessions", 3))
    zst_path = adm_cfg.get("status_file")
    zs = load_json(zst_path, {}) if zst_path else {}
    avail = zs.get("available_mb")
    procs = zs.get("zcode_procs")
    count = active_session_count(now)
    reasons = []
    if avail is not None and int(avail) < int(adm_cfg.get("min_available_mb", 600)):
        reasons.append("available_mb=%s<%s" % (avail, adm_cfg.get("min_available_mb", 600)))
    if procs is not None and int(procs) > int(adm_cfg.get("max_zcode_procs", 72)):
        reasons.append("zcode_procs=%s>%s" % (procs, adm_cfg.get("max_zcode_procs", 72)))
    if count is not None and count > max_sessions:
        reasons.append("active_sessions=%d>%d" % (count, max_sessions))
    if "00:00" <= hm < "01:00":
        reasons.append("quiet_start_window(00:00-01:00)")

    gate_log({"ts": now.strftime("%Y-%m-%d %H:%M:%S"), "sid": sid[:18],
              "decision": "advise", "reasons": reasons, "count": count,
              "available_mb": avail, "zcode_procs": procs})

    peak = ("23:00" <= hm) or (hm < "01:00")
    if peak:
        msg = ("[night-dispatcher] 高峰期(23:00-01:00)统一调度：本会话的任务在启动任何重负载前，"
               "必须先交给调度子代理 night-dispatcher 统一排程（Agent 工具 subagent_type="
               "night-dispatcher），由它决定 本地槽位 / 总控台外派(dispatch.py --target any|pi|msi) / "
               "顺延(heavy>=01:00) 与内存预算(reclaim.py)。")
        if reasons:
            msg += " 当前资源紧张：" + "；".join(reasons) + " —— 新任务默认外派或排队，不要直接本机开跑。"
        msg += " 会话结束纪律：reclaim.py --cleanup-own \"<本会话pid>\"。"
        emit({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                     "additionalContext": msg}})
        return 0

    # 01:00-08:50：轻量提醒
    tip = ("[night_gate] 已放行。夜间纪律：本会话结束时执行 "
           "python <home>\\bin\\nightstagger\\reclaim.py --cleanup-own \"<本会话拉起的pid>\"；"
           "批量/长任务优先总控台外派 dispatch.py；高算力任务仅 01:00 后。")
    emit({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                 "additionalContext": tip}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
