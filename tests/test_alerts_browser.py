"""16.12, 16.15. Поиск куратора и ручная проверка очереди на одноразовом локальном сервере."""

import asyncio
import os
import sys
import tempfile
from pathlib import Path

from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def sample(c):
    """Три разных потерянных ответа. Клиента Telegram у тестового приложения нет."""
    from app.common import packed

    n = c.sql(
        """INSERT INTO bookings(user_id,kind,starts,ends,items,status,created,updated,title,org,ref_no)
           VALUES(6,'equipment',?,?,?,'pending',?,?,'Учебный показ','Media BMSTU',501)""",
        c.now + 3600,
        c.now + 7200,
        '{"1":1}',
        c.now,
        c.now,
    ).lastrowid
    for kind, body in (
        ("reply", {"text": "Личный учебный ответ"}),
        ("talk", {"id": 41, "key": "private-conversation"}),
        ("card", {"number": n, "version": 1, "generation": 1}),
    ):
        card = kind == "card"
        c.sql(
            """INSERT INTO bot_delivery(code,kind,chat,gate,body,created,status,attempts,error)
               VALUES(?,?,?,?,?,?,'check',2,'Ответ не получен')""",
            "test-" + kind,
            kind,
            -900501 if card else 900502,
            "channel" if card else "guest",
            packed(body),
            c.now,
        )


def verify(c):
    from app.reports_alerts import current

    assert current(c)["data"] == {
        "enabled": True,
        "channelHours": 9,
        "seniorHours": 3,
        "recipients": [1],
    }
    assert [
        tuple(row) for row in c.all("SELECT kind,status,attempts,sent FROM bot_delivery ORDER BY id")
    ] == [
        ("reply", "sent", 2, c.now),
        ("talk", "skipped", 2, None),
        ("card", "waiting", 2, None),
    ]


