"""Личный список и архив через сервис, только учебные сессии и временные БД."""

import pytest

from app.common import MB, Problem
from tools.benchmark_pilot import OWNERS, RARE, count_sql, isolated, seed


@pytest.fixture
def pilot():
    with isolated() as p:
        for actor in OWNERS:
            p.sign_in(actor)
        active = p.store.run(seed, 180, False)
        yield p, active


def numbers(page):
    return [card["number"] for card in page["items"]]


def test_rare_and_missing_query_have_bounded_sql_cost():
    with isolated() as p:
        p.store.run(seed, 5000, False)
        p.sign_in("member")
        for q, expected in ((RARE.upper(), [1]), ("Нет совпадения", [])):
            assert numbers(p.mine("member", q=q)) == expected
            commands = count_sql(p, "member", "planning", {"view": "mine", "history": True, "q": q})
            # Includes authentication, access guards and the full summary of a matched card.
            assert commands < 30


@pytest.mark.parametrize("role", OWNERS)
def test_model_name_search_paginates_exactly_inside_own_history(pilot, role):
    p, _ = pilot
    actor = OWNERS.index(role)
    expected = [i * 3 + actor + 1 for i in reversed(range(180)) if (i + actor) % 3 == 0]
    cursor = None
    for start in range(0, 60, 20):
        data = p.mine(role, q="soNY np-fz100", kind="equipment", state="closed", cursor=cursor)
        assert numbers(data) == expected[start : start + 20]
        assert all(card["mine"] and card["closed"] and "staff" not in card for card in data["items"])
        cursor = data["next"]
        assert cursor == (expected[start + 19] if start < 40 else None)
    assert not p.mine(role, q="sony", kind="628")["items"]
    assert not p.mine(role, q="sony", state="cancelled")["items"]


def test_literal_unicode_fields_and_dates(pilot):
    p, _ = pilot
    p.store.run(
        lambda c: (
            c.sql(
                """UPDATE bookings SET title='СЪЁМКА_100% Straße', note='Внутренняя запись',
           data='{"private":"Скрытое поле"}',items='{"4":1,"3":2}' WHERE id=1"""
            ).rowcount
        )
    )
    for term in ("съёмка_100%", "STRASSE", "%", "_", "α7s iii", "1 съёмка", "Straße " + MB):
        assert numbers(p.mine("member", q=term)) == [1]
        assert not p.mine("senior", q=term)["items"]
    for term in ("Внутренняя запись", "Скрытое поле", "Внутренний маркер"):
        assert not p.mine("member", q=term)["items"]
    # Last member equipment booking was three Moscow calendar days before the pilot clock.
    assert numbers(p.mine("member", q="ЗАВЕРШЕНА", after="2027-01-18", before="2027-01-18")) == [532]
    assert numbers(p.mine("member", q="NP-fz100", after="2027-01-18")) == [532]
    assert not p.mine("member", q="NP-fz100", after="2027-01-19")["items"]


def test_live_labels_and_active_only(pilot):
    p, active = pilot

    def change(c):
        c.sql("UPDATE bookings SET status='issued',issue_at=? WHERE id=?", c.now, active["626"])
        c.sql(
            """UPDATE bookings SET status='pending',data='{"repeat":true}' WHERE id=?""", active["628"]
        )

    p.store.run(change)
    for q, group in (
        ("студия ОТКРЫТА", "626"),
        ("повторном СОГЛАСОВАНИИ", "628"),
        ("На РуКаХ", "held"),
    ):
        result = p.mine("member", history=False, q=q)
        assert numbers(result) == [active[group]]
        assert q.casefold() in result["items"][0]["label"].casefold()
        assert not p.mine("member", q=q)["items"]
    assert set(numbers(p.mine("member", history=False, q="np-fz"))) == {active["ready"], active["held"]}


def test_cursor_does_not_restore_access_after_revocation(pilot):
    p, _ = pilot
    cursor = p.mine("member", q="архив")["next"]
    assert cursor
    p.store.run(lambda c: c.sql("DELETE FROM consents WHERE user_id=?", p.uid("member")).rowcount)
    with pytest.raises(Problem) as denied:
        p.mine("member", q="архив", cursor=cursor)
    assert denied.value.status == 403
