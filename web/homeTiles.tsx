import { ArrowUpRight, ChevronRight, Layers3, Users } from 'lucide-react'
import { TileMascot } from './mascot227'
import { tabKey } from './tabStorage'
import { RoomNumber } from './roomNumber'
import { useApp } from './ui'

function presence(n?: number) {
  if (n === undefined) return 'Расписание'
  if (n === 0) return 'Нет свободных'
  const unit = n % 10
  return n + ' ' + (n % 100 !== 11 && unit === 1 ? 'свободен' : 'свободны')
}

export function StartBooking({ board, empty }: { board?: number; empty?: boolean }) {
  const { b, go } = useApp()
  const person = tabKey(String(b.me.id))
  return (
    <div className="launch-grid">
      <button className="launch-gear" type="button" onClick={() => go('catalog')}>
        <b>Техника</b>
        <span>
          Камеры, объективы,
          <br />
          свет, звук и&nbsp;т.&nbsp;д.
        </span>
        <TileMascot key={person} user={person} empty={empty} />
        <ArrowUpRight />
      </button>
      {(['626', '628'] as const).map((room) => (
        <button
          type="button"
          key={room}
          className={'launch-room launch-' + room}
          aria-label={'Студия ' + room}
          onClick={() => go('studio/' + room)}
        >
          <b>Студия</b>
          <ArrowUpRight />
          <RoomNumber room={room} />
        </button>
      ))}
      <button className="launch-board" type="button" onClick={() => go('board')}>
        <Users size={20} />
        <span>Сейчас в рубке</span>
        <span className={board ? 'board-count free' : 'board-count'}>{presence(board)}</span>
        <ChevronRight size={19} />
      </button>
      <button className="launch-kits" type="button" onClick={() => go('kits')}>
        <Layers3 size={21} />
        <span>Готовые наборы</span>
      </button>
    </div>
  )
}