# Node Playwright уже входит в сборку. Сценарий выполняется из корня приложения.
SCENARIO = r"""
import assert from 'node:assert/strict'
import { chromium, webkit } from 'playwright'
import { actor } from './tests/loopback-actor.mjs'

const site = new URL(process.env.BASE_URL)
assert.equal(site.origin, 'http://127.0.0.1:' + site.port)
const engine = process.env.TEST_ENGINE
const width = Number(process.env.TEST_WIDTH)
const colorScheme = process.env.TEST_THEME
const mobile = width < 600
const browser = await { chromium, webkit }[engine].launch()
const errors = []
const button = (root, name) => root.getByRole('button', { name, exact: true })
async function press(locator) {
  await locator.scrollIntoViewIfNeeded()
  // Защита приложения от второго нажатия на сменившийся элемент.
  await p.waitForTimeout(450)
  if (mobile) await locator.tap()
  else await locator.click()
}
async function submit(target, path, method = 'POST') {
  const [response] = await Promise.all([
    p.waitForResponse((r) => r.url().endsWith(path) && r.request().method() === method),
    press(target),
  ])
  assert.equal(response.status(), 200, path)
  return response
}
async function fit() {
  await p.evaluate(() => document.fonts.ready)
  const overflow = await p.evaluate(() =>
    [
      ...document.querySelectorAll(
        'body,.work,.rp,.rp-grid,.rp .panel,.rp .subcard,dialog,dialog .stack,dialog button',
      ),
    ]
      .filter((el) => el.getClientRects().length && el.scrollWidth > el.clientWidth + 2)
      .map((el) => [el.className, el.textContent.slice(0, 30), el.clientWidth, el.scrollWidth]),
  )
  assert.deepEqual(overflow, [], p.url())
  assert.equal(await p.locator('html').getAttribute('data-theme'), colorScheme)
}
const p = await browser.newPage({
  viewport: { width, height: mobile ? 660 : 850 },
  isMobile: mobile,
  hasTouch: mobile,
  serviceWorkers: 'block',
  colorScheme,
  reducedMotion: 'reduce',
})
p.setDefaultTimeout(15000)
p.on('pageerror', (e) => errors.push(e.message))
await p.route('**/*', (route) =>
  new URL(route.request().url()).origin === site.origin ? route.continue() : route.abort(),
)
async function open(who, route) {
  // Each deep link starts a new document, even when only the hash differs.
  if (p.url() !== 'about:blank') await p.goto('about:blank')
  await p.goto(site.origin + '/?as=' + who + '#' + route)
}
const form = p.locator('form').filter({ has: p.getByRole('heading', { name: 'Срочные выдачи' }) })
const save = button(form, 'Сохранить поиск куратора')
const channel = form.getByLabel('Метка в рабочем канале за, ч')
const senior = form.getByLabel('Сообщить старшим за, ч')
const switcher = form.getByLabel('Искать куратора согласованной заявки')
const dialog = p.getByRole('dialog')
const received = button(dialog, 'Подтвердить доставку')
const discarded = button(dialog, 'Закрыть без повтора')
const rows = p.locator('.subcard').filter({ has: button(p, 'Сверить отправку') })
async function inspect(item) {
  const row = rows.filter({ hasText: item.label + ' · №' + item.id })
  await press(button(row, 'Сверить отправку'))
  await dialog.getByText('Ответ Telegram потерян.', { exact: false }).waitFor()
  await fit()
}
async function settle(item, target, action, result) {
  const r = await submit(target, '/reports/transport/' + item.id)
  assert.deepEqual(r.request().postDataJSON(), { action, attempts: 2 })
  assert.equal((await r.json()).status, result)
  await dialog.waitFor({ state: 'hidden' })
  await rows.filter({ hasText: item.label }).waitFor({ state: 'hidden' })
}
try {
  const owner = await actor('senior')
  const initial = (await owner('reports/reminders')).alerts
  const config = async () => (await owner('reports/reminders')).alerts.data
  const { team } = initial
  assert.deepEqual(team.map((u) => u.id).sort(), [1, 2])
  const person = (id) => form.getByLabel(team.find((t) => t.id === id).name, { exact: true })
  await open('senior', 'reminders')
  await form.waitFor()
  assert.match(await form.innerText(), new RegExp('меньше ' + initial.decisionHours + ' ч'))
  assert.equal(await channel.inputValue(), '6')
  assert.equal(await senior.inputValue(), '2')
  assert.equal(await save.isDisabled(), true)
  assert.equal(await form.getByRole('checkbox').count(), 3)
  await form.getByText('Без получателей', { exact: false }).waitFor()
  await fit()
  await press(switcher)
  assert.equal(await channel.count(), 0)
  await press(button(form, 'Отменить правки'))
  await channel.fill('9')
  await senior.fill('10')
  assert.equal(await senior.evaluate((e) => e.validity.rangeOverflow), true)
  await senior.fill('3')
  for (const id of [1, 2]) await press(person(id))
  await submit(save, '/reports/alerts', 'PUT')
  assert.deepEqual(await config(), { enabled: true, channelHours: 9, seniorHours: 3, recipients: [1, 2] })
  await p.reload()
  await form.waitFor()
  assert.equal(await channel.inputValue(), '9')
  assert.equal(await senior.inputValue(), '3')
  for (const id of [1, 2]) assert(await person(id).isChecked())

  const queue = (await owner('reports/deliveries')).transport
  assert.equal(queue.length, 3)
  assert(!/900502|private-conversation|Личный учебный ответ/.test(JSON.stringify(queue)))
  const [reply, talk, card] = queue
  assert(card.needsNumber)
  await open('second', 'deliveries')
  await inspect(reply)
  const other = await owner('people/2')
  await owner('people/2/actions', {
    version: other.version,
    action: 'rights',
    staff: 'admin',
    head: false,
    reason: 'Учебная смена завершена',
    plan: { urgent: true },
  })
  await p.locator('[data-screen="home"]').waitFor()
  assert.equal(await dialog.count(), 0)
  for (const route of ['reminders', 'deliveries']) {
    await open('second', route)
    await p.locator('[data-screen="home"]').waitFor()
    assert.equal((await form.count()) + (await rows.count()), 0)
  }

  await open('senior', 'reminders')
  await form.getByText('Состав команды изменился', { exact: false }).waitFor()
  assert.equal(await person(2).count(), 0)
  assert(await person(1).isChecked())
  await submit(save, '/reports/alerts', 'PUT')
  assert.deepEqual((await config()).recipients, [1])

  await open('senior', 'deliveries')
  await inspect(reply)
  assert.equal(await dialog.getByRole('textbox').count(), 0)
  assert.equal(await button(dialog, 'Повторить отправку').count(), 0)
  await settle(reply, received, 'received', 'sent')
  await inspect(talk)
  await settle(talk, discarded, 'discard', 'skipped')
  await inspect(card)
  assert.equal(await discarded.count(), 0)
  const number = dialog.getByLabel('Номер сообщения из ссылки в этом канале')
  for (const value of ['', '0', '2147483648']) {
    await number.fill(value)
    assert(await received.isDisabled())
  }
  await number.fill('501')
  assert(await received.isEnabled())
  await press(button(dialog, 'Повторить отправку'))
  await dialog.getByText('получатель увидит сообщение дважды', { exact: false }).waitFor()
  await fit()
  assert.deepEqual(
    (await owner('reports/deliveries')).transport.map((i) => i.id),
    [card.id],
  )
  await settle(card, button(dialog, 'Проверил, можно повторить'), 'retry', 'waiting')
  await p.getByText('Нет нерешённых сбоев доставки.').waitFor()
  await p.reload()
  await p.getByText('Нет нерешённых сбоев доставки.').waitFor()
  assert.deepEqual(errors, [])
} catch (error) {
  console.error(
    engine,
    width,
    colorScheme,
    p.url(),
    await p
      .locator('[data-screen]')
      .first()
      .getAttribute('data-screen', { timeout: 1000 })
      .catch(() => null),
    errors,
  )
  throw error
} finally {
  await browser.close()
}
"""


