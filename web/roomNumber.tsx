// Контуры цифр с плиток 2.27. Одинаковая геометрия на iOS и на компьютере.
const curves = {
  '6': 'M66 29H42Q41 20 34 20Q23 20 23 43C34 30 68 31 68 65Q68 99 34 99Q0 99 0 51Q0 1 35 1Q64 1 66 29ZM24 67C24 84 44 84 44 67C44 50 24 50 24 67Z',
  '2': 'M0 34C0 12 12 1 34 1C58 1 68 13 68 31C68 49 56 58 39 70L30 77H68V98H0V79C10 65 43 46 43 32C43 18 24 16 24 34Z',
  '8': 'M14 48C-7 38 -2 1 34 1S75 38 54 48C77 57 75 99 34 99S-9 57 14 48ZM25 30C25 44 43 44 43 30C43 16 25 16 25 30ZM24 68C24 84 44 84 44 68C44 52 24 52 24 68Z',
}

export function RoomNumber({ room }: { room: '626' | '628' }) {
  return (
    <svg
      className="room-number-227"
      viewBox="-1 0 216 100"
      fill="currentColor"
      fillRule="evenodd"
      aria-hidden="true"
    >
      <path d={curves['6']} />
      <path d={curves['2']} transform="translate(73)" />
      <path d={curves[room === '626' ? '6' : '8']} transform="translate(146)" />
    </svg>
  )
}
