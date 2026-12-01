"""Drive the official MCP client in its qualified, separately isolated interpreter."""
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    source=json.load(sys.stdin)
    params=StdioServerParameters(command=sys.executable,args=["-I","-B",str(Path(source["server"]).resolve()),str(source["port"])],
                                 env={"PYTHONUTF8":"1","DO_NOT_TRACK":"1","EAIEF_HOST_SESSION":source["credential"],
                                      "EAIEF_HOST_BRIDGE":source["bridge"]})
    async with stdio_client(params) as (r,w),ClientSession(r,w) as session:
        hello=await session.initialize()
        available=await session.list_tools()
        result={"protocol":hello.protocolVersion,"server":hello.serverInfo.name,"tools":[t.name for t in available.tools],"calls":[]}
        for call in source["calls"]:
            reply=await session.call_tool(call["name"],call["arguments"])
            if reply.isError:
                result["calls"].append({"status":"unavailable"})
            elif reply.structuredContent is not None:
                result["calls"].append(reply.structuredContent)
            else:
                result["calls"].append(json.loads(reply.content[0].text))
    print(json.dumps(result))


if __name__=="__main__":asyncio.run(main())
