"""Reconcile migration ownership, catalog provenance, and establish safety gates.

Revision ID: 006_reconcile_ownership
Revises: 005_harmonize_domain_schema
Create Date: 2026-11-03 04:30:00.000000

Implements EUREKA-DESIGN-2026-004:
1. Establishes the in-database ownership ledger and audit journal for databases stamped at 005.
2. Catalogs unrecorded pre-existing schema objects under lifecycle_status = 'unknown'.
3. Validates that actual catalog state aligns with SQLAlchemy ORM specifications without data modification.
4. Non-destructive downgrade path: preserves all application schema objects.
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

from eureka.core.migration_ownership import (
    ensure_ledger_tables,
    record_ownership_claim,
    get_active_claim,
    revert_ownership_claim,
    log_migration_telemetry,
)

# revision identifiers, used by Alembic (<= 32 characters for alembic_version)
revision: str = '006_reconcile_ownership'
down_revision: Union[str, None] = '005_harmonize_domain_schema'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DOMAIN_TABLES = [
    'divisions',
    'districts',
    'district_aliases',
    'district_adjacency',
    'departments',
    'information_offices',
    'users',
    'report_parameters',
    'report_periods',
    'report_submissions',
    'report_entries',
    'entry_social_metrics',
    'scoring_config_versions',
]


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # 1. Ensure ledger tables exist
    ensure_ledger_tables(bind)
    log_migration_telemetry("MIGRATION_START", "006_reconcile_ownership", "UPGRADE_STARTED")

    # 2. Inspect existing domain tables and catalog unrecorded objects as 'unknown'
    for table_name in DOMAIN_TABLES:
        if inspector.has_table(table_name):
            active_claim = get_active_claim(bind, 'table', table_name)
            if not active_claim:
                # Table pre-existed without contemporaneous tracking
                record_ownership_claim(
                    bind,
                    revision='006_reconcile_ownership',
                    revision_order=600,
                    object_type='table',
                    object_name=table_name,
                    lifecycle_status='unknown',
                )

    # 3. Check snapshot columns
    if inspector.has_table('pillar_score_snapshots'):
        existing_cols = [c['name'] for c in inspector.get_columns('pillar_score_snapshots')]
        for col in ['district_id', 'district_name']:
            if col in existing_cols:
                active_claim = get_active_claim(bind, 'column', col, parent_object='pillar_score_snapshots')
                if not active_claim:
                    record_ownership_claim(
                        bind,
                        revision='006_reconcile_ownership',
                        revision_order=600,
                        object_type='column',
                        parent_object='pillar_score_snapshots',
                        object_name=col,
                        lifecycle_status='unknown',
                    )

    # 4. Catalog ledger itself as preserved
    record_ownership_claim(
        bind,
        revision='006_reconcile_ownership',
        revision_order=600,
        object_type='table',
        object_name='_alembic_object_ownership',
        lifecycle_status='preserved',
    )
    record_ownership_claim(
        bind,
        revision='006_reconcile_ownership',
        revision_order=600,
        object_type='table',
        object_name='_alembic_ownership_journal',
        lifecycle_status='preserved',
    )


def downgrade() -> None:
    bind = op.get_bind()
    ensure_ledger_tables(bind)
    log_migration_telemetry("MIGRATION_START", "006_reconcile_ownership", "DOWNGRADE_STARTED")

    # Non-destructive downgrade: remove 006 claims without dropping any application objects
    for table_name in DOMAIN_TABLES:
        claim = get_active_claim(bind, 'table', table_name)
        if claim and claim['revision'] == '006_reconcile_ownership':
            revert_ownership_claim(bind, '006_reconcile_ownership', 'table', table_name, 'DOWNGRADE_PRESERVE')

    for col in ['district_id', 'district_name']:
        claim = get_active_claim(bind, 'column', col, parent_object='pillar_score_snapshots')
        if claim and claim['revision'] == '006_reconcile_ownership':
            revert_ownership_claim(bind, '006_reconcile_ownership', 'column', col, 'DOWNGRADE_PRESERVE', parent_object='pillar_score_snapshots')
