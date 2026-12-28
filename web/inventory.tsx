import { modelPhoto } from './modelPhoto'
import { useState } from 'react'
import {
  Boxes,
  ChevronRight,
  CirclePlus,
  Copy,
  FileSpreadsheet,
  LayoutGrid,
  ListFilter,
  LockKeyhole,
  Pencil,
  Search,
  Wrench,
} from 'lucide-react'
import { Button, date, Loading, Notice, PageTitle, Tag, useApp, useLoad } from './ui'
import { TextField, useFilter } from './fields'
import type { Category, ListData, ModelData, Model } from './inventoryCommon'
import { art, flag, History, Impact, levels, matches, Pick, states } from './inventoryCommon'
import { AddEquipment, AddUnits, Archive, CategoryForm, EditModel } from './inventoryModels'
import { Blocks, CloseModels, Exchange } from './inventoryTools'
import UnitPage from './inventoryUnit'
import { SectionNav } from './sectionNav'
import './inventory.css'

function Counts({ m }: { m: Model }) {
  return (
    <div className="inv-stats inv-counts">
      <span>
        <strong>{m.accounted}</strong>Учтено
      </span>
      <span>
        <strong>{m.ready}</strong>Исправно
      </span>
      <span>
        <strong>{m.limit}</strong>Лимит
      </span>
      <span>
        <strong>{m.issued}</strong>На руках
      </span>
      <span>
        <strong>{m.available}</strong>Доступно
      </span>
    </div>
  )
}

function Details({ mid, uid }: { mid: number; uid?: number }) {
  const { b, go } = useApp()
  const { data, error, retry } = useLoad<ModelData>('/stock/models/' + mid, b.revision)
  const [mode, setMode] = useState(''),
    [query, setQuery] = useState('')
  const listing = useLoad<ListData>(mode === 'close' ? '/stock' : null, b.revision)
  if (!data) return <Loading error={error} retry={retry} />
  const m = data.model
  if (uid) return <UnitPage model={m} uid={uid} key={uid} />
  const blocks = data.blocks.filter((x) => x.model === m.id || x.category === m.categoryId)
  const filtered = data.units.filter((u) =>
    matches([String(u.number), u.place, u.inventory, u.serial, states[u.state]].join(' '), query),
  )
  const close = () => setMode('')
  return (
    <div className="wide stack inv">
      <PageTitle title={m.name} back>
        <Tag tone={flag(m) === 'В рентале' ? 'good' : 'attention'}>{flag(m)}</Tag>
      </PageTitle>
      <div className="inv-split">
        <div className="inv-stack">
          <section className="panel inv-stack">
            <div className="inv-lead">
              <img src={modelPhoto(m)} alt={m.name} />
              <div>
                <small>{m.category}</small>
                <h2>{m.full}</h2>
                <p>{m.description}</p>
              </div>
            </div>
            <Counts m={m} />
            <div>
              <small>Доступ · {levels[m.level]}</small>
              <b>{m.contents || 'Комплектация не заполнена'}</b>
            </div>
            <details className="inv-fold">
              <summary>Характеристики и поиск</summary>
              {m.mount && <p>Байонет · {m.mount}</p>}
              {m.battery && <p>Аккумулятор · {m.battery}</p>}
              {Object.entries(m.specs).map(([k, v]) => (
                <p key={k}>
                  {k} · {v}
                </p>
              ))}
              {m.tags.length > 0 && <small>Теги · {m.tags.join(', ')}</small>}
            </details>
            {(m.guide || m.guideUrl) && (
              <details className="inv-fold">
                <summary>Как пользоваться</summary>
                {m.guide && <p>{m.guide}</p>}
                {m.guideUrl && (
                  <a href={m.guideUrl} rel="noreferrer" target="_blank" className="textlink">
                    Открыть инструкцию
                  </a>
                )}
              </details>
            )}
            {b.rights.senior && (
              <div className="inv-actions">
                {!m.archived && (
                  <>
                    <Button onClick={() => setMode('units')}>
                      <CirclePlus size={18} />
                      Добавить экземпляры
                    </Button>
                    <Button kind="secondary" onClick={() => setMode('edit')}>
                      <Pencil size={17} />
                      Изменить модель
                    </Button>
                    <Button kind="secondary" onClick={() => setMode('close')}>
                      <LockKeyhole size={17} />
                      Закрыть выдачу
                    </Button>
                  </>
                )}
                <Button kind="secondary" onClick={() => setMode('copy')}>
                  <Copy size={17} />
                  Создать копию
                </Button>
                <Button kind="plain" onClick={() => setMode(m.archived ? 'restore' : 'archive')}>
                  {m.archived ? 'Восстановить' : 'В архив'}
                </Button>
                {!m.accounted && !m.archived && (
                  <Button kind="danger" onClick={() => setMode('remove')}>
                    Удалить ошибочную запись
                  </Button>
                )}
              </div>
            )}
          </section>
          {!!blocks.length && <Blocks items={blocks} />}
          {!!data.bookings.length && (
            <div className="panel">
              <Impact rows={data.bookings} />
            </div>
          )}
          {!!data.history.length && (
            <details className="panel inv-fold">
              <summary>История модели · {data.history.length}</summary>
              <History events={data.history} />
            </details>
          )}
        </div>
        <section className="panel inv-stack">
          <h2>Паспорта · {data.units.length}</h2>
          {!!data.units.length && (
            <TextField
              label="Поиск по номерам и месту"
              search
              value={query}
              onChange={setQuery}
              placeholder="Наклейка, серийный или инвентарный"
            />
          )}
          {!filtered.length && (
            <p>
              {data.units.length
                ? 'Таких номеров нет.'
                : 'Паспортов пока нет. Добавь экземпляры для выдачи.'}
            </p>
          )}
          {filtered.map((u) => (
            <button
              type="button"
              className="inv-link"
              key={u.id}
              onClick={() => go('inventory/' + mid + '/' + u.id)}
            >
              <span>
                <b>
                  {m.numbered ? '№' + u.number : 'Единица ' + u.number} · {u.place}
                </b>
                <small>{[u.inventory, u.serial].filter(Boolean).join(' · ')}</small>
                <span className="inv-actions">
                  <Tag tone={u.missing || u.state !== 'ready' ? 'attention' : 'good'}>
                    {u.missing ? 'Не найден' : states[u.state]}
                  </Tag>
                  {u.booking ? (
                    <Tag>
                      Техника №{u.displayNo} до {date(u.due)}
                    </Tag>
                  ) : (
                    u.readyAt && <Tag>Готов с {date(u.readyAt)}</Tag>
                  )}
                </span>
              </span>
              <ChevronRight size={17} />
            </button>
          ))}
        </section>
      </div>
      {mode === 'units' && <AddUnits record={data} close={close} />}
      {(mode === 'edit' || mode === 'copy') && (
        <EditModel categories={data.categories} initial={m} copy={mode === 'copy'} close={close} />
      )}
      {(mode === 'restore' || mode === 'archive' || mode === 'remove') && (
        <Archive action={mode} record={data} close={close} />
      )}
      {mode === 'close' &&
        (listing.data ? (
          <CloseModels data={listing.data} modelId={m.id} close={close} />
        ) : (
          <Loading error={listing.error} retry={listing.retry} />
        ))}
    </div>
  )
}

