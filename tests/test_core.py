#!/usr/bin/env python3
"""Framework-free unit tests for brief_agents_core: scanning, nudge extraction, memory
parsing, ranking, the staleness fingerprint, and full index assembly.

Run: python3 tests/test_core.py    (exit 0 = all pass; nonzero = failure)
No third-party deps — pure stdlib, so it runs directly against the source files."""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
import brief_agents_core as core  # noqa: E402

_fails = []


def check(cond, msg):
    if cond:
        print("  ok:", msg)
    else:
        print("  FAIL:", msg)
        _fails.append(msg)


# --------------------------------------------------------------------------
# scan_claude_md
# --------------------------------------------------------------------------
def test_scan_claude_md():
    print("scan_claude_md")
    body = (
        "# Global instructions\n\n"
        "## Verify before asserting a limitation\n\n"
        "Before telling the user something is unavailable, check the source first.\n\n"
        "## Web search\n\n"
        "Native WebSearch does not work on this machine.\n"
        "### Sub detail\n\n"
        "> a quoted gist line\n"
    )
    secs = core.scan_claude_md(body)
    headers = [h for h, _ in secs]
    check("Verify before asserting a limitation" in headers, "captures ## headers")
    check("Web search" in headers, "captures multiple headers")
    check("Sub detail" in headers, "captures ### headers too")
    gist = dict(secs)["Verify before asserting a limitation"]
    check(gist.startswith("Before telling"), "pulls one-line gist after header")
    check(dict(secs)["Sub detail"] == "a quoted gist line", "strips quote marker in gist")
    check(core.scan_claude_md("") == [], "empty text -> []")
    check(core.scan_claude_md("no headers here at all") == [], "headerless -> []")


# --------------------------------------------------------------------------
# extract_nudge_text
# --------------------------------------------------------------------------
def test_extract_nudge_bash():
    print("extract_nudge_text (bash NUDGE=)")
    script = (
        '#!/usr/bin/env bash\nset -uo pipefail\n'
        'NUDGE="measure-twice: before building durable automation STOP and consult the '
        'skill. Two checks first."\n'
        'printf "%s" "$NUDGE"\n'
    )
    txt = core.extract_nudge_text(script, "measure-twice")
    check(txt.startswith("measure-twice:"), "extracts bash NUDGE= text")
    check("consult the" in txt, "keeps the rule body")


def test_extract_nudge_python():
    print("extract_nudge_text (python string literal)")
    script = (
        'ctx = ("resume-interrupted: your most recent session appears interrupted; '
        'offer to resume. More detail follows.")\n'
        'print(json.dumps({"additionalContext": ctx}))\n'
    )
    txt = core.extract_nudge_text(script, "resume-interrupted")
    check(txt.startswith("resume-interrupted:"), "extracts python nudge by <name>: prefix")


def test_extract_nudge_fallback():
    print("extract_nudge_text (no match)")
    check(core.extract_nudge_text("", "x") == "", "empty script -> ''")
    check(core.extract_nudge_text("echo hi", "measure-twice") == "",
          "no nudge string -> '' (caller falls back to description)")


def test_extract_nudge_truncated_fragment():
    print("extract_nudge_text (truncated python fragment with %s)")
    # mimics resume-interrupted: a multi-line concatenated string whose first physical
    # segment ends dangling on a %s placeholder — should be rejected -> fallback.
    script = (
        'ctx = ("resume-interrupted: your most recent substantive session (%s) appears to have been "\n'
        '       "interrupted mid-task; offer to pick up where it left off." % (ts,))\n'
    )
    txt = core.extract_nudge_text(script, "resume-interrupted")
    check(txt == "", "fragment containing %s rejected so caller falls back to description")


