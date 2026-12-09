from itertools import chain

import pytest

from app.intel.quote_schedule import QuoteSchedule


def test_held_quotes_and_rotation_above_200():
    candidates = {f'S{i:03}' for i in range(530)}
    held = {'S529', 'HELD'}
    schedule = QuoteSchedule()
    first, second = [list(schedule.plan(held, candidates)) for _ in range(2)]
    for batches in (first, second):
        assert [len(b) for b in batches] == [200, 200]
        assert set(batches[0][:2]) == held
        assert len(set(chain.from_iterable(batches))) == 400
    assert set(chain.from_iterable(first + second)) == candidates | held


def test_unserved_candidate_batch_is_not_acknowledged():
    schedule = QuoteSchedule(2, 2)
    gen = schedule.plan({'H'}, {'A', 'B', 'C', 'D'})
    assert next(gen) == ['H', 'A']
    assert next(gen) == ['B', 'C']
    gen.close()
    assert next(schedule.plan({'H'}, {'A', 'B', 'C', 'D'})) == ['H', 'B']


def test_invalid_budget_and_held_overflow():
    with pytest.raises(ValueError):
        QuoteSchedule(201)
    with pytest.raises(ValueError):
        list(QuoteSchedule(1, 1).plan({'A', 'B'}, ()))
