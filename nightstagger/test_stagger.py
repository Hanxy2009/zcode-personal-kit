#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""nightstagger 回归测试（2026-12-16）。运行：python test_stagger.py"""
import datetime as dt
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stagger  # noqa: E402


def load_default():
    return stagger.load_policy(os.path.join(HERE, "policy.json"))


def make_tasks(n, est=120):
    tasks = []
    for i in range(n):
        tasks.append(
            {"id": f"T{i+1:02d}", "title": f"任务{i+1}",
             "importance": (i % 5) + 1, "urgency": ((i * 3) % 5) + 1,
             "est_min": est})
    return tasks


def check_invariants(plan, policy):
    cap = policy["max_concurrent_sessions"]
    s = plan["summary"]
    assert s["peak_concurrency"] <= cap, s
    assert s["quiet_window_starts"] == 0, s
    assert s["pre_midnight_starts"] <= policy["pre_midnight_max_starts"], s
    starts = []
    for t in plan["tasks"]:
        if t["status"] != "scheduled":
            continue
        st = dt.datetime.strptime(t["start"], "%Y-%m-%d %H:%M")
        en = dt.datetime.strptime(t["end"], "%Y-%m-%d %H:%M")
        hs = st.replace(hour=8, minute=50) if st.time() < dt.time(8, 50) else \
            (st + dt.timedelta(days=1)).replace(hour=8, minute=50)
        assert en <= hs, (t, hs)
        if st.hour == 0:
            assert False, f"start in quiet window: {t}"
        starts.append((st, en))
    # 同一时刻并发不超过 cap
    events = []
    for st, en in starts:
        events.append((st, 1))
        events.append((en, -1))
    events.sort()
    cur = 0
    for _, d in events:
        cur += d
        assert cur <= cap, (cur, events)


def test_basic_and_spread():
    policy = load_default()
    now = dt.datetime(2026, 12, 16, 23, 0)
    tasks = stagger.normalize_tasks(stagger.EXAMPLE)
    plan = stagger.schedule(tasks, now, policy)
    check_invariants(plan, policy)
    sched = [t for t in plan["tasks"] if t["status"] == "scheduled"]
    # 排序：得分非增
    scores = [t["score"] for t in plan["tasks"]]
    assert scores == sorted(scores, reverse=True), scores
    # 最高分 T1(非heavy) 23:30；T2(heavy) 最早 01:00；T3(非heavy) 23:45
    by = {t["id"]: t for t in sched}
    assert by["T1"]["start"].endswith("23:30"), by["T1"]
    assert by["T3"]["start"].endswith("23:45"), by["T3"]
    assert by["T2"]["start"] >= "2026-12-17 01:00", by["T2"]
    assert sched[0]["start"].endswith("23:30"), sched[0]
    # 00:00-01:00 无启动
    for t in sched:
        hh = int(t["start"][11:13])
        assert hh != 0, t


def test_heavy_load_and_deferred():
    policy = load_default()
    now = dt.datetime(2026, 12, 16, 23, 0)
    tasks = stagger.normalize_tasks(make_tasks(16, est=120))
    plan = stagger.schedule(tasks, now, policy)
    check_invariants(plan, policy)
    assert plan["summary"]["deferred"] >= 1, plan["summary"]
    assert plan["summary"]["scheduled"] >= 8, plan["summary"]


def test_heavy_earliest():
    policy = load_default()
    now = dt.datetime(2026, 12, 16, 23, 0)
    tasks = stagger.normalize_tasks([
        {"id": "H", "title": "高算力", "importance": 5, "urgency": 5, "est_min": 120, "heavy": True},
        {"id": "L", "title": "轻任务", "importance": 4, "urgency": 2, "est_min": 60},
    ])
    plan = stagger.schedule(tasks, now, policy)
    check_invariants(plan, policy)
    h = [t for t in plan["tasks"] if t["id"] == "H"][0]
    l = [t for t in plan["tasks"] if t["id"] == "L"][0]
    assert h["status"] == "scheduled" and h["heavy"] is True, h
    assert h["start"] >= "2026-12-17 01:00", h
    assert l["start"] == "2026-12-16 23:30", l


def test_deadline():
    policy = load_default()
    now = dt.datetime(2026, 12, 16, 23, 0)
    tasks = stagger.normalize_tasks([
        {"id": "A", "title": "低优", "importance": 2, "urgency": 2, "est_min": 60},
        {"id": "B", "title": "截止02点", "importance": 5, "urgency": 5, "est_min": 60, "deadline": "02:00"},
    ])
    plan = stagger.schedule(tasks, now, policy)
    check_invariants(plan, policy)
    b = [t for t in plan["tasks"] if t["id"] == "B"][0]
    assert b["status"] == "scheduled" and b["end"].endswith("00:30"), b


def test_admit():
    policy = load_default()
    d = tempfile.mkdtemp()
    sf = os.path.join(d, "status.json")
    with open(sf, "w", encoding="utf-8") as f:
        json.dump({"available_mb": 900, "zcode_procs": 55}, f)

    def at(y, mo, dd, h, m):
        t = dt.datetime(y, mo, dd, h, m)
        os.utime(sf, (t.timestamp(), t.timestamp()))
        return stagger.admit(t, policy, sf)["ok"]

    # 允许窗：23:30-23:45、01:00-08:49；静默区 00:00-00:59 与 23:46-23:59 拒绝
    for hm in [(23, 30), (23, 45), (1, 0), (8, 49)]:
        assert at(2026, 12, 16, *hm) is True, hm
    for hm in [(23, 29), (23, 46), (23, 55), (0, 30), (0, 59), (8, 50), (10, 0)]:
        assert at(2026, 12, 16, *hm) is False, hm
    # 阈值边界：599/73 拒绝，600/72 通过
    t = dt.datetime(2026, 12, 16, 23, 31)
    for avail, procs, want in [(600, 72, True), (599, 55, False), (900, 73, False)]:
        with open(sf, "w", encoding="utf-8") as f:
            json.dump({"available_mb": avail, "zcode_procs": procs}, f)
        os.utime(sf, (t.timestamp(), t.timestamp()))
        assert stagger.admit(t, policy, sf)["ok"] is want, (avail, procs)
    # 过期状态拒绝
    with open(sf, "w", encoding="utf-8") as f:
        json.dump({"available_mb": 900, "zcode_procs": 55}, f)
    old = t.timestamp() - 300
    os.utime(sf, (old, old))
    assert stagger.admit(t, policy, sf)["ok"] is False


if __name__ == "__main__":
    test_basic_and_spread()
    test_heavy_load_and_deferred()
    test_heavy_earliest()
    test_deadline()
    test_admit()
    print("OK: stagger basic/spread/heavy/earliest/deadline/admit")
