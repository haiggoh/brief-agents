#!/usr/bin/env python3
"""brief-agents — PreToolUse hook: CALL-TIME enforcement.

The SessionStart nudge alone proved too weak (it fires once, as one line among many, and
was missed in a real incident where an Agent got delegated architecture work unbriefed).
This hook reinforces the rule at the MOMENT an Agent/Task/Workflow call is made: if the
delegation looks like architecture/code work and carries no briefing reference, it
intervenes so the orchestrator re-issues the call WITH the agent-briefing index.

  * Agent/Task  -> permissionDecision "deny" (blocks; the reason tells the orchestrator to
                   re-issue after briefing, or add "[no-brief]" to opt out). This is the
                   incident case, where hard enforcement is wanted.
  * Workflow    -> non-blocking additionalContext reminder (a workflow script always looks
                   code-shaped, so hard-blocking every workflow would be too disruptive).
  * Bash        -> only a free-agent-tool stateless dispatch (payload from an inline heredoc
                   or a `< file` redirect): "deny" like Agent; a dispatch reads no disk, so
                   briefed = the index in its "files" or the rules pasted. Every other Bash
                   call passes silently (the door already lets most of them out before Python).

Agent(subagent_type="fork") is exempt: a fork inherits the caller's full conversation
context (including any briefing already established), so there is nothing to brief it
with — enforcing here would just force a meaningless "[no-brief]" tag on every fork call.

FAIL-SAFE above all: any error, unparseable stdin, or missing field -> emit nothing and
exit 0 (the tool call proceeds). A hook must never crash or wrongly block a call on a bug.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

# SessionStart primer (appended as its own line by hooks/brief-check.py): one line, <= 160 chars.
PRIMER = "Before Agent/Task/Workflow or a free dispatch for code/architecture, brief it with ~/.claude/agent-briefing-index.md; delegates inherit none of your rules."


def _index_path():
    try:
        import brief_agents_core as core
        return core.index_output_path()
    except Exception:
        return os.path.expanduser("~/.claude/agent-briefing-index.md")


# Word-bounded, conservative signals — one match flags "architecture/code-shaped". Kept
# specific (no bare "API"/"class"/"function") to avoid false-blocking ordinary prose.
CODE_SIGNALS = [
    r"\bimplement", r"\brefactor", r"\barchitect", r"\bdesign the\b",
    r"\bwrite (?:the )?code\b", r"\bcodebase\b", r"\bfix (?:the |this )?bug\b",
    r"\badd (?:a |the )?feature\b", r"\bmigration\b", r"\bendpoint\b",
    r"\bschema\b", r"\brewrite\b", r"\bpatch (?:the |a )?\w",
    r"\.(?:py|ts|tsx|js|jsx|go|java|rs|swift|php|rb|sh|yaml|yml)\b",
]
BRIEF_MARKERS = ["agent-briefing-index", "read the agent briefing", "[no-brief]", "[briefed]"]


def _is_code_shaped(text):
    return any(re.search(s, text, re.IGNORECASE) for s in CODE_SIGNALS)


def _is_briefed(text):
    return any(m in text for m in BRIEF_MARKERS)


def _is_fork(tool_name, tool_input):
    if tool_name != "Agent" or not isinstance(tool_input, dict):
        return False
    return str(tool_input.get("subagent_type", "")).strip().lower() == "fork"


def _delegation_text(tool_name, tool_input):
    """Pull the delegation intent out of the tool arguments. Note the real stdin schema:
    tool_name is top-level; the prompt/description/script live under payload['tool_input']."""
    if not isinstance(tool_input, dict):
        return ""
    if tool_name in ("Agent", "Task"):
        return " ".join(str(tool_input.get(k, "") or "") for k in ("prompt", "description"))
    if tool_name == "Workflow":
        return " ".join(str(tool_input.get(k, "") or "") for k in ("script", "scriptPath"))
    return ""


DISPATCH_TOOL = "free-agent-tool"
_NO_SEND = re.compile(r"--(?:list|help|resume)\b|\s-h\b")
_REDIRECT_IN = re.compile(r"(?<![<\d])<\s*([^\s<>|&;()]+)")


def _dispatch_text(tool_input, cwd):
    """A free-agent-tool stateless dispatch, as text to check: the command itself (an inline
    heredoc payload) plus any `< file` payload, read relative to the call's cwd. None when
    the Bash call is not a dispatch (or sends nothing: --list/--help/--resume).
    shortcut: a payload piped in (`cat f | free-agent-tool.py`) is only seen as the command
    text; read the pipe source too if that route shows up in practice."""
    cmd = str(tool_input.get("command", "") or "") if isinstance(tool_input, dict) else ""
    if DISPATCH_TOOL not in cmd or _NO_SEND.search(cmd):
        return None
    # drop the tool's own path: its ".py" would make EVERY dispatch look code-shaped
    parts = [re.sub(r"\S*" + DISPATCH_TOOL + r"\S*", "", cmd)]
    for path in _REDIRECT_IN.findall(cmd):
        path = os.path.expanduser(path.strip("'\"").replace("$HOME", "~", 1))
        try:
            with open(os.path.join(cwd or os.getcwd(), path), encoding="utf-8") as fh:
                parts.append(fh.read(1 << 20))
        except OSError:
            return None  # payload we cannot see -> fail-safe allow, never a blind block
    return " ".join(parts)


def _emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main():
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        sys.stdout.write(__doc__ or "")
        return 0
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception:
        return 0  # unparseable -> allow silently
    tool_name = payload.get("tool_name", "")
    tool_input = payload.get("tool_input", {})
    if tool_name and tool_name not in ("Agent", "Task", "Workflow", "Bash"):
        # Off-gate tool: the hooks.json matchers scope this hook to Agent|Task|Workflow and
        # Bash, so production traffic never looks like this — a synthetic caller (e.g. the
        # dependency-floor probe) does. Ack visibly, exit 0: a silent allow was classified
        # SILENT by the 2026-12-09 floor audit, indistinguishable from a dead hook. The
        # fail-safe contract above (missing field / unparseable -> silence) is unchanged.
        sys.stdout.write("brief-pretool: tool %r is outside this hook's gate "
                         "(Agent|Task|Workflow|Bash dispatch) — nothing to enforce, allowing\n"
                         % tool_name)
        return 0
    if _is_fork(tool_name, tool_input):
        return 0  # a fork inherits full context -> no fresh subagent to brief
    if tool_name == "Bash":
        text = _dispatch_text(tool_input, payload.get("cwd"))
        if text is None:
            return 0  # not a dispatch: every other Bash call passes silently
    else:
        text = _delegation_text(tool_name, tool_input)
    if not text.strip() or not _is_code_shaped(text) or _is_briefed(text):
        return 0  # nothing to enforce -> allow silently (no output = proceed)

    idx = _index_path()
    if tool_name == "Bash":  # a stateless dispatch reads no disk: "tell it to read" can't work
        reason = ("📝 brief-agents: this free-agent-tool dispatch looks like architecture/code "
                  "work, but its payload doesn't carry the agent-briefing index. A dispatch "
                  "cannot read files, so add %s to the payload's \"files\" list (it is inlined) "
                  "or paste the relevant rules into the prompt — or add '[no-brief]' to the "
                  "prompt if briefing is genuinely unneeded." % idx)
    else:
        reason = ("📝 brief-agents: this looks like architecture/code delegation, but the prompt "
                  "doesn't reference the agent-briefing index. Re-issue the call after briefing "
                  "the subagent with %s (paste the relevant rules or tell it to read that file) "
                  "— or add '[no-brief]' to the prompt if briefing is genuinely unneeded." % idx)

    if tool_name in ("Agent", "Task", "Bash"):
        _emit({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                      "permissionDecision": "deny",
                                      "permissionDecisionReason": reason}})
    else:  # Workflow -> soft, non-blocking reminder
        _emit({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                      "additionalContext": reason}})
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(0)  # last-resort guard: never block a tool call on error
