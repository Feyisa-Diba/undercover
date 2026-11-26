"""Tests for the technical challenge: score_run after work_claim, with stand-in workers."""

from datetime import datetime

import pytest
from langgraph.types import RetryPolicy

import score_dispatcher as sd

LABELS = sd.load_labels()
CLAIMS = sorted(LABELS)


def test_score_run_runs_once_after_every_worker_and_stores_scores():
    calls = []
    scored_at = []
    dispatcher = sd.build_dispatcher(
        sd.make_stand_in(LABELS, delay=0.05),
        CLAIMS,
        LABELS,
        on_score=lambda s: (calls.append(s), scored_at.append(datetime.now())),
    )
    state = dispatcher.invoke({}, {"max_concurrency": 25})
    assert len(calls) == 1
    assert state["scores"] == calls[0]
    assert state["scores"]["claims"] == len(CLAIMS)
    assert scored_at[0] >= max(r["finished"] for r in state["results"])


def test_scores_are_right_for_a_known_stand_in():
    wrong = CLAIMS[:4]
    dispatcher = sd.build_dispatcher(sd.make_stand_in(LABELS, wrong=wrong, delay=0.0), CLAIMS, LABELS)
    scores = dispatcher.invoke({}, {"max_concurrency": 5})["scores"]
    expected_wrong = [c for c in wrong if LABELS[c]["decision"] != "refer"]
    assert scores["decision_accuracy"] == pytest.approx(1 - len(expected_wrong) / len(CLAIMS))
    assert scores["accuracy"] == pytest.approx(1 - len(expected_wrong) / len(CLAIMS))
    expected_cost = sum(sd.mistake_cost({"decision": "refer", "payout": 0.0}, LABELS[c]) for c in wrong)
    assert scores["cost_of_mistakes"] == pytest.approx(expected_cost)


@pytest.mark.parametrize("cap", [1, 5, 25])
def test_scores_do_not_depend_on_concurrency(cap):
    dispatcher = sd.build_dispatcher(sd.make_stand_in(LABELS, wrong=CLAIMS[:3], delay=0.0), CLAIMS, LABELS)
    scores = dispatcher.invoke({}, {"max_concurrency": cap})["scores"]
    assert scores["accuracy"] == pytest.approx(
        (len(CLAIMS) - sum(LABELS[c]["decision"] != "refer" for c in CLAIMS[:3])) / len(CLAIMS)
    )


def test_a_retried_worker_still_gives_one_result_per_claim_and_one_score_run():
    tries = {}
    calls = []
    stand_in = sd.make_stand_in(LABELS, delay=0.0)

    def flaky(claim_id):
        tries[claim_id] = tries.get(claim_id, 0) + 1
        if claim_id == "CLM-1207" and tries[claim_id] == 1:
            raise Exception("429 Too Many Requests")  # noqa: TRY002, as the lab raises it; RetryPolicy skips RuntimeError
        return stand_in(claim_id)

    retry = RetryPolicy(max_attempts=3, initial_interval=0.01)
    state = sd.build_dispatcher(flaky, CLAIMS, LABELS, retry_policy=retry, on_score=calls.append).invoke(
        {}, {"max_concurrency": 25}
    )
    ids = [r["claim_id"] for r in state["results"]]
    assert tries["CLM-1207"] == 2
    assert sorted(ids) == CLAIMS
    assert len(calls) == 1
