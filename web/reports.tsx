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
  if (route === 'inbox') return <Inbox />
  if (route === 'digest' && b.rights.admin) return <Personal key={b.me.id} />
  if (!b.rights.senior) return null
  if (route === 'reminders') return <Reminders />
  if (route === 'deliveries') return <Deliveries />
  return <Suspense fallback={<Loading />}>{route === 'scores' ? <Scores /> : <Analytics />}</Suspense>
}
