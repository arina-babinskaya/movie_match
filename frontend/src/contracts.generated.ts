// Generated from FastAPI OpenAPI. See README.md.

export type CatalogMovie = { "backdrop_url"?: string | null; "cached_backdrop_url"?: string | null; "cached_poster_url"?: string | null; "content_type"?: "movie" | "series" | null; "external_id": string; "genres": Array<string>; "id": string; "original_language": string | null; "original_title": string | null; "overview": string | null; "poster_url": string | null; "rating": number | null; "release_year": number | null; "title": string };
export type ErrorDetail = { "code": string; "message": string };
export type ErrorResponse = { "error": ErrorDetail };
export type FavoriteRequest = { "movie_id": string };
export type Genre = { "name": string; "slug": string };
export type GenreTheme = "default" | "horror" | "animation" | "family" | "sci-fi" | "fantasy" | "romance" | "comedy" | "action" | "noir" | "sport" | "drama" | "documentary" | "historical" | "music" | "adventure" | "western" | "war";
export type Health = { "status": string };
export type HistoryEntry = { "created_at": string; "id": string; "request": SearchRequest; "result_count": number };
export type MovieDetails = { "backdrop_url"?: string | null; "cached_backdrop_url"?: string | null; "cached_poster_url"?: string | null; "content_type"?: "movie" | "series" | null; "details"?: MovieMetadata | null; "external_id": string; "genres": Array<string>; "id": string; "original_language": string | null; "original_title": string | null; "overview": string | null; "poster_url": string | null; "rating": number | null; "release_year": number | null; "theme"?: ThemeDecision | null; "title": string };
export type MovieMatch = { "match_type"?: "exact_title" | "semantic"; "movie": CatalogMovie; "movie_id": string; "rank": number; "score": number };
export type MovieMetadata = { "budget"?: number | null; "cast"?: Array<string>; "directors"?: Array<string>; "homepage"?: string | null; "imdb_rating"?: number | null; "imdb_vote_count"?: number | null; "keywords"?: Array<string>; "production_companies"?: Array<string>; "production_countries"?: Array<string>; "release_date"?: string | null; "revenue"?: number | null; "runtime"?: number | null; "spoken_languages"?: Array<string>; "status"?: string | null; "tagline"?: string | null; "vote_count"?: number | null; "writers"?: Array<string> };
export type SearchFilters = { "genres"?: Array<string>; "min_rating"?: number | null; "original_language"?: string | null; "year_from"?: number | null; "year_to"?: number | null };
export type SearchRequest = { "filters"?: SearchFilters; "query": string; "top_k"?: number | null };
export type SearchResponse = { "algorithm": string; "query": string; "results": Array<MovieMatch>; "theme"?: ThemeDecision | null };
export type ThemeDecision = { "detected_genre": string | null; "genre_count"?: number | null; "is_fallback": boolean; "strategy": string; "theme_id": GenreTheme; "total_results"?: number | null };

export interface Operations {
  addFavorite: { body: FavoriteRequest; response: void };
  clearHistory: { body: undefined; response: void };
  ensureSession: { body: undefined; response: void };
  getFavorites: { body: undefined; response: Array<CatalogMovie> };
  getGenres: { body: undefined; response: Array<Genre> };
  getHealth: { body: undefined; response: Health };
  getHistory: { body: undefined; response: Array<HistoryEntry> };
  getMovie: { body: undefined; response: MovieDetails };
  removeFavorite: { body: undefined; response: void };
  searchMovies: { body: SearchRequest; response: SearchResponse };
}
