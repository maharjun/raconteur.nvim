#!/usr/bin/env python3
"""Drive the user's Neovim through its RPC socket.

    nvim_coord.py ping                      print Neovim's current directory
    nvim_coord.py open FILE [LINE]          open FILE at LINE in the user's window
    nvim_coord.py qf --title T < entries    load a quickfix list and jump to the first entry
    nvim_coord.py sessions                  list the running Neovim sessions

Entries on stdin are one per line, `PATH:LINE: text`; relative paths resolve against the
current directory. The worktree is the git toplevel of the current directory, or --worktree.

The socket is --socket if given, else /tmp/<worktree>.sock (<worktree> is the worktree's
basename) if Neovim listens there, else the socket of the one running Neovim whose current
directory is in the worktree. Running sessions are found from the `--listen` path on each
Neovim's command line, and from the sockets Neovim generates in its run directory: the default
`nvim.<pid>.0` of a Neovim started without `--listen`, and `<name>.<pid>.<n>` for a
`--listen <name>` without a slash.
When no single session matches, it exits listing every running session's PID, socket and open
file so the user can pick one for --socket; `sessions` prints the same list.

Neovim must be working inside the worktree, so a list never opens in a session on another
checkout. With --confine, every file must also lie inside it.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ENTRY = re.compile(r"^(?P<path>[^:]+):(?P<line>\d+):\s?(?P<text>.*)$")
TCP_ADDRESS = re.compile(r"^[\w.-]+:\d+$")
GENERATED_SOCKET = re.compile(r"^.+\.(?P<pid>\d+)\.\d+$")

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


@dataclass(frozen=True)
class Session:
    pid: int
    socket: str
    cwd: Path
    file: str


def running_nvims() -> dict[str, list[str]]:
    """Each running Neovim's PID and command line, split on spaces, from `ps`."""
    listing = subprocess.run(
        ["ps", "-A", "-ww", "-o", "pid=,args="], capture_output=True, text=True, check=True
    ).stdout
    found: dict[str, list[str]] = {}
    for line in listing.splitlines():
        pid, _, args = line.strip().partition(" ")
        argv = args.split()
        if argv and Path(argv[0]).name == "nvim":
            found[pid] = argv
    return found


def process_cwd(pid: str) -> Path | None:
    proc = Path("/proc", pid, "cwd")
    if proc.exists():
        return proc.resolve()
    # macOS has no /proc.
    result = subprocess.run(
        ["lsof", "-a", "-p", pid, "-d", "cwd", "-Fn"], capture_output=True, text=True
    )
    names = [line[1:] for line in result.stdout.splitlines() if line.startswith("n")]
    return Path(names[0]) if names else None


def listen_addresses(nvims: dict[str, list[str]]) -> list[str]:
    """The `--listen` path or host:port on each running Neovim's command line."""
    found: list[str] = []
    for pid, argv in nvims.items():
        for flag, value in zip(argv, argv[1:]):
            if flag != "--listen":
                continue
            if TCP_ADDRESS.match(value) or value.startswith("/"):
                found.append(value)
            elif "/" in value and (cwd := process_cwd(pid)) is not None:
                found.append(str(cwd / value))
    return found


def generated_sockets(nvims: dict[str, list[str]]) -> list[str]:
    """Sockets Neovim generates in its run directory, `<name>.<pid>.<n>`, of running Neovims."""
    # The run directory is $XDG_RUNTIME_DIR, else $TMPDIR/nvim.$USER/<random> (always on macOS).
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    candidates = list(Path(runtime).glob("*.*.*")) if runtime else []
    candidates += Path(tempfile.gettempdir(), f"nvim.{getpass.getuser()}").glob("*/*.*.*")
    found: list[str] = []
    for candidate in candidates:
        match = GENERATED_SOCKET.match(candidate.name)
        # A killed Neovim leaves its socket file behind.
        if match is not None and match["pid"] in nvims:
            found.append(str(candidate))
    return found


def sessions() -> list[Session]:
    """One entry per running Neovim, whichever of its sockets answered first."""
    found: dict[int, Session] = {}
    nvims = running_nvims()
    for socket in dict.fromkeys(listen_addresses(nvims) + generated_sockets(nvims)):
        if TCP_ADDRESS.match(socket) is None and not Path(socket).is_socket():
            continue
        try:
            pid, cwd, file = json.loads(
                remote_expr(socket, "json_encode([getpid(), getcwd(), expand('%:p')])")
            )
        except (subprocess.SubprocessError, ValueError):
            continue
        found.setdefault(pid, Session(pid, socket, Path(cwd), file or "[No Name]"))
    return sorted(found.values(), key=lambda s: s.pid)


def session_table(found: list[Session]) -> str:
    return "\n".join(f"{s.pid}\t{s.socket}\t{s.file}" for s in found)


def find_socket(worktree: Path) -> str:
    named = Path("/tmp") / f"{worktree.name}.sock"
    if named.is_socket():
        return str(named)
    found = sessions()
    if not found:
        raise SystemExit(
            f"No running Neovim found. Start one with `nvim --listen {named}`."
        )
    matching = [s for s in found if toplevel(s.cwd) == worktree]
    if len(matching) == 1:
        return matching[0].socket
    reason = (
        f"Several Neovim sessions are working in {worktree}"
        if matching
        else f"No Neovim is working in {worktree}"
    )
    raise SystemExit(
        f"{reason}. Pass the chosen one's socket with --socket.\n"
        f"PID\tSOCKET\tOPEN FILE\n{session_table(matching or found)}"
    )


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
    sub.add_parser("sessions")
    args = parser.parse_args()

    if args.command == "sessions":
        print(f"PID\tSOCKET\tOPEN FILE\n{session_table(sessions())}")
        return
    worktree = toplevel(args.worktree or Path.cwd())
    if worktree is None:
        raise SystemExit(f"{args.worktree or Path.cwd()} is not inside a git worktree.")
    socket: str = args.socket or find_socket(worktree)
    confine = worktree if args.confine else None
    # if/elif, not match: macOS ships Python 3.9.
    if args.command == "ping":
        print(f"{socket}\t{remote_expr(socket, 'getcwd()')}")
    elif args.command == "open":
        path = resolve(args.file, confine)
        check_worktree(socket, worktree)
        run_request(socket, {"kind": "open", "path": path, "line": max(1, args.line)})
    elif args.command == "qf":
        items = parse_entries(sys.stdin.readlines(), confine)
        check_worktree(socket, worktree)
        run_request(socket, {"kind": "qf", "title": args.title, "items": items})
        print(f"Loaded {len(items)} locations.")


if __name__ == "__main__":
    main()
