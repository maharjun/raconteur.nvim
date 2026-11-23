--- Quickfix relay: loads a list of code locations into the user's Neovim quickfix window.
---
---   nvim -l quickfix.lua < <request>
---
--- The request is one JSON object:
---
---   {"server": "/tmp/<worktree>.sock", "worktree": "<absolute path>",
---    "title": "<what the list is about>",
---    "items": [{"path": "<relative to the worktree>", "lnum": 12, "text": "<why it matters>"}]}
---
--- The result is one JSON object on stdout, { ok = true, count } or
--- { ok = false, error = "<sentence for the user>" }, exit 0 when ok. The relay talks to Neovim
--- over RPC, so it never types into the user's buffer, and only when Neovim's current directory
--- is inside `worktree`. Every path must name a file inside the worktree.

local MAX_ITEMS = 100

local function normalize(path)
  return (vim.fn.resolve(vim.fn.fnamemodify(path, ":p")):gsub("/$", ""))
end

local function toplevel(dir)
  local result = vim.system({ "git", "-C", dir, "rev-parse", "--show-toplevel" }, { text = true })
    :wait()
  if result.code ~= 0 then return nil end
  return normalize(vim.trim(result.stdout or ""))
end

--- Connect to the Neovim at `server`, but only when its global current directory is inside
--- `worktree`, so a list never opens in a session working on another checkout.
local function connect_in_worktree(server, worktree)
  local mode = server:match("^[%w%.%-]+:%d+$") and "tcp" or "pipe"
  local ok, chan = pcall(vim.fn.sockconnect, mode, server, { rpc = true })
  if not ok or chan == 0 then
    return nil, "Can't reach Neovim at " .. server .. ". Start it with nvim --listen " .. server .. "."
  end
  local cwd = vim.rpcrequest(chan, "nvim_call_function", "getcwd", { -1, -1 })
  local found = toplevel(cwd)
  if found ~= worktree then
    vim.fn.chanclose(chan)
    return nil, "Neovim at " .. server .. " is in " .. (found or cwd) .. ", not in " .. worktree .. "."
  end
  return chan
end

--- The request's items as quickfix entries with absolute file names.
local function entries(worktree, items)
  if type(items) ~= "table" or #items == 0 or #items > MAX_ITEMS then
    return nil, "items must be a list of 1 to " .. MAX_ITEMS .. " locations."
  end
  local out = {}
  for _, item in ipairs(items) do
    if type(item) ~= "table" or type(item.path) ~= "string" then
      return nil, "every item needs a path."
    end
    local filename = normalize(worktree .. "/" .. item.path)
    if filename:sub(1, #worktree + 1) ~= worktree .. "/" or vim.fn.filereadable(filename) ~= 1 then
      return nil, item.path .. " is not a file inside " .. worktree .. "."
    end
    local lnum = tonumber(item.lnum) or 1
    if lnum < 1 or lnum ~= math.floor(lnum) then return nil, "bad line for " .. item.path .. "." end
    local text = type(item.text) == "string" and item.text:sub(1, 300) or ""
    table.insert(out, { filename = filename, lnum = lnum, text = text })
  end
  return out
end

local function run(stdin)
  local parsed, request = pcall(vim.json.decode, stdin, { luanil = { object = true } })
  if not parsed or type(request) ~= "table" then
    return { ok = false, error = "The request is not a JSON object." }
  end
  if type(request.server) ~= "string" or type(request.worktree) ~= "string" then
    return { ok = false, error = "The request needs server and worktree." }
  end
  local worktree = normalize(request.worktree)
  local items, bad = entries(worktree, request.items)
  if not items then return { ok = false, error = bad } end
  local chan, failure = connect_in_worktree(request.server, worktree)
  if not chan then return { ok = false, error = failure } end
  local title = type(request.title) == "string" and request.title:sub(1, 200) or "locations"
  vim.rpcrequest(chan, "nvim_exec_lua", [[
    local title, items = ...
    vim.fn.setqflist({}, " ", { title = title, items = items })
    vim.cmd("botright copen")
    vim.cmd("cfirst")
  ]], { title, items })
  vim.fn.chanclose(chan)
  return { ok = true, count = #items }
end

-- Any failure still prints one JSON result, so callers always get an answer they can read.
local ran, result = xpcall(run, debug.traceback, io.read("*a"))
if not ran then result = { ok = false, error = "The relay failed: " .. tostring(result) } end
io.stdout:write(vim.json.encode(result) .. "\n")
os.exit(result.ok and 0 or 1)
