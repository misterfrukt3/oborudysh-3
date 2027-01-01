import { useState } from 'react'
import { Button, Loading, Modal, Notice, useApp, useLoad } from './ui'

const route = '/reports/work-route'
type Destination = { key: string; name: string }
type ChannelState = {
  version: number
  token: string
  simulated: boolean
  current: string | null
  options: Destination[]
  active: number
  pending: number
  reviews: number
  checks: number
}
type Choice = { from: Destination; to: Destination; snapshot: ChannelState }

function Blockers({ state, refresh }: { state: ChannelState; refresh: () => void }) {
  const { go, busy } = useApp()
  return (
    <div className="subcard stack">
      <strong>Смена канала пока недоступна</strong>
      {state.pending > 0 && (
        <p>В очереди на отправку · {state.pending}. Дождись доставки в текущий канал.</p>
      )}
      {state.reviews > 0 && (
        <>
          <p>
            Отправок без подтверждения · {state.reviews}. В разделе «Доставка» выбери «Сверить отправку».
          </p>
          <Button kind="secondary" disabled={busy} onClick={() => go('deliveries')}>
            Открыть диагностику
          </Button>
        </>
      )}
      {state.checks > 0 && (
        <>
          <p>
            Проверок доступа · {state.checks}. В «Участниках» выбери «Проверить каналы». Проверь доступ
            бывших администраторов и отметь результат в каждой карточке.
          </p>
          <Button kind="secondary" disabled={busy} onClick={() => go('people')}>
            Открыть участников
          </Button>
        </>
      )}
      <Button kind="plain" disabled={busy} onClick={refresh}>
        Обновить состояние
      </Button>
    </div>
  )
}

function ChangeChannel({
  state,
  current,
  refresh,
}: {
  state: ChannelState
  current: Destination
  refresh: () => void
}) {
  const { busy, send } = useApp()
  const [choice, select] = useState<Choice>()
  const [confirming, confirm] = useState(false)
  const [error, warn] = useState('')
  const options = state.options.filter((x) => x.key !== current.key)
  const blocked = !!(state.pending || state.reviews || state.checks)
  // A booking edit can change the preview token without changing the route
  // version or the number of active bookings. Never silently adopt a new token.
  const stale =
    !!choice && (state.version !== choice.snapshot.version || state.token !== choice.snapshot.token)
  const recheck = () => {
    confirm(false)
    select(undefined)
    warn('')
    refresh()
  }
  const change = async () => {
    if (!choice || !confirming || busy || blocked || stale || error) return
    const { version, token, simulated } = choice.snapshot
    const result = await send(
      route,
      { version, token, target: choice.to.key, confirm: true },
      {
        method: 'PUT',
        message: simulated ? 'Учебный канал изменён' : 'Рабочий канал изменён',
        onError: (e) => warn(e.message),
      },
    )
    if (result) recheck()
  }
  const issue = blocked ? (
    <Blockers state={state} refresh={recheck} />
  ) : stale || error ? (
    <>
      <Notice tone="error">
        {error || 'Заявки или настройки канала изменились. Перед сменой проверь данные заново.'}
      </Notice>
      <Button kind="secondary" disabled={busy} onClick={recheck}>
        Проверить заново
      </Button>
    </>
  ) : null
  return (
    <>
      {issue && !confirming ? (
        issue
      ) : (
        <>
          <label className="field">
            Новый рабочий канал
            <select
              value={stale ? '' : choice?.to.key || ''}
              disabled={busy || confirming}
              onChange={(e) => {
                const to = options.find((x) => x.key === e.target.value)
                select(to && { from: current, to, snapshot: state })
              }}
            >
              <option value="">Выбери канал</option>
              {options.map((x) => (
                <option key={x.key} value={x.key}>
                  {x.name}
                </option>
              ))}
            </select>
          </label>
          <Button kind="secondary" disabled={busy || !choice || !!issue} onClick={() => confirm(true)}>
            Перейти к подтверждению
          </Button>
        </>
      )}
      {confirming && choice && (
        <Modal title="Сменить рабочий канал?" close={() => !busy && confirm(false)}>
          <div className="stack">
            {issue || (
              <>
                <div className="subcard stack tight">
                  <p>
                    Сейчас · <strong>{choice.from.name}</strong>
                  </p>
                  <p>
                    После смены · <strong>{choice.to.name}</strong>
                  </p>
                </div>
                <strong>Активных заявок к переносу · {choice.snapshot.active}</strong>
                <p>
                  Новые заявки и сводки поступят в выбранный канал. Архив останется в прежнем рабочем
                  канале.
                </p>
                <p>Отдельный канал истории не изменится.</p>
                {choice.snapshot.simulated && (
                  <Notice>Учебный режим. В Telegram ничего не изменится.</Notice>
                )}
              </>
            )}
            <Button kind="secondary" disabled={busy} onClick={() => confirm(false)}>
              Отмена
            </Button>
            <Button disabled={busy || !!issue} aria-busy={busy} onClick={() => void change()}>
              {busy ? 'Проверяем канал…' : 'Сменить канал'}
            </Button>
          </div>
        </Modal>
      )}
    </>
  )
}

export function WorkChannels() {
  const { b } = useApp()
  const q = useLoad<ChannelState>(b.rights.senior ? route : null, b.revision)
  if (!b.rights.senior) return null
  const state = q.data
  if (!state) return <Loading error={q.error} retry={q.retry} />
  const current = state.options.find((x) => x.key === state.current)
  if (!current) return null
  return (
    <section className="panel stack" aria-labelledby="work-channel-title">
      <h2 id="work-channel-title">Рабочий канал</h2>
      {state.options.length > 1 ? (
        <p>
          Сейчас · <strong>{current.name}</strong>
        </p>
      ) : (
        <strong>{current.name}</strong>
      )}
      {state.options.length > 1 && <ChangeChannel state={state} current={current} refresh={q.invalidate} />}
    </section>
  )
}
