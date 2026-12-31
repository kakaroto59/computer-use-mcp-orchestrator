---
name: desktop-automation
description: >-
  Orchestrates Windows desktop automation using a strict API/CLI-first hierarchy
  and delegates visual GUI workflows to the `desktop-operator` subagent
  (`computer-use-actuator`). Use whenever the user asks to control native Windows
  apps, desktop GUIs, sliders/timelines, or OS windows outside the browser sandbox.
---

# Desktop Automation Router

Routes desktop tasks through the fastest, most reliable execution layer and isolates screenshot-heavy GUI work inside the **`desktop-operator`** subagent.

## 1. Routing Hierarchy (API / CLI First, GUI Last)

Always select the highest layer that can complete the task:

1. **Specialized MCP server** — e.g., `craft-ai-mcp` (Craft suite), `gmail`, `gdrive`, `gcalendar`, `gdocs`, `gsheets`, `gslides`.
2. **Shell / CLI (`run_command` PowerShell)** — launching apps, file operations, reading logs/text, scripting, verifying exported outputs.
3. **Built-in `browser` subagent** — live web pages, interactive sites, and browser UI workflows.
4. **`desktop-operator` subagent (`computer-use-actuator`)** — native Windows desktop GUIs, custom GPU/Canvas UIs, dialogs, sliders, timelines, or legacy apps lacking an API/CLI.

Never burn GUI screenshots on tasks that layers 1–3 handle faster and more deterministically.

## 2. Why Delegate to `desktop-operator`

- **Context isolation:** 10–30 GUI screenshots stay inside the subagent instead of bloating and degrading the main conversation.
- **Built-in OAV loop:** uses `list_windows` → `manage_window`, leverages post-action screenshots without redundant `capture_screen` calls, and zooms in with `capture_region(..., color=True)` when needed.
- **Safety guardrails:** enforces a 3-attempt circuit breaker (`BLOCKED`) and pauses for Human-in-the-Loop confirmation (`NEEDS_CONFIRMATION`) before destructive/sensitive actions.

*(For a single trivial 1-click check, direct tool execution is acceptable; for any workflow with 2+ visual steps, always delegate to `desktop-operator`.)*

## 3. Briefing Checklist for `invoke_subagent`

Invoke with:
- `TypeName`: `"desktop-operator"`
- `Role`: `"Desktop GUI Operator"` (or a specific 2–5 word role)
- `Prompt`: include all 5 items below:
  1. **Target app / window:** executable path (if it may need launching) and expected title substring.
  2. **Exact goal:** concrete actions to perform in the UI.
  3. **Domain playbook / shortcuts:** relevant app-specific steps or hotkeys (e.g., from a domain skill like `craft`).
  4. **Done criteria:** verifiable end state (UI change, saved file path, exported artifact).
  5. **Safety boundaries:** explicitly state what requires pausing (`NEEDS_CONFIRMATION`).

## 4. Authoring Domain Skills

When creating a domain-specific skill (like `craft`), keep the domain skill focused on **app routing, MCP/CLI-first steps, shortcuts, and verification**, and delegate multi-step visual fallback flows to **`desktop-operator`** instead of duplicating low-level GUI loop rules.
