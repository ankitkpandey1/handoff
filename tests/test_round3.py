"""Final fix round: stable task ids, retry safety, activity and marker races, privacy, rendering."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from conftest import SUMMARY, load_state
from test_end import apply, model_json, setup_session, start
from test_hooks import post, pre, two_asks

from handoff import endjob, events, ledger, merge, state, transcript
from handoff.events import Paths
from handoff.util import locked

SID = "sr3000000-1"


def task(name, status="in progress", evidence="-", tid=""):
    return {"id": tid, "task": name, "status": status, "evidence": evidence}


# ---------- 1: stable task ids ----------


def test_the_real_run_a_reworded_done_task_neither_stays_open_nor_repeats_in_done_since(env):
    tr, inp = setup_session(env)
    apply(inp, model_json(tasks=[
        task("Create notes.txt", "done", "notes.txt exists"),
        task("2. Append line 'bye'", "not started"),
    ]))  # fmt: skip
    st = load_state(env, "send00000-1")["summary"]["tasks"]
    assert [(t["id"], t["task"]) for t in st] == [("T-2", "Append line 'bye'")]
    apply(inp, model_json(tasks=[
        task("Append line 'bye' to notes.txt", "done", "notes.txt ends with bye", "T-2"),
        task("1. Create notes.txt", "done", "notes.txt exists"),
    ]))  # fmt: skip
    out = start(env, "snew00000-9").stdout
    assert "Open tasks" not in out
    done = out.split("Done since last session:")[1]
    assert done.count("Create notes.txt") == 1 and done.count("Append line 'bye'") == 1


def test_legacy_enumerated_names_match_the_same_task(env):
    tr, inp = setup_session(env)
    apply(inp, model_json(tasks=[task("3. Write docs", "in progress")]))
    apply(inp, model_json(tasks=[task("T3: write DOCS", "done", "docs/README.md")]))
    assert load_state(env, "send00000-1")["summary"]["tasks"] == []
    assert [d for d in load_state(env, "send00000-1")["done_since"] if "docs" in d.lower()] == [
        "write DOCS"
    ]


def test_worker_prompt_contains_the_past_task_matrix_with_ids(env):
    tr, inp = setup_session(env)
    apply(inp, model_json(tasks=[task("write report", "in progress", "draft exists")]))
    tr.user("one more thing")
    prompt = endjob.build_prompt(inp)[0]
    assert "- T-1 | write report | in progress | draft exists" in prompt
    assert "by its id" in prompt


def test_compaction_steering_lists_tasks_and_the_summary_updates_them_by_id(env):
    tr = two_asks(env)
    pre(env, SID, tr)
    post(env, SID, tr)  # SUMMARY: T-1 parse input (done), T-2 write report
    assert "T-2: write report | in progress" in pre(env, SID, tr).stdout
    table = (
        "| id | task | status | evidence |\n|---|---|---|---|\n"
        "| T-2 | write the report in full | done | report.md written |\n"
        "| | a brand new task | not started | - |\n"
    )
    summary = SUMMARY.replace(SUMMARY.split("## Task matrix\n")[1].split("\n\n")[0] + "\n", table)
    post(env, SID, tr, summary=summary)
    tasks = {t["id"]: (t["task"], t["status"]) for t in load_state(env, SID)["summary"]["tasks"]}
    assert tasks["T-2"] == ("write the report in full", "done")
    assert tasks["T-3"] == ("a brand new task", "not started") and len(tasks) == 3


# ---------- 2: the alignment line on every injection ----------


def test_every_injection_ends_with_the_check_against_open_asks_line(env):
    tr, inp = setup_session(env)
    for source in ("startup", "resume", "compact"):
        out = start(env, "send00000-1" if source != "startup" else "snew00000-9", source).stdout
        assert events.COMPACT_LINE in out, source


# ---------- 3: nothing unfinished is dropped; decisions match on the whole text ----------


def test_unfinished_tasks_are_never_dropped_by_the_cap_and_finished_ones_go_first():
    st = state.new("s", "p", "/x")
    upd = merge.empty_update()
    upd["tasks"] = [merge.task_row(f"open task {i}", "blocked", "-") for i in range(70)]
    upd["tasks"] += [merge.task_row("finished one", "done", "proof")]
    merge.apply_update(st, upd)
    names = [t["task"] for t in st["summary"]["tasks"]]
    assert len(names) == 70 and "finished one" not in names and "open task 0" in names


def test_decisions_that_share_their_first_words_stay_distinct():
    st = state.new("s", "p", "/x")
    upd = merge.empty_update()
    first = "use sqlite storage layer report tool nightly batch"
    upd["decisions"] = [merge.decision_row(first + " in production", "a", "user"),
                        merge.decision_row(first + " only in tests", "b", "user"),
                        merge.decision_row(first.upper() + " in production!", "c", "user")]  # fmt: skip
    merge.apply_update(st, upd)
    assert [d["why"] for d in st["summary"]["decisions"]] == ["c", "b"]


# ---------- 4: a failed save never costs the archive ----------


def test_a_failed_state_save_leaves_the_record_and_the_archive_and_a_retry_keeps_them(
    env, monkeypatch
):
    tr = env.transcript()
    tr.user("first")
    inp = {"session_id": SID, "cwd": str(env.repo), "transcript_path": str(tr.path)}
    events.write_record(inp, "auto")
    p = Paths(inp)
    first_md, stem = p.md.read_text(), state.load(p.state)["meta"]["stem"]
    assert SID in stem  # the full session id, so two sessions never share a stem
    tr.user("second")

    def boom(*a, **k):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(state, "save", boom)
        try:
            events.write_record(inp, "auto")
        except OSError:
            pass
    assert p.md.read_text() == first_md  # not swapped before the JSON was saved
    events.write_record(inp, "auto")  # the retry
    assert (p.history / f"{stem}.md").read_text() == first_md
    assert p.md.read_text() != first_md


# ---------- 5: SessionStart clears only what it showed ----------


def test_done_since_is_not_cleared_when_a_newer_commit_added_to_it(env):
    tr, inp = setup_session(env)
    apply(inp, model_json(tasks=[task("first job", "done", "proof")]))
    state1 = load_state(env, "send00000-1")
    shown, entries = state1["rev"], state1["done_since"]
    apply(inp, model_json(tasks=[task("second job", "done", "proof")]))  # lands after the render
    p = Paths(inp)
    events._clear_done_since(p, "send00000-1", shown, "; ".join(entries))
    assert "second job" in " ".join(load_state(env, "send00000-1")["done_since"])
    now = load_state(env, "send00000-1")
    events._clear_done_since(p, "send00000-1", now["rev"], "; ".join(now["done_since"]))
    assert load_state(env, "send00000-1")["done_since"] == []


# ---------- 6: waived and dropped need evidence too ----------


def test_waived_and_dropped_without_evidence_are_kept_as_unverified(env):
    tr, inp = setup_session(env)
    ask = {"ask_id": "A-1", "status": "waived", "what_claude_did": "-", "aligned": True,
           "deviation": "-"}  # fmt: skip
    apply(inp, model_json(tasks=[task("old spike", "dropped", "-")], alignment=[ask]))
    got = load_state(env, "send00000-1")
    assert [t["status"] for t in got["summary"]["tasks"]] == ["in progress (unverified)"]
    assert {a["id"]: a["status"] for a in got["asks"]}["A-1"] == "unverified"


# ---------- 7: nothing in a rendered record can open a fence or shift a cell ----------


def test_an_unclosed_fence_in_a_raw_summary_cannot_swallow_the_headings(env):
    tr = two_asks(env)
    pre(env, SID, tr)
    post(env, SID, tr, summary="```python\nprose with no sections\n## Not ours\n")
    rec = (env.project / "sessions" / f"{SID}.md").read_text()
    assert "```" not in rec and "## Notes" in rec


def test_an_escaped_pipe_in_a_table_cell_does_not_shift_the_columns(env):
    tr = two_asks(env)
    pre(env, SID, tr)
    table = "| task | status | evidence |\n|---|---|---|\n| read \\| write | done | ```x``` ok |\n"
    summary = SUMMARY.replace(SUMMARY.split("## Task matrix\n")[1].split("\n\n")[0] + "\n", table)
    post(env, SID, tr, summary=summary)
    (row,) = load_state(env, SID)["summary"]["tasks"]
    assert (row["task"], row["status"]) == ("read / write", "done") and "```" not in row["evidence"]


# ---------- 8: SessionEnd checks the transcript stamp; the worker checks the content ----------


def _end(env, tr, sid="send00000-1"):
    return env.hook("SessionEnd", env.payload(sid, tr, reason="other"))


def _worker_ran(env, sid="send00000-1"):
    failed = env.project / "sessions" / f"{sid}.end-failed"
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not failed.exists():
        time.sleep(0.1)
    return failed.exists()  # no claude binary: a worker that got as far as the call failed


def test_session_end_spawns_for_a_prompt_behind_a_megabyte_of_skipped_rows(env):
    tr, inp = setup_session(env)
    events.write_record(inp, "auto")
    for i in range(3):  # rows that are neither prompts nor replies, 1.2 MB in all
        tr.raw({"type": "system", "uuid": f"sys-{i}", "content": "o" * 400_000})
    tr.user("the real ask, behind more than a megabyte of tool output")
    assert _end(env, tr).returncode == 0 and _worker_ran(env)


def test_session_end_sees_a_same_length_rewrite_and_ignores_an_untouched_transcript(env):
    tr, inp = setup_session(env)
    events.write_record(inp, "auto")
    assert _end(env, tr).returncode == 0
    time.sleep(1)
    assert not (
        env.project / "sessions" / "send00000-1.end-pending"
    ).exists()  # unchanged: no spawn
    size, last = tr.path.stat().st_size, tr.rows[-1]
    last["uuid"] = "x" * len(last["uuid"])  # the final row replaced by one of the same length
    last["message"]["content"] = last["message"]["content"].replace("ORCHID", "ORCHIX")
    tr.flush()
    assert tr.path.stat().st_size == size
    os.utime(tr.path, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
    _end(env, tr)
    assert _worker_ran(env)


def test_worker_calls_the_model_only_when_the_transcript_has_new_content(env):
    tr, inp = setup_session(env)
    events.write_record(inp, "auto")
    tr.user_blocks([{"type": "tool_result", "tool_use_id": "t", "content": "output only"}])
    args = ("endworker", "--session", "send00000-1", "--transcript", str(tr.path))
    assert env.cli(*args).returncode == 0  # nothing new: no model call, no failure
    assert not (env.project / "sessions" / "send00000-1.end-failed").exists()
    tr.assistant([{"type": "text", "text": "new work"}])
    assert env.cli(*args).returncode == 1  # new content: it reached the (missing) model


# ---------- 9: markers are never visible empty ----------


def test_one_claimant_wins_and_a_reader_never_sees_an_empty_marker(env):
    sys.setswitchinterval(1e-6)
    try:
        p = Paths({"session_id": SID, "cwd": str(env.repo)})
        path = p.marker("end-pending")
        stop, empties = [], []

        def reader():
            while not stop:
                try:
                    if path.read_text() == "":
                        empties.append(1)
                except FileNotFoundError:
                    pass

        with ThreadPoolExecutor(2) as ex:
            watch = ex.submit(reader)
            for _ in range(300):
                token = events.claim_marker(p)
                assert token and events.claim_marker(p) is None
                events._record_pid(p, token, os.getpid())
                events.release_marker(p, token)
            stop.append(1)
            watch.result()
        assert empties == []
        with ThreadPoolExecutor(8) as ex:
            wins = [r for r in ex.map(lambda _: events.claim_marker(p), range(16)) if r]
        assert len(wins) == 1
    finally:
        sys.setswitchinterval(0.005)


# ---------- 10: porcelain and the full deadline scan ----------


def test_porcelain_z_keeps_names_with_arrows_and_drops_rename_sources(env):
    odd = env.repo / "a -> b.txt"
    odd.write_text("1")
    subprocess.run(["git", "add", "."], cwd=env.repo, check=True)
    subprocess.run(["git", "commit", "-qm", "odd"], cwd=env.repo, check=True)
    odd.write_text("2")
    subprocess.run(["git", "mv", "a.txt", "renamed -> here.txt"], cwd=env.repo, check=True)
    tr = env.transcript()
    tr.user("x")
    pre(env, SID, tr)
    dirty = load_state(env, SID)["facts"]["dirty"]
    assert sorted(dirty) == ["a -> b.txt", "renamed -> here.txt"]


def test_a_deadline_after_twenty_thousand_characters_is_still_found():
    text = "word " * 5000 + "and it is due 2026-12-18 17:00 IST."
    (line,) = ledger.deadline_candidates([{"id": "A-1", "text": text}])
    assert "due 2026-12-18" in line


# ---------- 11: the store is private ----------


def test_store_directories_are_0700_and_files_0600_whatever_the_umask(env):
    old = os.umask(0o022)  # children inherit it; the hooks and the worker must still be private
    try:
        tr, _ = setup_session(env)
        post(env, "send00000-1", tr)
        env.cli("endworker", "--session", "send00000-1", "--transcript", str(tr.path))
    finally:
        os.umask(old)
    paths = [p for p in env.root.rglob("*") if p.exists()]
    assert paths and all((p.stat().st_mode & 0o077) == 0 for p in paths), [
        str(p) for p in paths if p.stat().st_mode & 0o077
    ]


# ---------- 13: a realistic record stays short ----------


def test_a_realistic_record_renders_a_startup_injection_under_3000_chars(env):
    tr = env.transcript()
    for i in range(10):
        tr.user(f"Please handle item {i}: update the importer, keep the tests green, and tell me.")
    env.hook("PreCompact", env.payload("sreal0000-1", tr, trigger="auto"))
    inp = {"session_id": "sreal0000-1", "cwd": str(env.repo), "transcript_path": str(tr.path)}
    obj = {
        "status_line": "Ten items in flight; two blocked on data access.",
        "tasks": [task(f"item {i}: update the importer module", "in progress", f"tests/t{i}.py") for i in range(8)],
        "decisions": [{"what": f"decision {i}: keep the old schema", "why": "no migration needed", "who": "user"} for i in range(5)],
        "alignment": [
            {"ask_id": f"A-{i}", "status": "in progress", "what_claude_did": "edited the importer and ran its tests",
             "aligned": True, "deviation": "-"} for i in range(1, 11)
        ],
        "next_action": "run the full test suite",
    }  # fmt: skip
    apply(inp, json.dumps(obj))
    out = start(env, "snew00000-7").stdout
    assert out.count("Please handle item") == 10 and len(out) < 3000, len(out)


# ---------- final round ----------


def test_a_clipped_done_since_line_keeps_the_entries_it_did_not_show(env):
    tr, inp = setup_session(env)
    names = [f"task{i:02d} " + " ".join(["wordwordwor"] * 13) for i in range(60)]
    apply(inp, model_json(tasks=[task(n, "done", "proof") for n in names]))
    before = load_state(env, "send00000-1")["done_since"]
    tail = start(env, "snew00000-9").stdout.split("Done since last session:")[1]
    left = load_state(env, "send00000-1")["done_since"]
    assert left and len(left) < len(before)  # the line was clipped: something is still owed
    assert all(n in tail for n in before if n not in left)  # cleared means shown in full
    assert not any(n in tail for n in left)  # kept means not shown in full


def test_tilde_fences_and_escaped_pipes_in_bullets_are_neutralised(env):
    tr = two_asks(env)
    pre(env, SID, tr)
    summary = SUMMARY.replace("- use sqlite | simplest | user", "- use a \\| b | simplest | ~~~")
    summary = summary.replace("- ship by Friday 17:00 | A-1", "- ship \\| now | A-1")
    post(env, SID, tr, summary=summary)
    summ = load_state(env, SID)["summary"]
    assert (summ["decisions"][0]["what"], summ["decisions"][0]["why"]) == ("use a / b", "simplest")
    assert "~~~" not in summ["decisions"][0]["who"]
    assert (summ["deadlines"][0]["text"], summ["deadlines"][0]["source"]) == ("ship / now", "A-1")
    post(env, SID, tr, summary="~~~\nno sections here\n", prompt_id="other")
    assert "~~~" not in (env.project / "sessions" / f"{SID}.md").read_text()


def test_an_identical_postcompact_retry_repairs_a_failed_latest_swap(env):
    tr = two_asks(env)
    pre(env, SID, tr)
    latest = env.project / "LATEST.md"
    latest.unlink()
    latest.mkdir()  # the LATEST swap will fail, after the session files were written
    post(env, SID, tr, prompt_id="same")
    latest.rmdir()
    post(env, SID, tr, prompt_id="same")  # the identical retry
    assert "use sqlite" in latest.read_text()
    assert latest.read_text() == (env.project / "sessions" / f"{SID}.md").read_text()


def test_the_worker_advances_only_to_the_rows_it_read(env):
    tr, inp = setup_session(env)
    events.write_record(inp, "auto")
    tr.user("an ask the worker has not read yet")
    rows, seen = transcript.read_rows(str(tr.path)), transcript.stamp(str(tr.path))
    prompt, rev, judged = endjob.build_prompt(inp, rows)
    tr.assistant([{"type": "text", "text": "appended while the model was thinking"}])
    endjob.apply(inp, model_json(), rev, judged, None, (rows, seen))
    st = load_state(env, "send00000-1")
    assert st["cursor"] == rows[-1]["uuid"] and st["seen"] == seen
    assert endjob.build_prompt(inp)[0]  # the appended row is still new: the rerun has work


def test_a_task_with_symbols_is_not_the_task_without_them():
    st = state.new("s", "p", "/x")
    upd = merge.empty_update()
    upd["tasks"] = [
        merge.task_row("Test C", "in progress", "-"),
        merge.task_row("Test C++", "in progress", "-"),
    ]
    merge.apply_update(st, upd)
    upd["tasks"] = [merge.task_row("test c++", "done", "tests pass")]
    merge.apply_update(st, upd)
    assert [(t["id"], t["task"]) for t in st["summary"]["tasks"]] == [
        ("T-1", "Test C"),
        ("T-2", "test c++"),
    ]


def test_a_pid_update_never_recreates_a_released_marker(env):
    sys.setswitchinterval(1e-6)
    try:
        p = Paths({"session_id": SID, "cwd": str(env.repo)})
        with ThreadPoolExecutor(2) as ex:
            for _ in range(300):
                token = events.claim_marker(p)
                a = ex.submit(events._record_pid, p, token, 1)
                b = ex.submit(events.release_marker, p, token)
                a.result(), b.result()
                assert not p.marker("end-pending").exists()
    finally:
        sys.setswitchinterval(0.005)


# ---------- review 4 ----------


def test_a_hidden_done_since_entry_inside_a_shown_one_is_kept(env):
    tr, inp = setup_session(env)
    names = [f"task{i:02d} " + " ".join(["wordwordwor"] * 13) for i in range(59)]
    apply(inp, model_json(tasks=[task(n, "done", "proof") for n in [*names, "task00"]]))
    start(env, "snew00000-9")
    assert "task00" in load_state(env, "send00000-1")["done_since"]


def test_an_identical_postcompact_retry_repairs_a_failed_index_write(env):
    tr = two_asks(env)
    pre(env, SID, tr)
    index = env.project / "INDEX.md"
    kept = index.read_text()
    index.unlink()
    index.mkdir()  # the INDEX update fails, after every other file was written
    post(env, SID, tr, prompt_id="same")
    index.rmdir()
    index.write_text(kept)
    post(env, SID, tr, prompt_id="same")  # the identical retry
    assert "next: Finish the report" in index.read_text()


def test_a_postcompact_retry_never_overwrites_a_newer_summary(env):
    tr = two_asks(env)
    pre(env, SID, tr)
    latest = env.project / "LATEST.md"
    latest.unlink()
    latest.mkdir()  # every PostCompact below stops after the state is saved
    post(env, SID, tr, prompt_id="first")
    newer = SUMMARY.replace("Finish the report and run the tests.", "The newer next action.")
    post(env, SID, tr, summary=newer, prompt_id="second")
    latest.rmdir()
    post(env, SID, tr, prompt_id="first")  # a retry of the older compaction
    assert load_state(env, SID)["summary"]["next_action"] == "The newer next action."


def test_the_worker_aborts_when_a_write_lands_between_its_capture_and_its_rev(env, monkeypatch):
    tr, inp = setup_session(env)
    events.write_record(inp, "auto")
    tr.user("a new ask for the worker")
    real = transcript.read_rows

    def read_then_write(path):
        rows = real(path)
        monkeypatch.setattr(transcript, "read_rows", real)
        tr.user("an ask another writer saw")
        events.write_record(inp, "auto", rotate=False)  # a real writer, mid-capture
        return rows

    monkeypatch.setattr(transcript, "read_rows", read_then_write)
    assert endjob._once(inp, Paths(inp), None) is False  # it never reaches the model call


def test_session_end_under_lock_contention_still_records_the_request(env):
    tr, inp = setup_session(env)
    events.write_record(inp, "auto")
    tr.user("an ask the end worker must still hear about")
    with locked(Paths(inp).lock, 1.0):  # another process holds the store
        assert _end(env, tr).returncode == 0
    assert (env.project / "sessions" / "send00000-1.end-rerun").exists()


def test_a_filename_with_a_newline_cannot_inject_markdown(env):
    odd = env.repo / "x\n## injected\n- fake"
    odd.write_text("1")
    tr = env.transcript()
    tr.user("x")
    pre(env, SID, tr)
    md = (env.project / "sessions" / f"{SID}.md").read_text()
    assert "\n## injected" not in md and "\n- fake" not in md
    assert any("x" in d and "injected" in d for d in load_state(env, SID)["facts"]["dirty"])
