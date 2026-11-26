"""Tests for the stretch challenge.

The first tests use LangGraph's InMemorySaver and a worker that fails, so they need no database.
The last test runs the real kill-and-resume demo on Supabase. It runs only when DATABASE_URL is
set, for example with: uv run --env-file ../../../.env pytest ...
"""

import os

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import RetryPolicy

import durable_dispatcher as dd
import score_dispatcher as sd

LABELS = sd.load_labels()
CLAIMS = sorted(LABELS)[:6]


def failing_dispatcher(fail_on: str, log, calls, scores):
    stand_in = sd.make_stand_in(LABELS, delay=0.0)
    broken = {"on": True}

    def work_claim(claim_id):
        calls.append(claim_id)
        if claim_id == fail_on and broken["on"]:
            raise RuntimeError("process died")
        return stand_in(claim_id)

    graph = sd.build_dispatcher(
        work_claim,
        CLAIMS,
        LABELS,
        checkpointer=InMemorySaver(),
        retry_policy=RetryPolicy(max_attempts=1),
        on_score=scores.append,
    )
    return graph, broken


def test_resume_on_the_same_thread_reruns_only_the_unfinished_claim(tmp_path):
    calls, scores = [], []
    graph, broken = failing_dispatcher(CLAIMS[2], tmp_path / "log.jsonl", calls, scores)
    config = {"configurable": {"thread_id": "t-1"}, "max_concurrency": len(CLAIMS)}
    with pytest.raises(RuntimeError):
        graph.invoke({}, config, durability="sync")

    before = dd.inspect_thread(graph, config, CLAIMS)
    assert set(before["next"]) == {"work_claim"}
    assert before["unsaved_tasks"] == [CLAIMS[2]]
    assert before["saved_tasks"] == sorted(set(CLAIMS) - {CLAIMS[2]})
    assert not before["scores_in_state"]
    assert scores == []

    calls.clear()
    broken["on"] = False
    state = graph.invoke(None, config, durability="sync")
    assert calls == [CLAIMS[2]]
    ids = [r["claim_id"] for r in state["results"]]
    assert sorted(ids) == CLAIMS
    assert len(ids) == len(set(ids))
    assert len(scores) == 1
    assert state["scores"]["claims"] == len(CLAIMS)


def test_a_new_thread_starts_from_scratch(tmp_path):
    calls, scores = [], []
    graph, broken = failing_dispatcher(CLAIMS[0], tmp_path / "log.jsonl", calls, scores)
    broken["on"] = False
    graph.invoke({}, {"configurable": {"thread_id": "a"}}, durability="sync")
    calls.clear()
    graph.invoke({}, {"configurable": {"thread_id": "b"}}, durability="sync")
    assert sorted(calls) == CLAIMS


def test_analyse_flags_reruns_of_saved_work():
    events = [
        {"event": "start", "pid": 1, "claim_id": "A"},
        {"event": "finish", "pid": 1, "claim_id": "A"},
        {"event": "start", "pid": 1, "claim_id": "B"},
        {"event": "crash", "pid": 1},
        {"event": "start", "pid": 2, "claim_id": "A"},
        {"event": "start", "pid": 2, "claim_id": "B"},
        {"event": "score_run", "pid": 2},
    ]
    before = {"saved_tasks": ["A"], "unsaved_tasks": ["B"]}
    final = {"results": [{"claim_id": "A"}, {"claim_id": "B"}], "scores": {"claims": 2}}
    report = dd.analyse(events, 1, before, ["A", "B"], final)
    assert report["in_flight_at_crash"] == ["B"]
    assert not report["checks"]["no_saved_task_rerun"]
    assert not report["checks"]["only_unsaved_tasks_rerun"]
    assert report["checks"]["no_duplicate_results"]


def test_log_round_trip(tmp_path):
    log = tmp_path / "log.jsonl"
    dd.log_event(log, "start", claim_id="CLM-1")
    dd.log_event(log, "finish", claim_id="CLM-1")
    assert [e["event"] for e in dd.read_log(log)] == ["start", "finish"]
    assert dd.read_log(tmp_path / "missing.jsonl") == []


@pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="needs DATABASE_URL for Supabase")
@pytest.mark.parametrize("scenario", ["capped", "uncapped"])
def test_kill_and_resume_on_supabase(scenario):
    report = dd.run_scenario(f"test-{scenario}", dd.SCENARIOS[scenario])
    assert report["first_exit_code"] == dd.CRASH_EXIT_CODE
    assert report["resume_exit_code"] == 0
    assert all(report["checks"].values()), report["checks"]
    assert report["worked_on_resume"] == report["checkpoint_before_resume"]["unsaved_tasks"]
    if scenario == "uncapped":
        assert report["finished_but_lost"] == []
        assert report["saved_in_checkpoint"]
