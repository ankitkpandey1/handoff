"""Phase 2: SessionEnd, the end-of-session update, eviction, briefing order, drift, markers."""

from __future__ import annotations

import json
import subprocess
import time

import pytest

from handoff import endjob, state
from handoff.events import Paths


def model_json(**over) -> str:
    base = {
        "status_line": "Report drafted; tests pass; one question open.",
        "tasks": [
            {"task": "parse input", "status": "done", "evidence": "tests/test_parse.py"},
            {"task": "old spike", "status": "dropped", "evidence": "replaced by sqlite"},
            {"task": "write report", "status": "in progress", "evidence": "draft exists"},
            {"task": "review report", "status": "not started", "evidence": "-"},
        ],
        "decisions": [{"what": "use sqlite", "why": "simplest", "who": "user"}],
        "alignment": [
            {"ask_id": "A-1", "status": "in progress", "what_claude_did": "drafted",
             "aligned": True, "deviation": "-"},
            {"ask_id": "A-2", "status": "done", "what_claude_did": "answered ORCHID",
             "aligned": True, "deviation": "-"},
        ],
        "deviations_needing_user": [
            {"ask_id": "A-1", "asked": "ship by Friday", "done": "draft only",
             "why_differs": "needs data you have"},
        ],
        "deadlines": [{"text": "2030-01-01 10:00 UTC - ship report", "source_ask_id": "A-1"}],
        "next_action": "Finish the report.",
    }  # fmt: skip
    base.update(over)
    return "```json\n" + json.dumps(base) + "\n```"


def apply(inp, text):
    """One worker round without the model: build the prompt's inputs, then commit `text`."""
    _, rev, judged = endjob.build_prompt(inp)
    return endjob.apply(inp, text, rev, judged, None)


def asks_of(inp):
    return {a["id"]: a["status"] for a in state.load(Paths(inp).state)["asks"]}


def setup_session(env, sid="send00000-1"):
    tr = env.transcript()
    tr.user("Build the report. Ship by Friday 17:00 please.")
    tr.assistant([{"type": "text", "text": "drafting"}])
    tr.user("Also answer: what is the code word? It is ORCHID.")
    env.hook("PreCompact", env.payload(sid, tr, trigger="auto"))
    return tr, {"session_id": sid, "cwd": str(env.repo), "transcript_path": str(tr.path)}


def start(env, sid, source="startup"):
    return env.hook("SessionStart", {"session_id": sid, "cwd": str(env.repo), "source": source})


# ---------- parsing and validation ----------


def test_parse_json_handles_fences_and_prose():
    assert endjob.parse_json('Sure!\n```json\n{"a": 1}\n```')["a"] == 1
    for bad in ("no json here", "[1, 2]", "{broken"):
        with pytest.raises(ValueError):
            endjob.parse_json(bad)


def test_validate_trims_words_drops_unknown_ids_and_normalises():
    long = " ".join(f"w{i}" for i in range(40))
    obj = json.loads(model_json(status_line=long)[8:-4])
    obj["tasks"][0]["status"] = "WEIRD"
    obj["alignment"].append({"ask_id": "A-77", "status": "done"})
    obj["deviations_needing_user"].append({"ask_id": "A-88", "asked": "x"})
    obj["alignment"][0]["aligned"] = False
    v = endjob.validate(obj, {"A-1", "A-2"})
    assert len(v["status_line"].split()) == 20 and v["status_line"].endswith("…")
    assert v["tasks"][0]["status"] == "in progress"  # an unknown status is never 'done'
    assert [a["ask_id"] for a in v["alignment"]] == ["A-1", "A-2"]
    assert v["alignment"][0]["aligned"] == "no"
    assert v["unknown"] == ["A-77", "A-88"]
    assert all(len(r["text"]) <= 300 for r in v["needs_you"])


# ---------- apply: new record, history copy, eviction ----------


