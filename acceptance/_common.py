#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""双模型验收脚本共用工具：密钥读取、媒体转码、多模态消息构造、HTTP 调用。

安全约定：密钥只从环境变量或 ~/.config 读取；任何输出/异常都不得回显密钥。
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

HOME = os.path.expanduser("~")


def load_key(env_names: list[str], files: list[str]) -> str:
    for name in env_names:
        v = os.environ.get(name, "").strip()
        if v:
            return v
    for p in files:
        p = os.path.expanduser(p)
        try:
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    v = f.read().strip()
                if v:
                    return v
        except Exception:
            continue
    return ""


def ffmpeg_path() -> str:
    return shutil.which("ffmpeg") or r"C:\AI\music\ffmpeg\bin\ffmpeg.exe"


def to_mp3(src: str) -> str:
    """API 对 OGG 等格式不稳定；统一转 MP3 192k。已是 mp3 则原样返回。"""
    if src.lower().endswith(".mp3"):
        return src
    out = os.path.join(tempfile.gettempdir(), "dma_%s_%s.mp3" % (os.getpid(), int(time.time() * 1000)))
    r = subprocess.run(
        [ffmpeg_path(), "-y", "-i", src, "-codec:a", "libmp3lame", "-b:a", "192k", out],
        capture_output=True, text=True, timeout=180,
    )
    if r.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) == 0:
        raise RuntimeError("ffmpeg 音频转码失败: %s" % (r.stderr or "")[-400:])
    return out


def b64_file(path: str) -> str:
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


def image_mime(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".gif": "image/gif",
    }.get(ext, "image/png")


def _downscale_if_large(path: str, limit_mb: float = 8.0) -> str:
    """图片过大时用 ffmpeg 缩到长边 2048 并转 PNG，避免 API 10MB 限制。"""
    try:
        if os.path.getsize(path) <= limit_mb * 1024 * 1024:
            return path
    except OSError:
        return path
    out = os.path.join(tempfile.gettempdir(), "dma_%s_%s.png" % (os.getpid(), int(time.time() * 1000)))
    r = subprocess.run(
        [ffmpeg_path(), "-y", "-i", path,
         "-vf", "scale='min(2048,iw)':-2", "-frames:v", "1", out],
        capture_output=True, text=True, timeout=120,
    )
    return out if r.returncode == 0 and os.path.exists(out) else path


def build_messages(prompt: str, images: list[str], audios: list[str], extra_text: str = "") -> list[dict]:
    """按 OpenAI 兼容格式构造消息：媒体在前、文本在后。"""
    content: list[dict] = []
    for img in images:
        img = _downscale_if_large(img)
        content.append({
            "type": "image_url",
            "image_url": {"url": "data:%s;base64,%s" % (image_mime(img), b64_file(img))},
        })
    for au in audios:
        mp3 = to_mp3(au)
        content.append({
            "type": "input_audio",
            "input_audio": {
                "data": "data:audio/mp3;base64,%s" % b64_file(mp3),
                "format": "mp3",
            },
        })
        if mp3 != au:
            try:
                os.remove(mp3)
            except OSError:
                pass
    text = prompt if not extra_text else prompt + "\n\n" + extra_text
    content.append({"type": "text", "text": text})
    return [{"role": "user", "content": content}]


def post_json(url: str, key: str, body: dict, timeout: float = 120.0) -> tuple[int, str, float]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace"), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), time.time() - t0
    except Exception as e:
        return -1, repr(e), time.time() - t0


def get_json(url: str, key: str, timeout: float = 30.0) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return -1, repr(e)


def extract_content(payload: str) -> str:
    """兼容 content 为字符串或分段数组的返回。"""
    try:
        j = json.loads(payload)
    except Exception:
        return ""
    try:
        content = j["choices"][0]["message"]["content"]
    except Exception:
        return ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict):
                if isinstance(p.get("text"), str):
                    parts.append(p["text"])
            elif isinstance(p, str):
                parts.append(p)
        return "\n".join(parts).strip()
    return ""


def usage_of(payload: str) -> dict:
    try:
        return json.loads(payload).get("usage") or {}
    except Exception:
        return {}


def emit(obj: dict, as_json: bool, exit_code: int = 0) -> int:
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, indent=2))
    else:
        if obj.get("ok"):
            print(obj.get("content", ""))
        else:
            print("ERROR: %s\n%s" % (obj.get("error"), obj.get("detail", "")))
    return exit_code
