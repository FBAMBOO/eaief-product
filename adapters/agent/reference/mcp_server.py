"""Official MCP stdio server bound at startup to one token, Core address, and fixed operation surface."""
from importlib.metadata import version
import importlib.util
import os
from pathlib import Path
import sys

from mcp.server.fastmcp import FastMCP

if version("mcp")!="1.30.0":raise RuntimeError("Unqualified MCP version")
module=importlib.util.spec_from_file_location("eaief_reference_sdk",Path(__file__).with_name("sdk.py"))
sdk=importlib.util.module_from_spec(module)
module.loader.exec_module(sdk)
client=sdk.HostClient(int(sys.argv[1]),os.environ["EAIEF_HOST_SESSION"],bridge=os.environ["EAIEF_HOST_BRIDGE"])
mcp=FastMCP("EAIEF local reference")


@mcp.tool()
def capabilities()->dict:
    """Read actual operation qualification for the current Core session."""
    return client.request()


@mcp.tool()
def invoke(operation:str,arguments:dict)->dict:
    """Request one registered local projection, checkpoint read, operation read, or handoff."""
    return client.request(operation,arguments)


if __name__=="__main__":mcp.run(transport="stdio")
