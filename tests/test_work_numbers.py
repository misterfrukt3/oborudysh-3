"""017. Public references can repeat across resources. Every command keeps its booking id."""

from test_foundation import env as env
from test_handoff import plan, rights, view
from test_rental import change, order, reserve, see
from test_work import book, photo, run, unit
from test_work import w as w

from app.common import iso
from app.http import STORE


async def messages(env, event):
    return await env.app[STORE].call(
        lambda c: [
            (r["route"], r["message"])
            for r in c.all("SELECT route,message FROM outbox WHERE event_key LIKE ?", event)
        ]
    )


async def test_room_move_relabels_the_same_work_and_simulated_links(env):
    member, other = await env.actor("member"), await env.actor("head")
    await reserve(member)
    keep = await reserve(member, order("628", "17:00", "18:00"))
    moved = await reserve(member, order("626"))
    uid = moved["number"]
    assert uid != 1 and uid != 2

    async def check(kind, visible):
        card = await member.get(f"/work/{uid}")
        assert (card["number"], card["kind"], card["displayNo"]) == (uid, kind, visible)
        await other.get(f"/work/{uid}", 404)
        for action in ("work", "booking", "chat", "amend"):
            path = f"/sim/start/{action}_{uid}"
            answer = await member.get(path)
            assert answer["route"] == f"{action}/{uid}"
            assert answer["displayNo"] == visible and answer["bookingKind"] == kind
            assert answer["message"].startswith(f"Студия {kind} №{visible}.")
            error = await other.get(path, 404)
            assert "displayNo" not in error and "Студия" not in str(error)

    await check("626", 1)
    moved = await change(member, moved, "edit", kind="628")
    await check("628", 2)
    await change(member, moved, "edit", kind="626")
    await check("626", 1)
    assert (await see(member, keep))["displayNo"] == 1


async def test_same_display_number_handoff_preserves_visit_and_chat_keys(env):
    member = await env.actor("member")
    admin, senior, replacement = (
        await env.actor("admin"),
        await env.actor("senior"),
        await env.actor("tech"),
    )
    gear = await change(admin, await reserve(member), "approve_take")
    review = await change(senior, await reserve(member, order("628", "17:00", "18:00")), "approve")
    room = await change(admin, review, "take")
    n = room["number"]
    result = await member.cmd(
        f"/talk/chat/{n}", {"action": "send", "version": 0, "text": "Проверим время"}
    )
    impact = await view(senior, admin)
    jobs = {item["key"]: item for item in impact["jobs"]}
    assert "Техника №1" in jobs[f"receiver:{gear['number']}"]["title"]
    for slot in ("opener", "receiver"):
        item = jobs[f"{slot}:{n}"]
        assert item["route"] == f"booking/{n}" and item["displayNo"] == 1
        assert "Студия 628 №1" in item["title"]
    chat = jobs[f"talk:{result['number']}"]
    assert chat["route"] == f"chat/{n}" and chat["title"] == "Чат · Студия 628 №1"
    await senior.manage(admin, rights(plan=plan(impact, **{f"receiver:{n}": replacement.uid})))
    assert (await see(senior, room))["staff"]["receiver"] == replacement.uid
    assert (await see(senior, gear))["staff"]["receiver"] is None
    [(route, message)] = await messages(env, f"staff-transfer:{n}:%")
    assert route == f"booking/{n}" and message.startswith("Студия 628 №1.")
    await admin.get(f"/work/{n}", 404)


async def test_equipment_reference_is_not_the_unit_label_or_the_problem_id(w):
    first = await book(w, kind="626")
    second = await book(w, kind="628")
    path = await book(w, items={"3": 1})
    later = await book(w, w.other, items={"3": 1}, offset=14400)
    n = int(path.rsplit("/", 1)[1])
    for target, kind in [(first, "626"), (second, "628"), (path, "equipment")]:
        card = await w.user.get(target)
        assert (card["kind"], card["displayNo"]) == (kind, 1)
    result = await run(w.admin, path, "issue", units=[unit(7)])
    assert result["number"] == n
    blocker = (await w.admin.get(later))["blockers"][0]
    assert (blocker["booking"], blocker["displayNo"], blocker["number"]) == (n, 1, 2)
    assert "blockers" not in await w.other.get(later)
    await run(w.admin, path, "extra", units=[unit(8)])
    event = (await w.senior.get(path))["reviews"][0]["id"]
    await run(w.senior, path, "review", event=event, accept=True)
    await run(w.admin, path, "permit", place="Стойка", until=iso(w.now + 600))
    pic = await photo(w.user, path, "submit")
    await run(w.user, path, "submit", photos=[pic])
    for prefix in ("work-permit", "work-review", "work-submit"):
        [(route, message)] = await messages(w, f"{prefix}:{n}:%")
        assert route == path.lstrip("/") and message.startswith("Техника №1.")
    await run(
        w.admin,
        path,
        "receive",
        units=[8],
        issues=[{"unit": 7, "kind": "fault", "description": "Не заряжается", "location": "Стойка"}],
    )
    card = await w.admin.get(path)
    assert all(entry["tag"].startswith("#Оборудование_1 #Оборудование ") for entry in card["log"])
    case = card["issues"][0]
    assert (case["booking"], case["bookingKind"], case["displayNo"]) == (n, "equipment", 1)
    assert case["item"].endswith("№2") and case["id"] != n
    detail = await w.admin.get(f"/work/problems/{case['id']}")
    [visit] = detail["visits"]
    assert (visit["id"], visit["displayNo"], visit["kind"]) == (n, 1, "equipment")
    [next_booking] = detail["affected"]
    assert later == f"/work/{next_booking['id']}" and next_booking["displayNo"] == 2
    assert {"booking": n, "id": pic} in detail["photos"]
    assert (await w.admin.get(f"{path}/photos/{pic}"))["id"] == pic
    await w.admin.get(f"{first}/photos/{pic}", 404)
    await w.user.get(f"/work/problems/{case['id']}", 403)
    assert (await w.user.get(first))["status"] == (await w.user.get(second))["status"] == "approved"


async def test_studio_problem_links_and_tags_keep_their_room_when_numbers_coincide(w):
    await book(w, kind="626")
    path = await book(w, kind="628")
    later = await book(w, w.other, kind="628", offset=14400)
    await book(w, w.other, kind="626", offset=14400)
    await run(w.user, path, "submit", photos=[await photo(w.user, path, "submit")])
    await run(
        w.tech,
        path,
        "studio",
        outcome="problem",
        effect="feature",
        feature="Белый фон",
        note="Нужна замена",
    )
    [item] = (await w.senior.get("/work/problems"))["items"]
    assert (item["bookingKind"], item["displayNo"]) == ("628", 1)
    assert path == f"/work/{item['booking']}"
    case = await w.senior.get(f"/work/problems/{item['id']}")
    [next_booking] = case["affected"]
    assert (next_booking["kind"], next_booking["displayNo"]) == ("628", 2)
    assert later == f"/work/{next_booking['id']}"
    log = (await w.senior.get(path))["log"]
    assert log and all(item["tag"].startswith("#Студия628_1 #Студия628 ") for item in log)
    link = await w.admin.get(f"/sim/start/problems_{item['id']}")
    assert link["route"] == f"problems/{item['id']}" and "Студия 628 №1" in link["message"]
    await w.user.get(f"/sim/start/problems_{item['id']}", 404)
    alerts = await messages(w, f"work-case:{item['id']}")
    assert alerts and all(
        route == link["route"] and "Студия 628 №1" in message for route, message in alerts
    )
