// Bridge from a web page to the quickfix relay: POST /qf with {title, items}, or a link to
// GET /qf?list=<base64url JSON>, loads the items into the Neovim of one worktree. The worktree
// and the server are fixed when the bridge starts, so a page can only send locations, which the
// relay checks.
//
//   node bridge.mjs <worktree> <nvim server> [port]
import { createServer } from "node:http";
import { spawn } from "node:child_process";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const RELAY = join(dirname(fileURLToPath(import.meta.url)), "quickfix.lua");
const [worktreeArg, server, portArg] = process.argv.slice(2);
if (!worktreeArg || !server) {
  console.error("usage: node bridge.mjs <worktree> <nvim server> [port]");
  process.exit(2);
}
const worktree = resolve(worktreeArg);
const port = Number(portArg ?? 37206);

// Private Network Access: a page on a public origin may call 127.0.0.1 only when the preflight
// answer allows it.
const HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
  "Access-Control-Allow-Headers": "content-type",
  "Access-Control-Allow-Private-Network": "true",
};

function relay(request) {
  return new Promise((done) => {
    const child = spawn("nvim", ["-l", RELAY]);
    let out = "";
    child.stdout.on("data", (chunk) => (out += chunk));
    child.on("close", () => {
      try {
        done(JSON.parse(out));
      } catch {
        done({ ok: false, error: "The relay printed no result." });
      }
    });
    child.stdin.end(JSON.stringify(request));
  });
}

function reply(res, status, body) {
  res.writeHead(status, { ...HEADERS, "content-type": "application/json" });
  res.end(JSON.stringify(body));
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
}

// A sandboxed page (a claude.ai artifact) may not fetch 127.0.0.1, but it can open a link in a
// new tab: GET /qf?list=<base64url of the {title, items} JSON> sends the list and answers with a
// short page that closes itself where the browser allows it.
async function openFromLink(res, encoded) {
  let result;
  try {
    const body = JSON.parse(Buffer.from(encoded ?? "", "base64url").toString("utf8"));
    result = await relay({ server, worktree, title: body.title, items: body.items });
  } catch {
    result = { ok: false, error: "The link does not hold a list." };
  }
  const message = result.ok ? `Opened ${result.count} locations in Neovim.` : result.error;
  res.writeHead(result.ok ? 200 : 400, { "content-type": "text/html; charset=utf-8" });
  res.end(
    `<!doctype html><meta charset="utf-8"><title>Neovim</title>` +
      `<p style="font:16px system-ui;margin:2rem">${escapeHtml(message)}</p>` +
      (result.ok ? `<script>setTimeout(() => window.close(), 800)</script>` : ""),
  );
}

createServer((req, res) => {
  if (req.method === "OPTIONS") {
    res.writeHead(204, HEADERS);
    return res.end();
  }
  const url = new URL(req.url ?? "/", "http://127.0.0.1");
  if (req.method === "GET" && url.pathname === "/qf") {
    return void openFromLink(res, url.searchParams.get("list"));
  }
  if (req.method !== "POST" || url.pathname !== "/qf") return reply(res, 404, { ok: false });
  let raw = "";
  req.on("data", (chunk) => {
    raw += chunk;
    if (raw.length > 200_000) req.destroy();
  });
  req.on("end", async () => {
    let body;
    try {
      body = JSON.parse(raw);
    } catch {
      return reply(res, 400, { ok: false, error: "The body is not JSON." });
    }
    const result = await relay({ server, worktree, title: body.title, items: body.items });
    reply(res, result.ok ? 200 : 400, result);
  });
}).listen(port, "127.0.0.1", () => {
  console.log(`quickfix bridge on http://127.0.0.1:${port}/qf -> ${server} in ${worktree}`);
});
