export type Staff = 'none' | 'admin' | 'senior'
export type Stage =
  | 'intro'
  | 'rules'
  | 'username'
  | 'match'
  | 'wrong'
  | 'manual'
  | 'other'
  | 'waiting'
  | 'member'
  | 'maintenance'
  | 'locked'
  | 'paused'
export type PersonData = {
  last: string
  first: string
  middle?: string
  org: string[]
  faculty?: string
  squad?: string
  other?: string
  unit?: string[]
  level?: string
  note?: string
  explanation?: string
}
export type Errors = Record<string, string>
export type Diff = Record<string, [string | string[] | null, string | string[] | null]>
export type Rule = {
  id: string
  title: string
  version: number
  summary: string
  body: string
  author?: string
  required: boolean
  at: string
}
export type Contact = { name: string; username: string }
export type Mode = {
  mode: 'open' | 'pause' | 'admin'
  reason: string
  from: string | null
  until: string | null
}
export type HelpPhoto = { kind: 'photo'; title: string } & (
  { photo: number; image?: never } | { image: string; photo?: never }
)
export type HelpMaterial = HelpPhoto | { kind: 'video' | 'link'; title: string; url: string }
export type Help = { category: string; question: string; answer: string; materials?: HelpMaterial[] }
export type HintTemplate = { key: string; title: string; text: string }
export type PublicConfig = {
  contacts: Contact[]
  fallback: Contact
  organizations: string[]
  faculties: string[]
  squads: string[]
  disabledOrgs: string[]
  levels: string[]
  departments: string[]
  requireNote: boolean
  help: Help[]
  service: Mode
  registration: Mode
  maintenance: Mode | null
}
export type Config = Omit<PublicConfig, 'service' | 'registration' | 'maintenance'> & {
  bookingHints?: Record<string, string>
  reasons: string[]
  restrictionReasons: string[]
  terms: number[]
  modes: { service: Mode; registration: Mode }
  reminderText: string
  reminderMinutes: number
  sync: {
    interval: number
    threshold: number
    summaryMinutes: number
    notify: boolean
    recipients: number[]
    columns: Record<string, string>
  }
}
export type Settings = {
  version: number
  data: Config
  hintTemplates: HintTemplate[]
  documents: Rule[]
  history: Audit[]
  columns: string[]
}
export type Audit = { at: string; event: string; actor: string; detail: Record<string, unknown> }
export type Restriction = {
  id: number
  scope: string
  reason: string
  from: string
  until: string | null
  actor: string
}
export type Me = {
  id: number
  staff: Staff
  head: boolean
  mediaTech: boolean
  username: string
  firstName: string
  photo: string | null
  profile: PersonData | null
  verified: boolean
  version: number
  profileVersion: number
  registeredAt: string | null
  archived: boolean
  source: 'manual' | 'sheet' | null
  label: string
  start: string
  restrictions: Restriction[]
}
export type Person = Me & {
  impact: import('./handoff').Impact
  visitsToday?: number
  activeJobs?: number
  channelCheck?: boolean
  restricted: boolean
  lastSeen: string
  issue: boolean
  history: Audit[]
  grantAt: string
  grantBy: string
  grantReason: string
  terms: number[]
  reasons: string[]
  lastSync: string
  issueText: string
  sync: Matches
  applications: { number: number; kind: string; status: string }[]
}
export type Review = {
  action: 'return' | 'approve' | 'reject'
  fields: string[]
  level: string | null
  reason?: string
  at: string
  actor?: string
}
export type Matches = {
  checkedAt?: string | null
  error?: string
  manualToken?: string
  reviewToken?: string
  items: {
    key: string
    username: string
    data: PersonData
    head?: boolean
    relation: string
    disabled: boolean
    eligible: boolean
    exact: boolean
    token: string
    diff: Diff
  }[]
}
export type Snapshot = {
  version: number
  data: PersonData
  explanation: string
  submittedAt: string
  dueAt: string
  review: Review | null
  diff: Diff
  baseline: PersonData | null
}
export type Application = {
  number: number
  version: number
  kind: 'registration' | 'change'
  status: 'pending' | 'correction' | 'approved' | 'rejected'
  username: string
  data: PersonData
  history: Snapshot[]
  review: Review | null
  submittedAt: string
  dueAt: string
  late: boolean
  baseline: PersonData | null
  stale: boolean
  matches?: Matches
  head?: boolean
  profile?: PersonData
  scenario: string
  submittedUsername?: string
}
export type QueueItem = Pick<
  Application,
  'number' | 'kind' | 'username' | 'submittedAt' | 'dueAt' | 'late' | 'version'
> & { name: string; mine: boolean }
export type SyncReport = {
  count: number
  matched: number
  manual: number
  day: number
  next: string
  last: string
  error: string | null
  issues: { id: number; name: string; reason: string; at: string }[]
  runs: {
    id: number
    scope: number | null
    at: string
    error?: string
    checked: number
    matched: number
    added: string[]
    removed: string[]
    unlinked?: { key: string; name: string; diff: Diff; org: string[] }[]
    changes: { name: string; id: number; diff: Diff; org: string[] }[]
    issues: { name: string; reason: string; id: number }[]
  }[]
}
export type Draft = { version: number; baseVersion: number; previousBase?: number; data: PersonData | null }
export type Receipt = {
  ok: true
  helpPhotoIds?: number[]
  job?: number
  version?: number
  number?: number
  error?: string | null
  changed?: number
  issues?: number
  status?: string
}
export type Boot = {
  phoneRole?: string
  me: Me
  stage: Stage
  application: Application | null
  starts: string[]
  rights: {
    member: boolean
    admin: boolean
    senior: boolean
    special: boolean
    active: boolean
    register: boolean
  }
  rules: Rule[]
  needsConsent: boolean
  matchReason: string | null
  match: { token: string; data: PersonData; head?: boolean } | null
  config: PublicConfig
  now: string
  revision: number
  demo: boolean
  connected?: boolean
  integrations?: { work: boolean; history: boolean; reports: boolean; directory: boolean }
  training?: { generation: string; offset: number }
  inbox: { id: number; message: string; at: string; route: string }[]
}
export type Command = (
  path: string,
  data: object,
  options?: {
    method?: 'POST' | 'PUT'
    then?: string
    message?: string
    onError?: (e: import('./api').ApiError) => void
  },
) => Promise<Receipt | undefined>
export type Shell = {
  b: Boot
  route: string
  go: (r: string, replace?: boolean) => void
  back: () => void
  send: Command
  busy: boolean
  refresh: () => Promise<void>
  theme: string
  setTheme: (s: string) => void
  toast: (s: string) => void
  openHelp: () => void
  openRoles: () => void
  switchRole: (alias: string, route?: string) => Promise<void>
  reauth: (found: boolean) => Promise<void>
  actor: string
}
