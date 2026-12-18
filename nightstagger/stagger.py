#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""nightstagger — WU 午夜任务错峰排程器（2026-12-16）

把 23:00-24:00 分配的夜间任务按「重要性优先、紧急性次之」排序，并错峰到夜间各时段，
避免全部挤在 00:00-01:00 把 ZCode shared-local-tasks 运行时压垮（2026-12-16 事故）。

用法：
  python stagger.py --tasks tasks.json --out NIGHT-PLAN.md [--json-out plan.json]
  python stagger.py --admit [--status-file path] [--now "YYYY-MM-DD HH:MM"]
  python stagger.py --example

退出码：0 成功/允许启动；2 准入拒绝；1 输入/参数错误。
"""
import argparse
import datetime as dt
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_POLICY = os.path.join(BASE, "policy.json")

DEFAULT = {
    "profile": "WU-8GB-4C",
    "max_concurrent_sessions": 3,
    "max_starts_per_slot": 1,
    "pre_midnight_max_starts": 2,
    "pre_midnight_grid": ["23:30", "23:45"],
    "quiet_start_window": ["00:00", "01:00"],
    "post_midnight_grid_start": "01:00",
    "post_midnight_grid_end": "07:30",
    "post_midnight_step_min": 30,
    "hard_stop": "08:50",
    "max_task_min": 240,
    "heavy_earliest_start": "01:00",
    "admission": {
        "min_available_mb": 600,
        "max_zcode_procs": 72,
        "max_status_age_sec": 90,
        "status_file": r"<home>\bin\zguard\state\status.json",
    },
    "score": {"importance_weight": 10, "urgency_weight": 1},
}


def load_policy(path=None):
    p = dict(DEFAULT)
    p["admission"] = dict(DEFAULT["admission"])
    p["score"] = dict(DEFAULT["score"])
    path = path or DEFAULT_POLICY
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                user = json.load(f)
            for k, v in user.items():
                if isinstance(v, dict) and isinstance(p.get(k), dict):
                    p[k].update(v)
                else:
                    p[k] = v
        except Exception as e:
            print(f"[warn] policy load failed: {e}", file=sys.stderr)
    return p


def parse_hm(s):
    h, m = s.strip().split(":")
    return int(h), int(m)


def at_hm(day, s):
    h, m = parse_hm(s)
    return dt.datetime.combine(day, dt.time(h, m))


def in_hm_window(t, start, end):
    """半开区间 [start, end) 比较，支持跨零点（如 23:00-01:00）。"""
    sh, sm = parse_hm(start)
    eh, em = parse_hm(end)
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    cur = t.hour * 60 + t.minute + t.second / 60.0
    if start_min <= end_min:
        return start_min <= cur < end_min
    return cur >= start_min or cur < end_min


def build_slots(now, policy):
    """返回 [(datetime, is_pre_midnight), ...], hard_stop_dt, ref_dt。"""
    t = now.time()
    pre_grid = policy.get("pre_midnight_grid", ["23:30", "23:45"])
    step = int(policy.get("post_midnight_step_min", 30))

    if t < dt.time(1, 0):
        # 凌晨 00:00-00:59：静默区，只有 01:00 之后的槽位（若是 00:xx 则排今天）
        day = now.date()
        hard_stop = at_hm(day, policy["hard_stop"])
        ref = at_hm(day, "00:00")
        slots = []
        cur = at_hm(day, policy["post_midnight_grid_start"])
        end = at_hm(day, policy["post_midnight_grid_end"])
        while cur <= end:
            if cur > now:
                slots.append((cur, False))
            cur += dt.timedelta(minutes=step)
        return slots, hard_stop, ref

    if t < dt.time(8, 50):
        # 凌晨 01:00-08:50：只排今天剩余槽位
        day = now.date()
        hard_stop = at_hm(day, policy["hard_stop"])
        ref = at_hm(day, "00:00")
        slots = []
        cur = at_hm(day, policy["post_midnight_grid_start"])
        end = at_hm(day, policy["post_midnight_grid_end"])
        while cur <= end:
            if cur > now:
                slots.append((cur, False))
            cur += dt.timedelta(minutes=step)
        return slots, hard_stop, ref

    # 白天/前半夜（含 23:00-23:59）：排今晚 23:30 起 + 次日 01:00-07:30
    day = now.date()
    next_day = day + dt.timedelta(days=1)
    hard_stop = at_hm(next_day, policy["hard_stop"])
    ref = at_hm(day, "23:00")
    slots = []
    for s in pre_grid:
        cand = at_hm(day, s)
        if cand > now:
            slots.append((cand, True))
    cur = at_hm(next_day, policy["post_midnight_grid_start"])
    end = at_hm(next_day, policy["post_midnight_grid_end"])
    while cur <= end:
        slots.append((cur, False))
        cur += dt.timedelta(minutes=step)
    return slots, hard_stop, ref


def priority_class(imp, urg):
    if imp >= 4 and urg >= 4:
        return "P0"
    if imp >= 4:
        return "P1"
    if urg >= 4:
        return "P2"
    return "P3"


def normalize_tasks(raw):
    errs = []
    tasks = raw.get("tasks") if isinstance(raw, dict) else raw
    if not isinstance(tasks, list):
        raise ValueError("tasks JSON 需为 {\"tasks\":[...]} 或数组")
    out = []
    for i, t in enumerate(tasks):
        try:
            tid = str(t.get("id") or f"T{i+1}")
            title = str(t.get("title") or "").strip() or tid
            imp = int(t["importance"])
            urg = int(t["urgency"])
            est = int(t["est_min"])
            if not (1 <= imp <= 5 and 1 <= urg <= 5):
                raise ValueError("importance/urgency 需为 1..5")
            if est <= 0:
                raise ValueError("est_min 需 >0")
            heavy = bool(t.get("heavy", False)) or str(t.get("compute", "")).lower() in ("high", "heavy")
            item = {
                "id": tid, "title": title, "importance": imp, "urgency": urg,
                "est_min": est, "heavy": heavy,
                "deadline": (t.get("deadline") or "").strip() or None,
                "notes": (t.get("notes") or "").strip() or None,
            }
            if item["deadline"]:
                parse_hm(item["deadline"])
            out.append(item)
        except Exception as e:
            errs.append(f"task[{i}] {t.get('id','?')}: {e}")
    if errs:
        raise ValueError("; ".join(errs))
    return out


def schedule(tasks, now, policy):
    slots, hard_stop, ref = build_slots(now, policy)
    cap = int(policy["max_concurrent_sessions"])
    pre_max = int(policy["pre_midnight_max_starts"])
    per_slot = int(policy.get("max_starts_per_slot", 1))
    imp_w = int(policy["score"]["importance_weight"])
    urg_w = int(policy["score"]["urgency_weight"])
    max_min = int(policy.get("max_task_min", 240))

    for t in tasks:
        t["score"] = t["importance"] * imp_w + t["urgency"] * urg_w
        t["class"] = priority_class(t["importance"], t["urgency"])
    tasks.sort(key=lambda x: (-x["score"], -x["importance"], -x["urgency"], x["est_min"], x["id"]))

    total_min = int((hard_stop - ref).total_seconds() // 60) + 1
    active = [0] * max(total_min, 1)
    pre_count = 0
    slot_used = {}
    warnings = []
    heavy_hm = policy.get("heavy_earliest_start", "01:00")
    if ref.hour >= 12:
        heavy_cutoff = at_hm(ref.date() + dt.timedelta(days=1), heavy_hm)
    else:
        heavy_cutoff = at_hm(ref.date(), heavy_hm)

    def offset(d):
        return int((d - ref).total_seconds() // 60)

    for t in tasks:
        t["status"] = "deferred"
        t["start"] = None
        t["end"] = None
        t["reason"] = ""
        est = t["est_min"]
        if est > max_min:
            warnings.append(f"{t['id']} 预估 {est}min > {max_min}min，建议拆分（仍按整段参与排程）")
        ddl = None
        if t["deadline"]:
            hh, mm = parse_hm(t["deadline"])
            cand = dt.datetime.combine(ref.date(), dt.time(hh, mm))
            if cand < ref:
                cand += dt.timedelta(days=1)
            ddl = cand
        placed = False
        for start, is_pre in slots:
            if start <= now:
                continue
            if t.get("heavy") and start < heavy_cutoff:
                continue
            if slot_used.get(start, 0) >= per_slot:
                continue
            if ddl and start >= ddl:
                continue
            if is_pre and pre_count >= pre_max:
                continue
            end = start + dt.timedelta(minutes=est)
            if end > hard_stop:
                continue
            if ddl and end > ddl:
                continue
            s_off, e_off = offset(start), offset(end)
            if s_off < 0 or e_off > len(active):
                continue
            if any(active[m] + 1 > cap for m in range(s_off, e_off)):
                continue
            for m in range(s_off, e_off):
                active[m] += 1
            t["start"] = start
            t["end"] = end
            t["status"] = "scheduled"
            slot_used[start] = slot_used.get(start, 0) + 1
            if is_pre:
                pre_count += 1
            placed = True
            break
        if not placed:
            if t["est_min"] > 560:
                t["reason"] = "任务过长，无法在 08:50 前完成，需拆分或改日"
            elif ddl:
                t["reason"] = "在截止时间/并发/静默区限制下无可用槽位"
            else:
                t["reason"] = "08:50 前容量已满，顺延到次日 09:05 后或拆分为更短任务"

    peak = max(active) if active else 0
    quiet_starts = sum(
        1 for t in tasks if t["start"] and in_hm_window(t["start"], *policy["quiet_start_window"]))
    scheduled = [t for t in tasks if t["status"] == "scheduled"]
    deferred = [t for t in tasks if t["status"] == "deferred"]
    plan = {
        "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "profile": policy.get("profile"),
        "policy": {
            "max_concurrent_sessions": cap,
            "pre_midnight_max_starts": pre_max,
            "quiet_start_window": policy["quiet_start_window"],
            "hard_stop": policy["hard_stop"],
            "max_task_min": max_min,
            "heavy_earliest_start": heavy_hm,
        },
        "summary": {
            "total": len(tasks),
            "scheduled": len(scheduled),
            "deferred": len(deferred),
            "peak_concurrency": peak,
            "quiet_window_starts": quiet_starts,
            "pre_midnight_starts": pre_count,
            "warnings": warnings,
        },
        "tasks": [
            {
                "rank": i + 1,
                "id": t["id"], "title": t["title"],
                "importance": t["importance"], "urgency": t["urgency"],
                "class": t["class"], "score": t["score"], "est_min": t["est_min"],
                "heavy": bool(t.get("heavy", False)),
                "deadline": t["deadline"],
                "status": t["status"], "reason": t["reason"],
                "start": t["start"].strftime("%Y-%m-%d %H:%M") if t["start"] else None,
                "end": t["end"].strftime("%Y-%m-%d %H:%M") if t["end"] else None,
            }
            for i, t in enumerate(tasks)
        ],
    }
    return plan


def render_md(plan):
    s = plan["summary"]
    lines = []
    lines.append("# 午夜任务错峰排程")
    lines.append("")
    lines.append(f"- 生成时间：{plan['generated_at']}（profile={plan['profile']}）")
    lines.append(
        f"- 硬约束：并发≤{plan['policy']['max_concurrent_sessions']}；"
        f"启动静默区 {plan['policy']['quiet_start_window'][0]}-{plan['policy']['quiet_start_window'][1]}；"
        f"硬停止 {plan['policy']['hard_stop']}；"
        f"午夜前最多 {plan['policy']['pre_midnight_max_starts']} 个启动；"
        f"高算力任务最早 {plan['policy'].get('heavy_earliest_start', '01:00')} 启动")
    lines.append(
        f"- 结果：共 {s['total']} 项，已排 {s['scheduled']}，顺延/需拆分 {s['deferred']}；"
        f"峰值并发 {s['peak_concurrency']}；静默区启动数 {s['quiet_window_starts']}；"
        f"午夜前启动数 {s['pre_midnight_starts']}")
    if s["warnings"]:
        lines.append("- 提醒：" + "；".join(s["warnings"]))
    lines.append("")
    lines.append("| 序号 | 得分 | 类 | I | U | 预估min | 计划开始 | 计划结束 | 状态 | 任务 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for t in plan["tasks"]:
        st = t["start"] or "-"
        en = t["end"] or "-"
        title = t["title"].replace("|", "\\|")
        if t.get("heavy"):
            title = "[heavy] " + title
        state = t["status"] if t["status"] == "scheduled" else f"deferred: {t['reason']}"
        if t["deadline"]:
            title += f" (deadline {t['deadline']})"
        lines.append(
            f"| {t['rank']} | {t['score']} | {t['class']} | {t['importance']} | {t['urgency']} | "
            f"{t['est_min']} | {st} | {en} | {state} | {title} |")
    lines.append("")
    lines.append("> 排序：score = importance×10 + urgency（重要性优先、紧急性次之）。")
    lines.append("> 启动前必须 `python <home>\\bin\\nightstagger\\stagger.py --admit` 返回 0；"
                 "任务实际耗时超预估时，后续任务顺延到下一 30 分钟槽位并复查。")
    return "\n".join(lines) + "\n"


def admit(now, policy, status_file=None):
    cfg = policy["admission"]
    status_file = status_file or cfg.get("status_file")
    t = now.time()
    q = policy["quiet_start_window"]
    reasons = []
    if in_hm_window(t, q[0], q[1]):
        reasons.append("quiet_peak_window(00:00-01:00 不新起会话)")
    allowed_slot = (dt.time(23, 30) <= t < dt.time(23, 46)) or (dt.time(1, 0) <= t < dt.time(8, 50))
    if not allowed_slot and not in_hm_window(t, q[0], q[1]):
        reasons.append("outside_night_slots(仅 23:30-23:45 或 01:00-08:50 允许启动)")
    data = None
    try:
        st = os.stat(status_file)
        age = abs(now.timestamp() - st.st_mtime)
        if age > float(cfg["max_status_age_sec"]):
            reasons.append(f"stale_status(age={int(age)}s>{cfg['max_status_age_sec']}s)")
        with open(status_file, encoding="utf-8") as f:
            data = json.load(f)
        avail = data.get("available_mb")
        procs = data.get("zcode_procs")
        if avail is None or int(avail) < int(cfg["min_available_mb"]):
            reasons.append(f"low_available(available_mb={avail}<{cfg['min_available_mb']})")
        if procs is None or int(procs) > int(cfg["max_zcode_procs"]):
            reasons.append(f"too_many_zcode_procs(zcode_procs={procs}>{cfg['max_zcode_procs']})")
    except Exception as e:
        reasons.append(f"status_unreadable({e})")
    ok = not reasons
    return {
        "ok": ok,
        "decision": "GO" if ok else "WAIT",
        "now": now.strftime("%Y-%m-%d %H:%M:%S"),
        "reasons": reasons,
        "status": {k: data.get(k) for k in ("ts", "available_mb", "zcode_procs", "zcode_cpu_pct", "commit_pct")} if isinstance(data, dict) else None,
        "policy": {k: policy["admission"][k] for k in ("min_available_mb", "max_zcode_procs")},
    }


EXAMPLE = {
    "tasks": [
        {"id": "T1", "title": "P0 核心交付：修复线上回归并验收", "importance": 5, "urgency": 5, "est_min": 120},
        {"id": "T2", "title": "P0 夜间批次：主功能开发轮", "importance": 5, "urgency": 4, "est_min": 180, "heavy": True},
        {"id": "T3", "title": "重要不紧急：整理文档与索引", "importance": 4, "urgency": 2, "est_min": 90},
        {"id": "T4", "title": "紧急不重要：清理告警与日志", "importance": 2, "urgency": 5, "est_min": 45},
        {"id": "T5", "title": "普通任务：SKILL 库同步", "importance": 3, "urgency": 3, "est_min": 60},
    ]
}


def main():
    ap = argparse.ArgumentParser(description="WU 午夜任务错峰排程器")
    ap.add_argument("--tasks", help="任务 JSON 文件")
    ap.add_argument("--out", help="输出 Markdown 排程文件")
    ap.add_argument("--json-out", help="输出 JSON 排程文件")
    ap.add_argument("--policy", default=DEFAULT_POLICY)
    ap.add_argument("--now", help='调试用当前时间 "YYYY-MM-DD HH:MM"')
    ap.add_argument("--admit", action="store_true", help="启动前准入检查（读 zguard 状态）")
    ap.add_argument("--status-file", help="覆盖 admission.status_file")
    ap.add_argument("--example", action="store_true", help="打印示例 tasks.json")
    ns = ap.parse_args()
    policy = load_policy(ns.policy)
    now = dt.datetime.strptime(ns.now, "%Y-%m-%d %H:%M") if ns.now else dt.datetime.now()

    if ns.example:
        print(json.dumps(EXAMPLE, ensure_ascii=False, indent=2))
        return 0
    if ns.admit:
        res = admit(now, policy, ns.status_file)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0 if res["ok"] else 2
    if not ns.tasks:
        ap.error("--tasks 必填（或用 --admit / --example）")
    try:
        with open(ns.tasks, encoding="utf-8-sig") as f:
            raw = json.load(f)
        tasks = normalize_tasks(raw)
    except Exception as e:
        print(f"[error] {e}", file=sys.stderr)
        return 1
    plan = schedule(tasks, now, policy)
    md = render_md(plan)
    if ns.out:
        with open(ns.out, "w", encoding="utf-8") as f:
            f.write(md)
    if ns.json_out:
        with open(ns.json_out, "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
