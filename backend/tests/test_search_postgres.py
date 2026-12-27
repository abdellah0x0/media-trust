import os
import uuid

import numpy as np
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models import Content, Embedding, Fingerprint, User
from app.services.vision import _postgres_candidates, find_similar

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL non défini")


@pytest.fixture
def db():
    engine = create_engine(URL)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    Base.metadata.drop_all(engine)
    engine.dispose()


def unit(seed):
    vector = np.random.default_rng(seed).normal(size=2048)
    return (vector / np.linalg.norm(vector)).tolist()


def add(db, owner, title, vector, phash, dhash):
    content = Content(id=uuid.uuid4(), owner_id=owner.id, title=title, original_path=f"/x/{title}",
                      sha256=uuid.uuid4().hex * 2)
    db.add(content)
    db.flush()
    db.add(Fingerprint(content_id=content.id, phash=phash, dhash=dhash))
    db.add(Embedding(content_id=content.id, vector=vector))
    db.flush()
    return content


def test_sql_search_combines_vector_pool_and_hamming_candidates(db):
    owner = User(email="search@example.invalid", password_hash="x")
    db.add(owner)
    db.flush()
    query = unit(1)
    near_vector = add(db, owner, "near-vector", query, "ffffffffffffffff", "ffffffffffffffff")
    near_hash = add(db, owner, "near-hash", unit(2), "0000000000000003", "0000000000000000")
    add(db, owner, "unrelated", unit(3), "ffffffff00000000", "ffffffff00000000")
    db.commit()

    # Vector pool of one: the hash-near item can only come from the SQL Hamming filter.
    candidates = _postgres_candidates(db, query, "0000000000000000", "0000000000000000", None, 1)
    assert candidates == {near_vector.id, near_hash.id}

    results = find_similar(db, query, "0000000000000000", "0000000000000000", top_k=5, candidate_pool=5)
    titles = {r["title"]: r for r in results}
    assert results[0]["title"] == "near-vector"
    assert titles["near-hash"]["phash_hamming_distance"] == 2
    assert titles["near-vector"]["cosine_similarity"] == pytest.approx(1.0, abs=1e-3)
    assert str(near_vector.id) in {r["content_id"] for r in results}
    assert str(near_hash.id) in {r["content_id"] for r in results}


def test_owner_scope_is_respected(db):
    alice = User(email="alice@example.invalid", password_hash="x")
    bob = User(email="bob@example.invalid", password_hash="x")
    db.add_all([alice, bob])
    db.flush()
    add(db, alice, "alice-image", unit(4), "0000000000000000", "0000000000000000")
    add(db, bob, "bob-image", unit(4), "0000000000000000", "0000000000000000")
    db.commit()
    results = find_similar(db, unit(4), "0000000000000000", "0000000000000000", owner_id=alice.id, top_k=5)
    assert [r["title"] for r in results] == ["alice-image"]
