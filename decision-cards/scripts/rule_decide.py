# -*- coding: utf-8 -*-
"""规则决策卡调用器：硬门提示 + 决策模型主引擎 + 轻量云端 fallback + 决策日志。

用法:
  python rule_decide.py --list
  python rule_decide.py --show R07a_compute_target
  python rule_decide.py --card R07a_compute_target --state-file state.json [--out result.json]
  python rule_decide.py --card R07a_compute_target --state '{"task_summary":"..."}' --dry-run

环境变量:
  DECISION_MODEL_BASE_URL   覆盖主端点
  DECISION_MODEL_API_KEY    覆盖主引擎 key（默认读 provider_config.json bailian-token-plan）
  DECISION_FALLBACK_API_KEY 覆盖 fallback key（默认读 ~/.config/dashscope/api_key）
  DECISION_LOG_PATH         覆盖日志路径
仅标准库；不打印任何密钥。
"""
import argparse, hashlib, json, os, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
REG_PATH = HERE.parent / "references" / "decision_registry.json"
PROVIDER_CFG = Path(r"<home>\.zcode\v2\provider_config.json")
DASHSCOPE_KEY = Path(r"<home>\.config\dashscope\api_key")
LOG_DEFAULT = Path(r"<home>\.zcode\decision_log.jsonl")
SENSITIVE_KEYS = ("key", "token", "password", "passwd", "secret", "cookie", "auth")


def load_registry():
    return json.loads(REG_PATH.read_text(encoding="utf-8"))


def get_card(reg, cid):
    for c in reg.get("cards", []):
        if c["id"] == cid:
            return c
    raise SystemExit(f"card not found: {cid}")


def read_key_file(p):
    try:
        return Path(p).read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def primary_key():
    env = os.environ.get("DECISION_MODEL_API_KEY")
    if env:
        return env.strip()
    try:
        pc = json.loads(PROVIDER_CFG.read_text(encoding="utf-8"))
        rules = pc["config"]["providerConfigRules"]["providerRules"]
        for p in rules:
            if p.get("providerId") == "bailian-token-plan":
                return p["config"]["access"]["apiKey"].strip()
    except Exception:
        pass
    return ""


def fallback_key():
    env = os.environ.get("DECISION_FALLBACK_API_KEY")
    if env:
        return env.strip()
    return read_key_file(DASHSCOPE_KEY)


def sanitize(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if any(s in str(k).lower() for s in SENSITIVE_KEYS):
                out[k] = "***"
            else:
                out[k] = sanitize(v)
        return out
    if isinstance(obj, list):
        return [sanitize(x) for x in obj]
    if isinstance(obj, str) and len(obj) > 4000:
        return obj[:4000] + "...[truncated]"
    return obj


def post_json(url, key, payload, timeout=75):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Authorization", "Bearer " + key)
    req.add_header("Content-Type", "application/json")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            return True, time.time() - t0, json.loads(body)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:400]
        except Exception:
            pass
        return False, time.time() - t0, f"HTTP {e.code}: {detail}"
    except Exception as e:
        return False, time.time() - t0, f"{type(e).__name__}: {e}"


def call_decision_model(reg, state, questions):
    key = primary_key()
    if not key:
        return False, None, "no primary key (bailian-token-plan)"
    base = os.environ.get("DECISION_MODEL_BASE_URL") or reg["endpoint_primary"]
    payload = {"model": reg.get("model_primary", "decision-model"), "state": state, "questions": questions}
    ok, wall, j = post_json(base, key, payload)
    if not ok:
        return False, None, j
    if "answers" not in j:
        return False, None, f"unexpected response: {json.dumps(j, ensure_ascii=False)[:300]}"
    return True, j, None


def build_fallback_prompt(card, state):
    qs = card.get("questions") or {}
    lines = [
        "你是严格的结构化规则分类器。只依据下面给出的任务状态与每个问题的判定标准作答。",
        "只输出一个 JSON 对象，不要 markdown 代码块，不要解释。",
        "choice 输出选项名字符串；noul 输出 true/false；score 输出等级索引数字 0 到 N-1（0-based）。",
        "",
        "任务状态 state:",
        json.dumps(state, ensure_ascii=False)[:8000],
        "",
        "问题定义:",
    ]
    schema = {}
    for qid, q in qs.items():
        lines.append(f"- {qid} | type={q.get('type')} | instructions={q.get('instructions','')}")
        crit = q.get("criteria")
        if isinstance(crit, dict):
            lines.append("  criteria: " + " ; ".join(f"{k} = {v}" for k, v in crit.items()))
            if q.get("type") == "choice":
                schema[qid] = "<" + "|".join(crit.keys()) + ">"
            else:
                schema[qid] = "true|false"
        elif isinstance(crit, list):
            lines.append("  levels(0-based): " + " ; ".join(f"{i} = {v}" for i, v in enumerate(crit)))
            schema[qid] = f"number 0..{len(crit)-1}"
    lines.append("")
    lines.append("输出 JSON 字段与允许值: " + json.dumps(schema, ensure_ascii=False))
    return "\n".join(lines)


