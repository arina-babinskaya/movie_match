import {
  ArrowRight, CircleAlert, Clapperboard, Clock3, Heart, Search, SlidersHorizontal, Star,
} from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import type { ComponentPropsWithRef, FormEvent, ReactNode } from 'react'
import type { CatalogMovie, Genre, SearchFilters } from './contracts.generated'

type ButtonProps = ComponentPropsWithRef<'button'>
export function Button({ className = '', type = 'button', ...props }: ButtonProps) {
  return <button type={type} className={`button ${className}`} {...props} />
}

export function IconButton({ label, children, className = '', ...props }: ButtonProps & {
  label: string
  children: ReactNode
}) {
  return <Button aria-label={label} title={label} className={`icon-button ${className}`} {...props}>{children}</Button>
}

const sections = [
  { route: '', label: 'Поиск', icon: Search },
  { route: 'favorites', label: 'Избранное', icon: Heart },
  { route: 'history', label: 'История', icon: Clock3 },
]

export function Header({ route }: { route: string }) {
  return <header className="site-header">
    <div className="header-inner">
      <a className="wordmark" href="#" aria-label="MovieMatch, к поиску">
        <span className="brand-mark" aria-hidden="true"><Clapperboard size={19} /></span>
        <span>Movie<span className="wordmark-accent">Match</span></span>
      </a>
      <nav aria-label="Разделы MovieMatch">
        {sections.map(({ route: section, label, icon: Icon }) =>
          <a key={section} href={`#${section}`} className="nav-link"
            aria-current={route === section ? 'page' : undefined}>
            <Icon size={17} aria-hidden="true" />{label}
          </a>,
        )}
      </nav>
    </div>
  </header>
}

export function SearchInput({ value, setValue, onSubmit, loading }: {
  value: string
  setValue: (value: string) => void
  onSubmit: () => void
  loading: boolean
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (value.trim() && !loading) onSubmit()
  }

  return <form className="search-form" onSubmit={submit} role="search">
    <Search className="search-icon" size={21} aria-hidden="true" />
    <textarea rows={1} maxLength={1000} required value={value}
      aria-label="Описание фильма" placeholder="Опишите свои желания..."
      onChange={event => setValue(event.target.value)}
      onKeyDown={event => {
        if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
          event.preventDefault()
          event.currentTarget.form?.requestSubmit()
        }
      }} />
    <IconButton type="submit" className="search-submit" label="Найти фильмы" disabled={loading || !value.trim()}>
      <ArrowRight size={22} aria-hidden="true" />
    </IconButton>
  </form>
}

export function Badge({ children }: { children: ReactNode }) {
  return <span className="badge">{children}</span>
}

const languageNames = new Intl.DisplayNames(['ru'], { type: 'language' })

export function movieLanguage(code: string | null) {
  if (!code) return null
  return code === 'xx' ? 'Без языка' : languageNames.of(code)
}

export function Poster({ movie, backdrop = false }: { movie: CatalogMovie; backdrop?: boolean }) {
  const [failed, setFailed] = useState<string[]>([])
  const sources = backdrop
    ? [movie.cached_backdrop_url, movie.cached_poster_url, movie.backdrop_url, movie.poster_url]
    : [movie.cached_poster_url, movie.poster_url]
  const source = sources.find((url): url is string => Boolean(url && !failed.includes(url)))
  return <div className={`poster${backdrop ? ' detail-image' : ''}`}>
    {source
      ? <img src={source} alt="" loading="lazy" referrerPolicy="no-referrer"
          onError={() => setFailed(previous => [...previous, source])} />
      : <Clapperboard size={42} strokeWidth={1} aria-hidden="true" />}
  </div>
}

export function MovieCard({ movie, genreNames, saved, pending, toggle }: {
  movie: CatalogMovie
  genreNames: Record<string, string>
  saved: boolean
  pending: boolean
  toggle: () => void
}) {
  return <article className="movie-card">
    <div className="card-media">
      <a href={`#movie/${movie.id}`} aria-label={`О фильме «${movie.title}»`}><Poster movie={movie} /></a>
      <FavoriteButton title={movie.title} saved={saved} pending={pending} toggle={toggle} />
      {movie.rating !== null && <span className="rating" aria-label={`Рейтинг ${movie.rating} из 10`}>
        <Star size={13} aria-hidden="true" />{movie.rating.toLocaleString('ru-RU')}
      </span>}
    </div>
    <div className="card-body">
      <h3><a href={`#movie/${movie.id}`}>{movie.title}</a></h3>
      <div className="movie-meta">
        {[
          movie.release_year ?? 'Год неизвестен', movieLanguage(movie.original_language),
          movie.content_type === 'series' ? 'Сериал' : null,
        ].filter(Boolean).join(' · ')}
      </div>
      {movie.genres.length > 0 && <div className="badges">
        {movie.genres.map(genre => <Badge key={genre}>{genreNames[genre] ?? genre}</Badge>)}
      </div>}
      <p className="card-overview">{movie.overview ?? 'Описание пока недоступно.'}</p>
    </div>
  </article>
}

