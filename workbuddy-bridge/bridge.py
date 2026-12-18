# -*- coding: utf-8 -*-
"""统一移动网关 v3：WorkBuddy 混元 Hy4 flash 免费池 + <upstream> 性价比模型。

- 监听 127.0.0.1:18830，OpenAI 兼容。
- model=hy4flash-free -> codebuddy-lowmem 免费池（真流式 stream-json + 增量转发）。
- model=8s/<id>      -> 转发 https://<upstream>.com/v1（key 只在 wu-box）。

v3 修复（2026-12-18）：
- v2 伪流式（CLI 跑完才吐 chunk）导致客户端流空转看门狗杀请求 -> "Model request failed"。
- v3 用 --output-format stream-json --include-partial-messages 逐 token 转发；
  排队/思考期每 10s 发空 delta 心跳，首字节 <1s。
- 全局 LOCK 改信号量并发（max_concurrent，默认 2），队列上限 max_queue（默认 6），
  超限快速 503 + Retry-After，不再无限排队。
- 客户端断连即杀 CLI 进程，省免费池额度。
- Bearer token 来自 bridge_config.json；/health 免鉴权。
"""
import json, os, shutil, subprocess, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
CFG_PATH = BASE / "bridge_config.json"
CFG = json.loads(CFG_PATH.read_text(encoding="utf-8")) if CFG_PATH.exists() else {}
TOKENS = set(CFG.get("tokens") or [])
EIGHT_KEY_FILE = CFG.get("eight_key_file") or r"<home>\.config\wky\<upstream>_key.txt"
EIGHT_BASE = (CFG.get("eight_base") or "https://<upstream>.com/v1").rstrip("/")
EIGHT_PREFIX = CFG.get("eight_prefix") or "8s/"
MODELS_CACHE = BASE / "<upstream>_models.json"

HOST, PORT = "127.0.0.1", 18830
NODE = shutil.which("node") or r"C:\Program Files\nodejs\node.exe"
SCRIPT = r"<home>\AppData\Roaming\npm\node_modules\@tencent-ai\codebuddy-code\bin\codebuddy-lowmem"
MODEL = "hy4flash-free"
FALLBACKS = ["hy4flash", "hy4std"]
LOG = BASE / "bridge.log"
MAX_CONCURRENT = int(CFG.get("max_concurrent") or 2)
MAX_QUEUE = int(CFG.get("max_queue") or 6)
QUEUE_WAIT_S = int(CFG.get("queue_wait_s") or 120)
CLI_TIMEOUT_S = int(CFG.get("cli_timeout_s") or 300)
HEARTBEAT_S = int(CFG.get("heartbeat_s") or 10)
SEM = threading.Semaphore(MAX_CONCURRENT)
QLOCK = threading.Lock()
WAITING = 0


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def eight_key():
    return Path(EIGHT_KEY_FILE).read_text(encoding="utf-8").strip()


def load_eight_models():
    try:
        req = urllib.request.Request(EIGHT_BASE + "/models", headers={"Authorization": "Bearer " + eight_key()})
        r = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8"))
        ids = sorted(m.get("id") for m in r.get("data", []) if m.get("id"))
        if ids:
            MODELS_CACHE.write_text(json.dumps(ids, ensure_ascii=False, indent=1), encoding="utf-8")
            return ids
    except Exception as e:
        log(f"<upstream> models fetch fail: {type(e).__name__} {str(e)[:120]}")
    try:
        return json.loads(MODELS_CACHE.read_text(encoding="utf-8"))
    except Exception:
        return []


EIGHT_MODELS = load_eight_models()


def flatten(messages):
    parts = []
    for m in messages or []:
        role = (m.get("role") or "user").lower()
        content = m.get("content") or ""
        if isinstance(content, list):
            content = "\n".join(c.get("text", "") for c in content
                                if isinstance(c, dict) and c.get("type") == "text")
        content = str(content).strip()
        if not content:
            continue
        if role == "system":
            parts.append("系统指令：\n" + content)
        elif role == "assistant":
            parts.append("上一轮助手回答：\n" + content)
        else:
            parts.append(content)
    return "\n\n".join(parts).strip()


