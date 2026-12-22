#!/usr/bin/env bash
# Framework-free test for hooks/brief-check.py: it must emit ONE valid JSON object whose
# additionalContext carries the brief-agents nudge, with NO user-visible banner, and it
# must regenerate the index into the (env-redirected) output path. Requires python3.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK="$HERE/../hooks/brief-check.py"
fail=0
check() { if [ "$1" = 0 ]; then echo "  ok: $2"; else echo "  FAIL: $2"; fail=1; fi; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# Redirect every filesystem target into the sandbox so the test never touches the real
# ~/.claude, and seed a minimal source set so generation has something to scan.
export BRIEF_AGENTS_INDEX_FILE="$TMP/agent-briefing-index.md"
export BRIEF_AGENTS_FINGERPRINT_FILE="$TMP/fp"
export BRIEF_AGENTS_GLOBAL_CLAUDE_MD="$TMP/CLAUDE.md"
export BRIEF_AGENTS_INSTALLED_PLUGINS_FILE="$TMP/installed_plugins.json"
export BRIEF_AGENTS_MEMORY_INDEX_FILE="$TMP/MEMORY.md"
printf '# G\n## A rule\nthe gist\n' > "$BRIEF_AGENTS_GLOBAL_CLAUDE_MD"
printf '{"plugins":{}}' > "$BRIEF_AGENTS_INSTALLED_PLUGINS_FILE"
# The hook refreshes the index in a DETACHED child; WAIT makes it join that child so steps
# 4-5 stay deterministic while still running the real spawn. Step 8 drops it.
export BRIEF_AGENTS_REFRESH_WAIT=1

OUT="$(python3 "$HOOK")"

# 1) valid JSON + correct shape; extract additionalContext
CTX="$(printf '%s' "$OUT" | python3 -c 'import json,sys
d=json.load(sys.stdin)
assert d["hookSpecificOutput"]["hookEventName"]=="SessionStart"
print(d["hookSpecificOutput"]["additionalContext"])')"
check $? "emits valid SessionStart additionalContext JSON"

# 2) model-only: no user-visible banner
case "$OUT" in *systemMessage*) check 1 "no systemMessage (model-only)";; *) check 0 "no systemMessage (model-only)";; esac

# 3) key content present
# Credit-moment mark (plan 2026-10-28, W3 Task 10): the nudge leads with the About-emoji — exact prefix (R2).
case "$CTX" in "📝 brief-agents: when you invoke the Agent or Workflow tool"*) check 0 "leads with '📝 brief-agents:'";; *) check 1 "leads with '📝 brief-agents:'";; esac
case "$CTX" in *"brief-agents:"*) check 0 "labelled 'brief-agents:'";; *) check 1 "labelled 'brief-agents:'";; esac
case "$CTX" in *"agent-briefing-index.md"*) check 0 "names the index file";; *) check 1 "names the index file";; esac
case "$CTX" in *"Agent or Workflow tool"*) check 0 "names the Agent/Workflow tool trigger";; *) check 1 "names the Agent/Workflow tool trigger";; esac
LC="$(printf '%s' "$CTX" | tr 'A-Z' 'a-z')"
case "$LC" in *"none of them"*) check 0 "warns subagent inherits none of the rules";; *) check 1 "warns subagent inherits none of the rules";; esac

# 4) it regenerated the index into the redirected path
[ -f "$BRIEF_AGENTS_INDEX_FILE" ]; check $? "regenerated the index at the output path"
grep -q "A rule" "$BRIEF_AGENTS_INDEX_FILE"; check $? "index contains the scanned CLAUDE.md section"

# 5) idempotent-when-fresh: a second run must NOT rewrite (fingerprint unchanged)
# Clock-granularity-proof: plant an impossible mtime on the INDEX (the fingerprint covers the
# SOURCES, so this does not make it stale). Any rewrite replaces the file and loses the planted
# value. The old check slept 0.02s and compared mtimes, which on a 1s-granularity filesystem
# could land in the same tick and pass even when the index WAS rewritten.
PLANT=1000000000
plant() { python3 -c 'import os,sys; os.utime(sys.argv[1], (int(sys.argv[2]),)*2)' "$BRIEF_AGENTS_INDEX_FILE" "$PLANT"; }
mtime_s() { python3 -c 'import os,sys; print(int(os.stat(sys.argv[1]).st_mtime))' "$BRIEF_AGENTS_INDEX_FILE"; }
plant
python3 "$HOOK" >/dev/null
[ "$(mtime_s)" = "$PLANT" ]; check $? "does not rewrite the index when sources are unchanged"
# 5b) planted positive — the check above must be ABLE to fail: a changed source rewrites it.
plant
printf '# G\n## A rule\nthe gist\n## Another rule\nmore\n' > "$BRIEF_AGENTS_GLOBAL_CLAUDE_MD"
python3 -c 'import os,sys; os.utime(sys.argv[1], (1500000000,)*2)' "$BRIEF_AGENTS_GLOBAL_CLAUDE_MD"
python3 "$HOOK" >/dev/null
[ "$(mtime_s)" != "$PLANT" ]; check $? "a changed source DOES rewrite the index (the idempotency check can fail)"

# 6) session primer: the PreToolUse guard's PRIMER appears as its own line in the SessionStart context
PRIMER="$(python3 -c 'import importlib.util, sys
spec = importlib.util.spec_from_file_location("brief_pretool", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
p = getattr(m, "PRIMER", "")
assert isinstance(p, str) and p.strip() and "\n" not in p and len(p) <= 160, repr(p)
print(p)' "$HERE/../hooks/brief-pretool.py")"; rc=$?
check "$rc" "brief-pretool.py exposes a one-line PRIMER (<= 160 chars)"
if [ -n "$PRIMER" ]; then printf '%s\n' "$CTX" | grep -qxF "$PRIMER"; rc=$?; else rc=1; fi
check "$rc" "SessionStart additionalContext carries the PRIMER as its own whole line"

# 7) --help prints non-empty docs, no hook JSON (hook output starts with '{'), exit 0
H="$(python3 "$HOOK" --help </dev/null)"; rc=$?
if [ "$rc" = 0 ] && [ -n "$H" ] && [ "${H:0:1}" != "{" ]; then check 0 "--help prints docs, no hook JSON, exit 0"; else check 1 "--help prints docs, no hook JSON, exit 0"; fi

# 8) 2026-12-22: the refresh never blocks session start. With the child slowed by 3 s the hook
# must return with the index NOT yet written, and the detached child must then write it.
unset BRIEF_AGENTS_REFRESH_WAIT
export BRIEF_AGENTS_INDEX_FILE="$TMP/detached-index.md" BRIEF_AGENTS_FINGERPRINT_FILE="$TMP/detached-fp"
BRIEF_AGENTS_TEST_REFRESH_DELAY=3 python3 "$HOOK" >/dev/null
[ ! -f "$BRIEF_AGENTS_INDEX_FILE" ]; check $? "hook returns before the detached refresh finishes"
i=0; while [ ! -f "$BRIEF_AGENTS_INDEX_FILE" ] && [ $i -lt 100 ]; do sleep 0.2; i=$((i+1)); done
grep -q "A rule" "$BRIEF_AGENTS_INDEX_FILE" 2>/dev/null; check $? "detached child writes the index afterwards"

if [ "$fail" = 0 ]; then echo "ALL PASS"; else echo "FAILURES"; exit 1; fi
