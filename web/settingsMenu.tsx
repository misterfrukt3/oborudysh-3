import { ChevronRight } from 'lucide-react'
import { type Kind, type PolicyResponse, kinds } from './bookingTypes'
import { settingsSections, type SettingsSection } from './settingsRoutes'
import { type Mode, type Settings } from './types'
import { date, Notice, useApp, useLoad } from './ui'

const resources: Kind[] = ['equipment', '626', '628']
const extra: SettingsSection[] = ['contacts', 'review', 'sync', 'limits']

function status(setting: Pick<Mode, 'from' | 'until'> & { mode: string }, time: number) {
  if (setting.mode === 'open' || (setting.until && Date.parse(setting.until) <= time)) return
  const label = setting.mode === 'admin' ? 'Только администрация' : 'Пауза'
  if (setting.from && time < Date.parse(setting.from)) return label + ' с ' + date(setting.from)
  return setting.until ? label + ' до ' + date(setting.until) : label
}

function Row({ title, target, note }: { title: string; target: string; note?: string }) {
  const { go } = useApp()
  return (
    <button type="button" onClick={() => go(target)}>
      <span>
        <b>{title}</b>
        {note && <small>{note}</small>}
      </span>
      <ChevronRight size={16} aria-hidden="true" />
    </button>
  )
}

export default function SettingsMenu({ schema }: { schema: Settings }) {
  const { b, route, go } = useApp()
  const rules = route === 'settings/rules'
  const policy = useLoad<PolicyResponse>(rules ? null : '/rental/policy', b.revision)
  const now = Date.parse(b.now)
  const modes = schema.data.modes
  return (
    <div className="settings-grid">
      <div className="settings-primary">
        <div role="group" aria-label="Раздел настроек" className="settings-switch">
          <button
            type="button"
            aria-pressed={!rules}
            onClick={() => {
              if (rules) go('settings', true)
            }}
          >
            Доступ
          </button>
          <button
            type="button"
            aria-pressed={rules}
            onClick={() => {
              if (!rules) go('settings/rules', true)
            }}
          >
            Правила
          </button>
        </div>
        <div
          className="settings-list panel"
          role="group"
          aria-label={rules ? 'Изменить правила' : 'Управление доступом'}
        >
          {resources.map((k) => {
            const doc = schema.documents.find((item) => item.id === k)
            const note = rules
              ? doc
                ? 'Версия ' + doc.version
                : undefined
              : policy.data
                ? status(policy.data.data[k], now)
                : undefined
            return (
              <Row
                key={k}
                title={kinds[k]}
                target={(rules ? 'settings/rules/' : 'schedule/') + k}
                note={note}
              />
            )
          })}
          {!rules && (
            <>
              <Row
                title={settingsSections.registration}
                target="settings/registration"
                note={status(modes.registration, now)}
              />
              <Row
                title={settingsSections.service}
                target="settings/service"
                note={status(modes.service, now)}
              />
            </>
          )}
        </div>
        {!rules && policy.error && (
          <Notice tone="error">
            Не удалось проверить доступность техники и студий.
            <button type="button" className="textlink" onClick={policy.retry}>
              Повторить
            </button>
          </Notice>
        )}
      </div>
      <div className="settings-secondary">
        <div className="settings-list panel" role="group" aria-label="Справка и работа команды">
          <Row title={settingsSections.help} target="settings/help" />
          <Row title="Время сводок" target="reminders" />
          <Row title="Баллы за работу" target="scores" />
          <Row title={settingsSections.history} target="settings/history" />
        </div>
        <div className="settings-list panel" role="group" aria-label="Настройки участников">
          {extra.map((k) => (
            <Row key={k} title={settingsSections[k]} target={'settings/' + k} />
          ))}
        </div>
      </div>
    </div>
  )
}
