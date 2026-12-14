import importlib.util
from pathlib import Path

import pytest

from veredicto.schemas import IncidentType, Recommendation
from veredicto.tools import check_fraud_signals

RUNNER = Path(__file__).resolve().parent.parent / "evals" / "run_evals.py"
spec = importlib.util.spec_from_file_location("run_evals", RUNNER)
run_evals = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_evals)

CASES = run_evals.load_cases()
RECOMMENDATIONS = set(Recommendation.__args__)
INCIDENT_TYPES = set(IncidentType.__args__) | {None}


def test_there_are_twenty_unique_cases():
    ids = [case["id"] for case in CASES]
    assert len(ids) == 20
    assert len(set(ids)) == 20


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_expected_labels_are_valid(case):
    assert case["expected"]["recommendation"] in RECOMMENDATIONS
    assert case["expected"]["incident_type"] in INCIDENT_TYPES


def test_every_group_the_spec_asks_for_is_covered():
    groups = {case["group"] for case in CASES}
    assert {"clear", "single-signal", "multi-signal", "coverage", "ambiguous"} <= groups


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_scenario_fires_exactly_the_declared_signals(case, db_conn):
    claim_id = run_evals.insert_case(db_conn, case)
    fired = [s["code"] for s in check_fraud_signals(claim_id, conn=db_conn)["signals"]]
    assert fired == case["expected_signals"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_signals_agree_with_the_expected_recommendation(case):
    signals = case["expected_signals"]
    recommendation = case["expected"]["recommendation"]
    if recommendation == "fast_track":
        assert not signals
    if recommendation == "possible_fraud":
        assert len(signals) >= 2


def test_summarize_scores_only_cases_with_an_expected_type():
    outcomes = [
        {
            "recommendation_ok": True,
            "incident_type_ok": True,
            "error": None,
            "cost_usd": "0.010000",
        },
        {
            "recommendation_ok": False,
            "incident_type_ok": False,
            "error": None,
            "cost_usd": "0.030000",
        },
        {"recommendation_ok": True, "incident_type_ok": None, "error": None, "cost_usd": None},
    ]
    summary = run_evals.summarize(outcomes)
    assert summary["recommendation_correct"] == 2
    assert (summary["incident_type_correct"], summary["incident_type_scored"]) == (1, 2)
    assert summary["avg_cost_usd"] == "0.020000"
    assert summary["unpriced_cases"] == 1


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_insured_vehicle_matches_the_one_in_the_description(case):
    make, model = case["vehicle"].split(" ", 1)
    description = case["claim"]["description"]
    mentions_a_car = any(
        brand in description
        for brand in (
            "Toyota",
            "Honda",
            "Ford",
            "Nissan",
            "Hyundai",
            "Kia",
            "Chevrolet",
            "Volkswagen",
        )
    )
    assert not mentions_a_car or f"{make} {model}" in description
