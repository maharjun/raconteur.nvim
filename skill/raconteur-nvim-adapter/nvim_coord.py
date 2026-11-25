#!/usr/bin/env python3
"""Drive the user's Neovim through its --listen socket.

    nvim_coord.py ping                      print Neovim's current directory
    nvim_coord.py open FILE [LINE]          open FILE at LINE in the user's window
    nvim_coord.py qf --title T < entries    load a quickfix list and jump to the first entry

Entries on stdin are one per line, `PATH:LINE: text`; relative paths resolve against the
current directory. The socket defaults to /tmp/<worktree>.sock, where <worktree> is the
basename of the worktree; --socket overrides it. The worktree is the git toplevel of the
current directory, or --worktree. Neovim must be working inside it, so a list never opens in a
session on another checkout. With --confine, every file must also lie inside it.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ENTRY = re.compile(r"^(?P<path>[^:]+):(?P<line>\d+):\s?(?P<text>.*)$")
TCP_ADDRESS = re.compile(r"^[\w.-]+:\d+$")

# Run inside Neovim via luaeval(dofile(...)); returns "ok" or the error text.
LUA_TEMPLATE = """
local req = vim.json.decode([==[{payload}]==])
local ok, err = pcall(function()
  if req.kind == "open" then
    vim.cmd("edit " .. vim.fn.fnameescape(req.path))
    vim.api.nvim_win_set_cursor(0, {{req.line, 0}})
    vim.cmd("normal! zz")
  else
    vim.fn.setqflist({{}}, " ", {{title = req.title, items = req.items}})
    vim.cmd("copen")
    vim.cmd("wincmd p")
    vim.cmd("cfirst")
    vim.cmd("normal! zz")
  end
end)
if ok then return "ok" end
return tostring(err)
"""


def toplevel(directory: Path) -> Path | None:
    result = subprocess.run(
        ["git", "-C", str(directory), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
    )
    return Path(result.stdout.strip()).resolve() if result.returncode == 0 else None


def remote_expr(socket: str, expr: str) -> str:
    if TCP_ADDRESS.match(socket) is None and not Path(socket).is_socket():
        raise SystemExit(
            f"No Neovim socket at {socket}. Start Neovim with `nvim --listen {socket}`."
        )
    result = subprocess.run(
        ["nvim", "--server", socket, "--remote-expr", expr],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    return result.stdout.strip()


def check_worktree(socket: str, worktree: Path) -> None:
    cwd = Path(remote_expr(socket, "getcwd()"))
    found = toplevel(cwd)
    if found != worktree:
        raise SystemExit(f"Neovim at {socket} is in {found or cwd}, not in {worktree}.")


def run_request(socket: str, request: dict[str, object]) -> None:
    lua = LUA_TEMPLATE.format(payload=json.dumps(request))
    with tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False) as handle:
        handle.write(lua)
        script = Path(handle.name)
    try:
        reply = remote_expr(socket, f"luaeval('dofile(\"{script}\")')")
    finally:
        script.unlink()
    if reply != "ok":
        raise SystemExit(f"Neovim refused: {reply}")


def resolve(path: str, confine: Path | None) -> str:
    resolved = Path(path).expanduser().resolve()
    if confine is not None and not resolved.is_relative_to(confine):
        raise SystemExit(f"{path} is not inside {confine}.")
    if not resolved.is_file():
        raise SystemExit(f"No such file: {resolved}")
    return str(resolved)


def parse_entries(lines: list[str], confine: Path | None) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for raw in lines:
        if not raw.strip():
            continue
        match = ENTRY.match(raw.rstrip("\n"))
        if match is None:
            raise SystemExit(f"Bad entry (want PATH:LINE: text): {raw!r}")
        items.append(
            {
                "filename": resolve(match["path"], confine),
                "lnum": max(1, int(match["line"])),
                "text": match["text"],
            }
        )
    if not items:
        raise SystemExit("No entries on stdin.")
    return items


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--socket", default=None)
    parser.add_argument("--worktree", type=Path, default=None)
    parser.add_argument("--confine", action="store_true", help="refuse files outside the worktree")
    sub = parser.add_subparsers(dest="command", required=True)
    open_cmd = sub.add_parser("open")
    open_cmd.add_argument("file")
    open_cmd.add_argument("line", type=int, nargs="?", default=1)
    qf_cmd = sub.add_parser("qf")
    qf_cmd.add_argument("--title", required=True)
    sub.add_parser("ping")
    args = parser.parse_args()

    worktree = toplevel(args.worktree or Path.cwd())
    if worktree is None:
        raise SystemExit(f"{args.worktree or Path.cwd()} is not inside a git worktree.")
    socket: str = args.socket or str(Path("/tmp") / f"{worktree.name}.sock")
    confine = worktree if args.confine else None
    match args.command:
        case "ping":
            print(remote_expr(socket, "getcwd()"))
        case "open":
            path = resolve(args.file, confine)
            check_worktree(socket, worktree)
            run_request(socket, {"kind": "open", "path": path, "line": max(1, args.line)})
        case "qf":
            items = parse_entries(sys.stdin.readlines(), confine)
            check_worktree(socket, worktree)
            run_request(socket, {"kind": "qf", "title": args.title, "items": items})
            print(f"Loaded {len(items)} locations.")


if __name__ == "__main__":
    main()
