"""AVEP-4-I3 — tracking-assisted cameras: tracking_camera_bindings.

Additive + idempotent. One new table only; nothing existing is
touched.

tracking_camera_bindings: project-entity ``trackcamera/v1`` binding —
one row binds one camera to one versioned tracking-assisted camera
configuration (UNIQUE + RESTRICT on camera_id like camera_follows:
a binding is never silently rebound and a tracked camera is never
deleted out from under its configuration). ``timeline_id`` is an
optional scoping association (SET NULL — deleting the timeline never
silently re-scopes the binding). Targets are ``atomic-track/v1``
identities + the clips they observe *inside* the spec document (no
FKs — target unavailability is an evaluation state, not a
referential violation).

Downgrade drops only this table. Lossy by construction: tracking-
camera state cannot be represented in the predecessor schema.
"""

import sqlalchemy as sa
from alembic import op

revision = "0041_w4i3"
down_revision = "0040_w4i2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if not insp.has_table("tracking_camera_bindings"):
        op.create_table(
            "tracking_camera_bindings",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36),
                      sa.ForeignKey("projects.id", ondelete="CASCADE"),
                      nullable=False),
            sa.Column("camera_id", sa.String(36),
                      sa.ForeignKey("cameras.id", ondelete="RESTRICT"),
                      nullable=False),
            sa.Column("timeline_id", sa.String(36),
                      sa.ForeignKey("timelines.id", ondelete="SET NULL"),
                      nullable=True),
            sa.Column("contract", sa.String(30), nullable=False,
                      server_default="trackcamera/v1"),
            sa.Column("enabled", sa.Boolean(), nullable=False,
                      server_default="0"),
            sa.Column("spec_json", sa.Text(), nullable=False,
                      server_default="{}"),
            sa.Column("revision", sa.Integer(), nullable=False,
                      server_default="1"),
            sa.Column("created_at", sa.DateTime(timezone=True),
                      nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True),
                      nullable=False),
            sa.UniqueConstraint("camera_id",
                                name="uq_tracking_camera_camera"),
        )
        op.create_index("ix_tracking_camera_bindings_project_id",
                        "tracking_camera_bindings", ["project_id"])
        op.create_index("ix_tracking_camera_bindings_camera_id",
                        "tracking_camera_bindings", ["camera_id"])
        op.create_index("ix_tracking_camera_bindings_timeline_id",
                        "tracking_camera_bindings", ["timeline_id"])


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("tracking_camera_bindings"):
        op.drop_index("ix_tracking_camera_bindings_timeline_id",
                      table_name="tracking_camera_bindings")
        op.drop_index("ix_tracking_camera_bindings_camera_id",
                      table_name="tracking_camera_bindings")
        op.drop_index("ix_tracking_camera_bindings_project_id",
                      table_name="tracking_camera_bindings")
        op.drop_table("tracking_camera_bindings")
