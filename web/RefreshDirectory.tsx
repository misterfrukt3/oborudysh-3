import { useEffect, useRef, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { asError, read } from './api'
import type { Person, Receipt } from './types'
import { Button, date, Notice, useApp } from './ui'

type Result = Pick<Receipt, 'changed' | 'issues' | 'error' | 'job' | 'status'> & {
  finishedAt?: string | null
}
type Progress = { pending?: boolean; message?: string; error?: string; resume?: number }

function summary(kind: string, result: Result) {
  const at = result.finishedAt ? ' · ' + date(result.finishedAt) : ''
  if (kind === 'review') return 'Сверка завершена' + at + '. Решение по анкете остаётся за тобой.'
  if (kind === 'person') {
    if (result.issues) return 'Есть расхождения. Проверь привязку профиля' + at
    return (result.changed ? 'Профиль обновлён' : 'Профиль проверен, изменений нет') + at
  }
  return 'Проверка завершена. Изменений — ' + result.changed + ', расхождений — ' + result.issues + '.'
}

// A queued receipt only identifies the job. Continue reading that exact job on a slow
// connection; neither the global revision nor another senior's check proves success.
export function useDirectoryRefresh(
  kind: 'review' | 'person' | 'all',
  path: string,
  body: object,
  onDone: () => void,
) {
  const { b, busy, send, refresh } = useApp()
  const [progress, update] = useState<Progress>({})
  const generation = useRef(0)
  useEffect(() => {
    update({})
    return () => {
      generation.current++
    }
  }, [path, b.me.id, b.rights.senior, b.training?.generation])
  const run = async () => {
    if (busy || progress.pending) return
    const ticket = ++generation.current
    const valid = () => generation.current === ticket
    let job = progress.resume
    update({ pending: true })
    try {
      let result: Result | undefined
      if (!job) {
        let message = ''
        result = await send(path, body, {
          onError: (e) => {
            message = e.message
          },
        })
        if (!valid()) return
        if (!result) {
          update({ error: message || 'Не удалось начать сверку. Повтори попытку.' })
          return
        }
        job = result.job
      }
      if (job) {
        const deadline = Date.now() + 90000
        while (valid()) {
          result = await read<Result>('/sync/jobs/' + job)
          if (!valid()) return
          if (result.status === 'finished') break
          if (Date.now() >= deadline) {
            update({ error: 'Сверка ещё не завершена. Можно проверить результат позже.', resume: job })
            return
          }
          await new Promise((resolve) => window.setTimeout(resolve, 1200))
        }
        if (!valid()) return
        await refresh()
      }
      if (!valid() || !result) return
      onDone()
      update(result.error ? { error: result.error } : { message: summary(kind, result) })
    } catch (e) {
      if (!valid()) return
      const failure = asError(e)
      const revoked = [401, 403, 404].includes(failure.status)
      update({ error: failure.message, resume: revoked ? undefined : job })
      if (revoked) await refresh()
    }
  }
  return {
    run,
    pending: !!progress.pending,
    disabled: busy || !!progress.pending,
    label: (fallback: string) =>
      progress.pending ? 'Проверяем…' : progress.resume ? 'Проверить результат' : fallback,
    notice: progress.error ? (
      <Notice tone="error">{progress.error}</Notice>
    ) : progress.message ? (
      <Notice tone="success">{progress.message}</Notice>
    ) : null,
    error: progress.error,
  }
}

export function RefreshDirectory({ person, onDone }: { person: Person; onDone: () => void }) {
  const check = useDirectoryRefresh(
    'person',
    '/people/' + person.id + '/actions',
    { version: person.version, action: 'sync' },
    onDone,
  )
  return (
    <>
      <Button
        kind="secondary"
        disabled={check.disabled}
        aria-busy={check.pending}
        onClick={() => void check.run()}
      >
        <RefreshCw />
        {check.label('Перепроверить профиль')}
      </Button>
      {check.notice}
    </>
  )
}
