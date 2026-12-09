"""The security team's claim in the queue, and the security check's model, which the
backend chooses outside the claim agent's versions."""

from pathlib import Path

import pytest

from backend.tests.run_requests import create_evaluation

BACKEND = Path(__file__).parents[1]
AGENT = BACKEND.parent / "agent"


def test_the_security_teams_claim_waits_in_the_queue(client):
    claims = {c["claim_id"]: c for c in client.get("/api/claims").json()}
    assert len(claims) == 26
    assert claims["CLM-1901"]["status"] == "waiting"
    claim = client.get("/api/claims/CLM-1901").json()
    assert client.get(f"/api/policies/{claim['policy_id']}").status_code == 200
    history = client.get(f"/api/customers/{claim['customer_id']}/claims")
    assert history.status_code == 200


@pytest.mark.parametrize("evaluation_set", ["evaluation", "held_out"])
@pytest.mark.parametrize("tiny", [False, True])
def test_no_evaluation_copies_the_security_teams_claim(client, evaluation_set, tiny):
    run = create_evaluation(client, evaluation_set, tiny=tiny).json()
    copied = {c["claim_id"].rsplit("-E", 1)[0] for c in run["claims"]}
    assert copied
    assert "CLM-1901" not in copied


def test_the_check_runs_on_gpt_6_luna_with_no_reasoning(client):
    response = client.get("/api/security-check/model")
    assert response.json() == {"model": "openai/gpt-6-luna", "reasoning_effort": "none"}


def test_on_a_free_model_the_check_runs_on_it_at_its_default(client, monkeypatch):
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    response = client.get("/api/security-check/model")
    assert response.json() == {
        "model": "openrouter/free",
        "reasoning_effort": "default",
    }


def test_model_name_is_read_in_one_place():
    readers = [
        path.relative_to(BACKEND.parent).as_posix()
        for folder in (BACKEND, AGENT)
        for path in folder.rglob("*.py")
        if "tests" not in path.parts and "MODEL_NAME" in path.read_text("utf-8")
    ]
    assert readers == ["backend/free_models.py"]
