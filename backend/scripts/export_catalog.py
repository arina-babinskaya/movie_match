"""Export the exact catalog shape consumed by search factories."""
import json
import sys

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.repositories import CatalogRepository
from app.services import catalog_snapshot


def main() -> None:
    settings = Settings()
    engine = create_engine(settings.sqlalchemy_url())
    try:
        with Session(engine) as db:
            snapshot = catalog_snapshot(CatalogRepository(db), settings.catalog_mode)
        output = sys.stdout
        output.write(f'{{"revision":{json.dumps(snapshot.revision)},"movies":[')
        for position, movie in enumerate(snapshot.movies):
            if position:
                output.write(",")
            output.write(movie.model_dump_json())
        output.write("]}\n")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
