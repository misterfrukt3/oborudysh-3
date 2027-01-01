import { useState } from 'react'
import { ChevronRight, FlaskConical, RefreshCw, Settings } from 'lucide-react'
import type { SyncReport } from './types'
import {
  Button,
  date,
  DiffRows,
  Loading,
  Modal,
  Notice,
  PageTitle,
  Submit,
  Tag,
  useApp,
  useLoad,
} from './ui'
import { demo, reviewer } from './api'
import { useDirectoryRefresh } from './RefreshDirectory'

type AppliedChange = SyncReport['runs'][number]['changes'][number] & {
  affected?: {
    number: number
    displayNo: number
    issued: boolean
    gained: string[]
    lost: string[]
  }[]
}

function Affected({ change }: { change: AppliedChange }) {
  const { go } = useApp()
  const rows = change.affected
  if (!rows) return null
  return (
    <div className="stack tight">
      <small>Затронуто активных заявок при сверке · {rows.length}</small>
      {rows.map((r) => (
        <div className="stack tight" key={r.number}>
          <button type="button" className="textlink" onClick={() => go('booking/' + r.number)}>
            Заявка №{r.displayNo}
            <ChevronRight />
          </button>
          {!!r.lost.length && <span>Доступ закрыт · {r.lost.join(', ')}</span>}
          {!!r.gained.length && <span>Доступ открыт · {r.gained.join(', ')}</span>}
          {r.issued ? (
            <small>Уже выдано. Срок и порядок возврата сохранены.</small>
          ) : (
            !!r.lost.length && <small>До выдачи проверь состав заявки.</small>
          )}
        </div>
      ))}
    </div>
  )
}

type Table = {
  token: string
  data: {
    available: boolean
    complete: boolean
    rows: Array<(string | number | string[])[]>
    header: string[]
  }
}
function Fixture({ close }: { close: () => void }) {
  const { b, send } = useApp()
  const info = useLoad<Table>('/test-table', b.revision)
  const [level, setLevel] = useState(''),
    [mode, setMode] = useState('')
  const source = info.data?.data
  const row = source?.rows.find((r) => r[0] === 'r10')
  const save = () => {
    if (!source || !info.data) return
    const data = structuredClone(source)
    data.available = mode ? mode !== 'offline' : source.available
    data.complete = mode ? mode !== 'partial' : source.complete
    if (level && row) data.rows[source.rows.indexOf(row)][8] = level
    void send(
      '/test-table',
      { data, token: info.data.token },
      { method: 'PUT', message: 'Условия сохранены. Запусти сверку.' },
    ).then((r) => {
      if (r) close()
    })
  }
  return (
    <Modal title="Имитация таблицы" close={close}>
      {source ? (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault()
            save()
          }}
        >
          <p>
            Меняется только общая таблица этого локального стенда. Условия сохранятся до следующей правки.
          </p>
          <label className="field">
            Доступность
            <select
              value={mode || (!source.available ? 'offline' : !source.complete ? 'partial' : 'normal')}
              onChange={(e) => setMode(e.target.value)}
            >
              <option value="normal">Таблица доступна</option>
              <option value="offline">Таблица недоступна</option>
              <option value="partial">Неполный ответ</option>
            </select>
          </label>
          {row && (
            <label className="field">
              Уровень Софии Ясной
              <select value={level || String(row[8])} onChange={(e) => setLevel(e.target.value)}>
                {b.config.levels.map((k) => (
                  <option key={k}>{k}</option>
                ))}
              </select>
            </label>
          )}
          <Submit>Сохранить условия</Submit>
        </form>
      ) : (
        <Loading error={info.error} retry={info.retry} />
      )}
    </Modal>
  )
}

