"""Persistent campaign and webhook-event storage.

Use DATABASE_URL (PostgreSQL recommended for Render) for durable production data.
SQLite is the zero-configuration local-development fallback.
"""
import json
import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import Boolean, DateTime, String, Text, create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


def _database_url():
    url = (os.getenv("DATABASE_URL") or "").strip()
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    if url:
        return url
    os.makedirs("data", exist_ok=True)
    return "sqlite:///data/gurmad_bot.db"


DATABASE_URL = _database_url()
IS_SQLITE = DATABASE_URL.startswith("sqlite:")
engine_options = {"pool_pre_ping": True}
if IS_SQLITE:
    engine_options["connect_args"] = {"check_same_thread": False}
engine = create_engine(DATABASE_URL, **engine_options)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Campaign(Base):
    __tablename__ = "campaigns"

    post_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    keywords_json: Mapped[str] = mapped_column(Text, nullable=False)
    dm_text: Mapped[str] = mapped_column(Text, nullable=False)
    public_reply: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc)
    )


class ProcessedEvent(Base):
    __tablename__ = "processed_events"

    event_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="processing")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )


Base.metadata.create_all(engine)


def register_campaign(post_id, keywords, dm_text, public_reply="", active=True):
    with SessionLocal() as session:
        campaign = session.get(Campaign, post_id)
        if campaign is None:
            campaign = Campaign(
                post_id=post_id,
                keywords_json=json.dumps(keywords, ensure_ascii=False),
                dm_text=dm_text,
                public_reply=public_reply,
                active=active,
            )
            session.add(campaign)
        else:
            campaign.keywords_json = json.dumps(keywords, ensure_ascii=False)
            campaign.dm_text = dm_text
            campaign.public_reply = public_reply
            campaign.active = active
            campaign.updated_at = datetime.now(timezone.utc)
        session.commit()
    return get_campaign(post_id)


def get_campaign(post_id):
    if not post_id:
        return None
    with SessionLocal() as session:
        campaign = session.get(Campaign, str(post_id))
        if campaign is None:
            return None
        return {
            "post_id": campaign.post_id,
            "keywords": json.loads(campaign.keywords_json),
            "dm_text": campaign.dm_text,
            "public_reply": campaign.public_reply,
            "active": campaign.active,
        }


def claim_event(event_id, event_type):
    """Claim an event; recover abandoned processing claims after ten minutes."""
    with SessionLocal() as session:
        existing = session.get(ProcessedEvent, event_id)
        if existing:
            if existing.status == "completed":
                return False
            created = existing.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            age = datetime.now(timezone.utc) - created
            if age < timedelta(minutes=10):
                return False
            session.delete(existing)
            session.commit()
        try:
            session.add(ProcessedEvent(
                event_id=event_id, event_type=event_type, status="processing"
            ))
            session.commit()
            return True
        except IntegrityError:
            session.rollback()
            return False


def complete_event(event_id):
    with SessionLocal() as session:
        event = session.get(ProcessedEvent, event_id)
        if event:
            event.status = "completed"
            session.commit()


def release_event(event_id):
    """Release a failed event so Meta's webhook retry can process it again."""
    with SessionLocal() as session:
        event = session.get(ProcessedEvent, event_id)
        if event and event.status == "processing":
            session.delete(event)
            session.commit()


def storage_status():
    return "postgresql" if not IS_SQLITE else "sqlite_local"