def test_apply_writes_record_copies_history_and_evicts_finished(env):
    tr, inp = setup_session(env)
    before = (env.project / "sessions" / "send00000-1.md").read_text()
    apply(inp, model_json())
    rec = (env.project / "sessions" / "send00000-1.md").read_text()
    assert "trigger end" in rec
    hist = list((env.project / "history").glob("*.md"))
    assert before in [h.read_text() for h in hist]  # the previous record is kept
    full = [h.read_text() for h in hist if h.name.endswith("-pre-evict.md")]
    assert len(full) == 1 and "parse input | done" in full[0]  # and the record before eviction
    assert "write report" in rec and "review report" in rec
    tasks = rec.split("### Task matrix")[1].split("### Deadlines")[0]
    assert "parse input" not in tasks and "old spike" not in tasks  # finished tasks evicted
    assert "A-2" not in rec.split("## Asks ledger")[1].split("## Deadline")[0]
    assert "A-1" in rec
    assert asks_of(inp) == {"A-1": "open", "A-2": "archived"}
    assert "## Status\nReport drafted" in rec
    assert 'A-1: asked "ship by Friday"' in rec
    assert 'Done since last session\nparse input; old spike; A-2 "Also answer' in rec
    assert (env.project / "LATEST.md").read_text() == rec


def test_apply_with_unknown_and_missing_ids(env):
    tr, inp = setup_session(env)
    obj = json.loads(model_json()[8:-4])
    obj["alignment"] = [obj["alignment"][1], {"ask_id": "A-42", "status": "done"}]  # no A-1 row
    apply(inp, "```" + json.dumps(obj) + "```")
    rec = (env.project / "sessions" / "send00000-1.md").read_text()
    assert "A-42" in rec.split("## Notes")[1]
    assert asks_of(inp)["A-1"] == "unverified"


def test_apply_failure_leaves_record_unchanged(env):
    tr, inp = setup_session(env)
    path = env.project / "sessions" / "send00000-1.md"
    before = path.read_text()
    with pytest.raises(ValueError):
        apply(inp, "the model rambled instead of JSON")
    assert path.read_text() == before


# ---------- briefing at the next start ----------


def test_briefing_order_done_since_shown_once_and_deadline_as_written(env):
    tr, inp = setup_session(env)
    apply(inp, model_json())
    out = start(env, "snew00000-9").stdout
    assert out.startswith("Latest handoff from session send0000")
    order = [out.index(k) for k in ("Status:", "Needs you:", "Open tasks:", "Decisions:",
                                    "Deadlines:", "Done since last session:")]  # fmt: skip
    assert order == sorted(order)
    assert "2030-01-01 10:00 UTC - ship report | A-1\n" in out and "due in" not in out
    assert "parse input" in out.split("Done since last session:")[1]
    assert "parse input" not in out.split("Open tasks:")[1].split("Decisions:")[0]
    again = start(env, "snew00000-9").stdout
    assert "Done since last session" not in again
    assert "Done since last session" not in (env.project / "LATEST.md").read_text()
    assert "Done since last session" not in (env.project / "sessions/send00000-1.md").read_text()


def test_done_since_survives_a_later_precompact_until_shown(env):
    tr, inp = setup_session(env)
    apply(inp, model_json())
    env.hook("PreCompact", env.payload("send00000-1", tr, trigger="auto"))
    assert "Done since last session: parse input" in start(env, "snew00000-9").stdout


def test_drift_line_names_commits_and_files(env):
    tr, inp = setup_session(env)
    apply(inp, model_json())
    for n in range(3):
        (env.repo / f"f{n}.txt").write_text(str(n))
        subprocess.run(["git", "add", "-A"], cwd=env.repo, check=True)
        subprocess.run(["git", "commit", "-qm", f"c{n}"], cwd=env.repo, check=True)
    out = start(env, "snew00000-9").stdout
    line = [ln for ln in out.splitlines() if ln.startswith("Drift:")][0]
    assert "3 commits" in line and "f0.txt" in line and "f2.txt" in line