# --------------------------------------------------------------------------
# memory index parsing + ranking
# --------------------------------------------------------------------------
def test_parse_memory_index():
    print("parse_memory_index")
    body = (
        "# Memory Index\n\n"
        "- [Some Project](proj.md) — PROJECT: builds a thing; status open\n"
        "- [A gotcha](gotcha.md) — FEEDBACK: do X not Y\n"
        "- ⏰ [A reminder](rem.md) — REFERENCE: recognize the wifi\n"
        "not a bullet line\n"
    )
    entries = core.parse_memory_index(body)
    check(len(entries) == 3, "parses 3 bullet entries, ignores non-bullets")
    check(entries[0]["ref"] == "proj.md", "captures file ref")
    check(entries[0]["type"] == "project", "infers project type")
    check(entries[1]["type"] == "feedback", "infers feedback type")
    check(entries[2]["type"] == "reference", "infers reference type, tolerates ⏰ prefix")
    check(core.parse_memory_index("") == [], "empty -> []")


def test_rank_memory_entries():
    print("rank_memory_entries")
    entries = [
        {"title": "r", "ref": "r.md", "gist": "", "type": "reference"},
        {"title": "f", "ref": "f.md", "gist": "", "type": "feedback"},
        {"title": "p", "ref": "p.md", "gist": "", "type": "project"},
        {"title": "u", "ref": "u.md", "gist": "", "type": "user"},
    ]
    ranked = [e["type"] for e in core.rank_memory_entries(entries)]
    check(ranked[0] == "feedback" and ranked[1] == "project",
          "feedback+project ranked before reference/user")
    check(ranked.index("reference") > ranked.index("user"),
          "reference ranked last")


# --------------------------------------------------------------------------
# filter_memory_for_agents / cap_with_pointer (agent-relevance filtering)
# --------------------------------------------------------------------------
def test_filter_memory_for_agents():
    print("filter_memory_for_agents")
    entries = [
        {"title": "A gotcha", "ref": "g.md", "gist": "FEEDBACK: do X not Y", "type": "feedback"},
        {"title": "waypoints PROJECT", "ref": "w.md",
         "gist": "published plugin haiggoh/waypoints, a SessionStart hook + skill",
         "type": "project"},
        {"title": "Machine migration restore", "ref": "m.md",
         "gist": "new-MacBook restore complete; toolchain+venvs rebuilt", "type": "project"},
        {"title": "Corporate wifi fingerprint", "ref": "wifi.md",
         "gist": "REFERENCE: recognize P7S1-Corp SSID", "type": "reference"},
        {"title": "Personal shorthand", "ref": "u.md",
         "gist": "read 'wrap' as wrap up the session", "type": "user"},
        {"title": "Untyped note", "ref": "n.md", "gist": "no type cue at all", "type": ""},
    ]
    kept = core.filter_memory_for_agents(entries)
    titles = [e["title"] for e in kept]
    check("A gotcha" in titles, "keeps feedback entries unconditionally")
    check("waypoints PROJECT" in titles,
          "keeps a project entry that names a plugin/hook/skill (tool-relevant)")
    check("Machine migration restore" not in titles,
          "drops a project entry that's really a status log (no tool keywords)")
    check("Corporate wifi fingerprint" not in titles, "drops reference entries entirely")
    check("Personal shorthand" not in titles, "drops user entries entirely")
    check("Untyped note" not in titles, "drops untyped entries entirely")
    check(len(kept) == 2, "exactly the 2 agent-relevant entries survive")
    check(core.filter_memory_for_agents([]) == [], "empty input -> []")


def test_cap_with_pointer():
    print("cap_with_pointer")
    entries = [{"n": i} for i in range(25)]
    kept, pointer = core.cap_with_pointer(entries, 18, "~/.../MEMORY.md")
    check(len(kept) == 18, "trims to the limit")
    check(pointer is not None, "emits a pointer line when entries were dropped")
    check("7 more" in pointer, "pointer states the exact drop count")
    check("MEMORY.md" in pointer, "pointer names where to look for the rest")

    small = [{"n": i} for i in range(5)]
    kept2, pointer2 = core.cap_with_pointer(small, 18, "~/.../MEMORY.md")
    check(len(kept2) == 5 and pointer2 is None,
          "no pointer emitted when nothing was dropped (not a silent cap, just no cap)")

    exact = [{"n": i} for i in range(18)]
    kept3, pointer3 = core.cap_with_pointer(exact, 18, "x")
    check(len(kept3) == 18 and pointer3 is None, "exact-limit count triggers no pointer")

    one_over = [{"n": i} for i in range(19)]
    _, pointer4 = core.cap_with_pointer(one_over, 18, "x")
    check("1 more entry" in pointer4, "singular phrasing for exactly one dropped entry")


