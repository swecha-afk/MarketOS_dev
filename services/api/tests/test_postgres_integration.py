import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.main as app_main
from app.models import Workspace


def test_postgresql_constraint_failure_can_be_rolled_back(client):
    if app_main.engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL-specific transaction test")

    with Session(app_main.engine) as db:
        persisted = Workspace(name="Persisted workspace", slug="rollback-check")
        db.add(persisted)
        db.commit()
        persisted_id = persisted.id

        db.add(Workspace(name="Conflicting workspace", slug="rollback-check"))
        with pytest.raises(IntegrityError):
            db.flush()

        db.rollback()
        matches = db.scalars(select(Workspace).where(Workspace.slug == "rollback-check")).all()
        assert [workspace.id for workspace in matches] == [persisted_id]
