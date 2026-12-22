#!/usr/bin/env python3
"""Door contracts for the floor rollout (Task 7): hooks.json routes through the door
wrapper, and each door at a no-CLT base floor prints ONE reason (never SILENT, never a
download). Framework-free like tests/test_hook.sh. Usage: python3 tests/test_doors.py

Dual-mode: the AUTHORITATIVE run is this standalone one (exit 1 on any problem);
pytest also collects the test_* functions but ignores their returned problem lists
(run-to-completion lesson on resume-interrupted 0.10.1), so rtc-ship's test_cmd runs
this file directly.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOOR = os.path.join(ROOT, "bin", "brief-agents")
# Read, not Bash: since 0.3.0 the pretool hook gates Bash (dispatches) and an ordinary Bash
# call leaves the door silently before Python, so a Bash probe would skip the floor path.
AUDIT_PAYLOAD = ('{"tool_name":"Read","tool_input":{"file_path":"x"},'
                 '"session_id":"floor-audit"}')


def hooks_json_commands():
    with open(os.path.join(ROOT, "hooks", "hooks.json"), encoding="utf-8") as f:
        doc = json.load(f)
    return [h["command"] for evs in doc["hooks"].values() for e in evs
            for h in e.get("hooks", [])]


def _floor_env(home, full_path=True):
    """Worst spawner PATH: no python3 of our own; DEVELOPER_DIR=/nonexistent makes even a
    CLT Mac's /usr/bin/python3 shim fail its version probe, which the door must detect
    instead of executing blindly (the shim must NEVER be executed — it opens an install
    dialog). HOME/TMPDIR isolated so no private door-kit uv is found and once-markers
    stay in the sandbox. full_path=False also drops /usr/bin (-> no readlink, no
    xcode-select): exercises the `ls -l` chase fallback of the symlink tests. With
    xcode-select off PATH the kit probes /usr/bin/python3 by ABSOLUTE path (its
    Linux/no-xcode-select branch) — on a CLT Mac that is a real python, so the env pins
    DOOR_SHIM_PYTHON to a nonexistent path to keep the no-python state machine-independent
    (measured 2026-12-13: without this, a CLT Mac exec'd --help and the check could not
    classify)."""
    stub = os.path.join(home, "stub-bin")
    os.makedirs(stub, exist_ok=True)
    curl = os.path.join(stub, "curl")
    with open(curl, "w", encoding="utf-8") as f:
        f.write('#!/bin/sh\ntouch "$0.was-called"\n')
    os.chmod(curl, 0o755)
    path = stub + (":/usr/bin:/bin" if full_path else ":/bin")
    env = {"PATH": path, "HOME": home, "TMPDIR": home}
    if full_path:
        env["DEVELOPER_DIR"] = "/nonexistent"
    else:
        env["DOOR_SHIM_PYTHON"] = os.path.join(home, "no-python3-here")
    return env, os.path.join(stub, "curl.was-called")


def _run(argv, env, stdin_text=None, cwd=ROOT):
    return subprocess.run(argv, input=stdin_text, capture_output=True, text=True,
                          env=env, cwd=cwd, timeout=120)


def test_hooks_json_routes_through_the_door():
    cmds = hooks_json_commands()
    if not cmds:
        return ["hooks.json registers no hook commands"]
    bad = [c for c in cmds if not c.startswith(
        'sh "${CLAUDE_PLUGIN_ROOT}/bin/brief-agents" --hook ')]
    if bad:
        return ["hooks.json commands must route through the door wrapper, got: %r" % bad]
    named = sorted(c.rsplit("--hook ", 1)[1] for c in cmds)
    # pretool twice: Agent|Task|Workflow, and Bash for free-agent-tool dispatches (0.3.0)
    if named != ["check", "pretool", "pretool"]:
        return ["hooks.json must name the hook entries via --hook (check, pretool x2), "
                "got: %r" % named]
    return []


def _hook_door_reason_problems(route):
    """The exact hooks.json command under the worst spawner PATH (spawn seam): hook mode
    prints ONE reason on stdout, exit 0, and never downloads (Do-not 9)."""
    home = tempfile.mkdtemp()
    env, curl_flag = _floor_env(home)
    cmd = None
    for c in hooks_json_commands():
        if c.endswith("--hook " + route):
            cmd = c
    if cmd is None:
        return ["no hooks.json command routes --hook %s" % route]
    r = _run(["sh", "-c", cmd.replace("${CLAUDE_PLUGIN_ROOT}", ROOT)], env,
             stdin_text=AUDIT_PAYLOAD)
    problems = []
    if r.returncode != 0:
        problems.append("%s hook door rc=%d (must be 0); stderr=%r"
                        % (route, r.returncode, r.stderr))
    lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
    if len(lines) != 1:
        problems.append("%s hook door must print exactly ONE reason line, got %d: %r"
                        % (route, len(lines), r.stdout))
    for needle in ("needs Python >= 3.9", "xcode-select --install"):
        if needle not in r.stdout:
            problems.append("%s hook door reason must name the dependency and root-free "
                            "route; missing %r in %r" % (route, needle, r.stdout))
    if os.path.exists(curl_flag):
        problems.append("the hook door must never download (curl stub was invoked)")
    shutil.rmtree(home, ignore_errors=True)
    return problems


def test_hook_door_reason_path():
    return _hook_door_reason_problems("check") + _hook_door_reason_problems("pretool")


def test_hook_door_reason_once_per_session():
    home = tempfile.mkdtemp()
    env, _ = _floor_env(home)
    env["DOOR_SESSION"] = "doors-once-test"
    problems = []
    for route in ("check", "pretool"):
        argv = [DOOR, "--hook", route]
        first = _run(argv, env, stdin_text=AUDIT_PAYLOAD)
        second = _run(argv, env, stdin_text=AUDIT_PAYLOAD)
        if first.returncode != 0 or not first.stdout.strip():
            problems.append("%s: first hook run must print the reason once (rc=%d, out=%r)"
                            % (route, first.returncode, first.stdout))
        if second.returncode != 0 or second.stdout.strip():
            problems.append("%s: second hook run in the same session must stay silent "
                            "(rc=%d, out=%r)" % (route, second.returncode, second.stdout))
    shutil.rmtree(home, ignore_errors=True)
    return problems


def test_cli_door_reason_path():
    """Interactive door, no TTY, no interpreter: ONE reason on stderr, exit 1; never a
    download attempt (the uv offer needs a TTY — Do-not 9 holds here too)."""
    home = tempfile.mkdtemp()
    env, curl_flag = _floor_env(home)
    r = _run([DOOR, "--help"], env)
    problems = []
    if r.returncode != 1:
        problems.append("cli door rc=%d (must be 1 without an interpreter)" % r.returncode)
    for needle in ("needs Python >= 3.9", "xcode-select --install"):
        if needle not in r.stderr:
            problems.append("cli door stderr must name the dependency and root-free "
                            "route; got %r" % r.stderr)
    if r.stdout.strip():
        problems.append("cli door must not print to stdout on the reason path: %r" % r.stdout)
    if os.path.exists(curl_flag):
        problems.append("the cli door must not download without a TTY yes")
    shutil.rmtree(home, ignore_errors=True)
    return problems


def test_door_execs_entry_when_python_present():
    """Happy path: with a Python on PATH the door finds it and door_execs the entry,
    which owns the parser — `--help` prints the CLI usage (bin/brief-agents.py's)."""
    r = _run([DOOR, "--help"], dict(os.environ))
    problems = []
    if r.returncode != 0:
        problems.append("door rc=%d with a python present; stderr=%r"
                        % (r.returncode, r.stderr))
    if "brief-agents.py generate" not in r.stdout:
        problems.append("door must exec the real entry: --help usage missing (%r)"
                        % r.stdout[:200])
    return problems


def _brief_agents_env(home):
    """Redirect every index/fingerprint/memory target into a sandbox (like
    test_hook.sh) so hook runs through the door never touch the real ~/.claude."""
    env = dict(os.environ, HOME=home, TMPDIR=home,
               BRIEF_AGENTS_INDEX_FILE=os.path.join(home, "agent-briefing-index.md"),
               BRIEF_AGENTS_FINGERPRINT_FILE=os.path.join(home, "fp"),
               BRIEF_AGENTS_GLOBAL_CLAUDE_MD=os.path.join(home, "CLAUDE.md"),
               BRIEF_AGENTS_INSTALLED_PLUGINS_FILE=os.path.join(home, "ip.json"),
               BRIEF_AGENTS_MEMORY_INDEX_FILE=os.path.join(home, "MEMORY.md"))
    with open(env["BRIEF_AGENTS_GLOBAL_CLAUDE_MD"], "w", encoding="utf-8") as f:
        f.write("# G\n## A rule\nthe gist\n")
    with open(env["BRIEF_AGENTS_INSTALLED_PLUGINS_FILE"], "w", encoding="utf-8") as f:
        f.write('{"plugins":{}}')
    return env


def test_hook_door_check_emits_nudge_with_python():
    """With a Python present, --hook check execs the SessionStart entry: one valid
    SessionStart JSON on stdout (the door's WORKS shape at the CLT floor)."""
    home = tempfile.mkdtemp()
    env = _brief_agents_env(home)
    r = _run([DOOR, "--hook", "check"], env, stdin_text=AUDIT_PAYLOAD)
    problems = []
    if r.returncode != 0:
        problems.append("check hook rc=%d with a python present; stderr=%r"
                        % (r.returncode, r.stderr))
    try:
        doc = json.loads(r.stdout)
        ctx = doc["hookSpecificOutput"]["additionalContext"]
        if "brief-agents" not in ctx:
            problems.append("nudge must name brief-agents, got: %r" % ctx[:120])
        if doc["hookSpecificOutput"]["hookEventName"] != "SessionStart":
            problems.append("wrong hookEventName: %r" % doc["hookSpecificOutput"])
    except Exception as exc:  # noqa: BLE001 - any parse failure is the finding
        problems.append("check hook must emit one valid SessionStart JSON, got %r (%s)"
                        % (r.stdout[:200], exc))
    shutil.rmtree(home, ignore_errors=True)
    return problems


def test_hook_door_pretool_acks_off_matcher_payload():
    """THE 2026-12-09 audit fix: a parseable payload for a tool this hook does not gate
    (the probe's Bash payload; production never sends one — the hooks.json matcher scopes
    the hook to Agent|Task|Workflow) must ACK on stdout, exit 0 — never the SILENT
    allow-silently the audit classified as a broken door."""
    home = tempfile.mkdtemp()
    env = _brief_agents_env(home)
    r = _run([DOOR, "--hook", "pretool"], env, stdin_text=AUDIT_PAYLOAD)
    problems = []
    if r.returncode != 0:
        problems.append("pretool ack rc=%d; stderr=%r" % (r.returncode, r.stderr))
    if "outside this hook's gate" not in r.stdout or "Read" not in r.stdout:
        problems.append("pretool must ack an off-gate payload on stdout, got: %r"
                        % r.stdout[:200])
    shutil.rmtree(home, ignore_errors=True)
    return problems


def test_pretool_denial_preserved_through_door():
    """The enforcement contract is unchanged by the door: a code-shaped unbriefed Agent
    call still gets the deny JSON (test_pretool.sh pins the hook directly; this pins it
    through the spawn seam the hooks.json command builds)."""
    home = tempfile.mkdtemp()
    env = _brief_agents_env(home)
    payload = ('{"tool_name":"Agent","tool_input":{"prompt":"Implement a new feature '
               'in the auth module","description":"x"}}')
    r = _run([DOOR, "--hook", "pretool"], env, stdin_text=payload)
    problems = []
    if r.returncode != 0:
        problems.append("deny path rc=%d; stderr=%r" % (r.returncode, r.stderr))
    if '"permissionDecision": "deny"' not in r.stdout:
        problems.append("code-shaped unbriefed Agent call must still be denied "
                        "through the door, got: %r" % r.stdout[:200])
    shutil.rmtree(home, ignore_errors=True)
    return problems


def test_ordinary_bash_leaves_before_python():
    """0.3.0: the pretool hook matches every Bash call. An ordinary one must exit 0 silently
    BEFORE the Python floor check — proven on the no-Python floor, where reaching the check
    would print the missing-Python reason."""
    home = tempfile.mkdtemp()
    env, _ = _floor_env(home)
    r = _run([DOOR, "--hook", "pretool"], env,
             stdin_text='{"tool_name":"Bash","tool_input":{"command":"git status"}}')
    problems = []
    if r.returncode != 0 or r.stdout.strip() or r.stderr.strip():
        problems.append("ordinary Bash must leave silently before Python, got rc=%d out=%r "
                        "err=%r" % (r.returncode, r.stdout[:200], r.stderr[:200]))
    shutil.rmtree(home, ignore_errors=True)
    return problems


def test_dispatch_denied_through_door():
    """The seam for the new route: a heredoc dispatch payload, JSON-escaped exactly as Claude
    Code sends it, survives the door's stdin hand-off and is denied when unbriefed."""
    home = tempfile.mkdtemp()
    cmd = ("python3 bin/free-agent-tool.py <<'EOF'\n"
           '{"prompt": "Refactor the parser in core.py", "files": ["core.py"]}\nEOF')
    r = _run([DOOR, "--hook", "pretool"], _brief_agents_env(home),
             stdin_text=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}}))
    problems = []
    if r.returncode != 0 or '"permissionDecision": "deny"' not in r.stdout:
        problems.append("unbriefed code dispatch must be denied through the door, got rc=%d "
                        "out=%r" % (r.returncode, r.stdout[:200]))
    shutil.rmtree(home, ignore_errors=True)
    return problems


