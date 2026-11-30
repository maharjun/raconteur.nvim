---
name: raconteur-nvim-adapter
description: Show the user code in their own Neovim instead of pasting it into the chat — open one file at a line, or load a titled quickfix list of the locations that together explain a piece of logic, through the user's running Neovim, whose socket it finds without a restart; and give a web page (a local page or a claude.ai artifact) buttons that do the same through a local bridge. TRIGGER when the user asks to look at, see, open or be shown code ("show me where that happens", "open that function", "walk me through the code for X"), to see something "in vim" / "in Neovim", to "open the context" of a finding or review item, or wants a page with buttons that open code locations in Neovim.
---

# Neovim adapter

The user reads code in Neovim, usually started with `nvim --listen /tmp/<worktree>.sock`,
where `<worktree>` is the worktree's directory name. When they ask to see code, put it in front
of them there; the chat carries only the list of locations and one line on what each shows.

Use the Neovim the user already has open; never ask them to restart it. Every Neovim listens
on a socket, whether or not it was started with `--listen`. The script picks the socket in
this order:

1. `--socket`, when given. When a skill, memory or CLAUDE.md names the socket for this
   worktree or session, pass that.
2. `/tmp/<worktree>.sock`, when Neovim listens there.
3. The socket of the one running Neovim whose current directory is in the worktree. Running
   sessions come from the `--listen` path on each Neovim's command line, and from the sockets
   Neovim generates in its run directory (`$XDG_RUNTIME_DIR`, else `$TMPDIR/nvim.$USER/*`,
   which is the one on macOS):
   `nvim.<pid>.0` when started without `--listen`, `<name>.<pid>.<n>` for `--listen <name>`.

`<skill>` is this skill's base directory. It runs on Linux (including WSL) and macOS, and needs
`python3` (3.9 or newer, so macOS's own works), `nvim` (0.10 or newer), `git` and `ps` on the
PATH, `lsof` on macOS, and `node` for the bridge.

## Commands

Run `nvim_coord.py` from inside the worktree, so it finds the socket and the worktree:

```bash
python3 <skill>/nvim_coord.py ping                     # prints the socket and Neovim's directory
python3 <skill>/nvim_coord.py sessions                 # PID, socket, open file of each running Neovim
python3 <skill>/nvim_coord.py open PATH LINE           # open PATH at LINE, centred
python3 <skill>/nvim_coord.py qf --title "TITLE" <<'EOF'
PATH:LINE: what this location shows
PATH:LINE: what this location shows
EOF
```

- `--socket ADDRESS` overrides the socket; `--worktree DIR` overrides the worktree.
- It refuses when Neovim's current directory is in another worktree, so a list never opens in a
  session on another checkout. `--confine` also refuses files outside the worktree.
- `qf` replaces the quickfix list, opens the quickfix window, leaves focus in the editing
  window and jumps to the first entry. The user steps through with `:cnext` / `:cprev`, and
  `:colder` brings back earlier lists.

## Choosing what to show

- **One location explains it:** use `open`.
- **The logic spans several places** (a rule, the code that breaks it, the place to fix it; a
  caller, the callee, the state they share): use `qf`, with 2 to 15 entries in the order the
  explanation reads.
- Each entry's text says why the location matters, in a few words. Lead with its role
  ("Declared:", "Runs:", "Fix:") when the list contrasts them.
- Point each entry at the exact line that shows the claim (the call, the assignment, the
  failing index), not the top of the function unless the signature is the point. Check each
  line number with `grep -n` or Read just before sending; files change.
- Paths outside the worktree work, such as installed packages under `.venv`; find them with
  `python -c "import pkg; print(pkg.__file__)"` and pass the absolute path.

## Buttons on a page

A browser page cannot reach a Unix socket, so a page sends its list to the bridge, a local HTTP
server that passes it to `nvim_coord.py --confine qf` for one fixed worktree and socket:

```sh
node <skill>/bridge.mjs <absolute worktree path> <socket> [port]   # default port 37206
```

Run it in the background. The worktree and socket come from its command line, never from the
page. It stops with the session that started it; tell the user the command to start it again.
From WSL it is reachable from a Windows browser too: WSL forwards the port.

A list is `{"title": ..., "items": [{"path": ..., "lnum": ..., "text": ...}]}`, with each
`path` relative to the worktree's top level. The bridge takes it two ways:

- **A link**, `GET /qf?list=<base64url of the list's JSON>`, opened in a new tab. Use this on a
  claude.ai artifact: its sandboxed frame cannot `fetch` `127.0.0.1` (the request fails with
  "Failed to fetch" before it leaves the browser), but it can open a link. The tab shows one
  line ("Opened 6 locations in Neovim.") and closes itself where the browser allows. Any site
  the user visits could open such a link too; the worktree checks are what keep that harmless.
- **`POST /qf`** with the list as the JSON body, from a page served on the user's machine. It
  answers the Private Network Access preflight.

The link, built in the page:

```js
function nvimLink(list) {
  const bytes = new TextEncoder().encode(JSON.stringify({ title: list.title, items: list.items }));
  const b64 = btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return "http://127.0.0.1:37206/qf?list=" + b64;
}
// <a href="${nvimLink(list)}" target="_blank" rel="noopener">Open in Neovim</a>
```

Where the lists live:

- **A local page** (served from the worktree): keep them in a JSON file beside the page.
- **A claude.ai artifact**: keep them in the artifact's database, one document per list in a
  collection such as `vim`, written by the agent after publishing; the page subscribes to the
  collection once and shows a link for each list it finds.

## When it fails

- **No running Neovim found:** list the locations as `path:line` in the chat, and mention that
  `nvim --listen /tmp/<worktree>.sock` makes the next request open them in Neovim.
- **No single session matches** (none or several are working in the worktree): the script
  exits with a table of PID, socket and open file. Show the user the PIDs and open files and
  ask which Neovim to use, then rerun with `--socket` set to that session's socket. Pass the
  same socket to the bridge.
- **"Neovim refused: ... E37":** the user's current buffer has unsaved changes and `hidden` is
  off. Say so; never write or discard their buffer.

Never send keystrokes (`--remote-send`): they land in whatever mode the user is in. The script
runs a Lua chunk instead.
