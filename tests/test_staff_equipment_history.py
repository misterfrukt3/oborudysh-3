"""Поиск по фактически выданной технике после обмена и приёма."""

import pytest
from test_work import image

from app.common import Problem
from tools.benchmark_pilot import DAY, Pilot, order, seed


@pytest.fixture
def pilot(tmp_path):
    p = Pilot(tmp_path, True)
    try:
        for role in ("member", "admin", "senior", "tech"):
            p.sign_in(role)
        yield p
    finally:
        p.store.close()


def test_exchanged_and_returned_cameras_remain_searchable_by_staff(pilot):
    p = pilot
    number = p.request("member", "rental/bookings", order(items={"1": 2}))["number"]
    rental = f"rental/booking/{number}"
    work = f"work/{number}"

    def act(path, action, **data):
        body = dict(version=p.request("senior", path)["version"], action=action, **data)
        return p.request("senior", path, body)

    def photo(purpose, **data):
        body = dict(
            version=p.request("senior", work)["version"], purpose=purpose, image=image(), **data
        )
        return p.request("senior", work + "/photos", body)["number"]

    act(rental, "approve_take")
    p.now += DAY
    for role in ("member", "admin", "senior"):
        p.sign_in(role)
    models = p.request("senior", work)["models"]

    def units(model):
        available = next(m["units"] for m in models if m["id"] == model)
        return [dict(id=u["id"], model=model, number=u["number"]) for u in available]

    first, second = units(1)
    replacement = units(4)[0]
    act(work, "issue", units=[first, second])
    old = first["id"]
    act(work, "exchange", old=old, units=[replacement], photos=[photo("exchange", old=old)])
    event = p.request("senior", work)["reviews"][0]["id"]
    act(work, "review", event=event, accept=True)
    for returned, closed in ((replacement, False), (second, True)):
        act(work, "receive", units=[returned["id"]], photos=[photo("receive")])
        for view in ("orders", "search"):
            group = "archive" if closed else "held" if view == "search" else "active"

            def found(view=view, group=group, **filters):
                result = p.orders("admin", view, group, **filters)
                return [r["number"] for r in result["rows"]]

            staff = p.uid("senior")
            for query in ("A7M4", "A7S3", "Сони", "Sony α7 IV", "ILCE-7SM3"):
                assert found(query=query, staff=staff) == [number], (view, group, query)
            for model in (1, 4):
                assert found(model=model, approved=staff, issued=staff, received=staff) == [number]
            assert found(instance=old) == found(instance=replacement["id"]) == [number]
            assert found(query="A7S3 DEMO-04-01") == found(query="УЧ-01-01") == [number]
            assert not found(query="A7S3 DEMO-01-01")
            assert not found(query="A7M4 A7S3")
            assert not found(query="A7S3", staff=p.uid("admin"))
            with pytest.raises(Problem) as denied:
                p.orders("member", view, group, query="A7S3", staff=staff)
            assert denied.value.status == 404


@pytest.mark.parametrize("view", ["orders", "search"])
def test_empty_item_history_paginates_once_per_booking_and_keeps_number_lookup(pilot, view):
    p = pilot
    p.store.run(seed, 22, False)
    p.store.run(lambda c: c.sql("UPDATE bookings SET items='{}' WHERE closed_at IS NOT NULL").rowcount)
    filters = dict(query="батарейка", staff=p.uid("tech"), sort="asc")
    pages = [p.orders("admin", view, page=page, **filters) for page in range(3)]
    assert [page["counts"]["archive"] for page in pages] == [22, 22, 22]
    assert [page["more"] for page in pages] == [True, False, False]
    assert [len(page["rows"]) for page in pages] == [20, 2, 0]
    assert len({r["number"] for page in pages for r in page["rows"]}) == 22
    result = p.orders("admin", view, query="Техника №1", staff=p.uid("tech"))
    assert [r["number"] for r in result["rows"]] == [1]
