/** Optional pass over the rendered pages. Run with tools.browser_suite layout-ui. */
import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { chromium, webkit } from 'playwright'

const site = new URL(process.env.BASE_URL)
const engine = process.env.TEST_ENGINE
assert.equal(site.href, 'http://127.0.0.1:' + site.port + '/')
assert(['chromium', 'webkit'].includes(engine))
const routes = {
  member: [
    'home',
    'profile',
    'edit',
    'rules',
    'ask',
    'talk',
    'talk/mine',
    'notification',
    'inbox',
    'board',
    'mine',
    'archive',
    'catalog',
    'kits',
    'model/1',
    'model/4',
    'gear-time',
    'gear-cart',
    'studio/626',
    'studio/628',
  ],
  senior: [
    'admin',
    'people',
    'queue',
    'sync',
    'settings',
    'settings/registration',
    'settings/rules',
    'settings/rules/628',
    'settings/sync',
    'settings/review',
    'settings/limits',
    'settings/history',
    'settings/help',
    'settings/contacts',
    'settings/service',
    'day',
    'week',
    'tasks',
    'desk',
    'digest',
    'orders',
    'search',
    'state',
    'inventory',
    'work-settings',
    'reports',
    'scores',
    'reminders',
    'deliveries',
    'problems',
    'talk/inbox',
    'broadcasts',
    'schedule/626',
    'training',
  ],
}
const sizes = [
  [320, 640],
  [390, 844],
  [1366, 840],
]
const report = []
const parent = 'tmp/layout'
mkdirSync(parent, { recursive: true })
const folder = mkdtempSync(join(parent, engine + '-'))
console.log('Геометрия ·', folder)
const browser = await { chromium, webkit }[engine].launch()

// Observe the constraints of the real scroll area. Rails can scroll on purpose.
// Screen-reader text, line clamps and intentional ellipses are not overflow defects.
async function measure() {
  await document.fonts.ready
  await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))
  const work = document.querySelector('main.work')
  const room = work?.getBoundingClientRect()
  const top = document.querySelector('.apphead')?.getBoundingClientRect()
  const nav = document.querySelector('.footnav')?.getBoundingClientRect()
  const faults = []
  if (!room || !work.innerText.trim() || work.querySelector('.loading')) faults.push('empty or loading')
  if (document.documentElement.scrollWidth > innerWidth + 2) faults.push('viewport')
  if (top && room && top.bottom > room.top + 2) faults.push('header')
  if (nav?.height && room && nav.top + 2 < room.bottom) faults.push('navigation')
  const selector =
    'body,main.work,.apphead,.footnav,.wrap-head,.page-title,.title-line,.panel,.wide,.narrow,.stack,.model-tile,.gear-line,.settings-list,h1,h2,h3,p,label,button'
  const containers = 'body,main.work,.apphead,.footnav'
  for (const element of document.querySelectorAll(selector)) {
    if (!element.clientWidth || element.scrollWidth <= element.clientWidth + 2) continue
    if (element.closest('[hidden],.sr-only,.sr-only-227,details:not([open]) > :not(summary)')) continue
    const style = getComputedStyle(element)
    if (!element.matches(containers)) {
      if (
        ['scroll', 'auto'].includes(style.overflowX) ||
        style.textOverflow === 'ellipsis' ||
        style.webkitLineClamp !== 'none'
      )
        continue
      let accessibleLabel = false
      for (
        let ancestor = element;
        ancestor && ancestor !== document.body;
        ancestor = ancestor.parentElement
      ) {
        if (ancestor.offsetWidth <= 1 && getComputedStyle(ancestor).clipPath.includes('50%')) {
          accessibleLabel = true
          break
        }
      }
      if (accessibleLabel) continue
    }
    faults.push([element.tagName, element.className, element.clientWidth, element.scrollWidth])
  }
  for (const img of document.images) {
    if (!img.offsetWidth) continue
    const box = img.getBoundingClientRect()
    const visible = box.top < innerHeight && box.bottom > 0 && box.right > 0 && box.left < innerWidth
    if (img.complete ? !img.naturalWidth : visible) faults.push('image')
  }
  return faults
}
async function checkPages(context, width, theme, actor, list) {
  const page = await context.newPage()
  const events = []
  page.setDefaultTimeout(7500)
  page.on('pageerror', (err) => events.push(err.name))
  page.on('response', (resp) => {
    if (resp.status() >= 400) events.push([resp.status(), new URL(resp.url()).pathname])
  })
  const requests = new Set()
  page.on('request', (req) => {
    if (['fetch', 'xhr', 'script', 'stylesheet', 'font', 'image'].includes(req.resourceType()))
      requests.add(req)
  })
  for (const event of ['requestfailed', 'requestfinished']) page.on(event, (req) => requests.delete(req))
  try {
    for (const route of list) {
      const tag = [width, theme, actor, route.replaceAll('/', '_')].join('-')
      const row = { width, theme, actor, route, faults: [] }
      try {
        await page.goto(site.origin + '/?as=' + actor + '#' + route, { waitUntil: 'domcontentloaded' })
        await page
          .locator('[data-screen="' + route + '"]')
          .first()
          .waitFor()
        await page.locator('.work .loading').first().waitFor({ state: 'hidden' })
        // The destination may first display its shell and then fetch the section.
        // Require two idle samples and repeat the geometry read after late layout.
        const end = Date.now() + 6500
        let quiet = 0
        while (quiet < 2 && Date.now() < end) {
          await page.waitForTimeout(70)
          quiet = requests.size === 0 ? quiet + 1 : 0
        }
        if (quiet < 2) row.faults.push('busy')
        const first = await page.evaluate(measure)
        if (first.length) {
          await page.waitForTimeout(250)
          row.faults.push(...(await page.evaluate(measure)))
        }
        if ((await page.locator('[data-screen]').first().getAttribute('data-screen')) !== route)
          row.faults.push('unexpected navigation')
      } catch (e) {
        row.faults.push(e.name)
      }
      row.faults.push(...events.splice(0))
      if (row.faults.length) {
        console.log(tag, JSON.stringify(row.faults).slice(0, 200))
        await page.screenshot({ path: join(folder, tag + '.png') }).catch(() => {})
      }
      report.push(row)
    }
  } finally {
    await page.close()
  }
}
try {
  for (const [width, height] of sizes)
    for (const colorScheme of ['dark', 'light']) {
      const phone = width < 800
      const context = await browser.newContext({
        viewport: { width, height },
        isMobile: phone,
        hasTouch: phone,
        colorScheme,
        reducedMotion: 'reduce',
        timezoneId: 'Europe/Moscow',
        locale: 'ru-RU',
        serviceWorkers: 'block',
      })
      try {
        await context.route('**/*', (r) =>
          new URL(r.request().url()).origin === site.origin ? r.continue() : r.abort(),
        )
        const before = report.length
        for (const [actor, list] of Object.entries(routes))
          await checkPages(context, width, colorScheme, actor, list)
        const done = report.slice(before)
        console.log(
          engine,
          width,
          colorScheme,
          done.filter((x) => !x.faults.length).length + '/' + done.length,
        )
      } finally {
        await context.close()
      }
    }
} finally {
  writeFileSync(join(folder, 'results.json'), JSON.stringify({ engine, report }, null, 2))
  await browser.close()
}
assert.equal(report.length, 2 * sizes.length * Object.values(routes).flat().length)
assert.equal(report.filter((r) => r.faults.length).length, 0, 'Проверь отчёт и снимки в ' + folder)
