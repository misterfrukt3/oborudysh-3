import { useApp } from './ui'
import { Board, Desk } from './tasksDesk'
import { Plan } from './tasksPlan'
import { Orders } from './tasksOrders'
import { State, PersonWork } from './tasksState'
import './tasks.css'

export default function Tasks() {
  const { route, b } = useApp()
  const [page, filter, uid] = route.split('/')
  const key = b.me.id + '-' + route
  if (page === 'board') return <Board key={key} />
  if (page === 'desk') return <Desk key={key} />
  if (page === 'state') return <State key={key} />
  if (page === 'search' && uid) return <PersonWork key={key} uid={Number(uid)} />
  if (page === 'orders' || page === 'search')
    return <Orders key={key} search={page === 'search'} filter={filter} />
  return <Plan key={key} page={page} selected={filter} uid={uid} />
}
