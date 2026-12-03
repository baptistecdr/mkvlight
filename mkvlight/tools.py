"""Running the external tools."""
from __future__ import annotations

import shutil
import subprocess

# Needed by every run; mkvpropre only after an encode (checked there).
REQUIRED_TOOLS = ("nvencc", "mediainfo", "mkvmerge", "dovi_tool")


class ToolError(Exception):
    pass


def missing_tools(tools: tuple[str, ...] = REQUIRED_TOOLS) -> list[str]:
    return [tool for tool in tools if not shutil.which(tool)]


def run(cmd: list[str]) -> str:
    """Run a tool and return its standard output; ToolError if it fails."""
    try:
        res = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace")
    except OSError as e:
        raise ToolError(f"{cmd[0]}: {e}") from e
    if res.returncode != 0:
        output = "\n".join(s.strip() for s in (res.stdout, res.stderr) if s.strip())
        tail = "\n".join(output.splitlines()[-5:])
        raise ToolError(f"{cmd[0]} failed (exit {res.returncode}): {tail}")
    return res.stdout


def run_live(cmd: list[str]) -> int:
    """Run a tool with its output on the terminal (NVEncC's progress); returns the exit code."""
    try:
        return subprocess.run(cmd).returncode
    except OSError as e:
        raise ToolError(f"{cmd[0]}: {e}") from e
