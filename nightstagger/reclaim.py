#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""reclaim.py — 夜间任务启动内存修剪 / 任务结束进程清理（2026-12-16）

启动时（任务开工可自行执行，腾出可用内存）：
  python reclaim.py --start [--dry-run]
  - 用户空闲 >= browser_idle_min 分钟时，EmptyWorkingSet 修剪桌面浏览器进程家族（Chrome/Edge/Firefox…）
  - 修剪"孤儿"开发/脚本进程：父进程已不存在、无可见窗口、年龄 >= orphan_min_age_min 的
    node/python/bash/cmd/powershell/rg/esbuild 等（只修剪工作集，不杀）。
  - 永不触碰：系统关键进程、ZCode 树（ZCode.exe/zcode-runtime-host.exe，及 cmdline 含 zcode 的 node）、
    zguard、本脚本自身。

任务结束时（必须清理本任务拉起的进程，避免积累）：
  python reclaim.py --cleanup-own "1234,5678" [--dry-run]
  - 终止给定 PID 及其后代（跳过系统关键/ZCode 主运行时/自身/祖先）；记录释放。

其它：
  python reclaim.py --list [--dry-run]      # 查看用户空闲、浏览器窗口、候选目标
日志：<home>\\bin\\nightstagger\\logs\\reclaim-YYYYMMDD.jsonl
退出码：0 成功；1 输入错误。
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import datetime as dt
import json
import os
import re
import sys
import time

import psutil

BASE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_POLICY = os.path.join(BASE, "policy.json")
LOG_DIR = os.path.join(BASE, "logs")

DEFAULT_RECLAIM = {
    "browser_idle_min": 5,
    "browser_names": ["chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"],
    "orphan_names": ["node.exe", "python.exe", "pythonw.exe", "bash.exe", "sh.exe", "cmd.exe",
                     "powershell.exe", "pwsh.exe", "rg.exe", "esbuild.exe"],
    "orphan_min_age_min": 15,
    "exclude_cmdline_substrings": ["zcode", "zguard", "nightstagger", "workbuddy_bridge",
                                   "lan-remote", "lanshare", "qwen4api", "server-stack"],
    "exclude_names": ["system", "registry", "memory compression", "secure system", "idle",
                      "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe",
                      "smss.exe", "dwm.exe", "audiodg.exe", "fontdrvhost.exe", "msmpeng.exe",
                      "zcode.exe", "zcode-runtime-host.exe"],
}

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
psapi.EmptyWorkingSet.argtypes = [wt.HANDLE]
psapi.EmptyWorkingSet.restype = wt.BOOL
kernel32.GetTickCount.restype = wt.DWORD


def load_policy(path=None):
    p = {"reclaim": dict(DEFAULT_RECLAIM)}
    path = path or DEFAULT_POLICY
    try:
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
        if isinstance(user.get("reclaim"), dict):
            p["reclaim"].update(user["reclaim"])
    except Exception:
        pass
    return p


