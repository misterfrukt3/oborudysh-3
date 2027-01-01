import { useEffect, useState } from 'react'
import { Button, date, Loading, Notice, PageTitle, useApp, useLoad } from './ui'
import { Arrival } from './reports-message'
import { ETA, SubmitReturn } from './work-return'
import type { Card, Send } from './work-common'
import './work.css'
import './reports.css'

const headings: Record<string, string> = {
  arrival: 'Опаздываю',
  delay: 'Задерживаюсь',
  submit: 'Сдать студию',
  dispute: 'Сообщить о расхождении',
  rules: 'Правила студии',
}

// Links give the author a starting screen. Never apply a command when following one.
export default function Visit() {
  const { b, route, send, go, toast } = useApp()
  const [, raw, action, version] = route.split('/')
  const number = Number(raw)
  const target = 'booking/' + raw
  const { data: card, error, retry } = useLoad<Card>('/work/' + raw, b.revision)
  const [failure, setFailure] = useState('')
  const rule = card && b.rules.find((r) => r.id === card.kind)
  const expired =
    !!card &&
    (String(card.version) !== version ||
      (action === 'arrival' &&
        (card.status !== 'approved' ||
          card.originalStudioClosed ||
          Date.parse(card.end) <= Math.max(Date.parse(card.now), Date.parse(b.now)))) ||
      (action === 'delay' && !card.actions.includes('eta')) ||
      (action === 'rules' && (!rule || card.kind === 'equipment')) ||
      (action === 'submit' && (card.kind === 'equipment' || !card.actions.includes('submit'))) ||
      (action === 'dispute' && (card.kind !== 'equipment' || !card.held.length)))
  useEffect(() => {
    if (!card?.owner) return
    if (expired) {
      go(target, true)
      toast('Условия изменились. Проверь актуальную карточку брони.')
    } else if (action === 'dispute') go('chat/' + raw, true)
  }, [expired, go, raw, action, target, toast, card?.owner])
  if (!card || !card.owner)
    return (
      <div className="narrow stack">
        <PageTitle title="Уведомление" back />
        {card || error ? (
          <>
            <Notice>{error || 'Это действие доступно автору брони.'}</Notice>
            <Button kind="secondary" onClick={() => go('mine', true)}>
              Мои брони
            </Button>
          </>
        ) : (
          <Loading retry={retry} />
        )}
      </div>
    )
  if (expired || action === 'dispute') return <Loading />
  const save: Send = async (name, fields = {}, message) => {
    setFailure('')
    return !!(await send(
      '/work/' + raw,
      { ...fields, action: name, version: card.version },
      {
        then: target,
        message,
        onError: (e) => {
          setFailure(e.message)
          retry()
        },
      },
    ))
  }
  const kind = card.kind === 'equipment' ? 'Техника' : 'Студия ' + card.kind
  return (
    <div className="wk narrow stack">
      <PageTitle title={headings[action]} back />
      <div className="panel stack tight">
        <h2>
          {kind} №{card.displayNo}
        </h2>
        <strong>{card.title}</strong>
        <small>
          {date(card.start, true)} — {date(card.end, true)}
        </small>
      </div>
      {failure && <Notice tone="error">{failure}</Notice>}
      {action === 'arrival' && (
        <Arrival n={number} expected={card.version} close={() => go(target, true)} />
      )}
      {action === 'rules' && rule && (
        <section className="panel stack">
          <h2>{rule.title}</h2>
          <p>{rule.summary}</p>
          <p style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{rule.body}</p>
          <small>Редакция {rule.version}</small>
        </section>
      )}
      {action === 'delay' && <ETA expanded card={card} save={save} />}
      {action === 'submit' && <SubmitReturn card={card} save={save} />}
      <Button kind="secondary" onClick={() => go(target, true)}>
        Открыть бронь
      </Button>
    </div>
  )
}
