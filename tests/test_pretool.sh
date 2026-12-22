#!/usr/bin/env bash
# Framework-free test for hooks/brief-pretool.py — call-time enforcement.
# Contract: Agent/Task with architecture/code-shaped + UNbriefed prompt -> deny; briefed,
# non-code, or [no-brief] -> allow (no output); Workflow -> soft additionalContext (never
# deny); malformed stdin -> allow, never crash. Requires python3.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK="$HERE/../hooks/brief-pretool.py"
fail=0
check() { if [ "$1" = 0 ]; then echo "  ok: $2"; else echo "  FAIL: $2"; fail=1; fi; }

run() { echo "$1" | python3 "$HOOK" 2>/dev/null; }

# 1. Agent + code + unbriefed -> deny
OUT="$(run '{"tool_name":"Agent","tool_input":{"prompt":"Implement a new feature in the auth module","description":"x"}}')"
echo "$OUT" | grep -q '"permissionDecision": "deny"'; check $? "Agent code+unbriefed -> deny"
# The block reason is a credit moment (the plugin just prevented an unbriefed delegation) and
# leads with the About-emoji — exact prefix (plan 2026-10-28, W3 Task 10).
REASON="$(printf '%s' "$OUT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["hookSpecificOutput"]["permissionDecisionReason"])' 2>/dev/null)"
case "$REASON" in "📝 brief-agents: this looks like architecture/code delegation"*) check 0 "block reason leads with '📝 brief-agents:'";; *) check 1 "block reason leads with '📝 brief-agents:' (got: ${REASON:0:50})";; esac

# 2. Agent + code + briefed (references index) -> allow (empty output)
OUT="$(run '{"tool_name":"Agent","tool_input":{"prompt":"Refactor parser; read ~/.claude/agent-briefing-index.md first","description":""}}')"
[ -z "$OUT" ]; check $? "Agent code+briefed -> allow (no output)"

# 3. Agent + not code-shaped -> allow
OUT="$(run '{"tool_name":"Agent","tool_input":{"prompt":"Research and summarize tradeoffs","description":"no code"}}')"
[ -z "$OUT" ]; check $? "Agent non-code -> allow (no output)"

# 4. Workflow + code + unbriefed -> soft additionalContext, NOT deny
OUT="$(run '{"tool_name":"Workflow","tool_input":{"script":"await agent(\"refactor the module\")"}}')"
echo "$OUT" | grep -q '"additionalContext"'; check $? "Workflow code -> additionalContext present"
echo "$OUT" | grep -qv '"permissionDecision": "deny"'; check $? "Workflow code -> NOT deny"

# 5. [no-brief] opt-out -> allow
OUT="$(run '{"tool_name":"Agent","tool_input":{"prompt":"implement it [no-brief]","description":""}}')"
[ -z "$OUT" ]; check $? "[no-brief] opt-out -> allow"

# 6. Agent + subagent_type=fork + code-shaped + unbriefed -> allow (fork inherits context)
OUT="$(run '{"tool_name":"Agent","tool_input":{"subagent_type":"fork","prompt":"Implement a new feature in the auth module","description":"x"}}')"
[ -z "$OUT" ]; check $? "Agent fork code+unbriefed -> allow (no output)"

# 7. malformed stdin -> allow, no crash (exit 0, no output)
OUT="$(echo 'not json' | python3 "$HOOK" 2>/dev/null)"; rc=$?
[ "$rc" = 0 ] && [ -z "$OUT" ]; check $? "malformed stdin -> fail-safe allow (exit 0, no output)"

# 8. PRIMER constant on the guard module: one line, <= 160 chars
python3 -c 'import importlib.util, sys
spec = importlib.util.spec_from_file_location("brief_pretool", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
p = getattr(m, "PRIMER", "")
assert isinstance(p, str) and p.strip() and "\n" not in p and len(p) <= 160, repr(p)' "$HOOK"; rc=$?
check "$rc" "brief-pretool.py exposes a one-line PRIMER (<= 160 chars)"

# 9. --help prints the docs without reading stdin, exit 0, no hook JSON
H="$(python3 "$HOOK" --help </dev/null)"; rc=$?
if [ "$rc" = 0 ] && [ -n "$H" ] && printf '%s' "$H" | grep -q 'PreToolUse' && [ "${H:0:1}" != "{" ]; then check 0 "--help prints docs, no hook JSON, exit 0"; else check 1 "--help prints docs, no hook JSON, exit 0"; fi

# 10-15. 2026-12-22: stateless free-agent-tool dispatches are delegations too (a dispatch reads
# no disk, so "briefed" = the index in its "files" or the rules pasted). JSON payloads built with
# json.dumps so the embedded heredoc command is escaped exactly as Claude Code sends it.
bashp() { python3 -c 'import json,sys; print(json.dumps({"tool_name":"Bash","cwd":sys.argv[2],"tool_input":{"command":sys.argv[1]}}))' "$1" "${2:-$PWD}"; }
DTMP="$(mktemp -d)"; trap 'rm -rf "$DTMP"' EXIT
OUT="$(bashp 'git status --short' | python3 "$HOOK" 2>/dev/null)"
[ -z "$OUT" ]; check $? "ordinary Bash call -> allow silently"
OUT="$(bashp "python3 ~/src/free-agents/bin/free-agent-tool.py <<'EOF'
{\"prompt\": \"Refactor the parser in core.py\", \"files\": [\"core.py\"]}
EOF" | python3 "$HOOK" 2>/dev/null)"
echo "$OUT" | grep -q '"permissionDecision": "deny"'; check $? "heredoc dispatch code+unbriefed -> deny"
echo "$OUT" | grep -q '\\"files\\"'; check $? "dispatch deny reason says to add the index to \"files\""
OUT="$(bashp "python3 bin/free-agent-tool.py <<'EOF'
{\"prompt\": \"Refactor the parser in core.py\", \"files\": [\"core.py\", \"~/.claude/agent-briefing-index.md\"]}
EOF" | python3 "$HOOK" 2>/dev/null)"
[ -z "$OUT" ]; check $? "heredoc dispatch with the index in files -> allow"
printf '%s' '{"prompt": "Implement the retry loop in fetch.py", "files": ["fetch.py"]}' > "$DTMP/task.json"
OUT="$(bashp 'python3 bin/free-agent-tool.py --out res.json < task.json' "$DTMP" | python3 "$HOOK" 2>/dev/null)"
echo "$OUT" | grep -q '"permissionDecision": "deny"'; check $? "< task.json dispatch (relative to payload cwd) code+unbriefed -> deny"
OUT="$(bashp 'python3 bin/free-agent-tool.py < missing.json' "$DTMP" | python3 "$HOOK" 2>/dev/null)"
[ -z "$OUT" ]; check $? "dispatch whose payload file is unreadable -> fail-safe allow"
OUT="$(bashp "python3 bin/free-agent-tool.py <<'EOF'
{\"prompt\": \"Summarise the meeting notes below in five bullets\"}
EOF" | python3 "$HOOK" 2>/dev/null)"
[ -z "$OUT" ]; check $? "non-code dispatch -> allow (the tool's own .py name is not a code signal)"
OUT="$(bashp 'python3 bin/free-agent-tool.py --list' | python3 "$HOOK" 2>/dev/null)"
[ -z "$OUT" ]; check $? "free-agent-tool --list (sends nothing) -> allow"

if [ "$fail" = 0 ]; then echo "ALL PASS"; else echo "SOME FAILED"; exit 1; fi
