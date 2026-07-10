"""Diagnostic probe for the native-tool-calling 502 on the Neural Crypto router.

Observed error (2026-07-07):
  502 upstream_error: "split bridge auto tool calling requires decoder
  tool_call_parser support"

This talks to the router with the *raw* OpenAI SDK (bypassing our ModelClient)
so we can vary one request knob at a time — thinking on/off, tool_choice,
streaming, presence of tools — and see exactly which combination the router
rejects and with what status/message. Read-only benign probes; key never printed.

Usage:  python scripts/diagnose_tool_502.py   (reads .env)
"""
from __future__ import annotations

import os

import openai

BASE = os.environ.get("NOIR_BASE_URL", "https://api.oppyai.com/v1")
KEY = os.environ.get("NOIR_API_KEY", "")
MODEL = os.environ.get("NOIR_MODEL", "nemotron3-super")

sdk = openai.OpenAI(
    base_url=BASE, api_key=KEY or "unused",
    default_headers={"NOIR-API-KEY": KEY}, max_retries=0,
)

WEATHER_TOOL = [{
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get the current weather for a city.",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    },
}]
MSG = [{"role": "user", "content": "What's the weather in Tokyo? Use the tool."}]


def probe(name: str, **kwargs) -> None:
    body = dict(model=MODEL, messages=MSG, max_tokens=128, temperature=1.0, top_p=0.95)
    body.update(kwargs)
    stream = body.get("stream", False)
    try:
        resp = sdk.chat.completions.create(**body)
        if stream:
            chunks = list(resp)
            saw_tool = any(
                getattr(c.choices[0].delta, "tool_calls", None) for c in chunks if c.choices
            )
            print(f"  [OK]   {name}: streamed {len(chunks)} chunks, tool_calls_seen={saw_tool}")
        else:
            m = resp.choices[0].message
            tc = [t.function.name for t in (m.tool_calls or [])]
            print(f"  [OK]   {name}: finish={resp.choices[0].finish_reason} "
                  f"tool_calls={tc} content={ (m.content or '')[:40]!r}")
    except openai.APIStatusError as exc:
        msg = ""
        try:
            msg = exc.response.json().get("message", "")
        except Exception:
            msg = str(exc)[:160]
        print(f"  [ERR {exc.status_code}] {name}: {msg[:150]}")
    except Exception as exc:  # noqa: BLE001
        print(f"  [ERR]  {name}: {type(exc).__name__}: {str(exc)[:120]}")


def main() -> None:
    print("=" * 74)
    print(f"Tool-call 502 diagnosis  base={BASE}  model={MODEL}")
    print("=" * 74)

    print("\n-- baselines (no tools) --")
    probe("no-tools, thinking OFF",
          extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    probe("no-tools, thinking ON")

    print("\n-- tools present, varying tool_choice (thinking OFF) --")
    probe("tools, choice=auto (default)", tools=WEATHER_TOOL,
          extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    probe("tools, choice=none", tools=WEATHER_TOOL, tool_choice="none",
          extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    probe("tools, choice=required", tools=WEATHER_TOOL, tool_choice="required",
          extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    probe("tools, choice=explicit-fn", tools=WEATHER_TOOL,
          tool_choice={"type": "function", "function": {"name": "get_weather"}},
          extra_body={"chat_template_kwargs": {"enable_thinking": False}})

    print("\n-- tools present, thinking ON / low_effort --")
    probe("tools, choice=auto, thinking ON", tools=WEATHER_TOOL)
    probe("tools, choice=auto, low_effort", tools=WEATHER_TOOL,
          extra_body={"chat_template_kwargs": {"enable_thinking": True, "low_effort": True}})

    print("\n-- tools present, streaming --")
    probe("tools, choice=auto, stream", tools=WEATHER_TOOL, stream=True,
          extra_body={"chat_template_kwargs": {"enable_thinking": False}})

    print("=" * 74)


if __name__ == "__main__":
    main()
