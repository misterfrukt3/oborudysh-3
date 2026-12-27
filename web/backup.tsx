import { DatabaseBackup } from 'lucide-react'
import { useState } from 'react'
import { Button, Notice, Modal, useApp, useLoad, date } from './ui'
import { demo, reviewer } from './api'

type RecordInfo = { at: string; size: number; version: number; bookings: number }
type State = {
  available: boolean
  manual?: RecordInfo
  weekly?: RecordInfo
  due: string
  failed: string | null
}

export function Backup() {
  const { b, send, busy } = useApp()
  const [open, show] = useState(false)
  const [error, warn] = useState('')
  const { data: state, error: loadError, retry } = useLoad<State>(open ? '/backups' : null, b.revision)
  if (!demo || reviewer || !b.rights.senior) return null
  async function create() {
    warn('')
    if (
      await send('/backups', {}, { message: 'Копия создана и проверена', onError: (e) => warn(e.message) })
    )
      retry()
  }
  return (
    <>
      <Button kind="secondary" onClick={() => show(true)}>
        <DatabaseBackup />
        Резервные копии
      </Button>
      {open && (
        <Modal
          title="Резервные копии"
          close={() => {
            if (!busy) {
              show(false)
              warn('')
            }
          }}
        >
          <div className="stack">
            <p>Копии остаются на этом компьютере в папке var/backups. Активные сеансы в них не попадают.</p>
            {loadError && (
              <Notice tone="error">
                {loadError}
                <Button onClick={retry}>Повторить</Button>
              </Notice>
            )}
            {state?.available ? (
              <>
                {(
                  [
                    ['Ручная копия', state.manual],
                    ['Недельная копия', state.weekly],
                  ] as const
                ).map(([label, record]) => (
                  <div key={label} className="subcard stack tight">
                    <b>{label}</b>
                    {record ? (
                      <>
                        <span>Проверена · {date(record.at, true)}</span>
                        <small>
                          {(record.size / 1024 / 1024).toFixed(2)} МБ · Броней {record.bookings} · Версия
                          базы {record.version}
                        </small>
                      </>
                    ) : (
                      <small>Пока нет проверенных копий</small>
                    )}
                  </div>
                ))}
                <small>
                  Следующая попытка · {date(state.due, true)}. Хранятся три последние недельные копии и все
                  ручные.
                </small>
                {state.failed && (
                  <Notice tone="error">
                    Не удалось проверить копию {date(state.failed, true)}. Предыдущие копии сохранены.
                  </Notice>
                )}
                {error && <Notice tone="error">{error}</Notice>}
                <Button disabled={busy} onClick={() => void create()}>
                  {busy ? 'Проверяем…' : 'Создать копию'}
                </Button>
              </>
            ) : state ? (
              <Notice>Копирование доступно в именованном локальном экземпляре.</Notice>
            ) : (
              !loadError && <p>Проверяем состояние…</p>
            )}
            <Button
              disabled={busy}
              kind="plain"
              onClick={() => {
                show(false)
                warn('')
              }}
            >
              Закрыть
            </Button>
          </div>
        </Modal>
      )}
    </>
  )
}
