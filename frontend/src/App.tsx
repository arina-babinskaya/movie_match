import { ArrowLeft, Search, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from './api'
import {
  Badge, Button, EmptyState, ErrorState, FavoriteButton, Filter, Header,
  MovieCard, Poster, SearchInput, Skeleton, movieLanguage,
} from './components'
import type { CatalogMovie, HistoryEntry, SearchFilters, SearchRequest, SearchResponse, ThemeDecision } from './contracts.generated'
import { searchTheme, ThemeDecoration, ThemeLabel } from './themes/SearchTheme'

type Resource<T> = { data: T; error?: never } | { data?: never; error: string } | null
type SearchState = {
  request: SearchRequest
  resource: Resource<SearchResponse>
  theme: ThemeDecision | null
}

function message(error: unknown) {
  return error instanceof Error && !(error instanceof TypeError) ? error.message : 'Не удалось связаться с сервисом.'
}

function useResource<T>(key: string, read: (key: string, signal: AbortSignal) => Promise<T>) {
  const [result, setResult] = useState<{ key: string; resource: Resource<T> } | null>(null)
  const [version, setVersion] = useState(0)
  useEffect(() => {
    if (!key) return
    const controller = new AbortController()
    void read(key, controller.signal).then(
      data => { if (!controller.signal.aborted) setResult({ key, resource: { data } }) },
      error => { if (!controller.signal.aborted) setResult({ key, resource: { error: message(error) } }) },
    )
    return () => controller.abort()
  }, [key, read, version])

  const resource = result?.key === key ? result.resource : null
  return {
    resource,
    refresh: () => { setResult(null); setVersion(value => value + 1) },
    update: (data: T) => setResult({ key, resource: { data } }),
  }
}

const readGenres = (_: string, signal: AbortSignal) => api.genres(signal)
const readFavorites = (_: string, signal: AbortSignal) => api.favorites(signal)
const readHistory = (_: string, signal: AbortSignal) => api.history(signal)
const readMovie = (id: string, signal: AbortSignal) => api.movie(id, signal)

export function App() {
  const [route, setRoute] = useState(window.location.hash.slice(1))
  const [query, setQuery] = useState('')
  const [filters, setFilters] = useState<SearchFilters>({})
  const [search, setSearch] = useState<SearchState | null>(null)
  const [pending, setPending] = useState('')
  const [mutationError, setMutationError] = useState('')
  const searchController = useRef<AbortController | null>(null)
  const main = useRef<HTMLElement>(null)
  const previousRoute = useRef(route)

  const movieId = route.startsWith('movie/') ? route.slice(6) : ''
  const home = route === ''
  const genres = useResource('genres', readGenres)
  const favorites = useResource('favorites', readFavorites)
  const history = useResource(route === 'history' ? route : '', readHistory)
  const detail = useResource(movieId, readMovie)
  const genreNames = Object.fromEntries((genres.resource?.data ?? []).map(genre => [genre.slug, genre.name]))
  const saved = new Set(favorites.resource?.data?.map(movie => movie.id))
  const loading = search !== null && search.resource === null

  useEffect(() => {
    const onHashChange = () => setRoute(window.location.hash.slice(1))
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])
  useEffect(() => {
    if (previousRoute.current !== route) {
      previousRoute.current = route
      main.current?.focus()
      window.scrollTo(0, 0)
    }
  }, [route])

  async function runSearch(request: SearchRequest) {
    searchController.current?.abort()
    const controller = new AbortController()
    searchController.current = controller
    setSearch(previous => ({ request, resource: null, theme: previous?.theme ?? null }))
    try {
      const data = await api.search(request, controller.signal)
      if (!controller.signal.aborted) setSearch({ request, resource: { data }, theme: data.theme ?? null })
    } catch (error) {
      if (!controller.signal.aborted) setSearch({ request, resource: { error: message(error) }, theme: null })
    }
  }

  function submit() {
    if (query.trim()) void runSearch({ query: query.trim(), filters })
  }

  function repeat(entry: HistoryEntry) {
    setQuery(entry.request.query)
    setFilters(entry.request.filters ?? {})
    window.location.hash = ''
    void runSearch(entry.request)
  }

  async function toggleFavorite(movie: CatalogMovie) {
    const current = favorites.resource?.data
    if (!current || pending) return
    setPending(movie.id)
    setMutationError('')
    try {
      if (saved.has(movie.id)) {
        await api.removeFavorite(movie.id)
        favorites.update(current.filter(item => item.id !== movie.id))
      } else {
        await api.addFavorite(movie.id)
        favorites.update([movie, ...current])
      }
    } catch (error) {
      setMutationError(message(error))
    } finally {
      setPending('')
    }
  }

  async function deleteHistory() {
    if (pending) return
    setPending('history')
    setMutationError('')
    try {
      await api.clearHistory()
      history.refresh()
    } catch (error) {
      setMutationError(message(error))
    } finally {
      setPending('')
    }
  }

  function grid(movies: CatalogMovie[]) {
    return <div className="movie-grid">{movies.map(movie =>
      <MovieCard key={movie.id} movie={movie} genreNames={genreNames} saved={saved.has(movie.id)}
        pending={!!pending || !favorites.resource?.data} toggle={() => void toggleFavorite(movie)} />,
    )}</div>
  }

  const searchResults = search?.resource?.data
  const applied = search?.request.filters
  const activeFilterCount = (applied?.genres?.length ?? 0) +
    [applied?.year_from, applied?.year_to, applied?.min_rating, applied?.original_language]
      .filter(value => value != null).length
  const theme = searchTheme(search?.theme?.theme_id)
  const detectedGenre = searchResults?.theme?.detected_genre
  const filter = <Filter genres={genres.resource?.data ?? []} value={filters} setValue={setFilters}
    onApply={submit} loading={loading || !query.trim()} activeCount={activeFilterCount} />
  const historyEntries = history.resource?.data
  const favoriteMovies = favorites.resource?.data
  const movie = detail.resource?.data

  return <div className="app-shell">
    <Header route={route} />
    <main ref={main} tabIndex={-1} className={home ? 'search-main' : 'page'}
      data-search-theme={home ? theme : undefined}>
      {home && <>
        <ThemeDecoration key={theme} />
        <div className={search ? 'page' : 'home-initial'}>
          <section className={`search-section ${search ? 'search-compact' : ''}`} aria-label="Поиск фильмов">
            {searchResults && <ThemeLabel theme={theme} genre={detectedGenre ? genreNames[detectedGenre] : undefined} />}
            <h1 className={search ? 'compact-title' : 'hero-title'}>
              {search ? 'Поиск фильмов' : <>Что посмотрим<br /><span className="hero-accent">сегодня?</span></>}
            </h1>
            <SearchInput value={query} setValue={setQuery} onSubmit={submit} loading={loading} />
            {!search && <div className="initial-controls">
              <p className="hero-hint">Настроение, сюжет, атмосфера — расскажите, чего хочется.</p>
              {filter}
            </div>}
          </section>
          {search && <section className="results" aria-label="Результаты поиска" aria-busy={loading}>
            <div className="section-bar">
              <h2>Результаты поиска {searchResults && <span className="result-count">{searchResults.results.length}</span>}</h2>
              {filter}
            </div>
            {genres.resource?.error && <ErrorState message="Не удалось загрузить жанры." retry={genres.refresh} />}
            {favorites.resource?.error && <ErrorState message="Не удалось загрузить избранное." retry={favorites.refresh} />}
            {mutationError && <ErrorState message={mutationError} />}
            {loading && <Skeleton />}
            {search.resource?.error && <ErrorState message={search.resource.error} retry={() => void runSearch(search.request)} />}
            {searchResults && <div className="results-content">
              {searchResults.algorithm === 'mock' && <p className="demo-note">Поиск по совпадению слов</p>}
              {searchResults.algorithm === 'semantic' && <p className="demo-note">Семантический поиск</p>}
              {searchResults.results.length ? grid(searchResults.results.map(result => result.movie))
                : <EmptyState title="Фильмы не найдены">Попробуйте изменить описание или ослабить фильтры.</EmptyState>}
            </div>}
          </section>}
        </div>
      </>}
      {route === 'favorites' && <section>
        <div className="section-bar"><h1>Избранное</h1></div>
        {mutationError && <ErrorState message={mutationError} />}
        {!favorites.resource && <Skeleton />}
        {favorites.resource?.error && <ErrorState message={favorites.resource.error} retry={favorites.refresh} />}
        {favoriteMovies && (favoriteMovies.length ? grid(favoriteMovies)
          : <EmptyState title="Избранное пока пусто">Сохраните понравившийся фильм, чтобы вернуться к нему позже.</EmptyState>)}
      </section>}
      {route === 'history' && <section>
        <div className="section-bar"><h1>История поиска</h1>
          {!!historyEntries?.length && <Button disabled={!!pending} onClick={() => void deleteHistory()}>
            <Trash2 size={17} aria-hidden="true" />Очистить
          </Button>}
        </div>
        {mutationError && <ErrorState message={mutationError} />}
        {!history.resource && <Skeleton />}
        {history.resource?.error && <ErrorState message={history.resource.error} retry={history.refresh} />}
        {historyEntries && (historyEntries.length ? <ul className="history-list">
          {historyEntries.map(entry => <li key={entry.id}>
            <Button onClick={() => repeat(entry)}><Search size={17} aria-hidden="true" />{entry.request.query}</Button>
            <time dateTime={entry.created_at}>{new Date(entry.created_at).toLocaleString('ru-RU', {
              dateStyle: 'short', timeStyle: 'short',
            })}</time>
          </li>)}
        </ul> : <EmptyState title="История пока пуста">Здесь появятся ваши поисковые запросы.</EmptyState>)}
      </section>}
      {movieId && <section aria-label="О фильме">
        <a className="back-link" href="#"><ArrowLeft size={17} aria-hidden="true" />К поиску</a>
        {!detail.resource && <Skeleton />}
        {detail.resource?.error && <ErrorState message={detail.resource.error} retry={detail.refresh} />}
        {favorites.resource?.error && <ErrorState message="Не удалось загрузить избранное." retry={favorites.refresh} />}
        {mutationError && <ErrorState message={mutationError} />}
        {movie && <article className="movie-detail">
          <Poster movie={movie} backdrop />
          <div>
            <div className="section-bar"><h1>{movie.title}</h1>
              <FavoriteButton title={movie.title} saved={saved.has(movie.id)}
                pending={!!pending || !favoriteMovies} toggle={() => void toggleFavorite(movie)} /></div>
            <p className="movie-meta">
              {[
                movie.original_title, movie.release_year, movieLanguage(movie.original_language),
                movie.content_type === 'series' ? 'Сериал' : movie.content_type === 'movie' ? 'Фильм' : null,
                movie.rating !== null ? `${movie.rating.toLocaleString('ru-RU')} / 10` : null,
              ]
                .filter(value => value !== null).join(' · ')}
            </p>
            <div className="badges">{movie.genres.map(genre => <Badge key={genre}>{genreNames[genre] ?? genre}</Badge>)}</div>
            <p className="movie-overview">{movie.overview ?? 'Описание пока недоступно.'}</p>
          </div>
        </article>}
      </section>}
      {!home && route !== 'favorites' && route !== 'history' && !movieId &&
        <EmptyState title="Страница не найдена"><a href="#">Вернуться к поиску</a></EmptyState>}
    </main>
  </div>
}
