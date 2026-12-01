"""Use normal Claude Code MCP configuration and its documented model-free health commands."""
import json
import os
from pathlib import Path
import subprocess

os.setgroups([])
os.setgid(61342)
os.setuid(61342)
os.chdir("/work")
commands=[
    ["--version"],
    ["mcp","add","--scope","local","--transport","stdio","eaief","--","/usr/bin/python3","-I","-B","/stdio.py","relay"],
    ["mcp","list"],
    ["mcp","get","eaief"]]
rows=[]
for cmd in commands:
    result=subprocess.run(["/tool/claude",*cmd],text=True,capture_output=True,timeout=40)
    rows.append(dict(args=cmd,code=result.returncode,stdout=result.stdout,stderr=result.stderr))
print(json.dumps(dict(uid=os.getuid(),routes=Path("/proc/net/route").read_text(),commands=rows)))
