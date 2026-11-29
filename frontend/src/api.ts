import type { ErrorResponse, Operations, SearchRequest } from './contracts.generated'

import { messages } from './locale'

const prefix = '/api/v1'

async function call<K extends keyof Operations>(
  path: string, method: string, body?: Operations[K]['body'], signal?: AbortSignal,
): Promise<Operations[K]['response']> {
  const response = await fetch(prefix + path, {
    method, signal, credentials: 'same-origin',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) {
    const error: ErrorResponse | null = await response.json().catch(() => null)
    const code = error?.error?.code
    const labels: Record<string, string> = messages.errors
    throw new Error(code && Object.hasOwn(labels, code) ? labels[code] : messages.errors.unavailable)
  }
  if (response.status === 204) return undefined as Operations[K]['response']
  return response.json()
}

let session: Promise<void> | undefined
function ensureSession() {
  session ??= call<'ensureSession'>('/session', 'POST').catch((error: unknown) => {
    session = undefined
    throw error
  })
  return session
}

export const api = {
  async search(body: SearchRequest, signal: AbortSignal) {
    await ensureSession()
    return call<'searchMovies'>('/search', 'POST', body, signal)
  },
  genres: (signal: AbortSignal) => call<'getGenres'>('/genres', 'GET', undefined, signal),
  movie: (id: string, signal: AbortSignal) => call<'getMovie'>(`/movies/${encodeURIComponent(id)}`, 'GET', undefined, signal),
  favorites: (signal?: AbortSignal) => call<'getFavorites'>('/favorites', 'GET', undefined, signal),
  async addFavorite(id: string) {
    await ensureSession()
    await call<'addFavorite'>('/favorites', 'POST', { movie_id: id })
  },
  removeFavorite: (id: string) => call<'removeFavorite'>(`/favorites/${encodeURIComponent(id)}`, 'DELETE'),
  history: (signal: AbortSignal) => call<'getHistory'>('/history', 'GET', undefined, signal),
  clearHistory: () => call<'clearHistory'>('/history', 'DELETE'),
}
