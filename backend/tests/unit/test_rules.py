from datetime import datetime, timedelta

import pytest
from backend.app.artifacts.excel import safe
from backend.app.core.config import Problem
from backend.app.domain.production.hourly import _difference, _plan, _reading
from backend.app.domain.production.service import duration, percentage
from backend.app.domain.result import window
from backend.app.query.compiler import Filter, Query, compile_query
from backend.app.query.service import localize


def test_cross_shift_and_last_second():
    t = datetime(2026, 12, 12, 7)
    split = t + timedelta(minutes=30)
    end = t + timedelta(hours=1)
    parts = _plan(t, end, [(t, split), (split, end)])[0][2]
    assert parts == [
        ("2026-12-12T07:00:00", "2026-12-12T07:29:59"),
        ("2026-12-12T07:30:00", "2026-12-12T07:59:59"),
    ]
    assert _difference(parts, dict(zip(sum(parts, ()), [(200, "X"), (210, "X"), (0, "Y"), (20, "Y")]))) == (
        30,
        "ok",
    )
    assert not _plan(t, end, [(split, end)])[0][2]


def test_invalid_snapshots():
    assert not _reading({"actual": -2, "status": "200", "variant": "X"})
    assert not _reading({"actual": 20, "status": "204", "variant": "X"})
    for after in [(20, "A"), (300, "B"), None]:
        assert _difference([("a", "b")], {"a": (300, "A"), "b": after})[0] is None
    assert _difference([("a", "b")], {"a": (300, "A"), "b": (300, "A")})[0] == 0


def test_formulas_and_excel():
    assert "80.00%" in percentage(800, 1000)
    assert duration("01:03:20") == 3800
    with pytest.raises(Problem):
        percentage(1, 0)
    assert safe(" =2+3") == "' =2+3"
    assert safe(-2) == -2


def test_shift_once():
    row = {"MeasuredAt": "2026-12-12T16:00:00Z", "LocalTime": "unchanged", "ReceivedAt": "untouched"}
    assert localize(row) == {**row, "MeasuredAt": "2026-12-13 00:00:00"}
    left, right = window("MeasuredAt", datetime(2026, 12, 13), datetime(2026, 12, 14), True)
    assert (left.value, right.value) == ("2026-12-12T16:00:00", "2026-12-13T16:00:00")
    assert (left.op, right.op) == (">=", "<")


@pytest.mark.parametrize(
    "bad",
    [
        {"table": ".drop table foo"},
        {"columns": ["bad | count"]},
        {"order": "WorkLine; .show tables"},
        {"filters": [{"field": "x", "value": "a"}]},
    ],
)
def test_forbidden(bad):
    with pytest.raises(Problem):
        compile_query(Query(**({"table": "DemoEfficiency"} | bad)))


def test_same_predicate():
    q = Query(
        table="DemoEfficiency",
        filters=[Filter(field="WorkLine", value='A" | take 1')],
        columns=["ObservedOee"],
    )
    assert compile_query(q, "count").split(" | summarize")[0] == compile_query(q).split(" | project")[0]
    assert compile_query(q, "count").endswith(" | summarize Total=count()")
    assert '\\" | take 1' in compile_query(q)
