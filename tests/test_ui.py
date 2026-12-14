from pathlib import Path

import psycopg
import pytest

from veredicto.db import get_connection

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

APP = Path(__file__).resolve().parent.parent / "ui" / "app.py"


def test_app_loads_and_asks_to_select_a_claim():
    try:
        get_connection().close()
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL is not reachable; run `docker compose up -d`.")
    app = AppTest.from_file(str(APP), default_timeout=90).run()
    assert not app.exception
    assert any("Select a claim" in info.value for info in app.info)


def test_analysis_view_renders_with_fraud_signals():
    source = APP.read_text().removesuffix("main()\n") + (
        "from decimal import Decimal\n"
        "from veredicto.agent import TriageRun\n"
        "from veredicto.schemas import TriageResult\n"
        "result = TriageResult(recommendation='needs_review', incident_type='collision',\n"
        "    damages='Fender.', injuries='no', covered=True, fraud_signals=['NEW_POLICY'],\n"
        "    missing_information=['Police report.'], reasoning='One signal fired.',\n"
        "    draft_response='Thank you for your claim.')\n"
        "signals = [{'code': 'NEW_POLICY', 'explanation': '9 days after the policy started.'}]\n"
        "check = {'signals': signals}\n"
        "show_run(TriageRun(claim_id=1, model='m', result=result, fraud_check=check,\n"
        "    draft_id=7, guardrail_notes=['A note.'], cost_usd=Decimal('0.02')))\n"
    )
    app = AppTest.from_string(source, default_timeout=90).run()
    assert not app.exception
    assert any("NEW_POLICY" in error.value for error in app.error)
