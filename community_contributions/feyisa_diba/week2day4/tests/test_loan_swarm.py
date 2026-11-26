"""Tests for the loan decisioning swarm. They need scikit-learn: uv run --with scikit-learn pytest ..."""

import pytest

pytest.importorskip("sklearn")

import loan_swarm as ls  # noqa: E402


@pytest.fixture(scope="module")
def batch():
    applications = ls.make_applications(600, seed=11)
    train, test = ls.split(applications, seed=11)
    model = ls.train_model(train, seed=11)
    return train, test.head(60), model


def application(**overrides):
    base = {
        "application_id": "APP-T",
        "annual_income": 80_000,
        "loan_amount": 10_000,
        "loan_to_income": 0.125,
        "credit_history_years": 8.0,
        "debt_to_income": 0.2,
        "late_payments_12m": 0,
        "prior_defaults": 0,
        "on_time_payment_rate": 0.98,
    }
    return base | overrides


def test_synthetic_data_is_seeded_and_has_both_classes():
    first, second = ls.make_applications(300, seed=3), ls.make_applications(300, seed=3)
    assert first.equals(second)
    assert set(first["defaulted"]) == {0, 1}
    assert first["application_id"].is_unique


def test_train_and_test_sets_do_not_overlap(batch):
    train, _, _ = batch
    _, test = ls.split(ls.make_applications(600, seed=11), seed=11)
    assert not set(train["application_id"]) & set(test["application_id"])
    assert "applicant_group" not in ls.FEATURES
    assert "defaulted" not in ls.FEATURES


def test_model_beats_chance_on_held_out_labels(batch):
    _, test, model = batch
    probabilities = model.predict_proba(test[ls.FEATURES])[:, 1]
    metrics = ls.classification_metrics(
        test["defaulted"].tolist(), (probabilities >= 0.5).astype(int).tolist(), probabilities.tolist()
    )
    assert metrics["roc_auc"] > 0.6
    matrix = metrics["confusion_matrix"]
    assert sum(matrix.values()) == len(test)


@pytest.mark.parametrize(
    ("overrides", "probability", "decision", "reason"),
    [
        ({}, 0.05, "approve", "every policy rule passes"),
        ({}, 0.70, "decline", "at or above 60%"),
        ({"debt_to_income": 0.7}, 0.05, "decline", "hard limit"),
        ({}, 0.40, "refer", "between 25% and 60%"),
        ({"debt_to_income": 0.5}, 0.05, "refer", "Debt-to-income 50%"),
        ({"prior_defaults": 1}, 0.05, "refer", "prior default"),
        ({"loan_amount": 75_000, "loan_to_income": 0.5, "annual_income": 150_000}, 0.05, "refer", "person's review"),
        ({"credit_history_years": 0.5}, 0.05, "refer", "credit history"),
        ({"loan_to_income": 0.8}, 0.05, "refer", "of income"),
    ],
)
def test_policy_decisions_and_explanations(overrides, probability, decision, reason):
    got, reasons = ls.decide(application(**overrides), probability, ls.LendingPolicy())
    assert got == decision
    assert any(reason in text for text in reasons)


def test_policy_is_configurable():
    strict = ls.LendingPolicy(approve_probability=0.01)
    assert ls.decide(application(), 0.05, strict)[0] == "refer"


def test_graph_assesses_every_application_once_and_aggregates(batch):
    _, test, model = batch
    state = ls.build_graph(test, model, ls.LendingPolicy()).invoke({}, {"max_concurrency": 5})
    summary = state["summary"]
    assert summary["applications"] == len(test)
    assert summary["missing"] == []
    assert summary["duplicates"] == 0
    assert sum(summary["decisions"].values()) == len(test)
    assert all(0 <= a["default_probability"] <= 1 and a["reasons"] for a in state["assessments"])


@pytest.mark.parametrize("workers", [3, 5, 10])
def test_concurrency_does_not_change_predictions(batch, workers):
    _, test, model = batch
    sequential, sequential_summary, _ = ls.run_sequential(test, model, ls.LendingPolicy())
    state = ls.build_graph(test, model, ls.LendingPolicy()).invoke({}, {"max_concurrency": workers})
    assert ls.fingerprint(state["assessments"]) == ls.fingerprint(sequential)
    assert state["summary"] == sequential_summary


@pytest.mark.parametrize("workers", [3, 5, 10])
def test_max_concurrency_caps_the_workers(batch, workers):
    _, test, model = batch
    state = ls.build_graph(test.head(20), model, ls.LendingPolicy(), latency=0.02).invoke(
        {}, {"max_concurrency": workers}
    )
    assert ls.peak_overlap(state["assessments"]) <= workers


def test_workers_in_parallel_beat_sequential_when_waiting_on_io(batch):
    _, test, model = batch
    result = ls.compare(test.head(20), model, ls.LendingPolicy(), latency=0.1, levels=(10,))
    sequential, parallel = result["timings"]
    assert parallel["consistent"]
    assert parallel["seconds"] < sequential["seconds"] / 2
