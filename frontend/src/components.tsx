import {
  ArrowRight, CircleAlert, Clapperboard, Clock3, Heart, Search, SlidersHorizontal, Star,
} from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import type { ComponentPropsWithRef, FormEvent, ReactNode } from 'react'
import type { CatalogMovie, Genre, SearchFilters } from './contracts.generated'

import { contentType, genreName, messages, movieLanguage, number } from './locale'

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
  { route: '', label: messages.nav.search, icon: Search },
  { route: 'favorites', label: messages.nav.favorites, icon: Heart },
  { route: 'history', label: messages.nav.history, icon: Clock3 },
]

export function Header({ route }: { route: string }) {
  return <header className="site-header">
    <div className="header-inner">
      <a className="wordmark" href="#" aria-label={messages.nav.home}>
        <span className="brand-mark" aria-hidden="true"><Clapperboard size={19} /></span>
        <span>Movie<span className="wordmark-accent">Match</span></span>
      </a>
      <nav aria-label={messages.nav.main}>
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
      aria-label={messages.search.input} placeholder={messages.search.placeholder}
      onChange={event => setValue(event.target.value)}
      onKeyDown={event => {
        if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
          event.preventDefault()
          event.currentTarget.form?.requestSubmit()
        }
      }} />
    <IconButton type="submit" className="search-submit" label={messages.search.submit} disabled={loading || !value.trim()}>
      <ArrowRight size={22} aria-hidden="true" />
    </IconButton>
  </form>
}

export function Badge({ children }: { children: ReactNode }) {
  return <span className="badge">{children}</span>
}

export function Poster({ movie, backdrop = false }: { movie: CatalogMovie; backdrop?: boolean }) {
  const [failed, setFailed] = useState<string[]>([])
  const sources = backdrop
    ? [movie.cached_backdrop_url, movie.backdrop_url]
    : [movie.cached_poster_url, movie.poster_url]
  const source = sources.find((url): url is string => Boolean(url && !failed.includes(url)))
  return <div className={`poster${backdrop ? ' detail-image' : ''}`}>
    {source
      ? <img src={source} alt="" loading={backdrop ? "eager" : "lazy"} referrerPolicy="no-referrer"
          onError={() => setFailed(previous => [...previous, source])} />
      : !backdrop && <Clapperboard size={42} strokeWidth={1} aria-hidden="true" />}
  </div>
}

export function MovieCard({ movie, genreNames, saved, pending, toggle, exact = false, fromFavorites = false }: {
  movie: CatalogMovie
  genreNames: Record<string, string>
  saved: boolean
  pending: boolean
  toggle: () => void
  exact?: boolean
  fromFavorites?: boolean
}) {
  const href = `#movie/${movie.id}${fromFavorites ? '?from=favorites' : ''}`
  const metadata = [movie.release_year, contentType(movie.content_type)].filter(value => value != null).join(' · ')
  return <article className="movie-card">
    <div className="card-media">
      <a href={href} aria-label={messages.movie.view(movie.title)}><Poster movie={movie} /></a>
      <FavoriteButton title={movie.title} saved={saved} pending={pending} toggle={toggle} />
      {movie.rating !== null && <span className="rating" aria-label={messages.movie.ratingLabel(movie.rating)}>
        <Star size={13} aria-hidden="true" />{number(movie.rating, 1)}
      </span>}
    </div>
    <div className="card-body">
      {exact && <span className="exact-badge">{messages.search.exact}</span>}
      <h3><a href={href}>{movie.title}</a></h3>
      {metadata && <p className="movie-meta">{metadata}</p>}
      {movie.genres.length > 0 && <div className="badges">
        {movie.genres.map(genre => <Badge key={genre}>{genreName(genre, genreNames)}</Badge>)}
      </div>}
      {movie.overview && <p className="card-overview">{movie.overview}</p>}
    </div>
  </article>
}

