import os

os.environ["MARKETOS_RATE_LIMIT"] = "false"  # test_operations.py covers the limiter

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
import app.main as app_main


@pytest.fixture
def client():
    test_database_url = os.getenv("MARKETOS_TEST_DATABASE_URL")
    if test_database_url:
        database_url = make_url(test_database_url)
        if database_url.get_backend_name() != "postgresql" or not (
            database_url.database and database_url.database.endswith("_test")
        ):
            raise RuntimeError(
                "MARKETOS_TEST_DATABASE_URL must target a PostgreSQL database ending in '_test'"
            )
        engine = create_engine(test_database_url, pool_pre_ping=True)
    else:
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    app_main.engine = engine

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
