export const settingsSections = {
  service: 'Всё приложение',
  registration: 'Регистрация',
  contacts: 'Контакты',
  review: 'Проверка анкет',
  sync: 'Сверка с таблицей',
  limits: 'Ограничения',
  help: 'Редактор помощи',
  history: 'История изменений',
} as const

export type SettingsSection = keyof typeof settingsSections

export const settingsPath = (route: string) => {
  if (route === 'settings' || route === 'settings/rules') return true
  if (/^settings\/rules\/(equipment|626|628)$/.test(route)) return true
  return (
    route.startsWith('settings/') && Object.prototype.hasOwnProperty.call(settingsSections, route.slice(9))
  )
}