def stream_cli(prompt, model, timeout=CLI_TIMEOUT_S):
    """跑 codebuddy CLI（stream-json+partial），逐事件产出：
    {"type":"delta","text":...} / {"type":"done","ok":bool,"result":...,"usage":...,"cost":...}
    出错时产出 done ok=False（error）。"""
    cmd = [NODE, "--optimize-for-size", "--max-semi-space-size=2", SCRIPT,
           "-p", "--model", model, "--max-turns", "1", "--tools", "",
           "--output-format", "stream-json", "--include-partial-messages", "--verbose",
           prompt]
    t0 = time.time()
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace")
    except Exception as e:
        return {"ok": False, "error": f"spawn: {type(e).__name__} {str(e)[:200]}",
                "model": model, "duration": 0, "usage": {}, "cost_usd": None}
    killer = threading.Timer(timeout, proc.kill)
    killer.daemon = True
    killer.start()
    got_text = False
    result_text, usage, cost, is_error, err = "", {}, None, False, ""
    try:
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except Exception:
                continue
            t = e.get("type")
            if t == "stream_event":
                ev = e.get("event") or {}
                et = ev.get("type")
                if et == "content_block_start":
                    cb = ev.get("content_block") or {}
                    if cb.get("type") == "text" and not got_text:
                        got_text = True
                elif et == "content_block_delta":
                    d = ev.get("delta") or {}
                    if d.get("type") in ("text_delta", "text") and d.get("text"):
                        got_text = True
                        yield {"type": "delta", "text": d["text"]}
            elif t == "assistant":
                # 兜底：未收到增量时从完整 assistant 消息提取
                if not got_text:
                    blocks = (e.get("message") or {}).get("content") or []
                    txt = "\n".join(b.get("text", "") for b in blocks
                                    if isinstance(b, dict) and b.get("type") == "text")
                    if txt.strip():
                        got_text = True
                        yield {"type": "delta", "text": txt}
            elif t == "result":
                result_text = e.get("result") or result_text
                usage = e.get("usage") or usage
                cost = e.get("total_cost_usd")
                is_error = bool(e.get("is_error"))
                if is_error and not result_text:
                    err = "is_error result"
    except Exception as ex:
        err = f"{type(ex).__name__}: {str(ex)[:200]}"
    finally:
        killer.cancel()
        try:
            proc.stdout.close()
        except Exception:
            pass
        try:
            rc = proc.wait(timeout=5)
        except Exception:
            proc.kill()
            rc = proc.poll()
    dur = round(time.time() - t0, 2)
    ok = (not is_error) and (got_text or bool(result_text.strip())) and rc == 0
    if not ok and not err:
        err = f"rc={rc} got_text={got_text}"
    yield {"type": "done", "ok": ok, "result": result_text, "usage": usage,
           "cost_usd": cost, "model": model, "duration": dur, "error": err}


