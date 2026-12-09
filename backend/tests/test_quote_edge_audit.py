import sys
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'ml'))
from quote_edge_audit import projection
from app.intel.model_paper import BUFFER
from app.intel.paper_market import KRAKEN


def test_falling_quote_cannot_manufacture_a_cost_clearing_edge():
    old, capped = projection(KRAKEN, D('98.95'), D('99'), D('100'), D('.003'), 0, 300)
    assert old > BUFFER >= capped


def test_cap_retains_an_existing_adverse_repricing_penalty():
    old, capped = projection(KRAKEN, D('100.09'), D('100.1'), D('100'), D('.02'), 0, 300)
    assert old == capped > BUFFER