export function FavoriteButton({ title, saved, pending, toggle }: {
  title: string
  saved: boolean
  pending: boolean
  toggle: () => void
}) {
  return <IconButton className="favorite-button" label={`Избранное: ${title}`}
    aria-pressed={saved} disabled={pending} onClick={toggle}><Heart size={19} aria-hidden="true" /></IconButton>
}

const languages = [
  ['ru', 'Русский'], ['en', 'Английский'], ['ja', 'Японский'],
]

export function Filter({ genres, value, setValue, onApply, loading, activeCount }: {
  genres: Genre[]
  value: SearchFilters
  setValue: (value: SearchFilters) => void
  onApply: () => void
  loading: boolean
  activeCount: number
}) {
  const [expanded, setExpanded] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const panelId = useId()

  useEffect(() => {
    if (!expanded) return

    function outside(event: PointerEvent) {
      if (event.target instanceof Node && !root.current?.contains(event.target)) {
        setExpanded(false)
      }
    }

    function escape(event: KeyboardEvent) {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      event.preventDefault()
      setExpanded(false)
      trigger.current?.focus()
    }

    document.addEventListener('pointerdown', outside, true)
    document.addEventListener('keydown', escape)
    return () => {
      document.removeEventListener('pointerdown', outside, true)
      document.removeEventListener('keydown', escape)
    }
  }, [expanded])

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (loading) return
    onApply()
    setExpanded(false)
    trigger.current?.focus()
  }

  return <div className="filter" ref={root}>
    <Button ref={trigger} className="filter-toggle" aria-expanded={expanded} aria-controls={panelId}
      onClick={() => setExpanded(value => !value)}>
      <SlidersHorizontal size={17} aria-hidden="true" />Фильтры
      {activeCount > 0 && <span className="filter-count" aria-label={`Активных условий: ${activeCount}`}>{activeCount}</span>}
    </Button>
    <form className="filter-fields" id={panelId} aria-label="Фильтры поиска" hidden={!expanded} onSubmit={apply}>
      <fieldset>
        <legend>Жанры</legend>
        <div className="genre-options">{genres.map(genre => {
          const selected = value.genres ?? []
          const checked = selected.includes(genre.slug)
          return <label key={genre.slug} className="genre-option"><input type="checkbox" checked={checked}
            disabled={!checked && selected.length >= 10}
            onChange={event => setValue({
              ...value, genres: event.target.checked ? [...selected, genre.slug] : selected.filter(item => item !== genre.slug),
            })} />{genre.name}</label>
        })}</div>
      </fieldset>
      <div className="filter-numbers">
        {([
          { key: 'year_from', label: 'Год от', min: 1870, max: value.year_to ?? 2200, step: 1 },
          { key: 'year_to', label: 'Год до', min: value.year_from ?? 1870, max: 2200, step: 1 },
          { key: 'min_rating', label: 'Рейтинг от', min: 0, max: 10, step: 0.1 },
        ] as const).map(({ key, label, min, max, step }) =>
          <label key={key}>{label}<input type="number" min={min} max={max} step={step} value={value[key] ?? ''}
            onChange={event => setValue({ ...value, [key]: event.target.value === '' ? null : event.target.valueAsNumber })} /></label>,
        )}
        <label>Язык фильма<select value={value.original_language ?? ''}
          onChange={event => setValue({ ...value, original_language: event.target.value || null })}>
          <option value="">Любой</option>
          {value.original_language && !languages.some(([code]) => code === value.original_language)
            && <option value={value.original_language}>{value.original_language}</option>}
          {languages.map(([code, name]) => <option key={code} value={code}>{name}</option>)}
        </select></label>
      </div>
      <div className="filter-actions">
        <Button onClick={() => setValue({})}>Сбросить</Button>
        <Button type="submit" className="primary-button" disabled={loading}>Применить</Button>
      </div>
    </form>
  </div>
}

export function Skeleton() {
  return <div className="state" role="status"><div className="skeleton" aria-hidden="true" />Загрузка…</div>
}

export function EmptyState({ title, children }: { title: string; children: ReactNode }) {
  return <div className="state" role="status"><h2>{title}</h2><p>{children}</p></div>
}

export function ErrorState({ message, retry }: { message: string; retry?: () => void }) {
  return <div className="state error-state" role="alert"><CircleAlert size={22} aria-hidden="true" />
    <p>{message}</p>{retry && <Button onClick={retry}>Повторить</Button>}
  </div>
}
