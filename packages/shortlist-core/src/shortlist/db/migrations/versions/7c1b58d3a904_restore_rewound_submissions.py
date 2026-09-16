"""restore submissions an ingestion run rewound

Data only, no schema change.

Until now an ingestion run wrote ``scored`` over the status of every posting it
re-saw, including postings the user had already submitted. The event row saying
he submitted survived, the status did not, and the dashboard offered him the
button again for work he had already done. Pressing it then collided with the
event's unique constraint and returned a 500, so the status could never be
repaired by hand either.

The code no longer moves a status backwards. This repairs the rows that were
moved backwards before it stopped, by trusting the append only event log over
the column: any posting with a ``submitted_by_user`` event and a status still
short of submitted is put back to submitted, dated from its own event rather
than from the moment this migration runs.

Revision ID: 7c1b58d3a904
Revises: 2d4a0192c55c
Create Date: 2026-09-15 23:58:04.117204+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7c1b58d3a904"
down_revision: str | None = "2d4a0192c55c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The statuses that are short of submitted. Spelled out rather than computed
# from TRANSITIONS because a migration describes the database as it was on the
# day it ran, and importing application code would let a later edit to that
# table silently change what this migration did.
BEFORE_SUBMITTED = ("discovered", "scored", "queued", "prepared")


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE job_posting AS j
            SET status = 'submitted',
                updated_at = GREATEST(j.updated_at, e.occurred_at)
            FROM (
                SELECT job_id, MIN(occurred_at) AS occurred_at
                FROM application_event
                WHERE kind = 'submitted_by_user'
                GROUP BY job_id
            ) AS e
            WHERE e.job_id = j.id
              AND j.status = ANY(:before_submitted)
            """
        ).bindparams(before_submitted=list(BEFORE_SUBMITTED))
    )


def downgrade() -> None:
    """Nothing to undo.

    The old state was a posting whose status contradicted its own history. There
    is no record of which rows were wrong, and recreating the contradiction is
    not something a downgrade should do.
    """
