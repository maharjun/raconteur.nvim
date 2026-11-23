---
name: raconteur-quickfix
description: Show the user a list of code locations in their own Neovim, as a titled quickfix list with one line of explanation per location, sent over the Neovim server's socket; and give a web page (a local page or a claude.ai artifact) buttons that do the same through a local bridge. TRIGGER when the user asks to see something "in vim" / "in Neovim", to "open the context" of a finding, review item or explanation, or wants a page with buttons that open code locations in Neovim.
---

# Quickfix lists in the user's Neovim

The user reads code in Neovim. When an explanation points at several places in the code (a
rule, the code that breaks it, the place to fix it), send them as one quickfix list instead of
pasting excerpts: the user steps through the list with `:cnext`, and `:colder` brings back
earlier lists.

`<skill>` is this skill's base directory. It needs `nvim` (0.10 or newer) and `git` on the PATH,
and `node` for the bridge.

## The list

A list is one JSON object:

```json
{"title": "F14: final save rewrites the open document's file",
 "items": [{"path": "src/save.py", "lnum": 275, "text": "Declared: Save-As to the target"},
           {"path": "src/save.py", "lnum": 402, "text": "Runs: Save3 rewrites the source"}]}
```

- `path` is relative to the worktree's top level and must name a file inside it.
- `lnum` is the 1-based line the entry opens at; point at the line that shows the claim, not
  the top of the function, and check each one before sending.
- `text` says why the location matters, in a few words; the user reads it in the quickfix
  window, so lead with its role ("Declared:", "Runs:", "Fix:") when the list contrasts them.
- At most 100 items. Order them in reading order.

## Finding the user's Neovim

The user starts Neovim with `nvim --listen <socket>`; the usual socket is
`/tmp/<worktree folder name>.sock`. Confirm it before sending:

```sh
nvim --server /tmp/<name>.sock --remote-expr 'getcwd()'
```

It must print a directory inside the worktree. If no socket answers, ask the user for it.

## Sending a list

```sh
echo '{"server": "<socket>", "worktree": "<absolute worktree path>", "title": ..., "items": [...]}' |
  nvim -l <skill>/quickfix.lua
```

The relay connects over RPC, so it never types keys into the user's session or changes their
mode. It refuses when the socket doesn't answer, when that Neovim's current directory is in
another worktree, or when a path leaves the worktree, and prints one JSON result:
`{"ok": true, "count": n}` or `{"ok": false, "error": "<sentence>"}`. Write longer lists to a
file in the scratchpad and redirect it instead of `echo`.

## Buttons on a page

A browser page cannot reach a Unix socket, so a page sends its list to the bridge, a local
HTTP server that passes it to the relay for one fixed worktree and socket:

```sh
node <skill>/bridge.mjs <absolute worktree path> <socket> [port]   # default port 37206
```

Run it in the background. The worktree and socket come from its command line, never from the
page. It stops with the session that started it; tell the user the command to start it again.
From WSL it is reachable from a Windows browser too: WSL forwards the port.

It takes a list two ways:

- **A link**, `GET /qf?list=<base64url of the list's JSON>`, opened in a new tab. Use this on a
  claude.ai artifact: its sandboxed frame cannot `fetch` `127.0.0.1` (the request fails with
  "Failed to fetch" before it leaves the browser), but it can open a link. The tab shows one
  line ("Opened 6 locations in Neovim.") and closes itself where the browser allows. Any site
  the user visits could open such a link too; the relay's worktree checks are what keep that
  harmless.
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
