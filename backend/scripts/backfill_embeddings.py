"""Compute missing ResNet50 vectors for records created before phase 3."""
from pathlib import Path

from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models import Content, Embedding
from app.services.vision import create_embedding_service


def main():
    extractor = create_embedding_service(settings.model_device)
    with SessionLocal() as db:
        rows = db.execute(
            select(Content, Embedding).outerjoin(Embedding, Embedding.content_id == Content.id)
        ).all()
        missing = [(content, vector) for content, vector in rows if vector is None]
        print(f"Embeddings manquants: {len(missing)}")
        for content, _ in missing:
            path = Path(content.original_path)
            if not path.is_file():
                print(f"Ignore {content.id}: fichier original absent")
                continue
            vector = extractor.extract(path.read_bytes())
            db.add(Embedding(content_id=content.id, vector=vector))
            db.commit()
            print(f"Embedding cree: {content.id}")


if __name__ == "__main__":
    main()
