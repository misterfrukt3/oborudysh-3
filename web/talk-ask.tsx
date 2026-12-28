import { useState } from 'react'
import { Bot, MessageCircle, Shield, ArrowRight } from 'lucide-react'
import { Button, date, Loading, Notice, PageTitle, Submit, useApp, useLoad } from './ui'
import { bookLabel, local, Picker, SampleTile, TextBox, usePen } from './talk-shared'
import type { BotView, Topic } from './talk-shared'
type Options = {
  topics: Topic[]
  targets: { id: number; name: string }[]
  bookings: { id: number; displayNo: number; title: string; kind: string }[]
}
export function BotInbox({ close }: { close: () => void }) {
  const { b, go } = useApp()
  const inbox = useLoad<BotView>('/talk/bot', b.revision)
  if (!inbox.data) return <Loading error={inbox.error} retry={inbox.retry} />
  return (
    <div className="stack tight">
      <Notice>Это локальная имитация личного чата. Доставка в Telegram отключена.</Notice>
      <Button
        onClick={() => {
          close()
          go('ask')
        }}
      >
        <MessageCircle size={18} />
        Задать вопрос
      </Button>
      {inbox.data.items.length === 0 && <p>Новых сообщений пока нет.</p>}
      {inbox.data.items.map((item, i) => (
        <div className="stack tight subcard" key={i}>
          <small>{date(item.at)}</small>
          <p className="tk-copy">{item.title}</p>
          {!!item.photos?.length && (
            <div className="tk-pics">
              {item.photos.map((v, k) => (
                <SampleTile sample={v} key={k} />
              ))}
            </div>
          )}
          {item.route && (
            <Button
              kind="secondary"
              onClick={() => {
                close()
                go(item.route!)
              }}
            >
              {item.canReply ? 'Ответить' : 'Открыть диалог'}
              <ArrowRight size={17} />
            </Button>
          )}
        </div>
      ))}
    </div>
  )
}