class SseWriter:
    """SSE 写助手：多线程安全（心跳线程 + 主转发线程共用）。"""

    def __init__(self, handler, cid, model_id):
        self.h = handler
        self.cid = cid
        self.model_id = model_id
        self.wlock = threading.Lock()
        self.stop = threading.Event()

    def raw(self, s):
        with self.wlock:
            self.h.wfile.write(s.encode("utf-8"))
            self.h.wfile.flush()

    def chunk(self, delta, finish=None, usage=None):
        payload = {"id": self.cid, "object": "chat.completion.chunk",
                   "created": int(time.time()), "model": self.model_id,
                   "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        if usage is not None:
            payload["usage"] = usage
        self.raw("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n")

    def heartbeat(self):
        while not self.stop.wait(HEARTBEAT_S):
            try:
                self.chunk({})
            except Exception:
                return


def run_workbuddy(body, prompt, stream, w=None):
    """带降级链跑免费池。stream=True 时经由 w (SseWriter) 边跑边吐。
    返回 dict(ok, content, usage, cost, model, duration, error, attempts)。"""
    errors, attempts = [], []
    emitted_any = False
    content = ""
    last = {}
    for model in [MODEL] + FALLBACKS:
        cur = ""
        try:
            for ev in stream_cli(prompt, model):
                if ev["type"] == "delta":
                    cur += ev["text"]
                    if stream:
                        w.chunk({"content": ev["text"]})
                        emitted_any = True
                else:
                    last = ev
                    attempts.append(f"{model}:{'ok' if ev.get('ok') else 'fail'}"
                                    f"({ev.get('duration')}s)")
                    if ev.get("usage"):
                        pt = int(ev["usage"].get("input_tokens") or 0)
                        ct = int(ev["usage"].get("output_tokens") or 0)
                        last["_pt"], last["_ct"] = pt, ct
        except Exception as ex:
            last = {"ok": False, "error": f"{type(ex).__name__}: {str(ex)[:200]}",
                    "model": model, "duration": 0}
            attempts.append(f"{model}:exc")
        if cur.strip() or (last.get("ok") and (last.get("result") or "").strip()):
            content = cur if cur.strip() else last.get("result", "")
            log(f"wb model={model} ok=True dur={last.get('duration')}s "
                f"cost={last.get('cost_usd')} in_chars={len(prompt)} out_chars={len(content)} "
                f"attempts={';'.join(attempts)} err=")
            return {"ok": True, "content": content, "usage": last.get("usage") or {},
                    "cost_usd": last.get("cost_usd"), "model": model,
                    "duration": last.get("duration"), "error": "", "attempts": attempts}
        if emitted_any and stream:
            # 已向客户端吐过字，无法干净降级
            log(f"wb model={model} ok=False midstream in_chars={len(prompt)} "
                f"err={str(last.get('error'))[:120]} attempts={';'.join(attempts)}")
            return {"ok": False, "content": cur, "usage": {}, "cost_usd": None,
                    "model": model, "duration": last.get("duration"),
                    "error": last.get("error") or "stream broke mid-response",
                    "attempts": attempts}
        errors.append(f"{model}: {last.get('error')}")
        log(f"wb model={model} ok=False dur={last.get('duration')}s in_chars={len(prompt)} "
            f"err={str(last.get('error'))[:120]} attempts={';'.join(attempts)}")
    return {"ok": False, "content": "", "usage": {}, "cost_usd": None, "model": MODEL,
            "duration": 0, "error": " | ".join(errors)[:800], "attempts": attempts}


def eight_request(body, raw_model, timeout=180):
    b = dict(body)
    b["model"] = raw_model
    data = json.dumps(b, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(EIGHT_BASE + "/chat/completions", data=data,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + eight_key()})
    t0 = time.time()
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        return {"ok": True, "resp": r, "duration": round(time.time() - t0, 2), "model": raw_model}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:800]
        return {"ok": False, "status": e.code, "error": detail,
                "duration": round(time.time() - t0, 2), "model": raw_model}
    except Exception as e:
        return {"ok": False, "status": 502, "error": f"{type(e).__name__}: {str(e)[:300]}",
                "duration": round(time.time() - t0, 2), "model": raw_model}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _auth(self):
        h = self.headers.get("Authorization") or ""
        tok = h[7:].strip() if h.lower().startswith("bearer ") else ""
        return (not TOKENS) or (tok in TOKENS)

    def _send(self, code, obj, ctype="application/json", extra=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = self.path.rstrip("/")
        if p == "/health":
            with QLOCK:
                self._send(200, {"ok": True, "service": "workbuddy-bridge", "version": 3,
                                 "models": 1 + len(EIGHT_MODELS), "workbuddy": MODEL,
                                 "max_concurrent": MAX_CONCURRENT, "busy": MAX_CONCURRENT - SEM._value,
                                 "waiting": WAITING,
                                 "eight_models": len(EIGHT_MODELS), "eight_base": EIGHT_BASE})
            return
        if not self._auth():
            self._send(401, {"error": {"message": "invalid token"}})
            return
        if p in ("/v1/models", "/models"):
            data = [{"id": MODEL, "object": "model", "owned_by": "workbuddy"}]
            data += [{"id": EIGHT_PREFIX + m, "object": "model", "owned_by": "<upstream>"}
                     for m in EIGHT_MODELS]
            self._send(200, {"object": "list", "data": data})
        else:
            self._send(404, {"error": {"message": "not found"}})

    def do_POST(self):
        p = self.path.rstrip("/")
        if p not in ("/v1/chat/completions", "/chat/completions"):
            self._send(404, {"error": {"message": "not found"}})
            return
        if not self._auth():
            self._send(401, {"error": {"message": "invalid token"}})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n).decode("utf-8", "replace") or "{}")
        except Exception as e:
            self._send(400, {"error": {"message": f"bad json: {e}"}})
            return
        model = str(body.get("model") or MODEL)
        if model.startswith(EIGHT_PREFIX):
            raw_model = model[len(EIGHT_PREFIX):]
            r = eight_request(body, raw_model, timeout=180)
            if not r.get("ok"):
                log(f"8s model={raw_model} FAIL status={r.get('status')} dur={r.get('duration')}s err={str(r.get('error'))[:120]}")
                self._send(int(r.get("status") or 502), {"error": {"message": "<upstream> upstream failed",
                                                                  "detail": r.get("error")}})
                return
            up = r["resp"]
            if body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    while True:
                        chunk = up.read(4096)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    log(f"8s model={raw_model} stream ok dur={r.get('duration')}s")
                except Exception as ex:
                    log(f"8s model={raw_model} stream broken {type(ex).__name__} dur={r.get('duration')}s")
                return
            try:
                data = json.loads(up.read().decode("utf-8", "replace"))
            except Exception as e:
                self._send(502, {"error": {"message": f"<upstream> bad json: {e}"}})
                return
            self._send(200, data)
            log(f"8s model={raw_model} ok dur={r.get('duration')}s")
            return

        # ---- WorkBuddy free pool（信号量限并发，超队快速拒绝）----
        prompt = flatten(body.get("messages") or [])
        if not prompt:
            self._send(400, {"error": {"message": "empty messages"}})
            return
        global WAITING
        stream = bool(body.get("stream"))
        cid = "chatcmpl-wb-" + str(int(time.time() * 1000))
        w = None
        hb = None
        t0 = time.time()
        if stream:
            # 先开流+心跳再排队：客户端首字节恒 <1s，排队期也有字节，看门狗不会杀
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            w = SseWriter(self, cid, MODEL)
            w.chunk({"role": "assistant"})
            hb = threading.Thread(target=w.heartbeat, daemon=True)
            hb.start()
        with QLOCK:
            if WAITING >= MAX_QUEUE:
                busy = True
            else:
                WAITING += 1
                busy = False
        if not busy:
            acquired = SEM.acquire(timeout=QUEUE_WAIT_S)
            with QLOCK:
                WAITING -= 1
        else:
            acquired = False
        try:
            if not acquired:
                msg = "workbuddy bridge busy, retry later"
                log(f"wb reject busy waiting={WAITING} wait={round(time.time()-t0,1)}s in_chars={len(prompt)}")
                if stream:
                    w.raw("data: " + json.dumps({"error": {"message": msg, "type": "busy"}},
                                                ensure_ascii=False) + "\n\n")
                    w.raw("data: [DONE]\n\n")
                else:
                    self._send(503, {"error": {"message": msg}}, extra={"Retry-After": "30"})
                return
            if stream:
                try:
                    r = run_workbuddy(body, prompt, stream=True, w=w)
                    w.chunk({}, "stop",
                            usage={"prompt_tokens": int(r.get("usage", {}).get("input_tokens") or 0),
                                   "completion_tokens": int(r.get("usage", {}).get("output_tokens") or 0),
                                   "total_tokens": int(r.get("usage", {}).get("input_tokens") or 0)
                                                   + int(r.get("usage", {}).get("output_tokens") or 0)})
                    w.raw("data: [DONE]\n\n")
                    log(f"wb stream done ok={r.get('ok')} fb={round(time.time()-t0,1)}s "
                        f"model={r.get('model')} in_chars={len(prompt)} err={str(r.get('error'))[:100]}")
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    log(f"wb stream client-disconnect fb={round(time.time()-t0,1)}s in_chars={len(prompt)}")
                finally:
                    w.stop.set()
            else:
                r = run_workbuddy(body, prompt, stream=False)
                if not r.get("ok"):
                    self._send(502, {"error": {"message": "workbuddy bridge failed",
                                              "detail": r.get("error")}})
                    return
                usage = r.get("usage") or {}
                pt = int(usage.get("input_tokens") or 0)
                ct = int(usage.get("output_tokens") or 0)
                self._send(200, {
                    "id": cid, "object": "chat.completion", "created": int(time.time()),
                    "model": r.get("model") or MODEL,
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": r.get("content")},
                                 "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct},
                    "workbuddy": {"cost_usd": r.get("cost_usd"), "duration_s": r.get("duration"),
                                  "model": r.get("model")},
                })
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            log(f"wb client-disconnect in_chars={len(prompt)}")
        finally:
            if acquired:
                SEM.release()

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    log(f"START v3 host={HOST} port={PORT} wb={MODEL} conc={MAX_CONCURRENT} "
        f"queue={MAX_QUEUE} 8s={len(EIGHT_MODELS)} tokens={len(TOKENS)}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
