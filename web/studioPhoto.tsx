import { useState } from 'react'
import { Expand } from 'lucide-react'
import type { Room } from './bookingTypes'
import { Button, Modal, useLoad } from './ui'
import './studioPhoto.css'

export type PhotoInfo = { version: number; available: boolean }
export type StudioPhotos = { photos: Record<Room, PhotoInfo> }
export const photoPath = (room: Room) => '/rental/studios/' + room + '/photo'

export function StudioPhoto({ room, info }: { room: Room; info?: PhotoInfo }) {
  if (!info?.available) return null
  return <Photo key={room + '/' + info.version} room={room} version={info.version} />
}

function Photo({ room, version }: { room: Room; version: number }) {
  const { data, error, invalidate } = useLoad<{ image: string }>(photoPath(room) + '/' + version, 0)
  const [zoom, setZoom] = useState(false)
  const [broken, setBroken] = useState(false)
  const label = 'Фото студии ' + room
  if (error || broken || (data && !data.image?.startsWith('data:image/jpeg;base64,')))
    return (
      <Button
        kind="plain"
        onClick={() => {
          setBroken(false)
          invalidate()
        }}
      >
        Загрузить фото студии ещё раз
      </Button>
    )
  if (!data)
    return (
      <small className="studio-photo-pending" role="status">
        Загружаем фото студии {room}…
      </small>
    )
  return (
    <>
      <button
        type="button"
        className="studio-photo"
        aria-haspopup="dialog"
        aria-label={'Открыть фото студии ' + room}
        onClick={() => setZoom(true)}
      >
        <img src={data.image} alt={label} onError={() => setBroken(true)} />
        <span aria-hidden="true">
          <Expand size={18} />
        </span>
      </button>
      {zoom && (
        <Modal title={label} close={() => setZoom(false)}>
          <img className="studio-photo-full" src={data.image} alt={label} />
        </Modal>
      )}
    </>
  )
}
