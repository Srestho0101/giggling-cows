import asyncio
import os
import uuid
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Use in-memory SQLite for testing
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["DEBUG"] = "True"

from app.core.database import Base, get_db, tenant_farm_id
from app.main import app
from app.models.tenant import Farm, FarmMembership
from app.services.weight_group_service import ensure_default_weight_groups

test_engine = create_async_engine(
    "sqlite+aiosqlite:///:memory:",
    connect_args={"check_same_thread": False},
)


@event.listens_for(test_engine.sync_engine, "connect")
def enable_sqlite_foreign_keys(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


TestSessionLocal = async_sessionmaker(
    test_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


@pytest_asyncio.fixture(scope="session")
def event_loop():
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture(autouse=True)
async def prepare_database():
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with TestSessionLocal() as session:
        default_farm_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
        session.add(
            Farm(
                farm_id=default_farm_id,
                name="Giggling Cows",
                timezone="UTC",
                currency="BDT",
            )
        )
        await session.flush()
        session.add_all(
            [
                FarmMembership(
                    farm_id=default_farm_id,
                    user_subject=str(default_farm_id),
                    role="owner",
                    invitation_state="active",
                ),
                FarmMembership(
                    farm_id=default_farm_id,
                    user_subject="00000000-0000-0000-0000-000000000002",
                    role="data_entry",
                    invitation_state="active",
                ),
                FarmMembership(
                    farm_id=default_farm_id,
                    user_subject="00000000-0000-0000-0000-000000000003",
                    role="manager",
                    invitation_state="active",
                ),
            ]
        )
        tenant_token = tenant_farm_id.set(default_farm_id)
        await ensure_default_weight_groups(session)
        tenant_farm_id.reset(tenant_token)
        await session.commit()
    yield
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture
async def db_session():
    async with TestSessionLocal() as session:
        yield session


@pytest_asyncio.fixture
async def client(db_session: AsyncSession):
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()
