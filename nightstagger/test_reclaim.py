#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""reclaim.py 回归测试（2026-12-16）。运行：python test_reclaim.py"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import reclaim  # noqa: E402


def policy():
    p = {"reclaim": dict(reclaim.DEFAULT_RECLAIM)}
    p["reclaim"].update({"browser_idle_min": 5, "orphan_min_age_min": 15})
    return p


def test_select_browsers_and_orphans():
    now = 1000000.0
    procs = {
        10: {"pid": 10, "ppid": 1, "name": "chrome.exe", "create_time": now - 3600, "cmdline": ""},
        11: {"pid": 11, "ppid": 1, "name": "msedge.exe", "create_time": now - 3600, "cmdline": ""},
        20: {"pid": 20, "ppid": 999, "name": "node.exe", "create_time": now - 3600, "cmdline": "node server.js"},
        21: {"pid": 21, "ppid": 10, "name": "node.exe", "create_time": now - 3600, "cmdline": "node child.js"},
        22: {"pid": 22, "ppid": 999, "name": "node.exe", "create_time": now - 60, "cmdline": "node fresh.js"},
        23: {"pid": 23, "ppid": 999, "name": "node.exe", "create_time": now - 3600, "cmdline": "node <home>/.zcode/x.js"},
        24: {"pid": 24, "ppid": 999, "name": "python.exe", "create_time": now - 3600, "cmdline": "python x.py"},
        25: {"pid": 25, "ppid": 999, "name": "zcode.exe", "create_time": now - 3600, "cmdline": "ZCode.exe"},
    }
    wins = {10: ["Chrome"], 11: ["Edge"], 24: ["script window"]}
    bt, ot, notes = reclaim.select_targets(procs, wins, 600.0, policy(), {99}, now)
    assert bt == [10, 11], bt
    assert ot == [20], ot
    # 用户活跃：不修剪浏览器，但孤儿仍可修剪
    bt2, ot2, notes2 = reclaim.select_targets(procs, wins, 60.0, policy(), {99}, now)
    assert bt2 == [], bt2
    assert ot2 == [20], ot2
    assert any("user_active" in n for n in notes2), notes2
    # 自己进程树不修剪
    bt3, ot3, _ = reclaim.select_targets(procs, wins, 600.0, policy(), {20}, now)
    assert ot3 == [], ot3
    # 监听端口的常驻服务不作为孤儿修剪
    bt4, ot4, _ = reclaim.select_targets(procs, wins, 600.0, policy(), {99}, now, service_pids={20})
    assert ot4 == [], ot4


def test_idle_and_windows_smoke():
    idle = reclaim.get_idle_seconds()
    assert idle is None or isinstance(idle, (int, float))
    w = reclaim.visible_windows()
    assert isinstance(w, dict)


def test_cleanup_protects_self():
    import contextlib
    import io
    import json
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = reclaim.do_cleanup_own(policy(), str(os.getpid()), dry=True)
    assert rc == 0
    rec = json.loads(buf.getvalue())
    assert rec["results"][0]["killed"] == [], rec


def main():
    test_select_browsers_and_orphans()
    test_idle_and_windows_smoke()
    test_cleanup_protects_self()
    print("OK: reclaim select/browsers/orphans/cleanup-self")


if __name__ == "__main__":
    main()