def test_broken_install_guard_needs_door_kit():
    """A wrapper copy whose ROOT has no lib/door prints ONE reason (`needs door-kit:` —
    matches floor-sandbox's REASON regex), exit 1 — never the raw source crash."""
    home = tempfile.mkdtemp()
    env, _ = _floor_env(home)
    broken = os.path.join(home, "broken")
    os.makedirs(broken)
    shutil.copy2(DOOR, os.path.join(broken, "brief-agents"))
    r = _run([os.path.join(broken, "brief-agents"), "--help"], env)
    problems = []
    if r.returncode != 1:
        problems.append("broken-install rc=%d (must be 1); stderr=%r stdout=%r"
                        % (r.returncode, r.stderr, r.stdout))
    if "needs door-kit:" not in r.stderr:
        problems.append("broken install must print the door-kit reason, got: %r" % r.stderr)
    shutil.rmtree(home, ignore_errors=True)
    return problems


def test_via_symlink_same_reason():
    """Installed-route shape: reached through a symlink with a readlink-less PATH, the
    chase must fall back to `ls -l` (the joyia-keyswitch 0.5.2 crash class) and produce
    the same Python reason as the direct route — never CRASH, never the door-kit guard."""
    home = tempfile.mkdtemp()
    env, _ = _floor_env(home, full_path=False)  # no readlink, no xcode-select, no python3
    link = os.path.join(home, "brief-agents-link")
    os.symlink(DOOR, link)
    r = _run([link, "--help"], env)
    problems = []
    if r.returncode != 1:
        problems.append("via-symlink rc=%d (must be 1); stderr=%r stdout=%r"
                        % (r.returncode, r.stderr, r.stdout))
    if "needs Python >= 3.9" not in r.stderr:
        problems.append("via-symlink must produce the PYTHON reason, got: %r" % r.stderr)
    if "needs door-kit:" in r.stderr:
        problems.append("via-symlink degraded to the door-kit guard — the chase failed "
                        "to resolve ROOT (readlink-less PATH)")
    shutil.rmtree(home, ignore_errors=True)
    return problems


