"""simpler profile: no game IDs or looking-for; users may change their age

Revision ID: 0002
Revises: 0001
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("past_birth_year", sa.SmallInteger(), nullable=True))
    with op.batch_alter_table("profiles") as batch:
        batch.add_column(sa.Column("age_changed_at", sa.DateTime(timezone=True), nullable=True))
        batch.alter_column("looking_for", existing_type=sa.String(length=20), nullable=True)
    with op.batch_alter_table("user_games") as batch:
        batch.alter_column("player_id", existing_type=sa.String(length=64), nullable=True)
        batch.alter_column("player_id_norm", existing_type=sa.String(length=64), nullable=True)


def downgrade() -> None:
    op.execute("UPDATE profiles SET looking_for = 'duo' WHERE looking_for IS NULL")
    op.execute("UPDATE user_games SET player_id = '-', player_id_norm = CAST(id AS VARCHAR(64)) WHERE player_id IS NULL")
    with op.batch_alter_table("user_games") as batch:
        batch.alter_column("player_id_norm", existing_type=sa.String(length=64), nullable=False)
        batch.alter_column("player_id", existing_type=sa.String(length=64), nullable=False)
    with op.batch_alter_table("profiles") as batch:
        batch.alter_column("looking_for", existing_type=sa.String(length=20), nullable=False)
        batch.drop_column("age_changed_at")
    op.drop_column("users", "past_birth_year")
