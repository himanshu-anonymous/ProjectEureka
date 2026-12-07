"""Harmonize domain schema: missing domain tables, snapshot columns, and unique constraints.

Revision ID: 005_harmonize_domain_schema
Revises: 004_text_search_and_extraction
Create Date: 2026-11-02 01:25:00.000000

Adds:
1. 13 missing domain tables in foreign-key dependency order:
   - divisions, districts, district_aliases, district_adjacency, departments,
     information_offices, users, report_parameters, report_periods,
     report_submissions, report_entries, entry_social_metrics, scoring_config_versions
2. Repairs pillar_score_snapshots by adding missing columns:
   - district_id (Integer, nullable=True)
   - district_name (String(100), nullable=True)
   - Indexes on both columns
3. Repairs raw_events by upgrading ix_raw_events_source_hash to unique constraint

Protected by EUREKA-DESIGN-2026-004 in-database ownership ledger and zero-drop default policy.
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from eureka.core.migration_ownership import (
    ensure_ledger_tables,
    record_ownership_claim,
    get_active_claim,
    revert_ownership_claim,
    inspect_index_definition,
    check_incoming_dependencies,
    check_column_dependencies,
    verify_destruction_authorization,
    validate_and_format_index_restoration_ddl,
    log_migration_telemetry,
)

# revision identifiers, used by Alembic.
revision: str = '005_harmonize_domain_schema'
down_revision: Union[str, None] = '004_text_search_and_extraction'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    is_postgres = bind.dialect.name == "postgresql"

    # 0. Ensure ledger tables exist (idempotent, non-circular bootstrap)
    ensure_ledger_tables(bind)
    log_migration_telemetry("MIGRATION_START", "005_harmonize_domain_schema", "UPGRADE_STARTED")

    # Helper for JSONB / JSON
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_postgres else sa.JSON()

    # 1. divisions table
    if not inspector.has_table('divisions'):
        op.create_table(
            'divisions',
            sa.Column('division_code', sa.String(50), primary_key=True),
            sa.Column('name_en', sa.String(255), nullable=False, unique=True),
            sa.Column('name_mr', sa.String(255), nullable=False, unique=True),
            sa.Column('hq_district_code', sa.String(50), nullable=True),
            sa.Column('display_order', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='divisions', lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='divisions', lifecycle_status='adopted',
        )

    # 2. districts table
    if not inspector.has_table('districts'):
        op.create_table(
            'districts',
            sa.Column('district_code', sa.String(50), primary_key=True),
            sa.Column('division_code', sa.String(50), nullable=False),
            sa.Column('name_en', sa.String(255), nullable=False, unique=True),
            sa.Column('name_mr', sa.String(255), nullable=False, unique=True),
            sa.Column('former_name_en', sa.String(255), nullable=True),
            sa.Column('lgd_code', sa.Integer(), nullable=True),
            sa.Column('centroid_lat', sa.Float(), nullable=True),
            sa.Column('centroid_lon', sa.Float(), nullable=True),
            sa.Column('display_order', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        op.create_index('ix_districts_division_code', 'districts', ['division_code'])
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='districts', lifecycle_status='created',
        )
    else:
        # Reconcile missing nullable columns if pre-existing
        d_cols = {c['name'] for c in inspector.get_columns('districts')}
        for col_name, col_type in [
            ('former_name_en', sa.String(255)),
            ('lgd_code', sa.Integer()),
            ('centroid_lat', sa.Float()),
            ('centroid_lon', sa.Float()),
        ]:
            if col_name not in d_cols:
                op.add_column('districts', sa.Column(col_name, col_type, nullable=True))
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='districts', lifecycle_status='adopted',
        )

    # 3. district_aliases table
    if not inspector.has_table('district_aliases'):
        op.create_table(
            'district_aliases',
            sa.Column('alias_id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('district_code', sa.String(50), nullable=False),
            sa.Column('alias_text', sa.String(255), nullable=False, unique=True),
            sa.Column('language', sa.String(10), nullable=False),
            sa.Column('alias_type', sa.String(50), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        op.create_index('ix_district_aliases_district_code', 'district_aliases', ['district_code'])
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='district_aliases', lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='district_aliases', lifecycle_status='adopted',
        )

    # 4. district_adjacency table
    if not inspector.has_table('district_adjacency'):
        op.create_table(
            'district_adjacency',
            sa.Column('adjacency_id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('district_a', sa.String(50), nullable=False),
            sa.Column('district_b', sa.String(50), nullable=False),
            sa.Column('relation_type', sa.String(50), nullable=False, server_default='borders'),
            sa.Column('verified', sa.Boolean(), nullable=False, server_default='true'),
            sa.Column('source', sa.String(100), nullable=False, server_default='official_gazetteer'),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        op.create_index('ix_district_adjacency_district_a', 'district_adjacency', ['district_a'])
        op.create_index('ix_district_adjacency_district_b', 'district_adjacency', ['district_b'])
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='district_adjacency', lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='district_adjacency', lifecycle_status='adopted',
        )

    # 5. departments table
    if not inspector.has_table('departments'):
        op.create_table(
            'departments',
            sa.Column('department_code', sa.String(50), primary_key=True),
            sa.Column('name_en', sa.String(255), nullable=False, unique=True),
            sa.Column('name_mr', sa.String(255), nullable=False, unique=True),
            sa.Column('display_order', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='departments', lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='departments', lifecycle_status='adopted',
        )

    # 6. information_offices table
    if not inspector.has_table('information_offices'):
        op.create_table(
            'information_offices',
            sa.Column('office_id', sa.UUID(), primary_key=True),
            sa.Column('office_code', sa.String(50), nullable=False, unique=True),
            sa.Column('office_level', sa.String(50), nullable=False),
            sa.Column('division_code', sa.String(50), nullable=False),
            sa.Column('district_code', sa.String(50), nullable=True),
            sa.Column('name_en', sa.String(255), nullable=False),
            sa.Column('name_mr', sa.String(255), nullable=False),
            sa.Column('sheet_label_mr', sa.String(255), nullable=True),
            sa.Column('in_source_sheet', sa.Boolean(), nullable=False, server_default='true'),
            sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        op.create_index('ix_information_offices_division_code', 'information_offices', ['division_code'])
        op.create_index('ix_information_offices_district_code', 'information_offices', ['district_code'])
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='information_offices', lifecycle_status='created',
        )
    else:
        # Reconcile missing nullable columns if pre-existing
        io_cols = {c['name'] for c in inspector.get_columns('information_offices')}
        if 'sheet_label_mr' not in io_cols:
            op.add_column('information_offices', sa.Column('sheet_label_mr', sa.String(255), nullable=True))
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='information_offices', lifecycle_status='adopted',
        )

    # 7. users table
    if not inspector.has_table('users'):
        op.create_table(
            'users',
            sa.Column('user_id', sa.UUID(), primary_key=True),
            sa.Column('username', sa.String(100), nullable=False, unique=True),
            sa.Column('email', sa.String(255), nullable=True, unique=True),
            sa.Column('full_name_en', sa.String(255), nullable=False),
            sa.Column('full_name_mr', sa.String(255), nullable=True),
            sa.Column('role', sa.String(50), nullable=False),
            sa.Column('division_code', sa.String(50), nullable=True),
            sa.Column('district_code', sa.String(50), nullable=True),
            sa.Column('password_hash', sa.String(255), nullable=True),
            sa.Column('is_placeholder', sa.Boolean(), nullable=False, server_default='false'),
            sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
            sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        op.create_index('ix_users_role', 'users', ['role'])
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='users', lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='users', lifecycle_status='adopted',
        )

    # 8. report_parameters table
    if not inspector.has_table('report_parameters'):
        op.create_table(
            'report_parameters',
            sa.Column('param_code', sa.String(50), primary_key=True),
            sa.Column('sheet_column_index', sa.Integer(), nullable=False, unique=True),
            sa.Column('name_mr', sa.Text(), nullable=False),
            sa.Column('name_en', sa.Text(), nullable=False),
            sa.Column('param_group', sa.String(100), nullable=False),
            sa.Column('value_kind', sa.String(50), nullable=False),
            sa.Column('applies_to', sa.String(50), nullable=False, server_default='all'),
            sa.Column('department_code', sa.String(50), nullable=True),
            sa.Column('social_platform', sa.String(50), nullable=True),
            sa.Column('feeds_volume', sa.Boolean(), nullable=False, server_default='true'),
            sa.Column('feeds_sentiment', sa.Boolean(), nullable=False, server_default='false'),
            sa.Column('volume_weight', sa.Float(), nullable=False, server_default='1.0'),
            sa.Column('display_order', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='report_parameters', lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='report_parameters', lifecycle_status='adopted',
        )

    # 9. report_periods table
    if not inspector.has_table('report_periods'):
        op.create_table(
            'report_periods',
            sa.Column('period_id', sa.UUID(), primary_key=True),
            sa.Column('label', sa.String(50), nullable=False, unique=True),
            sa.Column('period_type', sa.String(20), nullable=False, server_default='daily'),
            sa.Column('period_start', sa.DateTime(timezone=True), nullable=False),
            sa.Column('period_end', sa.DateTime(timezone=True), nullable=False),
            sa.Column('status', sa.String(50), nullable=False, server_default='open'),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='report_periods', lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='report_periods', lifecycle_status='adopted',
        )

    # 10. report_submissions table
    if not inspector.has_table('report_submissions'):
        op.create_table(
            'report_submissions',
            sa.Column('submission_id', sa.UUID(), primary_key=True),
            sa.Column('period_id', sa.UUID(), sa.ForeignKey('report_periods.period_id'), nullable=False),
            sa.Column('office_id', sa.UUID(), sa.ForeignKey('information_offices.office_id'), nullable=False),
            sa.Column('status', sa.String(50), nullable=False, server_default='pending'),
            sa.Column('submitted_by', sa.UUID(), nullable=True),
            sa.Column('source_file_name', sa.String(255), nullable=True),
            sa.Column('source_sheet_row', sa.Integer(), nullable=True),
            sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        op.create_index('ix_report_submissions_period_id', 'report_submissions', ['period_id'])
        op.create_index('ix_report_submissions_office_id', 'report_submissions', ['office_id'])
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='report_submissions', lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='report_submissions', lifecycle_status='adopted',
        )

    # 11. report_entries table
    if not inspector.has_table('report_entries'):
        op.create_table(
            'report_entries',
            sa.Column('entry_id', sa.UUID(), primary_key=True),
            sa.Column('submission_id', sa.UUID(), sa.ForeignKey('report_submissions.submission_id', ondelete='CASCADE'), nullable=False),
            sa.Column('param_code', sa.String(50), sa.ForeignKey('report_parameters.param_code'), nullable=False),
            sa.Column('raw_value', sa.Text(), nullable=True),
            sa.Column('raw_cell_ref', sa.String(50), nullable=True),
            sa.Column('parse_status', sa.String(50), nullable=False, server_default='valid'),
            sa.Column('item_count', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('items', json_type, nullable=False, server_default='[]'),
            sa.Column('attachment_mentioned', sa.Boolean(), nullable=False, server_default='false'),
            sa.Column('quality_flags', json_type, nullable=False, server_default='{}'),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        op.create_index('ix_report_entries_submission_id', 'report_entries', ['submission_id'])
        op.create_index('ix_report_entries_param_code', 'report_entries', ['param_code'])
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='report_entries', lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='report_entries', lifecycle_status='adopted',
        )

    # 12. entry_social_metrics table
    if not inspector.has_table('entry_social_metrics'):
        op.create_table(
            'entry_social_metrics',
            sa.Column('id', sa.UUID(), primary_key=True),
            sa.Column('entry_id', sa.UUID(), sa.ForeignKey('report_entries.entry_id', ondelete='CASCADE'), nullable=False),
            sa.Column('platform_key', sa.String(50), nullable=False),
            sa.Column('posts', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('likes', sa.BigInteger(), nullable=False, server_default='0'),
            sa.Column('views', sa.BigInteger(), nullable=False, server_default='0'),
            sa.Column('comments', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('shares', sa.Integer(), nullable=False, server_default='0'),
        )
        op.create_index('ix_entry_social_metrics_entry_id', 'entry_social_metrics', ['entry_id'])
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='entry_social_metrics', lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='entry_social_metrics', lifecycle_status='adopted',
        )

    # 13. scoring_config_versions table
    if not inspector.has_table('scoring_config_versions'):
        op.create_table(
            'scoring_config_versions',
            sa.Column('version', sa.Integer(), primary_key=True),
            sa.Column('weights', json_type, nullable=False),
            sa.Column('parameters', json_type, nullable=False),
            sa.Column('is_active', sa.Boolean(), nullable=False, server_default='false'),
            sa.Column('notes', sa.Text(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='scoring_config_versions', lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind, revision='005_harmonize_domain_schema', revision_order=500,
            object_type='table', object_name='scoring_config_versions', lifecycle_status='adopted',
        )

    # 14. Repair pillar_score_snapshots columns and indexes
    if inspector.has_table('pillar_score_snapshots'):
        existing_cols = [c['name'] for c in inspector.get_columns('pillar_score_snapshots')]
        if 'district_id' not in existing_cols:
            op.add_column('pillar_score_snapshots', sa.Column('district_id', sa.Integer(), nullable=True))
            op.create_index('ix_pillar_score_snapshots_district_id', 'pillar_score_snapshots', ['district_id'])
            record_ownership_claim(
                bind, revision='005_harmonize_domain_schema', revision_order=500,
                object_type='column', object_name='district_id', parent_object='pillar_score_snapshots',
                lifecycle_status='created',
            )
        else:
            record_ownership_claim(
                bind, revision='005_harmonize_domain_schema', revision_order=500,
                object_type='column', object_name='district_id', parent_object='pillar_score_snapshots',
                lifecycle_status='adopted',
            )

        if 'district_name' not in existing_cols:
            op.add_column('pillar_score_snapshots', sa.Column('district_name', sa.String(100), nullable=True))
            op.create_index('ix_pillar_score_snapshots_district_name', 'pillar_score_snapshots', ['district_name'])
            record_ownership_claim(
                bind, revision='005_harmonize_domain_schema', revision_order=500,
                object_type='column', object_name='district_name', parent_object='pillar_score_snapshots',
                lifecycle_status='created',
            )
        else:
            record_ownership_claim(
                bind, revision='005_harmonize_domain_schema', revision_order=500,
                object_type='column', object_name='district_name', parent_object='pillar_score_snapshots',
                lifecycle_status='adopted',
            )

    # 15. Repair raw_events source_hash index uniqueness with duplicate preflight check
    if inspector.has_table('raw_events'):
        # Preflight check: query for duplicate (source_id, payload_hash) pairs
        dup_query = sa.text("""
            SELECT source_id, payload_hash, count(*) AS dup_count
            FROM raw_events
            GROUP BY source_id, payload_hash
            HAVING count(*) > 1
        """)
        duplicates = bind.execute(dup_query).fetchall()
        if duplicates:
            sample_details = [
                f"source_id={r[0]}, payload_hash={r[1]} (count={r[2]})"
                for r in duplicates[:10]
            ]
            sample_str = "; ".join(sample_details)
            err_msg = (
                f"Cannot create unique index 'ix_raw_events_source_hash' on raw_events: "
                f"found {len(duplicates)} duplicate (source_id, payload_hash) group(s). "
                f"Sample conflicting pairs: [{sample_str}]. "
                "Manual resolution required before running migration 005. "
                "Resolution procedure: Inspect conflicting rows in raw_events, identify canonical records, "
                "repoint any dependent normalized_records foreign keys, and safely remove redundant duplicate records."
            )
            raise RuntimeError(err_msg)

        existing_indexes = {idx['name']: idx for idx in inspector.get_indexes('raw_events')}
        old_idx_def = inspect_index_definition(bind, 'public', 'raw_events', 'ix_raw_events_source_hash')
        was_unique = existing_indexes.get('ix_raw_events_source_hash', {}).get('unique', False)

        if not was_unique:
            if 'ix_raw_events_source_hash' in existing_indexes:
                op.drop_index('ix_raw_events_source_hash', table_name='raw_events')
            op.create_index('ix_raw_events_source_hash', 'raw_events', ['source_id', 'payload_hash'], unique=True)

            record_ownership_claim(
                bind, revision='005_harmonize_domain_schema', revision_order=500,
                object_type='index', object_name='ix_raw_events_source_hash', parent_object='raw_events',
                lifecycle_status='modified',
                original_definition=old_idx_def or {"unique": False, "columns": ["source_id", "payload_hash"]},
                applied_definition={"unique": True, "columns": ["source_id", "payload_hash"]},
            )
        else:
            record_ownership_claim(
                bind, revision='005_harmonize_domain_schema', revision_order=500,
                object_type='index', object_name='ix_raw_events_source_hash', parent_object='raw_events',
                lifecycle_status='preserved',
                original_definition=old_idx_def,
                applied_definition=old_idx_def,
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    is_postgres = bind.dialect.name == "postgresql"

    ensure_ledger_tables(bind)
    log_migration_telemetry("MIGRATION_START", "005_harmonize_domain_schema", "DOWNGRADE_STARTED")

    # 1. Revert raw_events index: fail-closed validation before restoring original catalog definition
    if inspector.has_table('raw_events'):
        existing_indexes = {idx['name']: idx for idx in inspector.get_indexes('raw_events')}
        if 'ix_raw_events_source_hash' in existing_indexes:
            claim = get_active_claim(bind, 'index', 'ix_raw_events_source_hash', parent_object='raw_events')
            if claim and claim.get('lifecycle_status') == 'modified':
                # Fail-closed structural validation BEFORE modifying database (Phase 2.3D Task 1)
                try:
                    validated_ddl = validate_and_format_index_restoration_ddl(
                        claim=claim,
                        expected_schema='public',
                        expected_table='raw_events',
                        expected_index='ix_raw_events_source_hash',
                        expected_columns=['source_id', 'payload_hash'],
                        is_postgres=is_postgres,
                    )
                except Exception as exc:
                    raise RuntimeError(
                        f"Index restoration validation failed for 'ix_raw_events_source_hash': {exc}. "
                        "Aborting downgrade to preserve existing index and table integrity."
                    ) from exc

                # Drop and restore ONLY after definition is validated structurally
                op.drop_index('ix_raw_events_source_hash', table_name='raw_events')
                if is_postgres:
                    op.execute(validated_ddl)
                else:
                    op.create_index('ix_raw_events_source_hash', 'raw_events', ['source_id', 'payload_hash'], unique=False)
                revert_ownership_claim(bind, '005_harmonize_domain_schema', 'index', 'ix_raw_events_source_hash', 'DOWNGRADE_REVERT', parent_object='raw_events')
            else:
                # Fail-closed zero-drop: without active modified claim, preserve existing index unchanged
                pass

    # 2. Revert pillar_score_snapshots additions: Enforce Zero-Drop default & view dependency check
    if inspector.has_table('pillar_score_snapshots'):
        existing_cols = [c['name'] for c in inspector.get_columns('pillar_score_snapshots')]
        existing_indexes = {idx['name']: idx for idx in inspector.get_indexes('pillar_score_snapshots')}

        for col, idx_name in [('district_name', 'ix_pillar_score_snapshots_district_name'), ('district_id', 'ix_pillar_score_snapshots_district_id')]:
            claim = get_active_claim(bind, 'column', col, parent_object='pillar_score_snapshots')
            status = claim['lifecycle_status'] if claim else 'unknown'

            if status == 'created':
                # Check explicit destruction authorization token
                if verify_destruction_authorization(bind, '004_text_search_and_extraction', f"public.column.pillar_score_snapshots.{col}"):
                    # Enforce dependent view protection
                    dep_views = check_column_dependencies(bind, 'public', 'pillar_score_snapshots', col)
                    if dep_views:
                        raise RuntimeError(
                            f"Cannot drop column '{col}' from 'pillar_score_snapshots': dependent views exist: {dep_views}"
                        )
                    if idx_name in existing_indexes:
                        op.drop_index(idx_name, table_name='pillar_score_snapshots')
                    if col in existing_cols:
                        op.drop_column('pillar_score_snapshots', col)
                    revert_ownership_claim(bind, '005_harmonize_domain_schema', 'column', col, 'DOWNGRADE_DROP', parent_object='pillar_score_snapshots')
                else:
                    # Zero-drop default: preserve column!
                    revert_ownership_claim(bind, '005_harmonize_domain_schema', 'column', col, 'DOWNGRADE_PRESERVE', parent_object='pillar_score_snapshots')
            else:
                # Adopted or unknown: preserve column!
                revert_ownership_claim(bind, '005_harmonize_domain_schema', 'column', col, 'DOWNGRADE_PRESERVE', parent_object='pillar_score_snapshots')

    # 3. Domain tables: Zero-Drop default policy
    tables_to_drop = [
        'scoring_config_versions',
        'entry_social_metrics',
        'report_entries',
        'report_submissions',
        'report_periods',
        'report_parameters',
        'users',
        'information_offices',
        'departments',
        'district_adjacency',
        'district_aliases',
        'districts',
        'divisions',
    ]

    for table in tables_to_drop:
        if not inspector.has_table(table):
            continue
        claim = get_active_claim(bind, 'table', table)
        status = claim['lifecycle_status'] if claim else 'unknown'

        if status == 'created':
            # Check explicit destruction authorization token
            if verify_destruction_authorization(bind, '004_text_search_and_extraction', f"public.table..{table}"):
                deps = check_incoming_dependencies(bind, 'public', table)
                if deps:
                    raise RuntimeError(f"Cannot drop table '{table}': incoming foreign key dependencies exist: {deps}")
                op.drop_table(table)
                revert_ownership_claim(bind, '005_harmonize_domain_schema', 'table', table, 'DOWNGRADE_DROP')
            else:
                # Zero-drop default: preserve table!
                revert_ownership_claim(bind, '005_harmonize_domain_schema', 'table', table, 'DOWNGRADE_PRESERVE')
        else:
            # Adopted or unknown: PRESERVE TABLE!
            revert_ownership_claim(bind, '005_harmonize_domain_schema', 'table', table, 'DOWNGRADE_PRESERVE')