def parse_llm_json(text):
    s = (text or "").strip()
    if s.startswith("```"):
        s = s.strip("`")
        if s.startswith("json"):
            s = s[4:].strip()
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("no JSON object in reply: " + s[:200])
    return json.loads(s[i:j + 1])


def normalize_answers(card, parsed):
    qs = card.get("questions") or {}
    out = {}
    errors = []
    for qid, q in qs.items():
        if qid not in parsed:
            errors.append(f"missing {qid}")
            continue
        val = parsed[qid]
        typ = q.get("type")
        crit = q.get("criteria")
        if typ == "choice":
            val = str(val).strip()
            if isinstance(crit, dict) and val not in crit:
                errors.append(f"{qid}={val!r} not in choices")
                continue
            out[qid] = {"type": "choice", "choice": val, "confidence": None, "probabilities": None}
        elif typ == "noul":
            if isinstance(val, bool):
                b = val
            elif isinstance(val, (int, float)):
                b = bool(val)
            elif str(val).strip().lower() in ("true", "yes", "1", "是"):
                b = True
            elif str(val).strip().lower() in ("false", "no", "0", "否"):
                b = False
            else:
                errors.append(f"{qid}={val!r} not bool")
                continue
            out[qid] = {"type": "noul", "noul": 1.0 if b else 0.0, "confidence": None}
        elif typ == "score":
            try:
                f = float(val)
            except Exception:
                errors.append(f"{qid}={val!r} not number")
                continue
            n = len(crit) if isinstance(crit, list) else 0
            if n and (f < 0 or f > n - 1):
                errors.append(f"{qid}={val!r} out of 0..{n-1}")
                continue
            out[qid] = {"type": "score", "score": f, "confidence": None}
    if errors:
        raise ValueError("; ".join(errors))
    return out


def call_fallback(reg, card, state):
    key = fallback_key()
    if not key:
        return False, None, "no fallback key (dashscope api_key)"
    base = reg.get("fallback_base_url", "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/")
    model = os.environ.get("DECISION_FALLBACK_MODEL") or reg.get("fallback_model", "qwen3.8-flash")
    prompt = build_fallback_prompt(card, state)
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a strict JSON classifier. Output only valid JSON."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0,
        "max_tokens": 600,
        "enable_thinking": False,
    }
    ok, wall, j = post_json(base + "/chat/completions", key, payload, timeout=90)
    if not ok:
        return False, None, j
    try:
        text = j["choices"][0]["message"]["content"]
        parsed = parse_llm_json(text)
        answers = normalize_answers(card, parsed)
    except Exception as e:
        return False, None, f"fallback parse error: {e}; raw={json.dumps(j, ensure_ascii=False)[:300]}"
    return True, {"answers": answers, "usage": j.get("usage", {}), "latency_ms": round(wall * 1000, 1), "model": model}, None