function Index() {
  const { b, go } = useApp()
  const { data, error, retry } = useLoad<ListData>('/stock', b.revision)
  const [tab, setTab] = useFilter('stock.tab', 'models'),
    [query, setQuery] = useFilter('stock.query', ''),
    [category, setCategory] = useFilter('stock.category', 'all')
  const [mode, setMode] = useState(''),
    [editing, setEditing] = useState<Category>()
  if (!data) return <Loading error={error} retry={retry} />
  const { models, categories, blocks } = data
  const close = () => {
    setMode('')
    setEditing(undefined)
  }
  const inTab = models.filter((m) =>
    tab === 'archive' ? m.archived : !m.archived && (tab !== 'repair' || m.attention),
  )
  const visible = inTab.filter(
    (m) =>
      (category === 'all' || String(m.categoryId) === category) &&
      matches(m.search + ' ' + m.identifiers, query),
  )
  const stats = models.filter((m) => !m.archived)
  const active = stats.reduce((n, m) => n + m.available, 0)
  const issued = stats.reduce((n, m) => n + m.issued, 0)
  const repairs = stats.reduce((n, m) => n + m.attention, 0)
  const tabs = [
    { key: 'models', title: 'Модели', Icon: Boxes },
    { key: 'repair', title: 'Проверка и ремонт', Icon: Wrench },
    { key: 'groups', title: 'Категории', Icon: LayoutGrid },
    { key: 'closures', title: 'Закрытия', Icon: LockKeyhole },
    { key: 'archive', title: 'Архив', Icon: ListFilter },
  ]
  return (
    <div className="wide stack inv inv-index">
      <PageTitle title="Реестр техники" back />
      <section className="panel inv-head">
        <div className="inv-stats">
          <span>
            <strong>{stats.length}</strong>Моделей
          </span>
          <span>
            <strong>{active}</strong>Доступно
          </span>
          <span>
            <strong>{issued}</strong>На руках
          </span>
          <span>
            <strong>{repairs}</strong>Проверить
          </span>
        </div>
        {b.rights.senior && (
          <div className="inv-actions">
            <Button aria-label="Добавить оборудование" onClick={() => setMode('add')}>
              <CirclePlus size={18} />
              <span>
                Добавить<span className="inv-action-suffix"> оборудование</span>
              </span>
            </Button>
            <Button kind="secondary" onClick={() => setMode('close')}>
              <LockKeyhole size={17} />
              Закрыть выдачу
            </Button>
            <Button kind="secondary" onClick={() => setMode('excel')}>
              <FileSpreadsheet size={17} />
              Excel
            </Button>
          </div>
        )}
      </section>
      <SectionNav
        className="inv-tabs"
        innerClass="chips"
        label="Разделы реестра"
        active={tab}
        onSelect={setTab}
        options={tabs.map(({ key, title, Icon }) => ({
          key,
          title: (
            <>
              <Icon size={16} />
              {title}
              {key === 'closures' && !!blocks.length ? ' · ' + blocks.length : ''}
            </>
          ),
        }))}
      />
      {tab === 'closures' ? (
        <Blocks items={blocks} />
      ) : tab === 'groups' ? (
        <>
          {b.rights.senior && (
            <Button kind="secondary" onClick={() => setMode('category')}>
              <CirclePlus size={18} />
              Новая категория
            </Button>
          )}
          <div className="inv-grid">
            {categories.map((g) => (
              <article className="panel inv-stack" key={g.id}>
                <div className="inv-lead">
                  <img alt="" src={art(g.icon)} />
                  <div>
                    <h2>{g.name}</h2>
                    <small>
                      Порядок {g.position} · {g.visible ? 'В каталоге' : 'Скрыта'}
                    </small>
                    <small>{levels[g.level]}</small>
                  </div>
                </div>
                <p>{g.fields.join(' · ')}</p>
                <div className="inv-actions">
                  <Button
                    kind="plain"
                    onClick={() => {
                      setCategory(String(g.id))
                      setQuery('')
                      setTab('models')
                    }}
                  >
                    Модели · {stats.filter((m) => m.categoryId === g.id).length}
                  </Button>
                  {b.rights.senior && (
                    <Button
                      kind="secondary"
                      onClick={() => {
                        setEditing(g)
                        setMode('category')
                      }}
                    >
                      Изменить
                    </Button>
                  )}
                </div>
              </article>
            ))}
          </div>
        </>
      ) : (
        <>
          {tab === 'repair' && (
            <Notice>
              Следующее напоминание о проверке и чистке · {date(data.maintenance, true)}. Выдачи продолжатся
              по графику.
            </Notice>
          )}
          <section className="panel inv-search">
            <div className="inv-query">
              <Search size={18} aria-hidden="true" />
              <TextField
                search
                label="Поиск по реестру"
                placeholder="Модель, тег или номер"
                value={query}
                onChange={setQuery}
              />
            </div>
            <Pick
              label={<span className="inv-caption">Категория</span>}
              options={{
                all: 'Все категории',
                ...Object.fromEntries(categories.map((g) => [g.id, g.name])),
              }}
              value={category}
              onChange={setCategory}
            />
            {(!!query || category !== 'all') && (
              <Button
                kind="plain"
                onClick={() => {
                  setQuery('')
                  setCategory('all')
                }}
              >
                Сбросить
              </Button>
            )}
          </section>
          {!visible.length && (
            <div className="panel inv-stack">
              <h2>
                {query || category !== 'all'
                  ? 'Ничего не найдено'
                  : tab === 'archive'
                    ? 'Архив пуст'
                    : 'Нет моделей для проверки'}
              </h2>
              {category !== 'all' && (
                <Button kind="secondary" onClick={() => setCategory('all')}>
                  Искать во всех категориях
                </Button>
              )}
            </div>
          )}
          <div className="inv-grid">
            {visible.map((m) => (
              <button
                type="button"
                key={m.id}
                className="panel inv-card"
                onClick={() => go('inventory/' + m.id)}
              >
                <span className="inv-lead">
                  <img src={modelPhoto(m)} alt="" />
                  <span>
                    <small>{m.category}</small>
                    <strong>{m.name}</strong>
                    <span className="inv-actions">
                      <Tag tone={flag(m) === 'В рентале' ? 'good' : 'attention'}>{flag(m)}</Tag>
                      {!!m.attention && <Tag tone="negative">Проверить · {m.attention}</Tag>}
                    </span>
                  </span>
                  <ChevronRight size={20} />
                </span>
                <Counts m={m} />
              </button>
            ))}
          </div>
        </>
      )}
      {mode === 'add' && <AddEquipment models={models} next={() => setMode('model')} close={close} />}
      {mode === 'model' && <EditModel categories={categories} close={close} />}
      {mode === 'category' && <CategoryForm value={editing} close={close} />}
      {mode === 'close' && <CloseModels data={data} close={close} />}
      {mode === 'excel' && <Exchange close={close} />}
    </div>
  )
}

export default function Inventory() {
  const { route, b } = useApp()
  const viewKey = b.me.id + '-' + String(b.rights.senior)
  const [, model, unit] = route.split('/')
  return model ? (
    <Details key={viewKey + '/' + model + '/' + unit} mid={Number(model)} uid={Number(unit) || undefined} />
  ) : (
    <Index key={viewKey} />
  )
}
