"""AVEP-4-I2 — canonical masking foundation: mask_masks.

Additive + idempotent. One new table only; nothing existing is
touched.

mask_masks: clip-scoped ``maskshape/v1`` ordered stack member — one
row per mask bound to a timeline clip (CASCADE under both the clip
and its project), stack order in ``position``, contract metadata +
geometry + maskanim/v1 + maskbind/v1 inside spec_json, own revision
counter + entity_revisions trail. Tracking bindings reference
``tracking_tracks`` by id *inside* the document (no FK — the row's
ownership is the clip; binding unavailability is an evaluation
state, not a referential violation).

Downgrade drops only this table. Lossy by construction: mask state
cannot be represented in the predecessor schema.
"""

import sqlalchemy as sa
from alembic import op

revision = "0040_w4i2"
down_revision = "0039_w4i1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if not insp.has_table("mask_masks"):
        op.create_table(
            "mask_masks",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36),
                      sa.ForeignKey("projects.id", ondelete="CASCADE"),
                      nullable=False),
            sa.Column("clip_id", sa.String(36),
                      sa.ForeignKey("timeline_clips.id",
                                    ondelete="CASCADE"),
                      nullable=False),
            sa.Column("position", sa.Integer(), nullable=False,
                      server_default="0"),
            sa.Column("name", sa.String(120), nullable=False,
                      server_default=""),
            sa.Column("enabled", sa.Boolean(), nullable=False,
                      server_default="1"),
            sa.Column("spec_json", sa.Text(), nullable=False,
                      server_default="{}"),
            sa.Column("revision", sa.Integer(), nullable=False,
                      server_default="1"),
            sa.Column("created_at", sa.DateTime(timezone=True),
                      nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True),
                      nullable=False),
        )
        op.create_index("ix_mask_masks_project_id",
                        "mask_masks", ["project_id"])
        op.create_index("ix_mask_masks_clip_id",
                        "mask_masks", ["clip_id"])


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("mask_masks"):
        op.drop_index("ix_mask_masks_clip_id",
                      table_name="mask_masks")
        op.drop_index("ix_mask_masks_project_id",
                      table_name="mask_masks")
        op.drop_table("mask_masks")
