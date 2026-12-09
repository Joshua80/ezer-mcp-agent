#!/usr/bin/env python3
"""Step 1 smoke test: verify native tool-calling against a local Ollama/vLLM server."""

import json
import os
import sys
import time
from openai import OpenAI


def main() -> int:
    base_url = os.getenv("LLM_BASE_URL", "http://localhost:11434/v1")
    api_key = os.getenv("LLM_API_KEY", "ollama")
    model = os.getenv("LLM_MODEL", "qwen3:4b")

    client = OpenAI(base_url=base_url, api_key=api_key)

    tools = [
        {
            "type": "function",
            "function": {
                "name": "list_my_jobs",
                "description": "List jobs owned by the currently authenticated Ezer recruiter.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "status": {
                            "type": "string",
                            "enum": ["ACTIVE", "CLOSED", "ALL"],
                            "description": "Filter by job status.",
                        }
                    },
                    "required": ["status"],
                },
            },
        }
    ]

    t0 = time.perf_counter()
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "system",
                "content": "You are the Ezer assistant. Call the appropriate tool when asked about jobs.",
            },
            {"role": "user", "content": "Show me all my active jobs."},
        ],
        tools=tools,
        tool_choice="auto",
        temperature=0,
    )
    elapsed = time.perf_counter() - t0

    msg = resp.choices[0].message
    tool_calls = msg.tool_calls or []
    print(f"Model: {model} @ {base_url} ({elapsed:.2f}s)")
    if not tool_calls:
        print("FAIL: Model did not emit a tool call. Content:", msg.content)
        return 1

    call = tool_calls[0]
    args = json.loads(call.function.arguments)
    print(f"PASS: Tool call emitted -> {call.function.name}({args})")
    if call.function.name != "list_my_jobs" or args.get("status") != "ACTIVE":
        print("WARN: Unexpected tool name or argument.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