def log_decision(reg, card, state, result, truth=None):
    p = Path(os.environ.get("DECISION_LOG_PATH", str(LOG_DEFAULT)))
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        line = {
            "ts": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
            "registry_version": reg.get("version"),
            "card": card["id"],
            "mode": card.get("mode"),
            "engine": result.get("engine"),
            "model": result.get("model"),
            "state_sha256": hashlib.sha256(json.dumps(state, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16],
            "state": sanitize(state),
            "answers": result.get("answers"),
            "latency_ms": result.get("latency_ms"),
            "input_tokens": (result.get("usage") or {}).get("input_tokens"),
            "error": result.get("error"),
        }
        if truth is not None:
            line["truth"] = truth
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except Exception:
        pass


def main():
    ap = argparse.ArgumentParser(description="Rule decision card runner")
    ap.add_argument("--list", action="store_true", help="list cards and coverage")
    ap.add_argument("--show", metavar="CARD", help="show one card definition")
    ap.add_argument("--card", help="card id to run")
    ap.add_argument("--state", help="state JSON string")
    ap.add_argument("--state-file", help="state JSON file path")
    ap.add_argument("--out", help="write result JSON to file")
    ap.add_argument("--dry-run", action="store_true", help="print prepared request, no network/log")
    ap.add_argument("--engine", choices=["auto", "decision", "qwen"], default="auto")
    ap.add_argument("--truth", help="optional truth JSON for calibration log")
    args = ap.parse_args()

    reg = load_registry()
    if args.list:
        print("version:", reg.get("version"))
        for c in reg.get("cards", []):
            print(f"- {c['id']} [{c.get('mode')}] {c.get('title')}")
        print("\ncoverage:")
        for cov in reg.get("coverage", []):
            print(f"- {cov['rule']} -> {','.join(cov.get('cards') or []) or 'none'} ({cov.get('mode')})")
        return

    if args.show:
        print(json.dumps(get_card(reg, args.show), ensure_ascii=False, indent=2))
        return

    if not args.card:
        ap.error("need --card, --list or --show")
    card = get_card(reg, args.card)

    state = {}
    if args.state_file:
        state = json.loads(Path(args.state_file).read_text(encoding="utf-8"))
    elif args.state:
        state = json.loads(args.state)
    elif card.get("mode") == "deterministic_only":
        state = {}
    else:
        ap.error("need --state or --state-file")

    if card.get("mode") == "deterministic_only":
        res = {
            "card": card["id"], "mode": card.get("mode"), "engine": "deterministic_rule",
            "status": "no_model_call", "deterministic_criteria": card.get("deterministic_criteria", []),
            "precedence": card.get("precedence", ""),
        }
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    if args.dry_run:
        if args.engine in ("auto", "decision"):
            payload = {"model": reg.get("model_primary", "decision-model"), "state": state, "questions": card.get("questions", {})}
        else:
            payload = {"model": reg.get("fallback_model", "qwen3.8-flash"), "prompt": build_fallback_prompt(card, state)}
        print(json.dumps({
            "card": card["id"], "mode": card.get("mode"), "precedence": card.get("precedence", ""),
            "deterministic_gates": card.get("deterministic_gates", []), "state_fields": card.get("state_fields", []),
            "prepared_request": payload,
        }, ensure_ascii=False, indent=2))
        return

    answers = None
    usage = {}
    latency_ms = None
    engine = None
    err = None
    model_used = None

    if args.engine in ("auto", "decision"):
        ok, j, e = call_decision_model(reg, state, card.get("questions", {}))
        if ok:
            answers = j.get("answers")
            usage = j.get("usage", {})
            latency_ms = j.get("latency_ms")
            engine = "decision-model"
            model_used = reg.get("model_primary", "decision-model")
        else:
            err = str(e)
            if args.engine == "decision":
                answers = None

    if answers is None and args.engine in ("auto", "qwen"):
        ok2, j2, e2 = call_fallback(reg, card, state)
        if ok2:
            answers = j2["answers"]
            usage = j2.get("usage", {})
            latency_ms = j2.get("latency_ms")
            engine = "qwen3.8-flash-fallback"
            model_used = j2.get("model", reg.get("fallback_model"))
            if err:
                engine += " (primary_failed)"
        else:
            err = (err + " | " if err else "") + str(e2)

    result = {
        "card": card["id"],
        "title": card.get("title"),
        "mode": card.get("mode"),
        "precedence": card.get("precedence", ""),
        "deterministic_gates": card.get("deterministic_gates", []),
        "engine": engine,
        "model": model_used,
        "answers": answers,
        "action_mapping": card.get("action_mapping", {}),
        "confidence_policy": card.get("confidence_policy") or reg.get("confidence_policy", {}),
        "fallback": card.get("fallback", ""),
        "usage": usage,
        "latency_ms": latency_ms,
        "error": err,
        "calibration": {"confidence_available": engine == "decision-model", "auto_pass_allowed": False,
                        "note": "未校准前仅作建议；需 >=30 条标注样本 ECE<=0.15 才可自动放行"},
    }
    if args.truth:
        try:
            result["truth"] = json.loads(args.truth)
        except Exception:
            result["truth"] = args.truth

    txt = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(txt, encoding="utf-8")
    print(txt)
    log_decision(reg, card, state, result, truth=result.get("truth"))
    if result["answers"] is None:
        sys.exit(2)


if __name__ == "__main__":
    main()
