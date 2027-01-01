import { useState } from 'react'
import { questionDraft } from './api'
import { Bot, Check, MessageCircle, Shield, ArrowRight } from 'lucide-react'
import { Button, date, Loading, Notice, PageTitle, Submit, useApp, useLoad } from './ui'
import { bookLabel, local, SampleTile, simulatedChat, TextBox, usePen } from './talk-shared'
import { OfflinePhotos, PhotoPreview, usePhotos, type DraftPhoto } from './talk-photos'
import type { BotView, Topic } from './talk-shared'
type Options = {
  photosEnabled: boolean
  privateReplies?: boolean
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
          {item.photosExpired && <small>Срок хранения фотографий истёк.</small>}
          {!!item.photos?.length && (
            <div className="tk-pics">
              {item.photos.map((v, k) =>
                typeof v === 'number' ? (
                  <SampleTile sample={v} key={k} />
                ) : (
                  <PhotoPreview key={v.upload} item={v} n={k + 1} readOnly />
                ),
              )}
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
  const [draft, set, clear] = usePen(questionDraft(linked), {
    topic: '',
    text: '',
    anonymous: false,
    subject: 0,
    related: linked,
    photos: [] as DraftPhoto[],
    source: 'app',
    replyInBot: false,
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
  const uploads = usePhotos(draft.photos, (photos) => patch({ photos }), {})
  const simulator = simulatedChat(b.connected)
  const bot = simulator && draft.source === 'bot'
  const complaint = draft.topic === 'complaint'
  const submit = async () => {
    if (uploads.blocked) return
    if (!draft.topic) {
      fail('Выбери тему обращения.')
      return
    }
    if (complaint && !draft.subject) {
      fail('Выбери администратора, о котором хочешь сообщить.')
      return
    }
    const withPhotos = options.data?.photosEnabled && !draft.anonymous
    if (!draft.text.trim() && !(withPhotos && draft.photos.length)) {
      fail(withPhotos ? 'Напиши вопрос или выбери фото.' : 'Напиши вопрос.')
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
      ...(!bot && !b.connected && draft.replyInBot && options.data?.privateReplies
        ? { replyInBot: true }
        : {}),
      ...(complaint ? { subject: draft.subject } : {}),
      ...(!draft.anonymous
        ? {
            photos: withPhotos ? draft.photos : [],
            ...(draft.related && !bot ? { related: draft.related } : {}),
          }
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
  const related = opt.bookings.find((v) => v.id === draft.related)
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
        {simulator && (
          <div className="chips" aria-label="Способ отправки">
            <button
              type="button"
              disabled={uploads.blocked}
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
              disabled={uploads.blocked}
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
        )}
        {simulator && opening ? (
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
            <fieldset className="stack tk-fields" disabled={uploads.blocked}>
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
                  <label className="field ob-disclose">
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
              {!bot &&
                options.data?.privateReplies &&
                (b.connected ? (
                  <small>
                    Ответ команды придёт и в личный чат с ботом. Там можно продолжить это обращение.
                  </small>
                ) : (
                  <label className="check tk-anon">
                    Получать ответы и в личном чате с тестовым ботом
                    <input
                      type="checkbox"
                      checked={!!draft.replyInBot}
                      onChange={(e) => patch({ replyInBot: e.target.checked })}
                    />
                  </label>
                ))}
              <label className="check tk-anon">
                Отправить анонимно
                <input
                  type="checkbox"
                  checked={draft.anonymous}
                  onChange={(e) => {
                    if (e.target.checked) uploads.forget()
                    patch({ anonymous: e.target.checked, related: 0, photos: [] })
                  }}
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
                  <>
                    <label className="field ob-disclose">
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
                    {related && (
                      <small className="tk-attached" key={related.id} role="status">
                        <Check size={16} aria-hidden="true" />
                        Вместе с вопросом отправится ссылка на бронь №{related.displayNo}
                      </small>
                    )}
                  </>
                )
              )}
              {!draft.anonymous && (opt.photosEnabled ? uploads.panel : <OfflinePhotos />)}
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
                <small>Фотографий · {opt.photosEnabled ? draft.photos.length : 0}</small>
              </div>
            )}
            <Submit disabled={uploads.blocked}>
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
