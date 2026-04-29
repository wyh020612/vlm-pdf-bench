#!/usr/bin/env python3
"""
Unified provider verification using the OpenAI SDK.

Three providers, all expose OpenAI-compatible endpoints:
  - Doubao (ARK)   ->  ark.cn-beijing.volces.com/api/v3        latest seed-1-6
  - Qwen (DashScope) -> dashscope.aliyuncs.com/compatible-mode/v1   qwen3-vl-*
  - Gemini (Google) -> generativelanguage.googleapis.com/v1beta/openai/   gemini-3-pro-preview

Each is given the same tiny image + question. Prints model name, latency, output.
"""
from __future__ import annotations
import base64, os, time, sys
from pathlib import Path
from openai import OpenAI

# Load .env manually (no python-dotenv dep needed)
ENV = Path(__file__).resolve().parents[1] / ".env"
for line in ENV.read_text().splitlines():
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        os.environ[k.strip()] = v.strip()

# Same image for all providers (downloaded ahead of time)
TINY = Path("/tmp/tiny.png")
if not TINY.exists():
    import urllib.request
    urllib.request.urlretrieve(
        "https://upload.wikimedia.org/wikipedia/commons/thumb/a/a7/Camponotus_flavomarginatus_ant.jpg/240px-Camponotus_flavomarginatus_ant.jpg",
        TINY,
    )
B64 = base64.b64encode(TINY.read_bytes()).decode()
DATA_URL = f"data:image/jpeg;base64,{B64}"

PROVIDERS = [
    {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "OPENAI_API_KEY",
        "token_param": "max_completion_tokens",  # gpt-5.x rejects max_tokens
        "models": ["gpt-5.5"],                   # released 2026-04-23
    },
    {
        "label": "Gemini (Google)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "api_key_env": "GOOGLE_API_KEY",
        "token_param": "max_tokens",
        "models": ["gemini-3.1-pro-preview"],    # 2026-04
    },
    {
        "label": "Doubao (ARK)",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "api_key_env": "ARK_API_KEY",
        "token_param": "max_tokens",
        "models": ["doubao-seed-2-0-pro-260215"],  # Seed 2.0 Pro · ByteDance 旗舰
    },
    {
        "label": "Qwen (DashScope)",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "api_key_env": "DASHSCOPE_API_KEY",
        "token_param": "max_tokens",
        "models": ["qwen3-vl-plus-2025-12-19"],   # latest qwen3-vl variant (qwen3.6 not yet split into vl)
    },
]


def ask(client: OpenAI, model: str, prompt: str = "What single animal is in this picture? Reply in 5 English words.", token_param: str = "max_tokens"):
    t0 = time.time()
    kwargs = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": DATA_URL}},
            ],
        }],
        # Generous budget — thinking models (Gemini 3, Doubao Seed 2) burn most
        # of their tokens on reasoning before emitting output.
        token_param: 1500,
    }
    resp = client.chat.completions.create(**kwargs)
    dt = time.time() - t0
    msg = resp.choices[0].message.content
    usage = resp.usage
    return dt, msg, usage


def main():
    for p in PROVIDERS:
        api_key = os.environ.get(p["api_key_env"], "")
        if not api_key:
            print(f"[!] {p['label']}: no {p['api_key_env']} set, skipping")
            continue
        client = OpenAI(api_key=api_key, base_url=p["base_url"])
        print(f"=== {p['label']}  ({p['base_url']}) ===")
        for model in p["models"]:
            try:
                dt, msg, usage = ask(client, model, token_param=p.get("token_param", "max_tokens"))
                msg_short = msg.replace("\n", " ").strip()[:80] if msg else "(empty)"
                in_tok = getattr(usage, "prompt_tokens", "?")
                out_tok = getattr(usage, "completion_tokens", "?")
                print(f"  ✓ {model:42s} | {dt:5.2f}s | in={in_tok:>5} out={out_tok:>4} | {msg_short}")
            except Exception as e:
                print(f"  ✗ {model:42s} | ERROR: {type(e).__name__}: {str(e)[:140]}")
        print()


if __name__ == "__main__":
    main()
