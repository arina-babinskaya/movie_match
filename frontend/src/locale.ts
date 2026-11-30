const en = {
  nav: { search: 'Search', favorites: 'Favorites', history: 'History', main: 'Main navigation', home: 'MovieMatch home' },
  search: {
    hero: 'What are we', heroSecond: 'watching', heroAccent: 'today?',
    hint: 'Describe a story, a mood, or a scene to find your next favorite movie.',
    placeholder: "Describe the kind of movie you're looking for...",
    input: 'Movie title or description', submit: 'Find movies', title: 'Find a movie',
    results: 'Search results', count: (count: number) => `${number(count)} ${count === 1 ? 'result' : 'results'} found`,
    noResults: 'No movies found', noResultsHelp: 'Try a different description or broaden your filters.',
    keyword: 'Keyword search', semantic: 'Semantic search', exact: 'Exact title match',
    exactOnly: 'Exact title matches. Semantic search is unavailable.',
    resultPages: 'Result pages', previousPage: 'Previous', nextPage: 'Next',
    pageStatus: (current: number, total: number) => `Page ${number(current)} of ${number(total)}`,
  },
  filters: {
    title: 'Filters', panel: 'Search filters', genres: 'Genres', yearFrom: 'Release year from',
    yearTo: 'Release year to', rating: 'Minimum rating', language: 'Original language', any: 'Any language',
    apply: 'Apply filters', reset: 'Reset filters', active: (count: number) => `${number(count)} active filters`,
    invalid: 'Enter a valid year or rating within the allowed range.',
  },
  favorites: {
    title: 'Your favorites', empty: 'No favorites yet', help: 'Save a movie to find it here later.',
    add: (title: string) => `Add to favorites: ${title}`, remove: (title: string) => `Remove from favorites: ${title}`,
    actionAdd: 'Add to favorites', actionRemove: 'Remove from favorites',
    added: (title: string) => `Added ${title} to favorites.`, removed: (title: string) => `Removed ${title} from favorites.`,
  },
  history: {
    title: 'Your search history', empty: 'No searches yet', help: 'Your searches will appear here.',
    clear: 'Clear all', repeat: (query: string) => `Search again: ${query}`,
  },
  movie: {
    view: (title: string) => `View details for ${title}`, backSearch: 'Back to search', backResults: 'Back to results', backFavorites: 'Back to favorites',
    title: 'Movie details', overview: 'Overview', cast: 'Cast', crew: 'Crew', details: 'Details',
    originalTitle: 'Original title', releaseDate: 'Release date', runtime: 'Runtime', language: 'Original language',
    countries: 'Production countries', companies: 'Production companies', rating: 'TMDB rating',
    votes: 'TMDB votes', imdb: 'IMDb rating', imdbVotes: 'IMDb votes', spokenLanguages: 'Spoken languages',
    production: 'Production', budget: 'Reported budget', revenue: 'Reported revenue', status: 'Status',
    website: 'Website', visitWebsite: 'Visit website', keywords: 'Keywords', viewCast: 'View all cast', showLessCast: 'Show fewer cast members',
    ratingVotes: (count: number) => `${number(count)} ${count === 1 ? 'vote' : 'votes'}`,
    type: 'Content type', movie: 'Movie', series: 'TV Series', director: 'Directed by', writer: 'Written by',
    noLanguage: 'No spoken language', minutes: (minutes: number) => `${number(minutes)} min`,
    ratingText: (rating: number) => `${number(rating, 1)} / 10`,
    ratingLabel: (rating: number) => `Rated ${number(rating, 1)} out of 10`,
  },
  theme: {
    default: '', horror: 'Horror', animation: 'Animation', family: 'Family', 'sci-fi': 'Science Fiction',
    fantasy: 'Fantasy', romance: 'Romance', comedy: 'Comedy', action: 'Action', noir: 'Noir', sport: 'Sport',
    drama: 'Drama', documentary: 'Documentary', historical: 'Historical', music: 'Music',
    adventure: 'Adventure', western: 'Western', war: 'War',
  },
  status: {
    loading: 'Loading…', retry: 'Try again', pageNotFound: 'Page not found',
  },
  errors: {
    validation_error: 'Check your query and filter values.',
    not_found: 'This movie could not be found.',
    rate_limited: 'Too many searches. Try again in a minute.',
    request_too_large: 'Try a shorter search query.',
    unavailable: 'MovieMatch is temporarily unavailable. Try again.',
    connection: 'Could not connect to MovieMatch.',
    genres: 'Could not load genres.',
    favorites: 'Could not load favorites.',
  },
}

export const messages = en
export const locale = 'en-US'

export function number(value: number, digits = 0) {
  return value.toLocaleString(locale, { maximumFractionDigits: digits })
}

export function contentType(type: 'movie' | 'series' | null | undefined) {
  return type ? messages.movie[type] : null
}

const languageNames = new Intl.DisplayNames([locale], { type: 'language' })
export function movieLanguage(code: string | null) {
  if (!code) return null
  return code === 'xx' ? messages.movie.noLanguage : languageNames.of(code)
}

export function genreName(slug: string, labels: Record<string, string>) {
  return labels[slug] ?? slug.replace(/(^|-)([a-z])/g, (_, separator: string, letter: string) =>
    (separator ? ' ' : '') + letter.toUpperCase())
}