def get_idle_seconds():
    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]

    li = LASTINPUTINFO()
    li.cbSize = ctypes.sizeof(li)
    try:
        if not user32.GetLastInputInfo(ctypes.byref(li)):
            return None
        tick = int(kernel32.GetTickCount()) & 0xFFFFFFFF
        return ((tick - int(li.dwTime)) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return None


def visible_windows():
    """返回 {pid: [标题, ...]}，仅可见且有标题的顶层窗口。"""
    res = {}
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
    user32.EnumWindows.restype = wt.BOOL
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsWindowVisible.restype = wt.BOOL
    user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowThreadProcessId.restype = wt.DWORD

    def cb(hwnd, lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value.strip()
            if not title:
                return True
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            res.setdefault(int(pid.value), []).append(title)
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(cb), 0)
    except Exception:
        pass
    return res


def snapshot(candidate_names):
    procs = {}
    cand = {x.lower() for x in candidate_names}
    for p in psutil.process_iter(["pid", "ppid", "name", "create_time"]):
        try:
            i = p.info
            nm = i.get("name") or ""
            d = {"pid": i["pid"], "ppid": int(i.get("ppid") or 0), "name": nm,
                 "create_time": i.get("create_time") or 0.0, "cmdline": ""}
            if nm.lower() in cand:
                try:
                    d["cmdline"] = " ".join(p.cmdline())
                except Exception:
                    pass
            procs[d["pid"]] = d
        except Exception:
            continue
    return procs


def listening_pids():
    try:
        roots = {c.pid for c in psutil.net_connections(kind="inet")
                 if c.status == "LISTEN" and c.pid}
    except Exception:
        return set()
    out = set(roots)
    for pid in roots:
        try:
            out.update(ch.pid for ch in psutil.Process(pid).children(recursive=True))
        except Exception:
            pass
    return out


def own_tree_pids():
    me = psutil.Process(os.getpid())
    s = {me.pid}
    try:
        s.update(c.pid for c in me.children(recursive=True))
    except Exception:
        pass
    return s


def select_targets(procs, windows, idle_s, policy, own_pids, now_ts, service_pids=None):
    rc = policy["reclaim"]
    bnames = {x.lower() for x in rc["browser_names"]}
    onames = {x.lower() for x in rc["orphan_names"]}
    exclude = {x.lower() for x in rc["exclude_names"]}
    excl_cmd = [x.lower() for x in rc.get("exclude_cmdline_substrings", [])]
    service_pids = set(service_pids or [])
    notes = []
    # 浏览器：存在可见浏览器窗口，且用户空闲达到阈值才修剪
    browser_window_pids = [pid for pid in windows if pid in procs and procs[pid]["name"].lower() in bnames]
    browser_targets = []
    if browser_window_pids:
        if idle_s is not None and idle_s >= float(rc["browser_idle_min"]) * 60:
            browser_targets = sorted(
                pid for pid, s in procs.items()
                if s["name"].lower() in bnames and pid not in own_pids)
        else:
            notes.append("user_active(idle=%.1fmin<%smin): skip browser trim" % (
                (idle_s or 0) / 60.0, rc["browser_idle_min"]))
    # 孤儿：父进程不在快照中、无可见窗口、年龄足够、非排除/非 ZCode
    min_age = float(rc["orphan_min_age_min"]) * 60
    orphan_targets = []
    for pid, s in procs.items():
        nm = s["name"].lower()
        if nm not in onames or pid in own_pids or nm in exclude:
            continue
        if s["ppid"] in procs:          # 父进程存活
            continue
        if pid in windows:              # 有可见窗口
            continue
        if pid in service_pids:         # 监听端口的常驻服务
            continue
        if now_ts - float(s["create_time"] or 0) < min_age:
            continue
        cmd = (s.get("cmdline") or "").lower()
        if any(x in cmd for x in excl_cmd):
            continue
        orphan_targets.append(pid)
    return sorted(set(browser_targets)), orphan_targets, notes


def empty_working_set(pid):
    h = kernel32.OpenProcess(0x0100 | 0x0400, False, int(pid))
    if not h:
        return False
    try:
        return bool(psapi.EmptyWorkingSet(h))
    finally:
        kernel32.CloseHandle(h)


def trim_pids(pids, dry=False):
    trimmed = 0
    freed = 0
    details = []
    for pid in pids:
        try:
            p = psutil.Process(pid)
            before = p.memory_info().rss
            nm = p.name()
        except Exception:
            continue
        if dry:
            details.append({"pid": pid, "name": nm, "rss_mb": int(before >> 20)})
            continue
        ok = empty_working_set(pid)
        time.sleep(0.02)
        try:
            after = psutil.Process(pid).memory_info().rss
        except Exception:
            after = before
        d = max(0, before - after)
        freed += d
        if ok:
            trimmed += 1
        details.append({"pid": pid, "name": nm, "rss_mb": int(before >> 20), "freed_mb": int(d >> 20)})
    return trimmed, int(freed >> 20), details


def log_event(rec):
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        day = dt.datetime.now().strftime("%Y%m%d")
        with open(os.path.join(LOG_DIR, "reclaim-%s.jsonl" % day), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def do_start(policy, dry=False):
    rc = policy["reclaim"]
    idle_s = get_idle_seconds()
    wins = visible_windows()
    cand = set(x.lower() for x in rc["browser_names"]) | set(x.lower() for x in rc["orphan_names"])
    procs = snapshot(cand)
    own = own_tree_pids()
    svc = listening_pids()
    bt, ot, notes = select_targets(procs, wins, idle_s, policy, own, time.time(), svc)
    browser_trim = trim_pids(bt, dry) if bt else (0, 0, [])
    orphan_trim = trim_pids(ot, dry) if ot else (0, 0, [])
    rec = {
        "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "start",
        "dry_run": dry,
        "idle_s": round(idle_s, 1) if idle_s is not None else None,
        "browser_window_pids": sorted(pid for pid in wins if pid in procs and procs[pid]["name"].lower() in {x.lower() for x in rc["browser_names"]}),
        "browser_trimmed": browser_trim[0],
        "browser_freed_mb": browser_trim[1],
        "orphans_trimmed": orphan_trim[0],
        "orphans_freed_mb": orphan_trim[1],
        "notes": notes,
        "details": browser_trim[2] + orphan_trim[2],
    }
    log_event(rec)
    print(json.dumps(rec, ensure_ascii=False, indent=1))
    return 0


def parse_pids(s):
    return sorted(set(int(x) for x in re.split(r"[,\s]+", s.strip()) if x))


def do_cleanup_own(policy, pids_arg, dry=False):
    rc = policy["reclaim"]
    protected = {x.lower() for x in rc["exclude_names"]} | {
        "explorer.exe", "svchost.exe", "spoolsv.exe", "taskhostw.exe", "sihost.exe",
        "zcode.exe", "zcode-runtime-host.exe", "system", "registry"}
    try:
        pids = parse_pids(pids_arg)
    except Exception as e:
        print(json.dumps({"ok": False, "error": "bad pids: %s" % e}, ensure_ascii=False))
        return 1
    self_anc = set()
    try:
        p = psutil.Process(os.getpid())
        while p is not None and p.pid not in self_anc:
            self_anc.add(p.pid)
            try:
                p = p.parent()
            except Exception:
                break
    except Exception:
        pass
    results = []
    for pid in pids:
        entry = {"pid": pid, "killed": [], "skipped": []}
        try:
            root = psutil.Process(pid)
        except Exception:
            entry["skipped"].append("not_found")
            results.append(entry)
            continue
        listening = listening_pids()

        def has_protected_ancestor(proc):
            seen = set()
            cur = proc
            while cur is not None and cur.pid not in seen:
                seen.add(cur.pid)
                if cur.pid in self_anc or cur.pid <= 4 or cur.pid in listening:
                    return True
                try:
                    nm = (cur.name() or "").lower()
                except Exception:
                    nm = ""
                if nm in protected:
                    return True
                try:
                    cur = cur.parent()
                except Exception:
                    break
            return False
        try:
            tree = root.children(recursive=True) + [root]
        except Exception:
            tree = [root]
        targets = []
        for q in tree:
            try:
                nm = (q.name() or "").lower()
            except Exception:
                continue
            if has_protected_ancestor(q):
                entry["skipped"].append({"pid": q.pid, "name": nm, "why": "protected"})
                continue
            targets.append(q)
        freed = 0
        for q in targets:
            try:
                freed += q.memory_info().rss
            except Exception:
                pass
        if not dry:
            for q in targets:
                try:
                    q.terminate()
                except Exception:
                    pass
            gone, alive = psutil.wait_procs(targets, timeout=3)
            for q in alive:
                try:
                    q.kill()
                except Exception:
                    pass
            if alive:
                psutil.wait_procs(alive, timeout=2)
        entry["killed"] = [q.pid for q in targets]
        entry["freed_mb_est"] = int(freed >> 20)
        results.append(entry)
    rec = {"ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "mode": "cleanup-own",
           "dry_run": dry, "results": results}
    log_event(rec)
    print(json.dumps(rec, ensure_ascii=False, indent=1))
    return 0


def do_list(policy, dry):
    rc = policy["reclaim"]
    idle_s = get_idle_seconds()
    wins = visible_windows()
    cand = set(x.lower() for x in rc["browser_names"]) | set(x.lower() for x in rc["orphan_names"])
    procs = snapshot(cand)
    own = own_tree_pids()
    svc = listening_pids()
    bt, ot, notes = select_targets(procs, wins, idle_s, policy, own, time.time(), svc)
    bnames = {x.lower() for x in rc["browser_names"]}
    rec = {
        "ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "idle_s": round(idle_s, 1) if idle_s is not None else None,
        "browser_windows": {pid: wins[pid] for pid in wins if pid in procs and procs[pid]["name"].lower() in bnames},
        "browser_targets": [{"pid": p, "name": procs[p]["name"], "rss_mb": int(psutil.Process(p).memory_info().rss >> 20)} for p in bt if p in procs],
        "orphan_targets": [{"pid": p, "name": procs[p]["name"], "ppid": procs[p]["ppid"], "cmd": procs[p]["cmdline"][:100]} for p in ot if p in procs],
        "notes": notes,
        "dry_run": dry,
    }
    print(json.dumps(rec, ensure_ascii=False, indent=1))
    return 0


def main():
    ap = argparse.ArgumentParser(description="夜间任务启动内存修剪 / 结束进程清理")
    ap.add_argument("--start", action="store_true", help="修剪桌面浏览器(用户空闲时)与孤儿进程工作集")
    ap.add_argument("--cleanup-own", help="任务结束清理：传入本任务 PID 列表（逗号/空格分隔），杀进程树")
    ap.add_argument("--list", action="store_true", help="列出空闲/窗口/候选目标，不做修改")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--policy", default=DEFAULT_POLICY)
    ns = ap.parse_args()
    policy = load_policy(ns.policy)
    if ns.start:
        return do_start(policy, ns.dry_run)
    if ns.cleanup_own is not None:
        return do_cleanup_own(policy, ns.cleanup_own, ns.dry_run)
    if ns.list:
        return do_list(policy, ns.dry_run)
    ap.error("需指定 --start / --cleanup-own / --list 之一")
    return 1


if __name__ == "__main__":
    sys.exit(main())