def test_no_drift_line_when_head_is_unchanged(env):
    tr, inp = setup_session(env)
    assert "Drift:" not in start(env, "snew00000-9").stdout


def test_end_pending_and_end_failed_lines(env):
    tr, inp = setup_session(env)
    sessions = env.project / "sessions"
    (sessions / "send00000-1.end-pending").write_text(
        json.dumps({"started_at": time.time() - 30, "pid": 1})
    )
    assert "End-of-session update still running for session send0000" in start(env, "snew1").stdout
    (sessions / "send00000-1.end-pending").write_text(
        json.dumps({"started_at": time.time() - 3600, "pid": 1})
    )
    assert "still running" not in start(env, "snew1").stdout  # too old to be believed
    (sessions / "send00000-1.end-failed").write_text(json.dumps({"reason": "claude exit 1: boom"}))
    out = start(env, "snew1").stdout
    assert "End-of-session update failed for session send0000 (claude exit 1: boom)" in out


# ---------- SessionEnd hook ----------


def end(env, sid, tr, **envv):
    t0 = time.monotonic()
    r = env.hook("SessionEnd", env.payload(sid, tr, reason="other"), **envv)
    return r, time.monotonic() - t0


def wait_for(path, seconds=15):
    end_at = time.monotonic() + seconds
    while time.monotonic() < end_at:
        if path.exists():
            return True
        time.sleep(0.1)
    return False


def test_session_end_is_fast_spawns_worker_and_failure_leaves_record(env):
    tr, inp = setup_session(env)
    tr.assistant([{"type": "text", "text": "more work done"}])
    path = env.project / "sessions" / "send00000-1.md"
    before = path.read_text()
    r, took = end(env, "send00000-1", tr)
    assert (r.returncode, r.stdout) == (0, "")
    assert took < 0.5, took
    failed = env.project / "sessions" / "send00000-1.end-failed"
    assert wait_for(failed)  # the worker ran detached and failed: no claude binary
    assert "FileNotFoundError" in json.loads(failed.read_text())["reason"]
    assert not (env.project / "sessions" / "send00000-1.end-pending").exists()
    assert path.read_text() == before  # record unchanged on failure
    assert "failed" in start(env, "snew1").stdout


def test_session_end_noops(env):
    tr, inp = setup_session(env)
    marker = env.project / "sessions" / "send00000-1.end-pending"
    failed = env.project / "sessions" / "send00000-1.end-failed"
    # nothing new since the record: no activity
    r, _ = end(env, "send00000-1", tr)
    assert r.stdout == "" and not marker.exists()
    # new activity, but under the loop guard or with the model off
    tr.assistant([{"type": "text", "text": "more"}])
    for guard in ({"HANDOFF_WORKER": "1"}, {"HANDOFF_END_MODEL": "off"}):
        r, took = end(env, "send00000-1", tr, **guard)
        assert (r.returncode, r.stdout) == (0, "") and took < 0.5
    time.sleep(1)
    assert not marker.exists() and not failed.exists()


def test_session_end_second_call_with_fresh_marker_does_not_spawn_again(env):
    tr, inp = setup_session(env)
    tr.assistant([{"type": "text", "text": "more"}])
    marker = env.project / "sessions" / "send00000-1.end-pending"
    marker.write_text(json.dumps({"started_at": time.time(), "pid": 1}))
    end(env, "send00000-1", tr)
    time.sleep(1)
    assert marker.exists()
    assert not (env.project / "sessions" / "send00000-1.end-failed").exists()


def test_session_end_bad_input_exits_zero(env):
    for raw in ("", "nope", "{}", '{"session_id": "x/../y"}'):
        r = env.hook("SessionEnd", None, raw=raw)
        assert (r.returncode, r.stdout) == (0, "")


