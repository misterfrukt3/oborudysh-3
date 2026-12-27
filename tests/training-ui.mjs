// Manual + automatic backups and the shared training clock use a disposable named DB.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { chromium, webkit } from 'playwright'
const out = 'tmp/training-ui'
mkdirSync(out, { recursive: true })
async function run(engine, width, theme) {
  const name = [engine.name(), width, theme].join('-')
  const phone = width < 600
  const server = spawn(resolve('.venv/bin/python'), ['-m', 'tools.test_server'], {
    env: { ...process.env, TEST_PILOT_CLOCK: 'fixed', TEST_BACKUPS: '1' },
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  const stream = createInterface({ input: server.stdout })
  const exit = once(server, 'exit')
  const base = await Promise.race([once(stream, 'line').then(([v]) => v), exit.then(() => '')])
  assert.match(base, /^http:\/\/127\.0\.0\.1:\d+$/)
  const browser = await engine.launch()
  const errors = []
  async function visit(as) {
    const p = await browser.newPage({
      viewport: { width, height: phone ? (width === 320 ? 640 : 844) : 820 },
      colorScheme: theme,
      isMobile: phone,
      hasTouch: phone,
      timezoneId: 'Europe/London',
      reducedMotion: 'reduce',
    })
    p.setDefaultTimeout(15500)
    p.on('pageerror', (e) => errors.push(e.message))
    await p.route('**/*', (r) => {
      if (new URL(r.request().url()).origin === base) return r.continue()
      errors.push('External request')
      return r.abort()
    })
    await p.goto(base + '/?as=' + as)
    return p
  }
  let p
  try {
    const member = await visit('member#home')
    await member.locator('[data-screen="home"]').waitFor()
    p = await visit('senior#admin')
    const hit = async (label, scope = p) => {
      const button = scope.getByRole('button', { name: label, exact: typeof label === 'string' }).first()
      await button.waitFor()
      await p.waitForTimeout(460)
      if (phone) await button.tap()
      else await button.click()
    }
    const fit = async (stage) => {
      const bad = await p.evaluate(() =>
        [...document.querySelectorAll('body,main,.tile,.panel,.stack,dialog[open],button')]
          .filter((el) => {
            const { width, height, left, right } = el.getBoundingClientRect()
            return (
              width &&
              height &&
              (el.scrollWidth > el.clientWidth + 3 || left < -3 || right > innerWidth + 3)
            )
          })
          .map((el) => el.tagName + '.' + el.className),
      )
      assert.deepEqual(bad, [], stage)
      await p.screenshot({ path: out + '/' + name + '-' + stage + '.png', timeout: 30000 })
    }
    const dialog = p.getByRole('dialog')
    await hit('Резервные копии')
    await hit('Создать копию', dialog)
    await dialog
      .getByText(/Проверена ·/)
      .first()
      .waitFor()
    await fit('backup')
    await hit('Закрыть', dialog)
    await hit(/^Учебные часы/)
    await p.locator('[data-screen="training"]').waitFor()
    const time = p.locator('main .panel h2').first()
    await time.waitFor()
    const before = await time.innerText()
    await fit('clock')
    await hit(/^На час вперёд/)
    await p.goBack()
    await dialog.waitFor({ state: 'hidden' })
    assert.equal(new URL(p.url()).hash, '#training')
    assert.equal(await time.innerText(), before)
    for (const label of [/^На час вперёд/, /^На следующий день/]) {
      const previous = await time.innerText()
      await hit(label)
      const ack = p.waitForResponse((r) => r.url().endsWith('/training/advance'))
      await hit('Перевести часы', dialog)
      assert.equal((await ack).status(), 200)
      await dialog.waitFor({ state: 'hidden' })
      await p.waitForFunction((t) => document.querySelector('main .panel h2')?.innerText !== t, previous)
      assert.notEqual(await time.innerText(), previous)
    }
    await member.bringToFront()
    await member
      .getByRole('button', { name: /^Профиль ·/ })
      .first()
      .click()
    await member.locator('[data-screen="profile"]').waitFor()
    assert.equal(await member.getByRole('dialog').count(), 0)
    await p.bringToFront()
    await hit('Восстановить исходные данные')
    await hit('Оставить данные', dialog)
    await hit('Восстановить исходные данные')
    await fit('reset')
    const ack = p.waitForResponse((r) => r.url().endsWith('/training/reset'))
    await hit('Начать новый сценарий', dialog)
    assert.equal((await ack).status(), 200)
    await p.locator('.role-list').waitFor()
    assert.equal(await p.locator('.role-list .tile').count(), 14)
    await member.bringToFront()
    await member.evaluate(() => window.dispatchEvent(new Event('online')))
    await member.getByRole('heading', { name: 'Сеанс истёк' }).waitFor()
    await p.bringToFront()
    await p.goto(base + '/?as=senior#training')
    await time.waitFor()
    assert.equal(await time.innerText(), before)
    assert.deepEqual(errors, [])
    console.log('✓', name, '· копия, отмена, часы, сброс, отзыв всех сеансов')
  } catch (e) {
    if (p) await p.screenshot({ path: out + '/' + name + '-failed.png', timeout: 4000 }).catch(() => {})
    throw e
  } finally {
    await browser.close()
    if (server.exitCode === null) server.kill('SIGTERM')
    await exit
  }
}
for (const test of [
  [chromium, 390, 'light'],
  [webkit, 320, 'dark'],
  [chromium, 1366, 'dark'],
  [webkit, 1366, 'light'],
]) {
  if (!process.env.CASE || [test[0].name(), ...test.slice(1)].join('-').includes(process.env.CASE))
    await run(...test)
}