export default function Sync() {
  const { b, go, route } = useApp()
  const { data: s, error, retry } = useLoad<SyncReport>('/sync', b.revision)
  const [show, showFixture] = useState(false),
    [org, filter] = useState('')
  const check = useDirectoryRefresh('all', '/sync', {}, retry)
  const run = () => {
    if (route === 'sync/check') go('sync', true)
    void check.run()
  }
  if (!s) return <Loading error={error} retry={retry} />
  return (
    <div className="wide stack">
      <PageTitle title="Сверка с таблицей" back />
      <div className="cols">
        <div className="stack">
          <div className="panel stack">
            <h2>Пользователи</h2>
            <div className="kpis">
              {[
                [s.count, 'Аккаунты'],
                [s.matched, 'Привязаны'],
                [s.manual, 'Вручную'],
                [s.day, 'Изменений за сутки'],
                [s.issues.length, 'Расхождения'],
              ].map(([n, k]) => (
                <div key={k}>
                  <b>{n}</b>
                  <small>{k}</small>
                </div>
              ))}
            </div>
            <dl>
              <div>
                <dt>Последняя успешная</dt>
                <dd>{s.last ? date(s.last) : 'Ещё не было'}</dd>
              </div>
              <div>
                <dt>Следующая</dt>
                <dd>{date(s.next)}</dd>
              </div>
            </dl>
            {s.error && !check.error ? <Notice tone="error">{s.error}</Notice> : check.notice}
            <Button onClick={run} disabled={check.disabled} aria-busy={check.pending}>
              <RefreshCw />
              {check.label('Перепроверить пользователей')}
            </Button>
            <Button kind="secondary" onClick={() => go('settings/sync')}>
              <Settings />
              Настройки сверки
            </Button>
            {demo && !reviewer && (
              <Button kind="plain" onClick={() => showFixture(true)}>
                <FlaskConical />
                Имитация таблицы
              </Button>
            )}
          </div>
          <div className="panel stack">
            <h2>Требуют проверки</h2>
            {s.issues.length ? (
              s.issues.map((r) => (
                <button type="button" className="tile" key={r.id} onClick={() => go('people/' + r.id)}>
                  <span>
                    <b>{r.name}</b>
                    <small>{r.reason}</small>
                  </span>
                  <ChevronRight />
                </button>
              ))
            ) : (
              <p>Расхождений нет</p>
            )}
          </div>
        </div>
        <div className="panel stack">
          <h2>История сверок</h2>
          <select aria-label="Фильтр по организации" value={org} onChange={(e) => filter(e.target.value)}>
            <option value="">Все организации</option>
            {b.config.organizations.map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
          {!s.runs.length && <p>Результаты появятся после первой проверки.</p>}
          {s.runs.map((run, i) => {
            const changes = run.changes.filter(
              (x) => !org || x.org.includes(org) || x.diff.org?.[0]?.includes(org),
            )
            const unlinked = (run.unlinked || []).filter(
              (x) => !org || x.org.includes(org) || x.diff.org?.[0]?.includes(org),
            )
            if (org && !changes.length && !unlinked.length) return null
            return (
              <details className="question" key={run.id} open={i === 0 || !!org}>
                <summary>
                  <span>
                    {date(run.at)} · {run.scope ? 'Профиль' : 'Общая'}
                    <small>
                      {run.error
                        ? 'Не применено'
                        : 'Проверено ' + run.checked + ' · изменений ' + changes.length}
                    </small>
                  </span>
                  <ChevronRight />
                </summary>
                {run.error ? (
                  <p className="error">{run.error}</p>
                ) : (
                  <>
                    {changes.map((x) => (
                      <div className="subcard stack tight" key={x.id}>
                        <button className="textlink" onClick={() => go('people/' + x.id)}>
                          {x.name}
                          <ChevronRight />
                        </button>
                        <Tag tone="good">Применено · Общая таблица</Tag>
                        <DiffRows diff={x.diff} />
                        <Affected change={x} />
                      </div>
                    ))}
                    {unlinked.map((x) => (
                      <div className="subcard stack tight" key={x.key}>
                        <b>{x.name}</b>
                        <Tag>Без привязки</Tag>
                        <DiffRows diff={x.diff} />
                      </div>
                    ))}
                    {!org && (
                      <p>
                        Новых строк — {run.added.length}, исчезло — {run.removed.length}. Спорных записей —{' '}
                        {run.issues.length}.
                      </p>
                    )}
                  </>
                )}
              </details>
            )
          })}
        </div>
      </div>
      {show && <Fixture close={() => showFixture(false)} />}
      {route === 'sync/check' && (
        <Modal title="Перепроверить пользователей" close={() => go('sync', true)}>
          <p>
            Проверим {s.count} профилей. Однозначные изменения применятся сразу. Пропавшие и спорные записи
            останутся на ручной проверке.
          </p>
          <Button disabled={check.disabled} onClick={run}>
            Запустить сверку
          </Button>
        </Modal>
      )}
    </div>
  )
}
