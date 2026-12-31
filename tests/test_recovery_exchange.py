"""026 · check both the photo contents and the handover they belong to."""

import pytest
from test_foundation import env as env
from test_work import issue, photo, run, unit
from test_work import w as w

from app.http import STORE
from tools import recovery


async def test_restoring_an_exchange_checks_the_original_unit_and_the_draft(w):
    path = await issue(w)
    chosen = await photo(w.admin, path, "exchange", old=6)
    draft = await photo(w.admin, path, "exchange", old=7)
    await run(w.admin, path, "exchange", old=6, units=[unit(8)], photos=[chosen])

    def examine(c):
        before = recovery.check(c.db)
        assert before["photos"]["attached"] == before["photos"]["staged"] == 1
        current = c.one("SELECT exchange_holding FROM work_photos WHERE id=?", draft)[0]
        c.sql("UPDATE work_photos SET exchange_holding=NULL WHERE id=?", draft)
        with pytest.raises(ValueError, match="work_photos"):
            recovery.compare(before, recovery.check(c.db), c.db)
        c.sql("UPDATE work_photos SET exchange_holding=? WHERE id=?", current, draft)
        recovery.compare(before, recovery.check(c.db), c.db)
        # A wrongly reattached picture can still be a valid PNG with all foreign keys intact.
        c.sql("UPDATE work_photos SET exchange_holding=? WHERE id=?", current, chosen)
        assert not c.all("PRAGMA foreign_key_check")
        with pytest.raises(ValueError, match="Фото обмена"):
            recovery.check(c.db)

    await w.app[STORE].call(examine)
