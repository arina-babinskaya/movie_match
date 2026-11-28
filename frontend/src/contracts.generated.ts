// Generated from FastAPI OpenAPI. See README.md.

export type ErrorDetail = { "code": string; "message": string };
export type ErrorResponse = { "error": ErrorDetail };
export type FavoriteRequest = { "movie_id": string };
export type Genre = { "name": string; "slug": string };
export type Health = { "status": string };
export type HistoryEntry = { "created_at": string; "id": string; "request": SearchRequest; "result_count": number };
export type Movie = { "external_id": string; "genres": Array<string>; "id": string; "original_language": string | null; "original_title": string | null; "overview": string | null; "poster_url": string | null; "rating": number | null; "release_year": number | null; "title": string };
export type MovieMatch = { "movie": Movie; "movie_id": string; "rank": number; "score": number };
export type SearchFilters = { "genres"?: Array<string>; "min_rating"?: number | null; "original_language"?: string | null; "year_from"?: number | null; "year_to"?: number | null };
export type SearchRequest = { "filters"?: SearchFilters; "query": string; "top_k"?: number };
export type SearchResponse = { "algorithm": string; "query": string; "results": Array<MovieMatch> };

export interface Operations {
  addFavorite: { body: FavoriteRequest; response: void };
  clearHistory: { body: undefined; response: void };
  ensureSession: { body: undefined; response: void };
  getFavorites: { body: undefined; response: Array<Movie> };
  getGenres: { body: undefined; response: Array<Genre> };
  getHealth: { body: undefined; response: Health };
  getHistory: { body: undefined; response: Array<HistoryEntry> };
  getMovie: { body: undefined; response: Movie };
  removeFavorite: { body: undefined; response: void };
  searchMovies: { body: SearchRequest; response: SearchResponse };
}