# --------------------------------------------------------------------------
# fingerprint / staleness
# --------------------------------------------------------------------------
def test_fingerprint():
    print("compute_fingerprint")
    with tempfile.TemporaryDirectory() as d:
        a = os.path.join(d, "a"); b = os.path.join(d, "b")
        open(a, "w").write("x"); open(b, "w").write("y")
        f1 = core.compute_fingerprint([a, b])
        f2 = core.compute_fingerprint([b, a])
        check(f1 == f2, "order-independent (sorted before hashing)")
        missing = os.path.join(d, "nope")
        fm1 = core.compute_fingerprint([a, missing])
        check(len(fm1) == 64, "missing file contributes a stable token, no crash")
        # touch a to change mtime
        import time
        time.sleep(0.01)
        os.utime(a, None)
        f3 = core.compute_fingerprint([a, b])
        check(f3 != f1, "mtime change flips the fingerprint")
        # a file appearing flips it too
        open(missing, "w").write("z")
        fm2 = core.compute_fingerprint([a, missing])
        check(fm2 != fm1, "a file appearing flips the fingerprint")


def test_is_stale():
    print("is_stale")
    with tempfile.TemporaryDirectory() as d:
        idx = os.path.join(d, "index.md")
        fp = os.path.join(d, "fp")
        src = os.path.join(d, "CLAUDE.md")
        open(src, "w").write("# t\n## H\ngist\n")
        os.environ["BRIEF_AGENTS_INDEX_FILE"] = idx
        os.environ["BRIEF_AGENTS_FINGERPRINT_FILE"] = fp
        os.environ["BRIEF_AGENTS_GLOBAL_CLAUDE_MD"] = src
        os.environ["BRIEF_AGENTS_INSTALLED_PLUGINS_FILE"] = os.path.join(d, "ip.json")
        os.environ["BRIEF_AGENTS_MEMORY_INDEX_FILE"] = os.path.join(d, "MEMORY.md")
        try:
            check(core.is_stale(d) is True, "missing index -> stale")
            core.generate(d)
            check(core.is_stale(d) is False, "fresh after generate")
            import time; time.sleep(0.01); os.utime(src, None)
            check(core.is_stale(d) is True, "source mtime change -> stale again")
        finally:
            for k in ("BRIEF_AGENTS_INDEX_FILE", "BRIEF_AGENTS_FINGERPRINT_FILE",
                      "BRIEF_AGENTS_GLOBAL_CLAUDE_MD", "BRIEF_AGENTS_INSTALLED_PLUGINS_FILE",
                      "BRIEF_AGENTS_MEMORY_INDEX_FILE"):
                os.environ.pop(k, None)


def test_generate_degraded_scan_no_fresh_stamp():
    """Waypoint brief-agents-core-does: generate() must NOT stamp the fingerprint
    fresh when an input EXISTS but cannot be READ. The fingerprint is path+mtime
    only, and chmod/ACL changes move ctime, not mtime — so without a guard, an
    empty scan (fail-safe readers returned '') is latched FRESH forever and the
    PreToolUse guard points orchestrators at an index that says '_(none found)_'."""
    print("generate degraded scan")
    with tempfile.TemporaryDirectory() as d:
        idx = os.path.join(d, "index.md")
        fp = os.path.join(d, "fp")
        src = os.path.join(d, "CLAUDE.md")
        open(src, "w").write("# t\n## H\ngist\n")
        # an input that EXISTS but cannot be opened for reading: a directory
        # (EISDIR) — needs no chmod, so the test is permission-independent
        unreadable = os.path.join(d, "unreadable.json")
        os.makedirs(unreadable)
        os.environ["BRIEF_AGENTS_INDEX_FILE"] = idx
        os.environ["BRIEF_AGENTS_FINGERPRINT_FILE"] = fp
        os.environ["BRIEF_AGENTS_GLOBAL_CLAUDE_MD"] = src
        os.environ["BRIEF_AGENTS_INSTALLED_PLUGINS_FILE"] = unreadable
        os.environ["BRIEF_AGENTS_MEMORY_INDEX_FILE"] = os.path.join(d, "MEMORY.md")
        try:
            core.generate(d)
            check(core.is_stale(d) is True,
                  "degraded scan (existing but unreadable input) must NOT stamp fresh")
            stamp = open(fp).read().strip()
            check(stamp != core.compute_fingerprint(core.fingerprint_inputs(d)),
                  "stamp is a sentinel, never the real hash (is_stale stays True)")
            check("_(no plugin nudges found)_" in open(idx).read(),
                  "index honestly shows the empty section while degraded")
            # heal: replace the unreadable entry with a readable file
            os.rmdir(unreadable)
            open(unreadable, "w").write('{"plugins":{}}')
            check(core.is_stale(d) is True, "heal detected (sentinel != real hash)")
            core.generate(d)
            check(core.is_stale(d) is False, "fresh once inputs are readable again")
            check("**H**" in open(idx).read(), "content lands after the heal")
        finally:
            for k in ("BRIEF_AGENTS_INDEX_FILE", "BRIEF_AGENTS_FINGERPRINT_FILE",
                      "BRIEF_AGENTS_GLOBAL_CLAUDE_MD", "BRIEF_AGENTS_INSTALLED_PLUGINS_FILE",
                      "BRIEF_AGENTS_MEMORY_INDEX_FILE"):
                os.environ.pop(k, None)