async def main():
    from app import http
    from app.schedule import parse_day

    if os.getenv("ALERTS_BUILD"):
        target = Path(os.environ["ALERTS_BUILD"]).resolve()
        assert target.is_relative_to(ROOT / "tmp")
        http.ROOT = target
    assert (http.ROOT / "dist-pilot" / "index.html").is_file()
    os.umask(0o077)
    for engine in os.getenv("ALERTS_ENGINES", "chromium webkit").split():
        assert engine in ("chromium", "webkit")
        for width, theme in ((320, "dark"), (390, "light"), (1366, "dark"), (1366, "light")):
            with tempfile.TemporaryDirectory(dir=ROOT / "tmp", prefix="alerts-browser-") as td:
                app = http.create_app(
                    Path(td) / "test.sqlite",
                    demo=True,
                    background=False,
                    clock=lambda: parse_day("2027-01-18") + 9 * 3600,
                )
                await app[http.STORE].call(sample)
                async with TestServer(app, host="127.0.0.1") as server:
                    env = dict(
                        os.environ,
                        BASE_URL=str(server.make_url("/")),
                        TEST_ENGINE=engine,
                        TEST_WIDTH=str(width),
                        TEST_THEME=theme,
                        TMPDIR=td,
                    )
                    test = await asyncio.create_subprocess_exec(
                        "node", "--input-type=module", "-e", SCENARIO, env=env, cwd=ROOT
                    )
                    code = await test.wait()
                    if code:
                        raise SystemExit(code)
                    await app[http.STORE].call(verify)
                    print(
                        engine,
                        width,
                        theme,
                        "Поиск куратора, отзыв прав и сверка отправок проверены",
                        flush=True,
                    )


if __name__ == "__main__":
    asyncio.run(main())
