"""A returning row cannot transfer a previously bound identity to a recycled username."""

from test_foundation import REG
from test_foundation import env as env
from test_roles_directory import APPLICATION, applicant

from app import directory
from app.http import STORE


async def test_bound_row_returns_with_another_id_after_nickname_change(env):
    senior, owner = await env.actor("senior"), await env.actor("nick")
    data = (await senior.get("/test-table"))["data"]
    row = applicant(data)
    row[8] = "Глава"
    db = env.app[STORE]

    async def refresh(level, issues):
        await db.call(directory.import_sheet, data)
        result = await db.call(lambda c: directory.sync(c, scheduled=True))
        assert result["error"] is None
        state = await owner.get()
        assert state["me"]["username"] == "renamed_demo" and state["me"]["label"] == level
        assert state["rights"]["special"] == (level == "Глава")
        count = await env.scalar("SELECT count(*) FROM discrepancies WHERE user_id=?", owner.uid)
        assert count == issues
        links = await env.scalar(
            "SELECT count(*) FROM directory_links JOIN users USING(telegram_id) "
            "WHERE directory_links.sheet_key=? AND users.id=?",
            row[0],
            owner.uid,
        )
        assert links == 1

    await db.call(directory.import_sheet, data)
    assert (await owner.submit(APPLICATION))["status"] == "approved"
    owner = await env.actor("nick", username="renamed_demo")
    await refresh("Глава", 0)
    data["rows"].remove(row)
    await refresh("Глава", 1)

    other = await env.actor("new", username=row[2].lower())
    row[1] = await env.scalar("SELECT telegram_id FROM users WHERE id=?", other.uid)
    row[8] = "Стажёр"
    data["rows"].append(row)
    await refresh("Глава", 1)
    start = await other.enroll()
    assert start["matchReason"] == "manual" and not start["match"] and row[3] not in str(start)
    reply = await other.cmd(
        REG,
        {
            "action": "submit",
            "scenario": "manual",
            "version": start["me"]["version"],
            "data": APPLICATION,
        },
    )
    assert reply["status"] == "pending"

    row[1] = None
    await refresh("Стажёр", 0)
    state = await other.get()
    assert state["application"]["status"] == "pending" and not state["rights"]["member"]
