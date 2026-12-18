#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Token KPI 日报（token 纪律 2026-12-17 配套）。
只读查询 ZCode model_usage，输出近 N 天每日：总 token、DSF 折算成本(5元/亿)、
coding-plan 积分估算(GLM 系数+非峰50%+5.3F活动系数)、首包中位、5h 峰值积分、请求/turn。
用法: python token_kpi.py [--days 7] [--db PATH] [--quiet]
JSONL 追加: <home>\\bin\\tokenopt\\logs\\token-kpi.jsonl
"""
import argparse, collections, datetime, json, os, sqlite3, statistics, sys

DB_DEFAULT = r"<home>\.zcode\cli\db\db.sqlite"
OUT_DIR = r"<home>\bin\tokenopt\logs"
DSF_RMB_PER_1E8 = 5.0  # 用户口径: DeepSeek 5 元 / 1 亿 token
# GLM 积分系数 (input_noncache, cached, output)/10000；5.3-Flash 11-24~12-24 活动减半
COEF = {"GLM-5.3-Flash": (1.15, 0.28, 4.0), "GLM-5.4": (4.6, 1.1, 16), "GLM-5.3": (6.9, 1.7, 24)}

def is_peak(ts):
    dt = datetime.datetime.fromtimestamp(ts / 1000)
    return dt.weekday() < 5 and 14 <= dt.hour < 18

def day_bounds(days):
    today = datetime.date.today()
    for i in range(days - 1, -1, -1):
        d = today - datetime.timedelta(days=i)
        yield d, datetime.datetime(d.year, d.month, d.day).timestamp() * 1000, \
              datetime.datetime(d.year, d.month, d.day).timestamp() * 1000 + 86400000

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--db", default=DB_DEFAULT)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    cur = con.cursor()
    os.makedirs(OUT_DIR, exist_ok=True)
    out_lines = []
    print(f"{'date':10s} {'req':>6s} {'totTok':>10s} {'DSF元':>7s} {'GLM积分':>8s} {'首包中位k':>8s} {'5h峰值':>7s} {'req/turn':>8s}")
    for d, t0, t1 in day_bounds(a.days):
        row = cur.execute(
            "select count(*), sum(input_tokens), sum(output_tokens), sum(cache_read_input_tokens), sum(computed_total_tokens) "
            "from model_usage where started_at>=? and started_at<?", (t0, t1)).fetchone()
        n, tin, tout, tcr, ttot = row
        dsf = cur.execute("select sum(computed_total_tokens) from model_usage where provider_id='deepseek' and started_at>=? and started_at<?", (t0, t1)).fetchone()[0] or 0
        # GLM credits (coding-plan only, completed)
        credits = 0.0
        for ts_, md, i_, o_, cr_ in cur.execute(
                "select started_at, model_id, input_tokens, output_tokens, cache_read_input_tokens from model_usage "
                "where provider_id like '%individual-coding-plan%' and status='completed' and started_at>=? and started_at<?", (t0, t1)):
            c = COEF.get(md, (2.3, 0.56, 8.0))
            nc = max(0, (i_ or 0) - (cr_ or 0))
            v = (nc * c[0] + (cr_ or 0) * c[1] + (o_ or 0) * c[2]) / 10000.0
            credits += v * (1.0 if is_peak(ts_) else 0.5)
        firsts = [r[0] for r in cur.execute(
            "select m.input_tokens from model_usage m join session s on s.id=m.session_id "
            "where m.rowid in (select min(mu2.rowid) from model_usage mu2 where mu2.started_at>=? and mu2.started_at<? group by mu2.session_id) "
            "and s.task_type='interactive' and m.input_tokens is not null", (t0, t1)) if r[0]]
        p50 = statistics.median(firsts) / 1000 if firsts else 0
        # 5h rolling credits peak
        evs = cur.execute(
            "select started_at, model_id, input_tokens, output_tokens, cache_read_input_tokens from model_usage "
            "where provider_id like '%individual-coding-plan%' and status='completed' and started_at>=? and started_at<?", (t0, t1)).fetchall()
        events = []
        for ts_, md, i_, o_, cr_ in evs:
            c = COEF.get(md, (2.3, 0.56, 8.0))
            nc = max(0, (i_ or 0) - (cr_ or 0))
            events.append((ts_, (nc * c[0] + (cr_ or 0) * c[1] + (o_ or 0) * c[2]) / 10000.0 * (1.0 if is_peak(ts_) else 0.5)))
        peak5h = 0.0
        for ts0, _, _ in [(e[0], 0, 0) for e in events]:
            peak5h = max(peak5h, sum(v for t_, v in events if ts0 <= t_ < ts0 + 5 * 3600 * 1000))
        turns = cur.execute("select count(*), sum(model_request_count) from turn_usage where started_at>=? and started_at<?", (t0, t1)).fetchone()
        rpt = (turns[1] / turns[0]) if turns and turns[0] else 0
        rec = {"date": d.isoformat(), "requests": n or 0, "total_tokens": ttot or 0,
               "dsf_rmb": round(dsf / 1e8 * DSF_RMB_PER_1E8, 2), "glm_credits_est": round(credits),
               "first_packet_median_k": round(p50, 1), "peak_5h_credits": round(peak5h),
               "req_per_turn": round(rpt, 1)}
        out_lines.append(rec)
        print(f"{d} {n or 0:6d} {(ttot or 0)/1e6:10.1f}M {rec['dsf_rmb']:7.1f} {rec['glm_credits_est']:8d} {rec['first_packet_median_k']:8.1f} {rec['peak_5h_credits']:7d} {rec['req_per_turn']:8.1f}")
    with open(os.path.join(OUT_DIR, "token-kpi.jsonl"), "a", encoding="utf-8") as f:
        for r in out_lines:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    if not a.quiet:
        print(f"\n[ok] appended {len(out_lines)} lines -> {os.path.join(OUT_DIR, 'token-kpi.jsonl')}")

if __name__ == "__main__":
    sys.exit(main())