export function FavoriteButton({ title, saved, pending, toggle, showLabel = false }: {
  title: string
  saved: boolean
  pending: boolean
  toggle: () => void
  showLabel?: boolean
}) {
  const label = saved ? messages.favorites.remove(title) : messages.favorites.add(title)
  const icon = <Heart size={19} aria-hidden="true" />
  if (showLabel) return <Button className="favorite-button favorite-action" aria-label={label}
    aria-pressed={saved} disabled={pending} onClick={toggle}>
    {icon}{saved ? messages.favorites.actionRemove : messages.favorites.actionAdd}
  </Button>
  return <IconButton className="favorite-button" label={label}
    aria-pressed={saved} disabled={pending} onClick={toggle}>{icon}</IconButton>
}

const languages = ['en', 'fr', 'de', 'hi', 'it', 'ja', 'ko', 'pt', 'ru', 'es', 'zh']

export function Filter({ genres, value, setValue, onApply, loading, activeCount }: {
  genres: Genre[]
  value: SearchFilters
  setValue: (value: SearchFilters) => void
  onApply: () => void
  loading: boolean
  activeCount: number
}) {
  const [expanded, setExpanded] = useState(false)
  const [validation, setValidation] = useState('')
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
    const invalid = event.currentTarget.querySelector<HTMLInputElement>('input:invalid')
    if (invalid) {
      setValidation(messages.filters.invalid)
      invalid.focus()
      return
    }
    setValidation('')
    onApply()
    setExpanded(false)
    trigger.current?.focus()
  }

  return <div className="filter" ref={root}>
    <Button ref={trigger} className="filter-toggle" aria-expanded={expanded} aria-controls={panelId}
      onClick={() => setExpanded(value => !value)}>
      <SlidersHorizontal size={17} aria-hidden="true" />{messages.filters.title}
      {activeCount > 0 && <span className="filter-count" aria-label={messages.filters.active(activeCount)}>{activeCount}</span>}
    </Button>
    <form className="filter-fields" id={panelId} aria-label={messages.filters.panel} hidden={!expanded} onSubmit={apply} noValidate onChange={() => setValidation('')}>
      <fieldset>
        <legend>{messages.filters.genres}</legend>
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
          { key: 'year_from', label: messages.filters.yearFrom, min: 1870, max: value.year_to ?? 2200, step: 1 },
          { key: 'year_to', label: messages.filters.yearTo, min: value.year_from ?? 1870, max: 2200, step: 1 },
          { key: 'min_rating', label: messages.filters.rating, min: 0, max: 10, step: 0.1 },
        ] as const).map(({ key, label, min, max, step }) =>
          <label key={key}>{label}<input type="number" min={min} max={max} step={step} value={value[key] ?? ''}
            onChange={event => setValue({ ...value, [key]: event.target.value === '' ? null : event.target.valueAsNumber })} /></label>,
        )}
        <label>{messages.filters.language}<select value={value.original_language ?? ''}
          onChange={event => setValue({ ...value, original_language: event.target.value || null })}>
          <option value="">{messages.filters.any}</option>
          {value.original_language && !languages.includes(value.original_language)
            && <option value={value.original_language}>{movieLanguage(value.original_language)}</option>}
          {languages.map(code => <option key={code} value={code}>{movieLanguage(code)}</option>)}
        </select></label>
      </div>
      {validation && <p className="filter-validation" role="alert">{validation}</p>}
      <div className="filter-actions">
        <Button onClick={() => { setValue({}); setValidation('') }}>{messages.filters.reset}</Button>
        <Button type="submit" className="primary-button" disabled={loading}>{messages.filters.apply}</Button>
      </div>
    </form>
  </div>
}

export function Skeleton() {
  return <div className="state" role="status"><div className="skeleton" aria-hidden="true" />{messages.status.loading}</div>
}

export function EmptyState({ title, children }: { title: string; children: ReactNode }) {
  return <div className="state" role="status"><h2>{title}</h2><p>{children}</p></div>
}

export function ErrorState({ message, retry }: { message: string; retry?: () => void }) {
  return <div className="state error-state" role="alert"><CircleAlert size={22} aria-hidden="true" />
    <p>{message}</p>{retry && <Button onClick={retry}>{messages.status.retry}</Button>}
  </div>
}