# --------------------------------------------------------------------------
# load_installed_plugins + plugin_briefing_line
# --------------------------------------------------------------------------
def test_load_installed_plugins():
    print("load_installed_plugins")
    data = {"plugins": {
        "foo@haiggoh": [{"installPath": "/x/foo"}],
        "bar@official": [{"installPath": "/x/bar"}],
    }}
    got = core.load_installed_plugins(data)
    names = sorted(p["name"] for p in got)
    check(names == ["bar", "foo"], "extracts all plugin names")
    check(core.load_installed_plugins({}) == [], "malformed -> []")


def test_plugin_briefing_line():
    print("plugin_briefing_line")
    # fake a plugin whose hook script has a NUDGE, via injected script_reader
    with tempfile.TemporaryDirectory() as d:
        pdir = os.path.join(d, "p")
        os.makedirs(os.path.join(pdir, "hooks"))
        os.makedirs(os.path.join(pdir, ".claude-plugin"))
        open(os.path.join(pdir, "hooks", "hooks.json"), "w").write(
            '{"hooks":{"SessionStart":[{"hooks":[{"type":"command",'
            '"command":"bash \\"${CLAUDE_PLUGIN_ROOT}/hooks/nudge.sh\\""}]}]}}')
        open(os.path.join(pdir, "hooks", "nudge.sh"), "w").write(
            'NUDGE="demo-plugin: do the thing before the other thing."\n')
        open(os.path.join(pdir, ".claude-plugin", "plugin.json"), "w").write(
            '{"description":"fallback desc"}')
        bl = core.plugin_briefing_line(
            {"name": "demo-plugin", "installPath": pdir, "marketplace": "haiggoh"})
        check(bl["text"].startswith("demo-plugin:"), "prefers extracted nudge text")
        check(bl["has_nudge"] is True, "flags nudge present")

        # a plugin with no hook falls back to description
        pdir2 = os.path.join(d, "q")
        os.makedirs(os.path.join(pdir2, ".claude-plugin"))
        open(os.path.join(pdir2, ".claude-plugin", "plugin.json"), "w").write(
            '{"description":"just a description"}')
        bl2 = core.plugin_briefing_line({"name": "q", "installPath": pdir2})
        check(bl2["text"] == "just a description", "falls back to plugin.json description")


