import { ArrowLeft, Search, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from './api'
import {
  Button, EmptyState, ErrorState, Filter, Header, MovieCard, SearchInput, Skeleton,
} from './components'
import type { CatalogMovie, HistoryEntry, SearchFilters, SearchRequest, SearchResponse, ThemeDecision } from './contracts.generated'
import { MovieDetails } from './MovieDetails'
import { genreName, locale, messages } from './locale'
import { paginateResults } from './searchPagination'
import { supportedTheme, ThemeDecoration, ThemeLabel, usePageScrollbar } from './themes/SearchTheme'

type Resource<T> = { data: T; error?: never } | { data?: never; error: string } | null
type SearchState = {
  request: SearchRequest
  resource: Resource<SearchResponse>
  theme: ThemeDecision | null
}

function message(error: unknown) {
  return error instanceof Error && !(error instanceof TypeError) ? error.message : messages.errors.connection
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
  const [resultPage, setResultPage] = useState(0)
  const [pending, setPending] = useState('')
  const [mutationError, setMutationError] = useState('')
  const [feedback, setFeedback] = useState('')
  const searchController = useRef<AbortController | null>(null)
  const appShell = useRef<HTMLDivElement>(null)
  const main = useRef<HTMLElement>(null)
  const resultsHeading = useRef<HTMLHeadingElement>(null)
  const previousRoute = useRef(route)

  const [movieId, origin] = (route.startsWith('movie/') ? route.slice(6) : '').split('?from=')
  const fromFavorites = origin === 'favorites'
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
    if (!feedback) return
    const timer = window.setTimeout(() => setFeedback(''), 3500)
    return () => window.clearTimeout(timer)
  }, [feedback])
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
    setResultPage(0)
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

  function repeat({ request: { query, filters } }: HistoryEntry) {
    setQuery(query)
    setFilters(filters ?? {})
    window.location.hash = ''
    void runSearch({ query, filters })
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
        setFeedback(messages.favorites.removed(movie.title))
      } else {
        await api.addFavorite(movie.id)
        favorites.update([movie, ...current])
        setFeedback(messages.favorites.added(movie.title))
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

  function grid(movies: CatalogMovie[], exactIds = new Set<string>()) {
    return <div className="movie-grid">{movies.map(movie =>
      <MovieCard key={movie.id} movie={movie} genreNames={genreNames} saved={saved.has(movie.id)}
        exact={exactIds.has(movie.id)} fromFavorites={route === 'favorites'}
        pending={!!pending || !favorites.resource?.data} toggle={() => void toggleFavorite(movie)} />,
    )}</div>
  }

  const searchResults = search?.resource?.data
  const { resultCount, totalPages, visibleResults } = paginateResults(searchResults?.results ?? [], resultPage)
  const exactIds = new Set(visibleResults.filter(match => match.match_type === 'exact_title').map(match => match.movie_id))

  function changeResultPage(page: number) {
    setResultPage(page)
    resultsHeading.current?.focus({ preventScroll: true })
    resultsHeading.current?.scrollIntoView({ block: 'start' })
  }

  const applied = search?.request.filters
  const activeFilterCount = (applied?.genres?.length ?? 0) +
    [applied?.year_from, applied?.year_to, applied?.min_rating, applied?.original_language]
      .filter(value => value != null).length
  const theme = supportedTheme(search?.theme?.theme_id)
  const detectedGenre = searchResults?.theme?.detected_genre
  const filter = <Filter genres={genres.resource?.data ?? []} value={filters} setValue={setFilters}
    onApply={submit} loading={loading || !query.trim()} activeCount={activeFilterCount} />
  const historyEntries = history.resource?.data
  const favoriteMovies = favorites.resource?.data
  const movie = detail.resource?.data

  const filmTheme = supportedTheme(movie?.theme?.theme_id)
  const pageTheme = home ? theme : movieId ? filmTheme : undefined
  usePageScrollbar(appShell, pageTheme)
  const backLink = <a className="back-link" href={fromFavorites ? '#favorites' : '#'}>
    <ArrowLeft size={17} aria-hidden="true" />
    {fromFavorites ? messages.movie.backFavorites : search?.resource?.data ? messages.movie.backResults : messages.movie.backSearch}
  </a>
  const detailFeedback = <>
    {favorites.resource?.error && <ErrorState message={messages.errors.favorites} retry={favorites.refresh} />}
    {mutationError && <ErrorState message={mutationError} />}
  </>

  return <div ref={appShell} className="app-shell" data-theme={pageTheme}>
    <Header route={route} />
    <main ref={main} tabIndex={-1} className={home ? 'search-main' : movieId ? 'movie-page' : 'page'}>
      {home && <>
        <ThemeDecoration key={theme} theme={theme} />
        <div className={search ? 'page' : 'home-initial'}>
          <section className={`search-section ${search ? 'search-compact' : ''}`} aria-label={messages.nav.search}>
            {searchResults && <ThemeLabel theme={theme} genre={detectedGenre ? genreName(detectedGenre, genreNames) : undefined} />}
            <h1 className={search ? 'compact-title' : 'hero-title'}>
              {search ? messages.search.title : <>{messages.search.hero}{' '}<br />{messages.search.heroSecond}{' '}<span className="hero-accent">{messages.search.heroAccent}</span></>}
            </h1>
            <SearchInput value={query} setValue={setQuery} onSubmit={submit} loading={loading} />
            {!search && <div className="initial-controls">
              <p className="hero-hint">{messages.search.hint}</p>
              {filter}
            </div>}
          </section>
          {search && <section className="results" aria-label={messages.search.results} aria-busy={loading}>
            <div className="section-bar">
              <h2 ref={resultsHeading} tabIndex={-1}>{searchResults ? messages.search.count(resultCount) : messages.search.results}</h2>
              {filter}
            </div>
            {genres.resource?.error && <ErrorState message={messages.errors.genres} retry={genres.refresh} />}
            {favorites.resource?.error && <ErrorState message={messages.errors.favorites} retry={favorites.refresh} />}
            {mutationError && <ErrorState message={mutationError} />}
            {loading && <Skeleton />}
            {search.resource?.error && <ErrorState message={search.resource.error} retry={() => void runSearch(search.request)} />}
            {searchResults && <div className="results-content">
              {searchResults.algorithm === 'mock' && <p className="demo-note">{messages.search.keyword}</p>}
              {searchResults.algorithm === 'semantic' && <p className="demo-note">{messages.search.semantic}</p>}
              {searchResults.algorithm === 'exact_title' && <p className="demo-note">{messages.search.exactOnly}</p>}
              {resultCount ? grid(visibleResults.map(result => result.movie), exactIds)
                : <EmptyState title={messages.search.noResults}>{messages.search.noResultsHelp}</EmptyState>}
              {totalPages > 1 && <nav className="result-pages" aria-label={messages.search.resultPages}>
                <Button disabled={resultPage === 0} onClick={() => changeResultPage(resultPage - 1)}>{messages.search.previousPage}</Button>
                <span role="status">{messages.search.pageStatus(resultPage + 1, totalPages)}</span>
                <Button disabled={resultPage + 1 >= totalPages} onClick={() => changeResultPage(resultPage + 1)}>{messages.search.nextPage}</Button>
              </nav>}
            </div>}
          </section>}
        </div>
      </>}
      {route === 'favorites' && <section>
        <div className="section-bar"><h1>{messages.favorites.title}</h1></div>
        {mutationError && <ErrorState message={mutationError} />}
        {!favorites.resource && <Skeleton />}
        {favorites.resource?.error && <ErrorState message={favorites.resource.error} retry={favorites.refresh} />}
        {favoriteMovies && (favoriteMovies.length ? grid(favoriteMovies)
          : <EmptyState title={messages.favorites.empty}>{messages.favorites.help}</EmptyState>)}
      </section>}
      {route === 'history' && <section>
        <div className="section-bar"><h1>{messages.history.title}</h1>
          {!!historyEntries?.length && <Button disabled={!!pending} onClick={() => void deleteHistory()}>
            <Trash2 size={17} aria-hidden="true" />{messages.history.clear}
          </Button>}
        </div>
        {mutationError && <ErrorState message={mutationError} />}
        {!history.resource && <Skeleton />}
        {history.resource?.error && <ErrorState message={history.resource.error} retry={history.refresh} />}
        {historyEntries && (historyEntries.length ? <ul className="history-list">
          {historyEntries.map(entry => <li key={entry.id}>
            <Button aria-label={messages.history.repeat(entry.request.query)} onClick={() => repeat(entry)}><Search size={17} aria-hidden="true" />{entry.request.query}</Button>
            <time dateTime={entry.created_at}>{new Date(entry.created_at).toLocaleString(locale, {
              dateStyle: 'short', timeStyle: 'short',
            })}</time>
          </li>)}
        </ul> : <EmptyState title={messages.history.empty}>{messages.history.help}</EmptyState>)}
      </section>}
      {movieId && (movie
        ? <MovieDetails key={movie.id} movie={movie} theme={filmTheme} genres={genreNames}
            backLink={backLink} feedback={detailFeedback} saved={saved.has(movie.id)}
            pending={!!pending || !favoriteMovies} toggle={() => void toggleFavorite(movie)} />
        : <div className="page">
            {backLink}
            {!detail.resource && <Skeleton />}
            {detail.resource?.error && <ErrorState message={detail.resource.error} retry={detail.refresh} />}
          </div>)}
      {!home && route !== 'favorites' && route !== 'history' && !movieId &&
        <EmptyState title={messages.status.pageNotFound}><a href="#">{messages.movie.backSearch}</a></EmptyState>}
    </main>
    <div role="status" className={feedback ? 'feedback' : undefined}>{feedback}</div>
  </div>
}
