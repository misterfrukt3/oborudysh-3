/** Disposable DEMO on IPv4 loopback. STOCK_IN_MEMORY=1 transpiles from sources without touching the common build. */
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { createInterface } from 'node:readline'
import { once } from 'node:events'
import { resolve, extname, join } from 'node:path'
import { existsSync, readFileSync, mkdirSync } from 'node:fs'
import { randomUUID } from 'node:crypto'
import { chromium, webkit } from 'playwright'
import { build } from 'esbuild'

const output = resolve('tmp/stock-screens')
mkdirSync(output, { recursive: true })
const isolated = process.env.STOCK_IN_MEMORY === '1'
const local = new Map()
if (isolated) {
  const memory = await build({
    entryPoints: ['web/main.tsx'],
    bundle: true,
    format: 'esm',
    target: 'es2022',
    jsx: 'automatic',
    outfile: 'tmp/stock-client.js',
    write: false,
    external: ['/art/*'],
    define: { __LOCAL_ART__: 'false', 'process.env.NODE_ENV': '"production"' },
    plugins: [
      {
        name: 'other-pages-under-development',
        setup(b) {
          b.onResolve({ filter: /^\.\/(rental\.css|rental|reports|tasks)$/ }, (args) => {
            const file = join(args.resolveDir, args.path)
            if (!['', '.ts', '.tsx'].some((x) => existsSync(file + x)))
              return { path: args.path, namespace: 'missing' }
          })
          b.onLoad({ filter: /.*/, namespace: 'missing' }, (args) =>
            extname(args.path) === '.css'
              ? { contents: '', loader: 'css' }
              : { contents: 'export default function Placeholder(){return null}' },
          )
        },
      },
    ],
  })
  for (const file of memory.outputFiles) local.set('/' + file.path.split('/').at(-1), file.contents)
  local.set(
    '/',
    readFileSync('web/index.html', 'utf8')
      .replace('/main.tsx', '/stock-client.js')
      .replace('</head>', '<link rel="stylesheet" href="/stock-client.css"></head>'),
  )
}
async function start() {
  const child = spawn(resolve('.venv/bin/python'), ['-B', '-m', 'tools.test_server'], {
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  const rl = createInterface({ input: child.stdout })
  const url = await Promise.race([
    once(rl, 'line').then((v) => v[0]),
    once(child, 'exit').then(() => {
      throw Error('Стенд не запустился')
    }),
  ])
  assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/)
  return {
    url,
    stop: async () => {
      if (child.exitCode === null) {
        child.kill('SIGTERM')
        await once(child, 'exit')
      }
    },
  }
}
async function auth(base, actor) {
  const post = async (path, data, session) => {
    const response = await fetch(base + path, {
      method: 'POST',
      body: JSON.stringify(data),
      headers: {
        Origin: base,
        'Content-Type': 'application/json',
        ...(session
          ? {
              'Idempotency-Key': randomUUID(),
              Authorization: 'Bearer ' + session.token,
              'X-CSRF-Token': session.csrf,
            }
          : {}),
      },
    })
    assert.equal(response.status, 200, path)
    return response.json()
  }
  const { initData } = await post('/local/launch', { actor })
  const key = await post('/api/v3/session', { transport: 'memory', initData })
  const get = async (path) => {
    const response = await fetch(base + '/api/v3/' + path, {
      headers: { Authorization: 'Bearer ' + key.token },
    })
    assert.equal(response.status, 200, path)
    return response.json()
  }
  return { get, cmd: (path, body) => post('/api/v3/' + path, body, key) }
}
function editedWorkbook(file) {
  const r = spawnSync(
    resolve('.venv/bin/python'),
    [
      '-B',
      '-c',
      [
        'import sys',
        'from app.stock_excel import read_book,workbook',
        'rows=[r for _,r in read_book(sys.stdin.read())]',
        'rows[0][8]="Учебная полка А"',
        'rows[1][8]="Учебная полка Б"',
        'rows.pop()',
        'rows.append([*rows[0][:4],"","99","УЧ-99","E-99","Полка 1","Готов","","","",""])',
        'for n in (11,13):',
        '    rows.append(["","Пробный комплект","Звук","Учебный","",n,f"ДОП-{n}",f"P-{n}","Полка 1","Готов","","","",""])',
        'for n in (97,98):',
        '    rows.append([*rows[0][:4],"",n,"ДУБЛЬ",f"D-{n}","Полка 1","Готов","","","",""])',
        'rows.append([*rows[0][:4],"",96,"УЧ-96","E-96","Полка 1","Списан","","","",""])',
        'print(workbook(rows))',
      ].join('\n'),
    ],
    { input: file, encoding: 'utf8' },
  )
  assert.equal(r.status, 0, r.stderr)
  return Buffer.from(r.stdout.trim(), 'base64')
}
async function run(browser, engine, width, theme) {
  const server = await start()
  const page = await browser.newPage({
    viewport: { width, height: width < 600 ? 750 : 900 },
    colorScheme: theme,
    isMobile: width < 600,
    hasTouch: width < 600,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  const tag = engine + '-' + width + '-' + theme
  const errors = []
  page.setDefaultTimeout(25000)
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('response', (r) => {
    if (r.status() >= 500) errors.push(r.status() + ' ' + new URL(r.url()).pathname)
  })
  await page.route('**/*', (route) => {
    const url = new URL(route.request().url())
    if (url.origin !== server.url) {
      errors.push('Внешний запрос')
      return route.abort()
    }
    const path = url.pathname
    if (isolated && local.has(path))
      return route.fulfill({
        body: Buffer.from(local.get(path)),
        contentType: path.endsWith('css')
          ? 'text/css'
          : path.endsWith('.js')
            ? 'application/javascript'
            : 'text/html;charset=utf-8',
      })
    if (isolated && /^\/art\/[a-zA-Z0-9._-]+$/.test(path))
      return route.fulfill({ path: resolve('web/public' + path) })
    return route.continue()
  })
  const btn = (name, parent = page) =>
    parent
      .getByRole('button', { name, exact: typeof name === 'string' })
      .filter({ visible: true })
      .first()
  const show = async (actor, route = 'inventory') => {
    await page.goto(server.url + '/?as=' + actor + '#' + route)
    await page.locator('.inv').waitFor()
  }
  const click = async (target) => {
    const el = typeof target === 'string' ? btn(target) : target
    await el.waitFor()
    await el.scrollIntoViewIfNeeded()
    await page.waitForTimeout(475)
    if (width < 600) await el.tap()
    else await el.click()
  }
  const modal = page.getByRole('dialog')
  const done = async () => modal.waitFor({ state: 'hidden' })
  const save = async (label) => {
    await click(btn(label, modal))
    await done()
  }
  const check = async (label) => {
    await page.evaluate(() => document.fonts.ready)
    const problems = await page
      .locator(
        'body,main,.inv,.inv-stack,.inv-grid,.inv-card,.inv-lead,.inv-counts,.inv-link,.inv-picture,.modal-body,dialog[open],.inv-pair,.inv-select',
      )
      .evaluateAll((nodes) =>
        nodes
          .filter(
            (n) =>
              n.clientWidth > 0 &&
              (n.scrollWidth > n.clientWidth + 3 || n.getBoundingClientRect().right > innerWidth + 3),
          )
          .map((n) => n.className + ' ' + n.scrollWidth + '/' + n.clientWidth),
      )
    assert.deepEqual(problems, [], label + ' ' + JSON.stringify(problems))
    assert.deepEqual(errors, [])
    await page.screenshot({ path: join(output, tag + '-' + label + '.png') })
  }
  try {
    const staff = await auth(server.url, 'second')
    await show('senior')
    await page.locator('.inv-card').first().waitFor()
    await check('index')
    if (width < 600) {
      const first = await page.locator('.inv-card .inv-lead').first().boundingBox()
      const footer = await page.locator('.footnav').boundingBox()
      assert(first && footer && first.y + first.height <= footer.y, 'Первая модель видна без прокрутки')
      const tabs = page.locator('.inv-tabs')
      for (const name of ['Архив', 'Модели']) {
        await click(btn('Показать все разделы', tabs))
        await click(btn(name, tabs))
        const selected = btn(name, tabs)
        assert.equal(await selected.getAttribute('aria-pressed'), 'true')
        assert(
          await selected.evaluate((button) => {
            const row = button.parentElement
            const bounds = row.getBoundingClientRect()
            const item = button.getBoundingClientRect()
            const fade = (edge) => parseFloat(getComputedStyle(row).getPropertyValue('--fade-' + edge))
            return (
              row.dataset.expanded === 'false' &&
              item.left >= bounds.left + fade('left') - 1 &&
              item.right <= bounds.right - fade('right') + 1
            )
          }),
          'Выбранный раздел виден целиком после сворачивания · ' + name,
        )
      }
    }
    await page.getByLabel('Поиск по реестру').fill('DEMO-01-01')
    assert.equal(await page.locator('.inv-card').count(), 1)
    await click(page.locator('.inv-card').first())
    await page.getByText('Паспорта · 2').waitFor()
    await check('model')
    await click('Изменить модель')
    const joiner = modal.getByRole('checkbox', { name: 'Вводить по строкам, сохраняя запятые' })
    await joiner.check()
    const keywords = modal.getByLabel('Поисковые теги по одному в строке', { exact: true })
    const original = await keywords.inputValue()
    const suffix = 'Микрофон 3,5 мм'
    await keywords.fill('📷'.repeat(60) + '!')
    assert(await btn('Сохранить модель', modal).isDisabled())
    await keywords.fill([original, suffix].filter(Boolean).join('\n'))
    assert.equal(await joiner.count(), 0)
    await save('Сохранить модель')
    await page.reload()
    await click('Изменить модель')
    assert((await keywords.inputValue()).split('\n').includes(suffix))
    await keywords.fill(original)
    await save('Сохранить модель')
    await click(page.locator('.inv-link').filter({ hasText: 'DEMO-01-01' }).first())
    await page.getByText('Паспорт экземпляра').waitFor()
    await check('unit')
    await click('Заметка или фото')
    await modal.getByLabel('Заметка', { exact: true }).fill('Потёртость на нижней крышке')
    await modal.getByRole('checkbox').check()
    await save('Добавить заметку')
    await page.getByText('При выдаче и приёме').waitFor()
    await click('Неисправность')
    await modal.getByLabel('Неисправность', { exact: true }).fill('Требуется замена фиксатора')
    await save('Сообщить о неисправности')
    await page.getByText('Неисправен', { exact: true }).waitFor()
    await click('В ремонт')
    await modal.getByLabel('Неисправность', { exact: true }).fill('Замена фиксатора')
    await modal.getByLabel('Куда передали', { exact: true }).fill('Мастерская')
    await modal.getByRole('checkbox').check()
    await check('repair')
    await save('Отправить в ремонт')
    await page.getByText('На ремонте', { exact: true }).waitFor()
    await click('Проверить и вернуть')
    await modal.getByLabel('Результат проверки', { exact: true }).fill('Новый фиксатор работает')
    await modal.getByLabel('Место хранения', { exact: true }).fill('Рубка')
    assert(await btn('Подтвердить исправность', modal).isDisabled())
    for (const box of await modal.getByRole('checkbox').all()) await box.check()
    await save('Подтвердить исправность')
    await page.getByText('Готов', { exact: true }).waitFor()
    await show('senior', 'inventory/1')
    await click('Закрыть выдачу')
    await modal.getByLabel('Причина для участников', { exact: true }).fill('Учебное закрытие')
    await click(btn('Проверить брони', modal))
    await modal.getByText('Проверь, кого затронет закрытие').waitFor()
    await check('closure')
    await save('Подтвердить закрытие')
    await page.getByText('Выдача закрыта', { exact: true }).waitFor()
    await click('Снять закрытие')
    await save('Подтвердить открытие')
    await page.getByText('В рентале', { exact: true }).waitFor()
    await show('senior')
    await click('Excel')
    if (engine === 'chromium') {
      const [download] = await Promise.all([
        page.waitForEvent('download'),
        click(btn('Скачать реестр', modal)),
      ])
      assert.match(download.suggestedFilename(), /\.xlsx$/)
      assert.equal(await download.failure(), null)
    }
    const ex = await staff.get('stock/export')
    await modal.locator('input[type=file]').setInputFiles({
      name: 'review.xlsx',
      mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      buffer: editedWorkbook(ex.file),
    })
    await modal.getByText('Совпали 69 из 77 строк').waitFor()
    assert.equal(await modal.locator('.inv-sheet-group').count(), 6)
    const group = async (label, total) => {
      const title = modal.getByText(label + ' · ' + total, { exact: true })
      await click(title)
      const part = modal.getByRole('region', { name: label, exact: true })
      await part.waitFor()
      return part
    }
    const all = modal.getByRole('checkbox', { name: 'Выбрать все корректные строки · 5' })
    assert(await btn('Применить выбранные · 0', modal).isDisabled())
    await click(all)
    await btn('Применить выбранные · 5', modal).waitFor()
    await click(all)
    const issues = await group('Ошибки и возможные дубли', 3)
    assert.equal(await issues.getByText(/Возможный дубль строки/).count(), 2)
    await issues.getByText(/Состояние меняется в паспорте/).waitFor()
    const absent = await group('Без совпадения в файле', 1)
    await absent.getByText('Учебный объектив №1', { exact: true }).waitFor()
    const same = await group('Без изменений', 69)
    assert.equal(await same.locator('article').count(), 30)
    await click(btn('Показать ещё · 39', same))
    await same.locator('article').nth(59).waitFor()
    for (const part of [issues, absent, same]) assert.equal(await part.getByRole('checkbox').count(), 0)
    const extra = await group('Новые экземпляры', 1)
    await extra.getByRole('checkbox', { name: /Строка 73 · .*№99/ }).waitFor()
    const drafts = await group('Новые модели', 1)
    assert.equal(await drafts.getByRole('checkbox').count(), 2)
    const chooseNew = modal.getByRole('checkbox', { name: 'Выбрать группу «Новые модели»' })
    await click(chooseNew)
    await click(drafts.getByRole('checkbox', { name: /Строка 75 ·/ }))
    assert(await chooseNew.evaluate((el) => el.indeterminate))
    await click(modal.getByText('Новые модели · 1', { exact: true }))
    await drafts.waitFor({ state: 'hidden' })
    await group('Новые модели', 1)
    assert(await drafts.getByRole('checkbox', { name: /Строка 74 ·/ }).isChecked())
    const changes = await group('Изменения характеристик', 2)
    await changes.getByText(/→ Учебная полка А/).waitFor()
    await click(changes.getByRole('checkbox', { name: /Строка 2 ·/ }))
    await check('import')
    const sent = page.waitForRequest((r) => r.url().endsWith('/stock/import/apply'))
    await save('Применить выбранные · 2')
    assert.deepEqual((await sent).postDataJSON().selected, [2, 74])
    assert.equal((await staff.get('stock/units/1')).unit.place, 'Учебная полка А')
    assert.notEqual((await staff.get('stock/units/2')).unit.place, 'Учебная полка Б')
    assert.equal((await staff.get('stock/units/72')).unit.id, 72)
    const draft = (await staff.get('stock')).models.find((m) => m.name === 'Пробный комплект')
    assert.equal(draft.accounted, 1)
    assert.equal(draft.published, false)
    assert.equal((await staff.get('stock/export')).count, 73)
    await click('Excel')
    await modal.waitFor()
    const first = (await staff.get('people')).items.find((p) => p.username === 'demo_vetrova')
    const revoke = async (role) => {
      const current = await staff.get('people/' + first.id)
      await staff.cmd('people/' + first.id + '/actions', {
        version: current.version,
        action: 'rights',
        staff: role,
        head: false,
        mediaTech: false,
        reason: 'Проверка отзыва прав',
      })
    }
    await revoke('admin')
    await done()
    assert.equal(await btn('Excel').count(), 0)
    await page.getByRole('heading', { name: 'Главная', exact: true }).waitFor()
    await show('senior', 'inventory/1/1')
    await page.getByText('Паспорт экземпляра').waitFor()
    assert.equal(await btn('Изменить паспорт').count(), 0)
    assert.equal(await btn('В ремонт').count(), 0)
    assert.equal(await btn('Заметка или фото').count(), 1)
    await check('ordinary')
    await revoke('none')
    await page.locator('.inv').waitFor({ state: 'hidden' })
    assert.deepEqual(errors, [])
    console.log(tag + ' — паспорт, ремонт, закрытие, Excel и отзыв прав прошли.')
  } catch (err) {
    // A renderer timeout in diagnostics must not hide the failing assertion.
    await page.screenshot({ path: join(output, tag + '-error.png'), timeout: 6000 }).catch(() => {})
    const body = await page
      .locator('body')
      .innerText({ timeout: 3000 })
      .catch(() => '')
    console.log(tag, errors, body.slice(-950))
    throw err
  } finally {
    await page.close()
    await server.stop()
  }
}
for (const [name, engine, width, theme] of [
  ['chromium', chromium, 390, 'light'],
  ['webkit', webkit, 320, 'dark'],
  ['chromium', chromium, 1366, 'dark'],
]) {
  if (process.env.STOCK_WIDTH && Number(process.env.STOCK_WIDTH) !== width) continue
  const browser = await engine.launch({ headless: true })
  try {
    await run(browser, name, width, theme)
  } finally {
    await browser.close()
  }
}
