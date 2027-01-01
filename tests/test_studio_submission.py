"""Б4 · Т08, Т09, Т22. Сдача студии без отметки открытия, но с фото автора."""

import json

import pytest
from test_pilot_acceptance import denied
from test_pilot_acceptance import pilot as pilot
from test_pilot_acceptance_work import act, approved, photo

from app.common import iso, packed
from tools.benchmark_pilot import DAY, NOW, order


def propose(p, kind, path):
    return act(
        p,
        "senior",
        path,
        "propose",
        reason="Время открытия",
        options=[{"kind": kind, "start": iso(NOW + DAY), "end": iso(NOW + DAY + 3600)}],
    )


def submit(p, path):
    picture = photo(p, "member", path, "submit")
    version = p.request("member", path)["version"]
    payload = {"action": "submit", "photos": [picture], "version": version}
    receipt = p.request("member", path, payload, key="studio-return-001")
    assert receipt == p.request("member", path, payload, key="studio-return-001")
    assert receipt["version"] == version + 1


@pytest.mark.parametrize("kind", ["626", "628"])
@pytest.mark.parametrize("mode", ["offer", "reconfirm", "transfer", "legacy"])
def test_t22_submit_retires_only_opening_and_keeps_real_check(pilot, kind, mode):
    p = pilot
    n = approved(p, kind, approver="senior")
    card, work = f"rental/booking/{n}", f"work/{n}"
    if mode == "offer":
        propose(p, kind, card)
        assert p.request("member", card)["offer"]
        p.now = NOW + 1800
        assert p.request("senior", card)["staff"]["canKeepTime"]
        assert "Выбери другое время" not in p.request("member", card)["next"]
    elif mode == "reconfirm":
        act(p, "member", card, "edit", start=iso(NOW + 3600), end=iso(NOW + 4 * 3600))
        act(p, "senior", card, "approve")
        assert set(p.request("member", card)["reconfirm"]) == {"opener", "receiver"}
    elif mode == "transfer":
        act(p, "senior", card, "transfer", slot="opener", target=p.uid("tech"))
        act(p, "senior", card, "transfer", slot="receiver", target=p.uid("admin"))
        assert len(p.request("senior", card)["staff"]["invitations"]) == 2

    # Early handback, before the end of the booked time. No one marked opening.
    p.now = NOW + 2 * 3600
    submit(p, work)
    if mode == "legacy":
        # Old submitted rows may still contain stale flags and a transfer request.
        def legacy(c):
            state = json.loads(c.one("SELECT data FROM bookings WHERE id=?", n)["data"])
            state["reconfirm"] = ["opener"]
            c.sql("UPDATE bookings SET data=? WHERE id=?", packed(state), n)
            c.sql(
                "INSERT INTO schedule_offers VALUES(?,?,?,?,?)", n, p.uid("senior"), "[]", "Ранее", NOW
            )
            c.sql(
                "INSERT INTO transfers(booking_id,slot,sender,recipient,created) VALUES(?,?,?,?,?)",
                n,
                "opener",
                p.uid("senior"),
                p.uid("tech"),
                NOW,
            )

        p.store.run(legacy)
    else:
        assert not p.store.run(lambda c: c.one("SELECT 1 FROM schedule_offers WHERE booking_id=?", n))
    (main,) = p.request("member", "rental")["items"]
    current = p.request("member", card)
    assert current["submitted"] == iso(p.now)
    assert not current["issued"] and not current["actualOpener"]
    assert not current["offer"] and not current["canEdit"]
    staff = p.request("senior", card)
    assert not staff["offer"] and not staff["staff"]["canKeepTime"]
    for row in (main, current, staff):
        assert row["status"] == "returned" and not row["closed"] and not row["action"]
        assert row["next"] == "Сдача зафиксирована. Дождись проверки сотрудника."
        assert "opener" not in row["reconfirm"]
    invitations = staff["staff"]["invitations"]
    priority = p.orders("senior", group="priority")["rows"]
    assert [r["number"] for r in priority] == ([n] if mode == "reconfirm" else [])
    assert [i["slot"] for i in invitations] == (["receiver"] if mode == "transfer" else [])
    denied(
        p,
        "member",
        card,
        {"action": "accept_offer", "index": 0, "version": current["version"]},
        status=409,
    )
    denied(
        p,
        "senior",
        card,
        {"action": "release", "slot": "opener", "version": current["version"]},
        status=409,
    )
    denied(p, "senior", work, {"action": "open", "version": current["version"]}, status=409)
    if mode == "reconfirm":
        assert staff["reconfirm"] == ["receiver"]
        denied(
            p,
            "senior",
            work,
            {"action": "studio", "outcome": "accept", "version": current["version"]},
            status=409,
        )
        act(p, "senior", card, "confirm", slot="receiver", accept=True)
    act(p, "senior", work, "studio", outcome="accept")
    final = p.request("member", card)
    assert final["status"] == "closed" and final["closed"] and final["actualOpener"]
    assert not final["offer"] and not final["reconfirm"]


@pytest.mark.parametrize("kind", ["626", "628"])
def test_t22_unmarked_opening_is_not_a_free_assignment_after_submission(pilot, kind):
    p = pilot
    n = p.request(
        "member", "rental/bookings", order(kind, start=iso(NOW + 1800), end=iso(NOW + 4 * 3600))
    )["number"]
    card, work = f"rental/booking/{n}", f"work/{n}"
    act(p, "senior", card, "approve")
    act(p, "senior", card, "assign", slot="receiver", target=p.uid("admin"))
    p.now = NOW + 3600
    submit(p, work)
    (row,) = p.orders("senior", group="check")["rows"]
    assert row["number"] == n and not row["availableTask"]
    card_now = p.request("senior", card)
    assert not card_now["opener"] and card_now["receiver"]
    person = p.request("senior", f"people/{p.uid('admin')}")
    assert [job["key"] for job in person["impact"]["jobs"]] == [f"receiver:{n}"]
    act(p, "senior", card, "assign", slot="both", target=p.uid("tech"))
    moved = p.request("senior", card)
    assert moved["staff"]["receiver"] == p.uid("tech") and moved["staff"]["opener"] is None
    act(p, "tech", work, "studio", outcome="accept", opener=p.uid("admin"))
    assert p.request("member", card)["status"] == "closed"
