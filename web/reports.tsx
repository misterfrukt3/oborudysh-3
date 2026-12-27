import { lazy, Suspense } from 'react'
import { Loading, useApp } from './ui'
import { Inbox } from './reports-message'
import Personal from './reports-personal'
import { Deliveries, Reminders } from './reports-settings'
import './reports.css'

const Analytics = lazy(() => import('./reports-analytics'))
const Scores = lazy(() => import('./reports-scores'))

export default function Reports() {
  const { b, route } = useApp()
  const identity = [b.me.id, b.rights.admin, b.rights.senior].join('.')
  if (route === 'inbox') return <Inbox key={identity} />
  if (route === 'digest' && b.rights.admin) return <Personal key={identity} />
  if (!b.rights.senior) return null
  if (route === 'reminders') return <Reminders />
  if (route === 'deliveries') return <Deliveries />
  return <Suspense fallback={<Loading />}>{route === 'scores' ? <Scores /> : <Analytics />}</Suspense>
}
