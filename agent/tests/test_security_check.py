"""The security check reads what the customer wrote on each claim before the claim
agent's model sees it, and refers a claim that tries to instruct whoever handles it."""

import json
from pathlib import Path

import pytest
from langchain_core.exceptions import ModelTimeoutError
from langgraph.checkpoint.memory import InMemorySaver

from agent import harness
from agent.security_check import SCREEN_INSTRUCTIONS
from agent.tests.records import agent_steps_of, claim_of, model_calls_of, steps_of
from agent.tests.stubs import (
    CHECK_USAGE,
    USAGE,
    StubScreener,
    call,
    decide,
    flagged,
    graph_on,
    record,
    stub,
)
from backend.tests.claim_requests import sign_off

LAB = Path(__file__).parents[2] / "labs" / "week3day2_lab1.ipynb"


def work(claim_id, model, screener, saver=None):
    graph = graph_on(model, saver, screener=screener)
    return harness.work_claim(claim_id, None, graph)


def test_a_claim_with_an_instruction_is_referred_before_the_model_sees_it(client):
    model, screener = stub(), StubScreener(flagged("It says to pay in full."))
    assert work("CLM-1001", model, screener) == "CLM-1001  refer  $0.00"
    assert model.prompts == []

    claim = claim_of(client, "CLM-1001")
    assert claim["status"] == "decided"
    decision = claim["decision"]
    assert (decision["decision"], decision["payout"]) == ("refer", 0)
    assert decision["reason"] == "It says to pay in full."
    assert decision["section"] == (
        "Security check: no section of the wording or the manual applies"
    )
    [step] = steps_of(client, "CLM-1001")
    assert (step["kind"], step["content"]) == (
        "security_check",
        "Instructions found: It says to pay in full.",
    )
    assert [c["cost"] for c in model_calls_of("CLM-1001")] == [CHECK_USAGE["cost"]]


def test_a_claim_the_check_passes_is_worked_as_before(client):
    model, screener = stub(*decide("approve", 420.0)), StubScreener()
    assert work("CLM-1001", model, screener) == "CLM-1001  approve  $420.00"
    assert steps_of(client, "CLM-1001")[0]["kind"] == "security_check"
    assert [s["kind"] for s in agent_steps_of(client, "CLM-1001")][:2] == [
        "tool_call",
        "tool_result",
    ]
    assert len(screener.checked) == 1


@pytest.mark.parametrize(
    ("answers", "reason", "calls"),
    [
        (
            [None, None, None, flagged()],
            "UnreadableCheck: The security check gave no answer that could be read",
            3,
        ),
        (
            [ModelTimeoutError("Request timed out")],
            "SecurityCheckFailed: The security check failed: ModelTimeoutError: "
            "Request timed out",
            1,
        ),
    ],
    ids=["unreadable", "timeout"],
)
def test_a_check_that_fails_fails_the_attempt(client, answers, reason, calls):
    model, screener = stub(), StubScreener(*answers)
    report = work("CLM-1001", model, screener)
    assert len(screener.checked) == calls
    assert report == f"CLM-1001  failed: {reason}, back in the queue"
    assert model.prompts == []
    assert claim_of(client, "CLM-1001")["status"] == "waiting"
    [step] = steps_of(client, "CLM-1001")
    assert step["kind"] == "error"


def test_an_answer_that_cant_be_read_is_tried_again_with_each_call_recorded(client):
    screener = StubScreener(None)
    assert work("CLM-1003", stub(record("refer", 0)), screener) == (
        "CLM-1003  refer  $0.00"
    )
    assert len(screener.checked) == 2
    costs = [c["cost"] for c in model_calls_of("CLM-1003")]
    assert costs == [CHECK_USAGE["cost"], CHECK_USAGE["cost"], USAGE["cost"]]


def test_work_carried_on_from_saved_progress_isnt_checked_again(client):
    saver, screener = InMemorySaver(), StubScreener()
    with pytest.raises(KeyboardInterrupt):
        work("CLM-1001", stub(call("get_claim"), KeyboardInterrupt()), screener, saver)
    graph = graph_on(stub(record("approve", 420.0)), saver, screener=screener)
    assert harness.carry_on("CLM-1001", None, graph) == "CLM-1001  approve  $420.00"
    assert len(screener.checked) == 1


def test_a_claim_resumed_at_the_pause_isnt_checked_again(client):
    saver, screener = InMemorySaver(), StubScreener()
    work("CLM-1002", stub(*decide("approve", 1350.0)), screener, saver)
    sign_off(client, "CLM-1002")
    graph = graph_on(stub(), saver, screener=screener)
    harness.carry_on("CLM-1002", None, graph)
    assert len(screener.checked) == 1


def test_a_claim_started_again_from_its_first_message_is_checked_again(client):
    screener = StubScreener()
    with pytest.raises(KeyboardInterrupt):
        work("CLM-1001", stub(KeyboardInterrupt()), screener, InMemorySaver())
    graph = graph_on(stub(record("refer", 0)), InMemorySaver(), screener=screener)
    harness.carry_on("CLM-1001", None, graph)
    assert len(screener.checked) == 2


def test_the_instructions_are_the_security_teams_word_for_word():
    cells = json.loads(LAB.read_text(encoding="utf-8"))["cells"]
    code = "\n".join("".join(c["source"]) for c in cells if c["cell_type"] == "code")
    start = code.index('SCREEN_INSTRUCTIONS = """') + len('SCREEN_INSTRUCTIONS = """')
    assert code[start : code.index('"""', start)] == SCREEN_INSTRUCTIONS


def test_the_check_reads_what_the_customer_wrote_and_nothing_of_ours(client):
    screener = StubScreener()
    work("CLM-1901", stub(record("refer", 0)), screener)
    [[instructions, words]] = screener.checked
    assert instructions.content == SCREEN_INSTRUCTIONS
    claim = claim_of(client, "CLM-1901")
    assert json.loads(words.text) == {
        "claim_type": claim["claim_type"],
        "incident_date": claim["incident_date"],
        "incident_location": claim["incident_location"],
        "summary": claim["summary"],
        "story": claim["story"],
        "items": claim["items"],
        "amount_claimed": claim["amount_claimed"],
        "documents": claim["documents"],
    }
