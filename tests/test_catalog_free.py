"""03.01–04. Search, capacity and permissions share one pre-pagination snapshot."""

import pytest

from app import stock_engine
from app.common import Problem, iso
from tools.benchmark_pilot import DAY, NOW, isolated, order


@pytest.fixture
def pilot():
    with isolated() as p:
        p.sign_in("member")
        p.sign_in("senior")
        yield p


def free(p, *, user="member", **options):
    return p.request(
        user,
        "planning",
        {
            "kind": "equipment",
            "view": "catalog",
            "start": iso(NOW + DAY),
            "end": iso(NOW + DAY + 3600),
            "onlyFree": True,
            **options,
        },
    )


def seed(c):
    ids = []
    for i in range(46):
        mid = c.sql(
            """INSERT INTO models(category_id,name,full,level,published,rental_limit)
               VALUES(7,?,?,?,1,?)""",
            f"Маяк {i}",
            f"Прокатный образец {i}",
            "senior" if i < 13 else "СО/ССФ",
            1 if i == 20 else 2,
        ).lastrowid
        c.sql("INSERT INTO units(model_id,number) VALUES(?,1),(?,2)", mid, mid)
        ids.append(mid)
    c.sql("UPDATE units SET missing=1 WHERE model_id=?", ids[13])
    c.sql("UPDATE models SET published=0 WHERE id=?", ids[14])
    c.sql("UPDATE models SET archived=? WHERE id=?", c.now, ids[15])
    return ids


def test_free_filter_fills_first_page_from_later_matches_and_counts_once(pilot, monkeypatch):
    p = pilot
    ids = p.store.run(seed)

    def close(c):
        for hidden, mid in enumerate(ids[16:18]):
            c.sql(
                """INSERT INTO stock_blocks(model_id,starts,reason,hidden,actor,created)
                VALUES(?,?,?,?,?,?)""",
                mid,
                c.now,
                "Закрыта выдача",
                hidden,
                p.uid("senior"),
                c.now,
            )

    p.store.run(close)
    p.request(
        "senior", "rental/bookings", order(items={str(ids[18]): 2, str(ids[19]): 1, str(ids[20]): 1})
    )
    expected = [ids[19], *ids[21:]]
    options = {"q": "мАЯк", "category": "Память и кабели"}
    original = stock_engine.demand
    snapshots = []

    def track(*args, **kwargs):
        snapshots.append(kwargs.get("selected"))
        return original(*args, **kwargs)

    monkeypatch.setattr(stock_engine, "demand", track)
    seen = []
    for number in range(4):
        result = free(p, page=number, **options)
        index = result["catalog"]
        assert index["onlyFree"] and index["total"] == len(expected)
        assert index["ids"] == expected[number * 12 : (number + 1) * 12]
        assert [m["id"] for m in result["models"]] == index["ids"]
        assert all(m["available"] and m["allowed"] for m in result["models"])
        assert all("specs" not in m and "description" not in m for m in result["models"])
        seen.extend(index["ids"])
    assert seen == expected
    assert len(snapshots) == 4  # One stock computation per request, never one per model.
    assert not free(p, q="Маяк", category="Камеры")["catalog"]["total"]
    assert free(p, onlyFree=False, **options)["catalog"]["ids"] == ids[:12]
    assert ids[0] in free(p, user="senior", **options)["catalog"]["ids"]


def test_short_selected_quantities_on_all_pages_remain_in_cart_only(pilot):
    p = pilot
    ids = p.store.run(seed)
    p.request("senior", "rental/bookings", order(items={str(ids[-1]): 1}))
    selected = {str(ids[-1]): 2, str(ids[20]): 2, "15": 1, "1": 1}
    expected = [i for i in ids[14:-1] if i not in (ids[14], ids[15], ids[20])]
    for page in range(3):
        data = free(p, page=page, q="Маяк", items=selected)
        rows = {m["id"]: m for m in data["models"]}
        assert data["catalog"]["total"] == len(expected)
        assert data["catalog"]["ids"] == expected[page * 12 : (page + 1) * 12]
        assert rows[ids[-1]]["available"] == rows[ids[20]]["available"] == 1
        assert not rows[15]["allowed"]
        assert set(rows) == set(data["catalog"]["ids"]) | {int(k) for k in selected}
    updated = free(p, page=2, q="Маяк", items={str(ids[-1]): 1})
    assert ids[-1] in updated["catalog"]["ids"]
    assert updated["catalog"]["total"] == len(expected) + 2


def test_preparation_window_and_editing_exclusion_follow_booking_stock(pilot):
    p = pilot
    booking = p.request("member", "rental/bookings", order(items={"1": 2}))
    query = {"q": "A7M4"}
    assert free(p, **query)["catalog"]["total"] == 0
    edit = free(p, **query, exclude=booking["number"])
    assert edit["catalog"]["ids"] == [1] and edit["models"][0]["available"] == 2
    release = NOW + DAY + 7200 + stock_engine.PREP
    for start, count in ((release - 60, 0), (release, 1)):
        data = free(p, **query, start=iso(start), end=iso(start + 3600))
        assert data["catalog"]["total"] == count


def test_compatibility_is_limited_to_allowed_visible_items_and_known_types(pilot):
    p = pilot
    options = {"category": "Объективы", "items": {"1": 1}}
    lens = free(p, **options)
    assert lens["catalog"]["compatibility"] == {
        "2": {"matched": 1, "cameras": 1},
        "17": {"matched": 0, "cameras": 1},
    }
    assert 20 in lens["catalog"]["ids"]
    assert all(not {"mount", "battery", "specs"}.intersection(m) for m in lens["models"])
    two = free(p, category="Объективы", items={"1": 1, "5": 1})
    assert two["catalog"]["compatibility"]["2"] == {"matched": 1, "cameras": 2}
    assert "compatibility" not in free(p, category="Объективы", items={"15": 1})["catalog"]
    assert not free(p, q="FX6", responsible=True)["catalog"]["total"]
    p.store.run(lambda c: c.sql("UPDATE models SET level='senior' WHERE id=2").rowcount)
    assert "2" not in free(p, **options)["catalog"]["compatibility"]
    p.store.run(lambda c: c.sql("UPDATE models SET published=0 WHERE id=1").rowcount)
    assert "compatibility" not in free(p, **options)["catalog"]
    partly_hidden = free(p, category="Объективы", items={"1": 1, "5": 1})
    assert "compatibility" not in partly_hidden["catalog"]


@pytest.mark.parametrize(
    "options",
    [
        {"onlyFree": "true"},
        {"onlyFree": 1},
        {"onlyFree": None},
        {"start": ""},
        {"end": None},
        {"model": 1},
        {"view": "kits"},
        {"view": "cart"},
        {"kind": "626"},
        {"items": {"1": 0}},
    ],
)
def test_free_filter_requires_a_dated_catalog_and_valid_quantities(pilot, options):
    with pytest.raises(Problem) as ex:
        free(pilot, **options)
    assert ex.value.status in {400, 422}
