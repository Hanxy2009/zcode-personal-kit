# -*- coding: utf-8 -*-
"""决策模型置信度校准验收：读取带标签样本 JSONL，输出 ECE 与是否达标。

输入 JSONL 每行至少含:
  {"confidence": 0.93, "correct": true}
或
  {"confidence": 0.93, "pred": "exam_typeset", "truth": "exam_typeset"}
可选 "card": "R07a_compute_target" 用于按卡统计。

用法:
  python ece_check.py labels.jsonl [--bins 10] [--min-samples 30] [--max-ece 0.15] [--card ID]
"""
import argparse, json, sys
from collections import defaultdict


def load_rows(path, card=None):
    rows = []
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except Exception:
            continue
        if card and r.get("card") != card and r.get("card_id") != card:
            continue
        conf = r.get("confidence", r.get("conf"))
        if conf is None:
            continue
        try:
            conf = float(conf)
        except Exception:
            continue
        if "correct" in r:
            correct = bool(r["correct"])
        elif "pred" in r and "truth" in r:
            correct = r["pred"] == r["truth"]
        else:
            continue
        if 0.0 <= conf <= 1.0:
            rows.append((conf, correct))
    return rows


def compute_ece(rows, bins=10):
    n = len(rows)
    if n == 0:
        return None, []
    buckets = defaultdict(list)
    for conf, correct in rows:
        idx = min(int(conf * bins), bins - 1)
        buckets[idx].append((conf, 1.0 if correct else 0.0))
    ece = 0.0
    detail = []
    for idx in range(bins):
        arr = buckets.get(idx, [])
        if not arr:
            detail.append({"bin": idx, "n": 0, "avg_conf": None, "acc": None})
            continue
        avg_conf = sum(x[0] for x in arr) / len(arr)
        acc = sum(x[1] for x in arr) / len(arr)
        ece += (len(arr) / n) * abs(acc - avg_conf)
        detail.append({"bin": idx, "n": len(arr), "avg_conf": round(avg_conf, 4), "acc": round(acc, 4)})
    return ece, detail


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--bins", type=int, default=10)
    ap.add_argument("--min-samples", type=int, default=30)
    ap.add_argument("--max-ece", type=float, default=0.15)
    ap.add_argument("--card", default=None)
    args = ap.parse_args()

    rows = load_rows(args.file, args.card)
    ece, detail = compute_ece(rows, args.bins)
    n = len(rows)
    passed = bool(ece is not None and n >= args.min_samples and ece <= args.max_ece)
    out = {
        "file": args.file,
        "card": args.card,
        "n": n,
        "ece": None if ece is None else round(ece, 4),
        "bins": detail,
        "threshold": {"min_samples": args.min_samples, "max_ece": args.max_ece},
        "auto_pass_allowed": passed,
        "note": "PASS 才允许按 confidence 阈值自动放行；否则仅用于预筛/低置信升级。" if not passed else "校准达标，可按卡片阈值启用自动放行；高风险仍保留人工/强模型。",
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