def test_worker_records_why_it_failed_and_rejects_an_invalid_session(env, tmp_path):
    tr = env.transcript()
    tr.user("something to record")
    r = env.cli("endworker", "--session", "snone0000-1", "--transcript", str(tr.path))
    assert r.returncode == 1
    failed = env.project / "sessions" / "snone0000-1.end-failed"
    assert "FileNotFoundError" in json.loads(failed.read_text())["reason"]  # no claude binary
    bad = env.cli("endworker", "--session", "../x", "--transcript", "/nonexistent")
    assert bad.returncode != 0 and "unusable session id" in bad.stderr
    assert sorted(f.name for f in (env.project / "sessions").iterdir() if "x" in f.name) == []


def test_worker_prompt_caps_input_and_states_omissions(env, monkeypatch):
    from handoff import config

    tr = env.transcript()
    tr.user("the user's only ask")
    for i in range(20):
        tr.assistant([{"type": "text", "text": f"reply {i} " + "x" * 1000}])
    monkeypatch.setattr(config, "WORKER_INPUT_CAP", 8000)
    inp = {"session_id": "scap00000-1", "cwd": str(env.repo), "transcript_path": str(tr.path)}
    prompt = endjob.build_prompt(inp)[0]
    assert "A-1 [open]: the user's only ask" in prompt  # prompts are never dropped
    assert "reply 19" in prompt and "reply 0 " not in prompt
    assert " oldest replies omitted" in prompt and "(0 oldest" not in prompt
    assert len(prompt) <= 8000 + 600


def test_records_stay_crisp_after_end_update(env):
    tr = env.transcript()
    for i in range(10):
        tr.user(f"Please do thing number {i}: update the module and keep the tests green.")
    env.hook("PreCompact", env.payload("scrisp2-1", tr, trigger="auto"))
    inp = {"session_id": "scrisp2-1", "cwd": str(env.repo), "transcript_path": str(tr.path)}
    obj = {
        "status_line": "Ten things in flight.",
        "tasks": [{"task": f"thing {i}", "status": "in progress", "evidence": f"t{i}"} for i in range(8)],
        "decisions": [{"what": f"decision {i}", "why": "reason", "who": "user"} for i in range(5)],
        "alignment": [
            {"ask_id": f"A-{i}", "status": "in progress", "what_claude_did": "editing",
             "aligned": True, "deviation": "-"} for i in range(1, 11)
        ],
        "next_action": "run tests",
    }  # fmt: skip
    apply(inp, json.dumps(obj))
    out = start(env, "snew1").stdout
    assert 500 < len(out) < 3000, len(out)  # something real was injected, and it is short
    assert (
        out.count("thing number") == 10
        and "Open tasks:" in out
        and "Next action:\nrun tests" in out
    )


def test_prompt_puts_each_reply_under_the_ask_it_answers(env):
    tr = env.transcript()
    tr.user("first ask")
    tr.assistant([{"type": "text", "text": "long answer to first"}])
    tr.user("second ask")
    tr.assistant([{"type": "text", "text": "ORCHID"}])
    inp = {"session_id": "sorder000-1", "cwd": str(env.repo), "transcript_path": str(tr.path)}
    prompt = endjob.build_prompt(inp)[0]
    order = [prompt.index(k) for k in ("A-1 [open]: first ask", "long answer to first",
                                       "A-2 [open]: second ask", "assistant: ORCHID")]  # fmt: skip
    assert order == sorted(order)


def test_archived_asks_never_come_back(env):
    tr, inp = setup_session(env)
    apply(inp, model_json())  # A-2 done -> archived
    again = json.loads(model_json()[8:-4])
    again["alignment"] = [
        {"ask_id": "A-2", "status": "in progress", "what_claude_did": "x", "aligned": True},
        {"ask_id": "A-1", "status": "in progress", "what_claude_did": "y", "aligned": True},
    ]
    apply(inp, json.dumps(again))
    assert asks_of(inp) == {"A-1": "open", "A-2": "archived"}
    rec = (env.project / "sessions" / "send00000-1.md").read_text()
    assert "A-2" not in rec.split("## Asks ledger")[1].split("## Deadline")[0]
    assert "Notes\n(none)" in rec or "unknown" not in rec  # an archived id is not 'unknown'