# --------------------------------------------------------------------------
# build_index end-to-end (memory present AND absent)
# --------------------------------------------------------------------------
def test_build_index():
    print("build_index")
    with tempfile.TemporaryDirectory() as home:
        cwd = os.path.join(home, "proj")
        os.makedirs(cwd)
        gclaude = os.path.join(home, ".claude", "CLAUDE.md")
        os.makedirs(os.path.dirname(gclaude))
        open(gclaude, "w").write("# G\n## Rule one\nthe gist of rule one\n")
        # project CLAUDE.md
        open(os.path.join(cwd, "CLAUDE.md"), "w").write("# P\n## Proj rule\nproj gist\n")
        ip = os.path.join(home, ".claude", "plugins", "installed_plugins.json")
        os.makedirs(os.path.dirname(ip))
        open(ip, "w").write('{"plugins":{}}')

        os.environ["BRIEF_AGENTS_GLOBAL_CLAUDE_MD"] = gclaude
        os.environ["BRIEF_AGENTS_INSTALLED_PLUGINS_FILE"] = ip
        try:
            # memory ABSENT -> defensively skipped, no crash
            os.environ["BRIEF_AGENTS_MEMORY_INDEX_FILE"] = os.path.join(home, "nope", "MEMORY.md")
            txt = core.build_index(cwd, home=home)
            check("Rule one" in txt, "includes global CLAUDE.md section header")
            check("Proj rule" in txt, "includes project CLAUDE.md section header")
            check("no memory index" in txt.lower(), "memory absent -> skipped note, no crash")

            # memory PRESENT: mix of feedback / tool-relevant project / status-log project /
            # reference / user, to prove the filter operates end-to-end through build_index.
            mem = os.path.join(home, "mem", "MEMORY.md")
            os.makedirs(os.path.dirname(mem))
            open(mem, "w").write(
                "# Memory Index\n"
                "- [Thing](t.md) — FEEDBACK: do X\n"
                "- [Some Plugin](plug.md) — PROJECT: published plugin haiggoh/some-plugin, a hook\n"
                "- [Migration log](mig.md) — PROJECT: new laptop restore complete, toolchain rebuilt\n"
                "- [Wifi note](wifi.md) — REFERENCE: recognize the corp SSID\n"
                "- [Shorthand](short.md) — read 'wrap' as wrap up\n"
            )
            os.environ["BRIEF_AGENTS_MEMORY_INDEX_FILE"] = mem
            txt2 = core.build_index(cwd, home=home)
            check("Thing" in txt2 and "t.md" in txt2, "includes feedback entry + file pointer")
            check("Some Plugin" in txt2, "includes tool-relevant project entry")
            check("Migration log" not in txt2, "drops status-log project entry (no tool cue)")
            check("Wifi note" not in txt2, "drops reference entry entirely")
            check("Shorthand" not in txt2, "drops user entry entirely")
            check("~/" in txt2, "paths shown with ~ for portability")

            # memory PRESENT but nothing survives the filter -> explicit skip note, no crash
            mem_empty = os.path.join(home, "mem2", "MEMORY.md")
            os.makedirs(os.path.dirname(mem_empty))
            open(mem_empty, "w").write("# Memory Index\n- [Wifi](w.md) — REFERENCE: some fact\n")
            os.environ["BRIEF_AGENTS_MEMORY_INDEX_FILE"] = mem_empty
            txt3 = core.build_index(cwd, home=home)
            check("no feedback/tool-relevant-project entries" in txt3,
                  "all-filtered-out memory index -> explicit skip note, not a blank section")

            # cap-with-pointer fires when the filtered set exceeds MEMORY_AGENT_LIMIT
            mem_big = os.path.join(home, "mem3", "MEMORY.md")
            os.makedirs(os.path.dirname(mem_big))
            body = "# Memory Index\n" + "".join(
                "- [Fix %d](fix%d.md) — FEEDBACK: correction number %d\n" % (i, i, i)
                for i in range(core.MEMORY_AGENT_LIMIT + 5))
            open(mem_big, "w").write(body)
            os.environ["BRIEF_AGENTS_MEMORY_INDEX_FILE"] = mem_big
            txt4 = core.build_index(cwd, home=home)
            check("5 more entries" in txt4, "cap-with-pointer surfaces the exact drop count")
            check(txt4.count("FEEDBACK: correction number") == core.MEMORY_AGENT_LIMIT,
                  "inlines exactly the capped count, not the full set")
        finally:
            for k in ("BRIEF_AGENTS_GLOBAL_CLAUDE_MD", "BRIEF_AGENTS_INSTALLED_PLUGINS_FILE",
                      "BRIEF_AGENTS_MEMORY_INDEX_FILE"):
                os.environ.pop(k, None)


