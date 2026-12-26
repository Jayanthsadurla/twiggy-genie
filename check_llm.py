"""Ask the model one tiny question and show exactly what happens.

Run: python check_llm.py
"""
import asyncio
import time

from app import agent, config

TOOL = {"type": "function", "function": {
    "name": "search", "description": "Search for food",
    "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}}


async def main():
    print("URL:  ", config.LLM_BASE_URL)
    print("Model:", config.LLM_MODEL)
    print("Key:  ", "set" if config.LLM_API_KEY else "MISSING")
    started = time.time()
    try:
        reply, _ = await agent.call_llm([{"role": "user", "content": "Find me biryani"}], [TOOL])
        print("OK. Tool call:" if reply.get("tool_calls") else "OK, but no tool call:", reply)
    except RuntimeError as error:
        print("FAILED:", error)
    print(f"Took {time.time() - started:.1f} seconds")


asyncio.run(main())
