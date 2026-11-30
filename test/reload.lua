-- Run from the repository root:
-- nvim --headless -u NONE -i NONE -n -l test/reload.lua
vim.opt.runtimepath:prepend(vim.fn.getcwd())
local raconteur = require("raconteur")
local renderer = require("raconteur.renderer")
local fill = require("raconteur.fill")
local dir = vim.fn.tempname()
vim.fn.mkdir(dir .. "/.git", "p")
local path = dir .. "/walkthrough.md"
local source = { "local value = 1", "return value" }
local document = {
  "# Walkthrough", "", "```lua file=source.lua", "```", "",
  "Keep this paragraph.", "", "```lua file=source.lua lines=2", "```",
  "Keep this ending.",
}
local function equal(expected, actual)
  assert(vim.deep_equal(expected, actual),
    "Expected " .. vim.inspect(expected) .. ", got " .. vim.inspect(actual))
end
local function lines()
  return vim.api.nvim_buf_get_lines(0, 0, -1, false)
end
local function view(expected)
  equal(expected, lines())
  assert(raconteur.state[vim.api.nvim_get_current_buf()].rendered)
  assert(not vim.bo.modifiable)
  assert(not vim.bo.modified)
end
local function edit(expected)
  equal(expected, lines())
  assert(not raconteur.state[vim.api.nvim_get_current_buf()].rendered)
  assert(vim.bo.modifiable)
  assert(not vim.bo.modified)
  equal({}, vim.api.nvim_buf_get_extmarks(0, renderer.namespace(), 0, -1, {}))
end

local ok, err = xpcall(function()
  -- Explicit rendering must attach even without FileType auto-attachment.
  raconteur.setup({ auto_render = false })
  vim.fn.writefile(source, dir .. "/source.lua")
  vim.fn.writefile(document, path)
  vim.cmd.edit(path)
  raconteur.render()
  local expanded = fill.fill_lines(document, dir)
  view(expanded)

  for _ = 1, 3 do
    vim.cmd.edit()
    view(expanded)
    raconteur.toggle()
    edit(document)
    raconteur.toggle()
  end

  -- Reload changed markdown and source, never restoring old fence bodies.
  document = {
    "# Changed", "New introduction.", "", "```lua file=source.lua",
    "Existing body on disk.", "```", "A new ending.",
  }
  vim.fn.writefile(document, path)
  vim.fn.writefile({ "return 42" }, dir .. "/source.lua")
  vim.cmd("edit!")
  view(fill.fill_lines(document, dir))
  vim.cmd.write()
  equal(document, vim.fn.readfile(path))
  raconteur.toggle()
  edit(document)

  -- Edit-mode reload stays editable, including a pre-filled document.
  document = fill.fill_lines(document, dir)
  vim.fn.writefile(document, path)
  vim.cmd.edit()
  edit(document)
  raconteur.toggle()
  vim.cmd.edit()
  view(document)
  raconteur.toggle()
  edit(document)

  -- Removing every reference during reload must unlock the buffer.
  raconteur.toggle()
  document = { "# Plain markdown", "No references remain." }
  vim.fn.writefile(document, path)
  vim.cmd("edit!")
  edit(document)
  vim.cmd("bwipeout!")
end, debug.traceback)
vim.fn.delete(dir, "rf")
if not ok then
  io.stderr:write(err .. "\n")
  vim.cmd("cquit 1")
end
print("Reload regression checks passed")
vim.cmd("qa!")