def test_cwd_slug():
    print("cwd_slug")
    check(core.cwd_slug("/Users/bra0002h") == "-Users-bra0002h", "slugs / to -")
    check(core.cwd_slug("/a/b.c") == "-a-b-c", "slugs . to - as well")


def test_project_scope_is_current_repo_only():
    """2026-12-22: the depth-4 walk listed 10,575 dirs from ~/ClaudeWorkspace (25-170 s under
    load) to find 2 files. A subagent only needs the repo being worked on (user, 2026-12-22):
    cwd up to its git root, never below cwd, never above the root; no repo -> cwd only."""
    print("find_project_claude_mds = current repo only")
    with tempfile.TemporaryDirectory() as top:
        top = os.path.realpath(top)
        ws, repo, sub = (os.path.join(top, p) for p in ("ws", "ws/repo", "ws/repo/sub"))
        # planted ancestor: must stay OUT in both the repo and the no-repo case
        open(os.path.join(top, "CLAUDE.md"), "w").write("# above the workspace\n")
        for d in (ws, repo, sub):
            os.makedirs(d, exist_ok=True)
            open(os.path.join(d, "CLAUDE.md"), "w").write("# x\n")
        open(os.path.join(repo, "AGENTS.md"), "w").write("# x\n")
        open(os.path.join(repo, ".git"), "w").write("gitdir: elsewhere\n")  # worktree-style .git FILE
        got = core.find_project_claude_mds(sub)
        want = sorted([os.path.join(sub, "CLAUDE.md"), os.path.join(repo, "CLAUDE.md"),
                       os.path.join(repo, "AGENTS.md")])
        check(got == want, "from a repo subdir: cwd up to the git root (got %r)" % got)
        check(core.find_project_claude_mds(repo) == sorted([os.path.join(repo, "AGENTS.md"),
                                                            os.path.join(repo, "CLAUDE.md")]),
              "at the repo root: never walks down into sub/")
        check(core.find_project_claude_mds(ws) == [os.path.join(ws, "CLAUDE.md")],
              "outside a repo: the cwd's own files only, no walk into child repos")


def test_refresh_skips_when_locked():
    """Concurrent session starts must not run concurrent refreshes: the second one sees the
    lock and leaves without scanning."""
    print("refresh_locked")
    import fcntl
    with tempfile.TemporaryDirectory() as d:
        open(os.path.join(d, "CLAUDE.md"), "w").write("# t\n## H\ngist\n")
        env = {"BRIEF_AGENTS_INDEX_FILE": os.path.join(d, "index.md"),
               "BRIEF_AGENTS_FINGERPRINT_FILE": os.path.join(d, "fp"),
               "BRIEF_AGENTS_GLOBAL_CLAUDE_MD": os.path.join(d, "CLAUDE.md"),
               "BRIEF_AGENTS_INSTALLED_PLUGINS_FILE": os.path.join(d, "ip.json"),
               "BRIEF_AGENTS_MEMORY_INDEX_FILE": os.path.join(d, "MEMORY.md")}
        os.environ.update(env)
        try:
            with open(core.refresh_lock_path(), "w") as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                check(core.refresh_locked(d) == "busy", "held lock -> busy")
                check(not os.path.exists(env["BRIEF_AGENTS_INDEX_FILE"]), "busy run writes nothing")
            check(core.refresh_locked(d) == "generated", "free lock + stale -> generated")
            check(core.refresh_locked(d) == "fresh", "free lock + fresh -> fresh")
        finally:
            for k in env:
                os.environ.pop(k, None)


def main():
    for fn in (test_project_scope_is_current_repo_only, test_refresh_skips_when_locked,
               test_scan_claude_md, test_extract_nudge_bash, test_extract_nudge_python,
               test_extract_nudge_fallback, test_extract_nudge_truncated_fragment,
               test_parse_memory_index, test_rank_memory_entries,
               test_filter_memory_for_agents, test_cap_with_pointer,
               test_fingerprint, test_is_stale, test_generate_degraded_scan_no_fresh_stamp,
               test_load_installed_plugins,
               test_plugin_briefing_line, test_build_index, test_cwd_slug):
        fn()
    if _fails:
        print("\nFAILURES: %d" % len(_fails))
        return 1
    print("\nALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
