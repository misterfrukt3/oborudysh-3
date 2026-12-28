// Role data in one Telegram WebView must not collide with a personal draft,
// even if both databases assign the same numeric user or application ID.
let prefix = ''
let generationId = 0
// An old async writer may finish after unmount, even if the user has since
// visited the same role again. Compare the lifetime, not just the numeric ID.
export function currentTab() {
  const started = generationId
  return () => started === generationId
}
export function selectStorage(generation?: string, actor?: string) {
  ++generationId
  prefix = generation && actor ? 'training.' + generation + '.' + actor + '.' : ''
}
export const tabKey = (key: string) => prefix + key
export const tabStorage = {
  getItem: (key: string) => sessionStorage.getItem(tabKey(key)),
  setItem: (key: string, value: string) => sessionStorage.setItem(tabKey(key), value),
  removeItem: (key: string) => sessionStorage.removeItem(tabKey(key)),
  keys: () =>
    Object.keys(sessionStorage)
      .filter((key) => (prefix ? key.startsWith(prefix) : !key.startsWith('training.')))
      .map((key) => key.slice(prefix.length)),
}

const writers = new Set<() => Promise<void>>()
export function beforeRoleSwitch(save: () => Promise<void>) {
  writers.add(save)
  return () => writers.delete(save)
}
export async function saveBeforeSwitch() {
  await Promise.all([...writers].map((save) => save()))
}