def test_bare_rel_link_joins_its_dir():
    """A link in the door's own dir pointing at the wrapper by BARE name, invoked by
    absolute path: the chase must join the link's directory. The old `SELF=$LINK` case
    dropped the dir, so ROOT came from the caller's CWD and a valid install degraded to
    the door-kit guard."""
    home = tempfile.mkdtemp()
    env, _ = _floor_env(home, full_path=False)
    link = os.path.join(ROOT, "bin", ".t-brief-agents-link")
    os.symlink("brief-agents", link)
    try:
        r = _run([link, "--help"], env)
    finally:
        os.remove(link)
    problems = []
    if r.returncode != 1:
        problems.append("bare-rel-link rc=%d; stderr=%r stdout=%r"
                        % (r.returncode, r.stderr, r.stdout))
    if "needs Python >= 3.9" not in r.stderr or "needs door-kit:" in r.stderr:
        problems.append("bare-rel-link must produce the PYTHON reason (ROOT joined from "
                        "the link's dir), got: %r" % r.stderr)
    shutil.rmtree(home, ignore_errors=True)
    return problems


def test_wrapper_sources_the_uv_library():
    """Regression guard (summon-skills 0.5.0 lesson): door_need_uv lives in
    lib/door/door-uv.sh and is NOT defined by door.sh — a wrapper that forgets to source
    it breaks the private-uv route with 'door_need_uv: not found'."""
    with open(DOOR, encoding="utf-8") as f:
        wrapper = f.read()
    problems = []
    if "lib/door/door-uv.sh" not in wrapper:
        problems.append("wrapper must source lib/door/door-uv.sh")
    r = _run(["sh", "-c",
              '. "$1/lib/door/door.sh"; . "$1/lib/door/door-uv.sh"; '
              'command -v door_need_uv >/dev/null && echo LOADED', "sh", ROOT],
             dict(os.environ))
    if r.returncode != 0 or "LOADED" not in r.stdout:
        problems.append("sourcing both kit libraries must define door_need_uv: %r"
                        % (r.stdout + r.stderr))
    return problems


