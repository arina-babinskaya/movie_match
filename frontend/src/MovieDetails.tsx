import { ChevronDown, ExternalLink, Star } from 'lucide-react'
import { useId, useState } from 'react'
import type { ReactNode } from 'react'
import { Badge, Button, FavoriteButton, Poster } from './components'
import type { GenreTheme, MovieDetails as Movie } from './contracts.generated'
import { contentType, genreName, locale, messages, movieLanguage, number } from './locale'
import { ThemeDecoration } from './themes/SearchTheme'
import './movie-details.css'

const m = messages.movie
const dateFormat = new Intl.DateTimeFormat(locale, { dateStyle: 'long', timeZone: 'UTC' })
const INITIAL_CAST_SIZE = 6

function DetailSection({ title, children }: { title: string; children: ReactNode }) {
  const id = useId()
  return <section className="detail-section" aria-labelledby={id}>
    <h2 id={id}>{title}</h2>
    <div className="detail-section-body">{children}</div>
  </section>
}

type DetailField = [label: string, value: ReactNode]

function MovieFacts({ title, fields }: { title: string; fields: DetailField[] }) {
  const visible = fields.filter(([, value]) => value != null && value !== '')
  if (!visible.length) return null
  return <DetailSection title={title}>
    <dl className="detail-facts">{visible.map(([label, value]) =>
      <div key={label}><dt>{label}</dt><dd>{value}</dd></div>,
    )}</dl>
  </DetailSection>
}

function Cast({ names }: { names: string[] }) {
  const [expanded, setExpanded] = useState(false)
  const listId = useId()
  if (!names.length) return null

  return <DetailSection title={m.cast}>
    <ul id={listId} className="detail-cast">
      {(expanded ? names : names.slice(0, INITIAL_CAST_SIZE)).map((name, index) =>
        <li key={`${index}:${name}`}>
          <span className="cast-monogram" aria-hidden="true">
            {name.trim().split(/\s+/).slice(0, 2).map(part => Array.from(part)[0]).join('').toLocaleUpperCase(locale)}
          </span>
          <span>{name}</span>
        </li>,
      )}
    </ul>
    {names.length > INITIAL_CAST_SIZE &&
      <Button className="cast-toggle" aria-controls={listId} aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        {expanded ? m.showLessCast : m.viewCast}<ChevronDown size={16} aria-hidden="true" />
      </Button>}
  </DetailSection>
}

export function MovieDetails({ movie, theme, genres, backLink, feedback, saved, pending, toggle }: {
  movie: Movie
  theme: GenreTheme
  genres: Record<string, string>
  backLink: ReactNode
  feedback: ReactNode
  saved: boolean
  pending: boolean
  toggle: () => void
}) {
  const data = movie.details
  const type = contentType(movie.content_type)
  const original = movie.original_title !== movie.title ? movie.original_title : null

  return <article className="movie-detail">
    <header className="detail-hero">
      <div className="detail-scene" aria-hidden="true">
        <ThemeDecoration theme={theme} variant="detail" />
        <Poster movie={movie} backdrop />
      </div>
      <div className="detail-frame detail-hero-layout">
        <div>{backLink}</div>
        <div className="detail-lead">
          <div className="detail-poster"><Poster movie={movie} /></div>
          <div className="detail-identity">
            {(type || movie.release_year != null || data?.runtime != null) && <ul className="detail-kicker">
              {type && <li>{type}</li>}
              {movie.release_year != null && <li>{movie.release_year}</li>}
              {data?.runtime != null && <li>{m.minutes(data.runtime)}</li>}
            </ul>}
            <h1>{movie.title}</h1>
            {original && <p className="detail-original">{m.originalTitle} · {original}</p>}
            {data?.tagline && <p className="detail-tagline">{data.tagline}</p>}
            {movie.genres.length > 0 && <div className="badges detail-genres">
              {movie.genres.map(slug => <Badge key={slug}>{genreName(slug, genres)}</Badge>)}
            </div>}
            <div className="detail-actions">
              <FavoriteButton title={movie.title} saved={saved} pending={pending} toggle={toggle} showLabel />
              {movie.rating != null && <span className="detail-rating" aria-label={m.ratingLabel(movie.rating)}>
                <Star size={18} aria-hidden="true" />
                <strong>{m.ratingText(movie.rating)}</strong>
                {data?.vote_count != null && <span>{m.ratingVotes(data.vote_count)}</span>}
              </span>}
            </div>
          </div>
        </div>
      </div>
    </header>
    <div className="detail-frame detail-editorial">
      {feedback}
      {movie.overview && <DetailSection title={m.overview}>
        <p className="detail-overview">{movie.overview}</p>
      </DetailSection>}
      <Cast names={data?.cast ?? []} />
      <MovieFacts title={m.crew} fields={[
        [m.director, data?.directors?.join(', ')], [m.writer, data?.writers?.join(', ')],
      ]} />
      <MovieFacts title={m.details} fields={[
        [m.releaseDate, data?.release_date ? dateFormat.format(new Date(data.release_date)) : movie.release_year],
        [m.runtime, data?.runtime != null ? m.minutes(data.runtime) : null],
        [m.language, movieLanguage(movie.original_language)],
        [m.spokenLanguages, data?.spoken_languages?.join(', ')],
        [m.type, type],
        [m.rating, movie.rating != null ? m.ratingText(movie.rating) : null],
        [m.votes, data?.vote_count != null ? number(data.vote_count) : null],
        [m.imdb, data?.imdb_rating != null ? m.ratingText(data.imdb_rating) : null],
        [m.imdbVotes, data?.imdb_vote_count != null ? number(data.imdb_vote_count) : null],
      ]} />
      <MovieFacts title={m.production} fields={[
        [m.companies, data?.production_companies?.join(', ')],
        [m.countries, data?.production_countries?.join(', ')],
        [m.status, data?.status],
        [m.budget, data?.budget != null ? number(data.budget) : null],
        [m.revenue, data?.revenue != null ? number(data.revenue) : null],
        [m.website, data?.homepage ? <a href={data.homepage} target="_blank" rel="noreferrer">
          {m.visitWebsite}<ExternalLink size={14} aria-hidden="true" />
        </a> : null],
      ]} />
      {!!data?.keywords?.length && <DetailSection title={m.keywords}>
        <ul className="detail-keywords">{data.keywords.map(keyword => <li key={keyword}><Badge>{keyword}</Badge></li>)}</ul>
      </DetailSection>}
    </div>
  </article>
}
