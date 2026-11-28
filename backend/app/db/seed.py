from pathlib import Path

from pydantic import TypeAdapter
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import Settings
from app.contracts import Genre, Movie
from app.db.models import GenreRow, MovieGenre, MovieRow

DATA = Path(__file__).parents[1] / "data"


def seed_demo(db: Session) -> None:
    genres = TypeAdapter(list[Genre]).validate_json((DATA / "genres.json").read_bytes())
    movies = TypeAdapter(list[Movie]).validate_json((DATA / "movies.json").read_bytes())
    for genre in genres:
        db.execute(insert(GenreRow).values(**genre.model_dump()).on_conflict_do_nothing())
    for movie in movies:
        db.execute(insert(MovieRow).values(**movie.model_dump(exclude={"genres"})).on_conflict_do_nothing())
        for slug in movie.genres:
            db.execute(insert(MovieGenre).values(movie_id=movie.id, genre_slug=slug).on_conflict_do_nothing())


def main() -> None:
    engine = create_engine(Settings().sqlalchemy_url())
    try:
        with Session(engine) as db, db.begin():
            catalog_exists = db.scalar(
                select(MovieRow.id).where(~MovieRow.external_id.startswith("demo:")).limit(1)
            )
            if catalog_exists is None:
                seed_demo(db)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