export default function Ask({ linked = 0 }: { linked?: number }) {
  const { b, go, send, busy } = useApp()
  const options = useLoad<Options>('/talk/ask', b.revision)
  const [draft, set, clear] = usePen('ask.' + linked, {
    topic: '',
    text: '',
    anonymous: false,
    subject: 0,
    related: linked,
    photos: [] as number[],
    source: 'app',
  })
  const [error, fail] = useState('')
  const [confirm, review] = useState(false)
  const [intro, setIntro] = useState(false)
  const [plain, write] = useState('')
  const [opening, open] = useState(false)
  const patch = (data: Partial<typeof draft>) => {
    set({ ...draft, ...data })
    review(false)
    fail('')
  }
  const bot = draft.source === 'bot'
  const complaint = draft.topic === 'complaint'
  const submit = async () => {
    if (busy) return
    if (!draft.topic) {
      fail('Выбери тему обращения.')
      return
    }
    if (complaint && !draft.subject) {
      fail('Выбери администратора, о котором хочешь сообщить.')
      return
    }
    if (!draft.text.trim() && !draft.photos.length) {
      fail('Напиши вопрос или выбери тестовое фото.')
      return
    }
    if (bot && !confirm) {
      review(true)
      return
    }
    const data = {
      topic: draft.topic,
      text: draft.text,
      anonymous: draft.anonymous,
      confirm: true,
      ...(complaint ? { subject: draft.subject } : {}),
      ...(!draft.anonymous
        ? { photos: draft.photos, ...(draft.related && !bot ? { related: draft.related } : {}) }
        : {}),
    }
    const r = await send(bot ? '/talk/bot' : '/talk/ask', bot ? { action: 'ask', data } : data, {
      onError: (e) => fail(Object.values(e.fields)[0] || e.message),
    })
    if (r?.number) {
      clear()
      local(b.me.id + '.scope', 'mine')
      go('talk/' + r.number, true)
    }
  }
  if (!options.data) return <Loading error={options.error} retry={options.retry} />
  const opt = options.data
  const example = (
    <div className="stack tight subcard">
      <div className="toolbar">
        <Bot size={20} />
        <b>Личный чат с ботом</b>
      </div>
      <small>Тестовая версия. Реальных сообщений в Telegram нет.</small>
      {!intro ? (
        <>
          <TextBox title="Обычное сообщение боту" value={plain} set={write} limit={1600} rows={2} />
          <Button
            kind="secondary"
            disabled={busy || !plain.trim()}
            onClick={async () => {
              const r = await send('/talk/bot', { action: 'open', text: plain })
              if (r) setIntro(true)
            }}
          >
            Показать ответ бота
          </Button>
        </>
      ) : (
        <>
          <p>
            Команда пока не видит твоё сообщение. Чтобы получить ответ, выбери «Задать вопрос» и подтверди
            отправку.
          </p>
          <div className="toolbar">
            <Button kind="secondary" onClick={() => go('entry')}>
              Открыть Оборудыш
            </Button>
            <Button
              onClick={() => {
                patch({ source: 'bot', text: draft.text || plain })
                open(false)
              }}
            >
              Задать вопрос
            </Button>
          </div>
        </>
      )}
    </div>
  )
  return (
    <div className="tk tk-ask narrow stack">
      <PageTitle title="Задать вопрос" back />
      <div className="panel stack">
        <div className="chips" aria-label="Способ отправки">
          <button
            type="button"
            disabled={busy}
            aria-pressed={!bot && !opening}
            onClick={() => {
              open(false)
              patch({ source: 'app' })
            }}
          >
            В приложении
          </button>
          <button
            type="button"
            disabled={busy}
            aria-pressed={bot || opening}
            onClick={() => {
              if (!bot) {
                open(true)
                setIntro(false)
              }
            }}
          >
            Через бота
          </button>
        </div>
        {opening ? (
          example
        ) : (
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault()
              void submit()
            }}
          >
            {bot && (
              <Notice>
                Вопрос появится в общей очереди под тем же номером, что и в личном чате с ботом. На стенде
                доставка имитируется.
              </Notice>
            )}
            <fieldset className="stack tk-fields" disabled={busy}>
              <label className="field">
                Тема
                <select value={draft.topic} onChange={(e) => patch({ topic: e.target.value, subject: 0 })}>
                  <option value="">Выбери тему</option>
                  {opt.topics.map((x) => (
                    <option value={x.key} key={x.key}>
                      {x.title}
                    </option>
                  ))}
                </select>
              </label>
              {complaint && (
                <>
                  <label className="field">
                    На кого жалоба
                    <select
                      value={draft.subject}
                      onChange={(e) => patch({ subject: Number(e.target.value) })}
                    >
                      <option value={0}>Выбери администратора</option>
                      {opt.targets.map((x) => (
                        <option key={x.id} value={x.id}>
                          {x.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <Notice>
                    Только старшие администраторы смогут прочитать жалобу. Сотрудник, на которого она
                    подана, её не увидит.
                  </Notice>
                </>
              )}
              <TextBox
                title="Что случилось?"
                value={draft.text}
                set={(text) => patch({ text })}
                limit={1600}
                rows={5}
                placeholder="Расскажи, чем помочь"
              />
              <label className="check tk-anon">
                Отправить анонимно
                <input
                  type="checkbox"
                  checked={draft.anonymous}
                  onChange={(e) => patch({ anonymous: e.target.checked, related: 0, photos: [] })}
                />
              </label>
              <small>Ответ появится в «Моих обращениях».</small>
              {draft.anonymous ? (
                <div className="tk-privacy stack tight">
                  <div className="toolbar">
                    <Shield size={18} />
                    <b>Без имени и профиля</b>
                  </div>
                  <p>
                    Команда не увидит твоё имя, профиль и аккаунт Telegram. Чтобы доставить ответ, сервис
                    сохранит связь с отправителем. Текст может выдать тебя.
                  </p>
                  <p>В этом диалоге нельзя отправлять фото и связывать вопрос с бронью.</p>
                </div>
              ) : (
                !bot &&
                !!opt.bookings.length && (
                  <label className="field">
                    Бронь, если вопрос о ней
                    <select
                      value={draft.related}
                      onChange={(e) => patch({ related: Number(e.target.value) })}
                    >
                      <option value={0}>Без привязки</option>
                      {opt.bookings.map((v) => (
                        <option value={v.id} key={v.id}>
                          {bookLabel(v.kind)} №{v.displayNo} · {v.title}
                        </option>
                      ))}
                    </select>
                  </label>
                )
              )}
              {!draft.anonymous && <Picker value={draft.photos} set={(photos) => patch({ photos })} />}
            </fieldset>
            {error && <Notice tone="error">{error}</Notice>}
            {bot && confirm && (
              <div className="subcard stack tight">
                <b>Проверь перед отправкой</b>
                <p>
                  {opt.topics.find((x) => x.key === draft.topic)?.title} ·{' '}
                  {draft.anonymous ? 'Анонимно' : 'С именем'}
                </p>
                <p className="tk-copy">{draft.text}</p>
                <small>Фотографий · {draft.photos.length}</small>
              </div>
            )}
            <Submit>
              {bot ? (confirm ? 'Подтвердить отправку' : 'Проверить вопрос') : 'Отправить обращение'}
            </Submit>
          </form>
        )}
      </div>
      <Button kind="plain" onClick={() => go('talk/mine')}>
        Мои обращения
      </Button>
    </div>
  )
}
