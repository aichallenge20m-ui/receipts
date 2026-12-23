"""MCP interop check: connect to `receipts mcp` with the official MCP Python SDK client and call every tool.

Dev-only; the SDK is not a Receipts dependency. Run in a scratch virtualenv:
    python3 -m venv /tmp/mcpsdk && /tmp/mcpsdk/bin/pip install mcp
    /tmp/mcpsdk/bin/python bench/mcp_interop.py /path/to/a/repo/with/a/locked/contract
Last run (2026-12-23): mcp 2.4.1, protocol 2025-11-25, all six tools OK, receipts_init rejected as unknown.
"""
import asyncio, json, os, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

REPO = sys.argv[1]


def g(o, *names):
    for n in names:
        if hasattr(o, n):
            return getattr(o, n)
    return None


async def main():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    python = os.environ.get("RECEIPTS_PYTHON", "python3")  # the interpreter that has Receipts
    params = StdioServerParameters(command=python, args=["-m", "receipts", "mcp", "--root", REPO],
                                   env={**os.environ, "PYTHONPATH": here})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as s:
            init = await s.initialize()
            info = g(init, "server_info", "serverInfo")
            print("protocol", g(init, "protocol_version", "protocolVersion"), "server", info.name, info.version)
            tools = await s.list_tools()
            print("tools", sorted(t.name for t in tools.tools))
            for name, args in [("receipts_status", {}), ("receipts_verify", {"claim": "Fixed add"}),
                               ("receipts_dod_preview", {"task": "Fix the crash"}),
                               ("receipts_checkpoint", {"note": "sdk"}), ("receipts_resume", {"checkpoint": "latest"}),
                               ("receipts_check", {}), ("receipts_check", {"file": "../../etc/passwd"})]:
                r = await s.call_tool(name, args)
                text = r.content[0].text.splitlines()[0] if r.content else ""
                print(f"{name:<22} isError={g(r, 'is_error', 'isError')!s:<5} structured={'yes' if g(r, 'structured_content', 'structuredContent') else 'no':<3} {text[:70]}")
            try:
                await s.call_tool("receipts_init", {})
                print("receipts_init: NO ERROR (unexpected)")
            except Exception as e:
                print("receipts_init rejected:", type(e).__name__, str(e)[:80])
            await s.send_ping()
            print("ping ok")

asyncio.run(main())
