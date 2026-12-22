# 📝 brief-agents

A Claude Code plugin that closes a blind spot in delegation: **a subagent inherits none
of your durable rules.**

When your session delegates work through the **Agent** or **Workflow** tool, the spawned
subagent starts with a blank durable context. It does **not** see your global
`~/.claude/CLAUDE.md`, your project `CLAUDE.md`/`AGENTS.md`, your memory system, or the
SessionStart nudges your installed plugins inject into *your* context. So a subagent asked
to "fix this and make it live" can do exactly the wrong thing — e.g. hand-edit
`~/.claude/plugins/installed_plugins.json` instead of running `claude plugin update` —
purely because nobody told it the rule exists.

brief-agents fixes that by keeping a compact, always-current **agent briefing index** on
disk and nudging you to hand it to every code/architecture subagent you spawn.

## Install

```
/plugin marketplace add haiggoh/get-haiggoh
/plugin install brief-agents@haiggoh
```

## What it does

1. **Generates `~/.claude/agent-briefing-index.md`** — a compact, one-line-per-entry digest
   grouped by source:
   - **CLAUDE.md**: section headers + a one-line gist (global `~/.claude/CLAUDE.md` and the
     current repo's `CLAUDE.md`/`AGENTS.md`: from the cwd up to its git root; outside a
     repo, the cwd's own files only — never a walk down into other projects).
   - **Memory**: the entries already in `~/.claude/projects/<cwd-slug>/memory/MEMORY.md`,
     behavioural (`feedback`/`project`) first, each pointing at its file for full detail.
     Skipped silently if no memory index exists.
   - **Installed-plugin rules**: the **literal SessionStart nudge text** each plugin
     injects (falling back to its `plugin.json` description). This is the highest-value
     section — the actual rule wording, not a paraphrase.

   Built to be cheap to paste into a subagent prompt: hundreds of lines at most, a pointer
   to full detail rather than inlined text.

2. **Nudges the orchestrator** (SessionStart, model-facing — no user-visible banner): before
   invoking Agent/Workflow for architecture or code work, brief the subagent with the index
   (paste the relevant part, or tell it to read the file first).

3. **Regenerates only when sources change** — a cheap mtime fingerprint over the scanned
   files (sorted before hashing, so a harmless reorder doesn't trigger a rebuild) is
   compared against the last stamped fingerprint at SessionStart — in a detached,
   lock-guarded background process, so session start never waits on it.

4. **Enforces at call time** (PreToolUse on `Agent`/`Task`/`Workflow`): a SessionStart
   nudge fires once and is easy to lose track of by the time you actually delegate. So at
   the moment of the call, if the delegation prompt looks architecture/code-shaped and
   references no briefing, the hook **blocks** an `Agent`/`Task` call (`permissionDecision:
   deny`) with a reason telling you to re-issue it after briefing the subagent with the
   index — or add `[no-brief]` to opt out. `Workflow` gets a softer, non-blocking
   `additionalContext` reminder (a workflow script always looks code-shaped, so hard-
   blocking every one would be too disruptive). `Agent(subagent_type="fork")` is exempt —
   a fork inherits the caller's full conversation context, so there is no fresh subagent
   to brief. Fail-safe: any error → allow, never crash.

   **Stateless free-lane dispatches** (`free-agent-tool.py`, PreToolUse on `Bash`) are
   delegations too, and are blocked the same way. The guard reads the payload from an inline
   heredoc or a `< task.json` redirect. A dispatch cannot read files, so "briefed" means
   the index is in the payload's `"files"` list (it gets inlined) or the rules are pasted.
   An ordinary Bash call leaves the `sh` door before any Python starts. Headless free
   sessions are full Claude Code sessions with their own context, so they are not gated.

A hook still cannot rewrite another tool call's arguments, so it can't auto-inject the
briefing text; what it can do is make the briefing exist, remind you at session start, and
stop an unbriefed code delegation at the moment it happens so you re-issue it correctly.

## Usage

Normally hands-off: the SessionStart hook keeps the index current. To drive it manually:

```
sh bin/brief-agents generate   # rebuild the index + re-stamp the fingerprint
sh bin/brief-agents show       # print it (rebuilding first if stale)
sh bin/brief-agents path       # print the index path
sh bin/brief-agents stale      # exit 0 if stale/missing, 1 if fresh
```

Always go through the **door wrapper** `bin/brief-agents` (not `bin/brief-agents.py`
directly): the wrapper is floor-safe — without a Python ≥ 3.9 it prints one clear reason
(hooks: once per session, exit 0, so the session never breaks) or, on a terminal, offers a
root-free private Python via uv (~20 MB, one confirmation, remembered).

## Requirements and floor

Base floor = an untouched Mac: `/bin/sh`, `/bin/bash` 3.2, **no** Command Line Tools
(`/usr/bin/python3` is then only Apple's installer shim, which is never executed), no
Homebrew. Every entry point is a *door* routed through `bin/brief-agents` (vendored
`lib/door/`, drift-gated by `door-kit check`):

| feature | needs | on the floor | root-free route |
|---|---|---|---|
| SessionStart + PreToolUse hooks (`hooks.json`) | `/bin/sh`; Python ≥ 3.9 only to emit the nudge / enforce | no Python → ONE reason on stdout once per session, exit 0 (session never breaks); enforcement fails safe (allow) | run the CLI door once on a terminal (accept the uv offer) |
| CLI (`generate` / `show` / `path` / `stale`) | Python ≥ 3.9 | no Python → ONE reason on stderr, exit 1; on a TTY offers the private uv-fetched Python (~20 MB) once, remembered | `xcode-select --install`, or accept the door's uv offer |
| `bin/door-kit` shim (kit drift gate) | a real `door-kit` on PATH | not on PATH → one line naming the PATH fix, exit 127 | put run-to-completion's `bin/` on PATH |

Full compatibility at the floor: partial — every entry point answers visibly (never SILENT,
never CRASH), and the index itself needs a Python ≥ 3.9, which the door fetches root-free
after one confirmation.

Then, when delegating code/architecture work, paste the relevant lines from
`~/.claude/agent-briefing-index.md` into the subagent's prompt, or tell it to read that
file first.

## Layout

```
.claude-plugin/plugin.json   plugin manifest (no `hooks` key — hooks auto-load)
hooks/hooks.json             SessionStart + PreToolUse wiring (both through the door)
hooks/brief-check.py         staleness check + regen + the model-facing nudge (SessionStart)
hooks/brief-pretool.py       call-time enforcement on Agent/Task/Workflow + free dispatches (PreToolUse)
bin/brief-agents             door wrapper: floor check → ONE reason or private-Python bootstrap
bin/brief-agents.py          CLI (generate / show / path / stale)
bin/brief_agents_core.py     pure, fail-safe scan/parse/fingerprint/assembly logic (internal)
bin/door-kit                 shim to the door-kit tool (kit drift gate)
lib/door/                    vendored door kit (door.sh, door-uv.sh, needs + provenance json)
skills/brief-agents/SKILL.md the procedure: what the index is, when to brief, when to regen
tests/test_core.py           unit tests for scanning, extraction, ranking, fingerprint
tests/test_hook.sh           SessionStart hook emits a valid model-only nudge + regenerates
tests/test_pretool.sh        PreToolUse hook: deny/allow/soft-reminder/fail-safe cases
tests/test_doors.py          door contracts: spawn seam, once-per-session, never-download
tests/test_doors.sh          every door probed at the base floor via floor-sandbox.sh
scripts/build-portable.py    regenerates portable/ from the host tree (never hand-edit)
```

## Tests

```
python3 tests/test_core.py
bash    tests/test_hook.sh
bash    tests/test_pretool.sh
python3 tests/test_doors.py
sh      tests/test_doors.sh
```

All run directly against the source with no third-party dependencies (the door tests need
`floor-sandbox.sh` from run-to-completion on PATH).

## License

MIT © Heiko Brantsch