CHECKS = [("hooks.json routes through the door", test_hooks_json_routes_through_the_door),
          ("hook door reason path (no CLT, spawn seam)", test_hook_door_reason_path),
          ("hook door reason once per session", test_hook_door_reason_once_per_session),
          ("cli door reason path (no CLT, no TTY)", test_cli_door_reason_path),
          ("door execs the entry when python is present",
           test_door_execs_entry_when_python_present),
          ("check hook emits the nudge through the door",
           test_hook_door_check_emits_nudge_with_python),
          ("pretool hook acks an off-matcher payload through the door",
           test_hook_door_pretool_acks_off_matcher_payload),
          ("pretool denial preserved through the door",
           test_pretool_denial_preserved_through_door),
          ("ordinary Bash leaves the door before Python",
           test_ordinary_bash_leaves_before_python),
          ("dispatch denied through the door", test_dispatch_denied_through_door),
          ("broken install prints the door-kit reason",
           test_broken_install_guard_needs_door_kit),
          ("via-symlink route survives a readlink-less PATH",
           test_via_symlink_same_reason),
          ("bare rel-link chase joins its dir", test_bare_rel_link_joins_its_dir),
          ("wrapper sources the uv library", test_wrapper_sources_the_uv_library)]


def main():
    failures = []
    for name, fn in CHECKS:
        if os.uname().sysname != "Darwin" and "no CLT" in name:
            print("  SKIP: %s (the CLT-shim simulation is macOS-only)" % name)
            continue
        problems = fn()
        for p in problems:
            print("  FAIL: %s: %s" % (name, p))
        if not problems:
            print("  PASS: %s" % name)
        failures.extend(problems)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
