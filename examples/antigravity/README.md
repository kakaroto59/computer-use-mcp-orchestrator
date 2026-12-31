# Reusable Antigravity Templates

Portable templates pairing the **`computer-use-actuator`** MCP server (`v0.5.0`) with an isolated **GUI Agent** subagent and a routing skill.

## Files

- `agents/desktop-operator.md` — Dedicated subagent running the Observe–Ground–Act–Verify (OAV) loop outside the main conversation, with a 3-attempt circuit breaker and Human-in-the-Loop (HITL) pause gate.
- `skills/desktop-automation/SKILL.md` — Router skill enforcing the API/CLI/MCP-first hierarchy and briefing checklist before delegating multi-step visual tasks to `desktop-operator`.

## Installation

### Global setup (all workspaces)
```powershell
Copy-Item ".\agents\desktop-operator.md" "$env:USERPROFILE\.gemini\config\agents\" -Force
Copy-Item ".\skills\desktop-automation" "$env:USERPROFILE\.gemini\config\skills\" -Recurse -Force
```

### Workspace-local setup (single project)
```powershell
New-Item -ItemType Directory -Force -Path ".\.agents\agents", ".\.agents\skills" | Out-Null
Copy-Item ".\agents\desktop-operator.md" ".\.agents\agents\" -Force
Copy-Item ".\skills\desktop-automation" ".\.agents\skills\" -Recurse -Force
```

Reload or restart Antigravity after copying so the new subagent and skill are discovered.
