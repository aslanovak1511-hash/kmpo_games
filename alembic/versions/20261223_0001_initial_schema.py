"""initial schema and station seeds

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "event_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("session_code", sa.CHAR(length=6), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_event_sessions"),
        sa.UniqueConstraint("session_code", name="uq_event_sessions_session_code"),
        sa.CheckConstraint("ends_at > starts_at", name="ck_event_sessions_period"),
    )

    op.create_table(
        "stations",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column(
            "sort_order",
            sa.SmallInteger(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_stations"),
        sa.CheckConstraint("kind IN ('qr', 'click')", name="ck_stations_kind"),
    )

    stations_table = sa.table(
        "stations",
        sa.column("id", sa.SmallInteger()),
        sa.column("name", sa.Text()),
        sa.column("kind", sa.Text()),
        sa.column("sort_order", sa.SmallInteger()),
        sa.column("is_active", sa.Boolean()),
    )
    op.bulk_insert(
        stations_table,
        [
            {
                "id": 1,
                "name": "Официальная часть",
                "kind": "qr",
                "sort_order": 1,
                "is_active": True,
            },
            {
                "id": 2,
                "name": "Мастер-класс 1",
                "kind": "qr",
                "sort_order": 2,
                "is_active": True,
            },
            {
                "id": 3,
                "name": "Мастер-класс 2",
                "kind": "qr",
                "sort_order": 3,
                "is_active": True,
            },
            {
                "id": 4,
                "name": "Подписка ВК",
                "kind": "click",
                "sort_order": 4,
                "is_active": True,
            },
            {
                "id": 5,
                "name": "Подписка MAX",
                "kind": "click",
                "sort_order": 5,
                "is_active": True,
            },
        ],
    )

    op.create_table(
        "participants",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ticket_code", sa.CHAR(length=6), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("reset_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_participants"),
        sa.UniqueConstraint("ticket_code", name="uq_participants_ticket_code"),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["event_sessions.id"],
            name="fk_participants_session_id",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_participants_session_id", "participants", ["session_id"])
    op.create_index("ix_participants_last_seen_at", "participants", ["last_seen_at"])
    op.create_index(
        "ix_participants_archived_at_active",
        "participants",
        ["archived_at"],
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    op.create_table(
        "visits",
        sa.Column("participant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("station_id", sa.Integer(), nullable=False),
        sa.Column(
            "visited_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint(
            "participant_id", "station_id", name="pk_visits"
        ),
        sa.ForeignKeyConstraint(
            ["participant_id"],
            ["participants.id"],
            name="fk_visits_participant_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["station_id"],
            ["stations.id"],
            name="fk_visits_station_id",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_visits_participant_id", "visits", ["participant_id"])

    op.create_table(
        "station_codes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("station_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_station_codes"),
        sa.UniqueConstraint("code", name="uq_station_codes_code"),
        sa.ForeignKeyConstraint(
            ["station_id"],
            ["stations.id"],
            name="fk_station_codes_station_id",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_station_codes_expires_at", "station_codes", ["expires_at"])

    op.create_table(
        "events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("participant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column(
            "ts",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_events"),
        sa.ForeignKeyConstraint(
            ["participant_id"],
            ["participants.id"],
            name="fk_events_participant_id",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_events_participant_id", "events", ["participant_id"])

    op.create_table(
        "schedule_images",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("original_name", sa.Text(), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("uploaded_by", sa.Text(), nullable=False),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_schedule_images"),
    )
    op.create_index(
        "uq_schedule_images_active",
        "schedule_images",
        ["is_active"],
        unique=True,
        postgresql_where=sa.text("is_active = true"),
    )

    op.create_table(
        "programs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("direction_code", sa.Text(), nullable=False),
        sa.Column("program_code", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("qualification", sa.Text(), nullable=False),
        sa.Column("additional_professions", sa.Text(), nullable=True),
        sa.Column("after_9", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_11", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("tuition_cost", sa.Integer(), nullable=True),
        sa.Column(
            "sort_order",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_programs"),
        sa.UniqueConstraint(
            "direction_code",
            "program_code",
            name="uq_programs_direction_program",
        ),
        sa.CheckConstraint(
            "tuition_cost IS NULL OR tuition_cost >= 0",
            name="ck_programs_tuition_cost",
        ),
    )
    op.create_index(
        "ix_programs_direction_sort",
        "programs",
        ["direction_code", "sort_order"],
    )


def downgrade() -> None:
    op.drop_table("programs")
    op.drop_table("schedule_images")
    op.drop_table("events")
    op.drop_table("station_codes")
    op.drop_table("visits")
    op.drop_table("participants")
    op.drop_table("stations")
    op.drop_table("event_sessions")
