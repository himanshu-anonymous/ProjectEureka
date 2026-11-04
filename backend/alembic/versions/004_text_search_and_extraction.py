"""Additive migration for EUREKA Nirdeshak v2 Phase 2: Text Retrieval & Graph Context

Revision ID: 004_text_search_and_extraction
Revises: 003_meeting_changes_foundation
Create Date: 2026-10-28 17:55:00.000000

Adds:
1. Postgres pg_trgm extension & full-text search (simple config) and trigram GIN indexes
   over media_events, normalized_records, fact_check_tickets, clippings, transcript_segments, tv_clips.
2. Tables for schema-based entity & claim extraction:
   - extracted_entities
   - entity_mentions
   - extracted_relations
   - extraction_checkpoints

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
    verify_destruction_authorization,
    log_migration_telemetry,
)

revision: str = '004_text_search_and_extraction'
down_revision: Union[str, None] = '003_meeting_changes_foundation'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    is_postgres = bind.dialect.name == "postgresql"
    inspector = sa.inspect(bind)

    # 0. Ensure ledger tables exist (idempotent, non-circular bootstrap)
    ensure_ledger_tables(bind)
    log_migration_telemetry("MIGRATION_START", "004_text_search_and_extraction", "UPGRADE_STARTED")

    # 1. Enable pg_trgm extension on Postgres
    if is_postgres:
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")
        record_ownership_claim(
            bind,
            revision='004_text_search_and_extraction',
            revision_order=400,
            object_type='extension',
            object_name='pg_trgm',
            lifecycle_status='preserved',
        )

    # 2. extracted_entities table
    if not inspector.has_table('extracted_entities'):
        op.create_table(
            'extracted_entities',
            sa.Column('id', sa.String(100), primary_key=True),
            sa.Column('name', sa.String(255), nullable=False),
            sa.Column('category', sa.String(50), nullable=False),
            sa.Column('canonical_id', sa.String(100), nullable=True),
            sa.Column('properties', sa.JSON() if not is_postgres else postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default='{}'),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        op.create_index('ix_extracted_entities_name', 'extracted_entities', ['name'])
        op.create_index('ix_extracted_entities_category', 'extracted_entities', ['category'])
        op.create_index('ix_extracted_entities_canonical_id', 'extracted_entities', ['canonical_id'])
        record_ownership_claim(
            bind,
            revision='004_text_search_and_extraction',
            revision_order=400,
            object_type='table',
            object_name='extracted_entities',
            lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind,
            revision='004_text_search_and_extraction',
            revision_order=400,
            object_type='table',
            object_name='extracted_entities',
            lifecycle_status='adopted',
        )

    # 3. entity_mentions table
    if not inspector.has_table('entity_mentions'):
        op.create_table(
            'entity_mentions',
            sa.Column('id', sa.String(100), primary_key=True),
            sa.Column('entity_id', sa.String(100), sa.ForeignKey('extracted_entities.id', ondelete='CASCADE'), nullable=False),
            sa.Column('source_table', sa.String(100), nullable=False),
            sa.Column('source_id', sa.String(100), nullable=False),
            sa.Column('mention_text', sa.String(255), nullable=False),
            sa.Column('confidence', sa.Float(), nullable=False, server_default='1.0'),
            sa.Column('district_code', sa.String(50), nullable=True),
            sa.Column('as_of', sa.DateTime(timezone=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        op.create_index('ix_entity_mentions_entity_id', 'entity_mentions', ['entity_id'])
        op.create_index('ix_entity_mentions_source', 'entity_mentions', ['source_table', 'source_id'])
        op.create_index('ix_entity_mentions_district', 'entity_mentions', ['district_code'])
        record_ownership_claim(
            bind,
            revision='004_text_search_and_extraction',
            revision_order=400,
            object_type='table',
            object_name='entity_mentions',
            lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind,
            revision='004_text_search_and_extraction',
            revision_order=400,
            object_type='table',
            object_name='entity_mentions',
            lifecycle_status='adopted',
        )

    # 4. extracted_relations table
    if not inspector.has_table('extracted_relations'):
        op.create_table(
            'extracted_relations',
            sa.Column('id', sa.String(100), primary_key=True),
            sa.Column('source_entity_id', sa.String(100), sa.ForeignKey('extracted_entities.id', ondelete='CASCADE'), nullable=False),
            sa.Column('target_entity_id', sa.String(100), sa.ForeignKey('extracted_entities.id', ondelete='CASCADE'), nullable=False),
            sa.Column('relation_type', sa.String(100), nullable=False),
            sa.Column('source_table', sa.String(100), nullable=False),
            sa.Column('source_id', sa.String(100), nullable=False),
            sa.Column('confidence', sa.Float(), nullable=False, server_default='1.0'),
            sa.Column('as_of', sa.DateTime(timezone=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        op.create_index('ix_extracted_relations_source', 'extracted_relations', ['source_entity_id'])
        op.create_index('ix_extracted_relations_target', 'extracted_relations', ['target_entity_id'])
        op.create_index('ix_extracted_relations_type', 'extracted_relations', ['relation_type'])
        record_ownership_claim(
            bind,
            revision='004_text_search_and_extraction',
            revision_order=400,
            object_type='table',
            object_name='extracted_relations',
            lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind,
            revision='004_text_search_and_extraction',
            revision_order=400,
            object_type='table',
            object_name='extracted_relations',
            lifecycle_status='adopted',
        )

    # 5. extraction_checkpoints table
    if not inspector.has_table('extraction_checkpoints'):
        op.create_table(
            'extraction_checkpoints',
            sa.Column('source_table', sa.String(100), primary_key=True),
            sa.Column('last_processed_id', sa.String(100), nullable=True),
            sa.Column('last_processed_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('records_processed', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        )
        record_ownership_claim(
            bind,
            revision='004_text_search_and_extraction',
            revision_order=400,
            object_type='table',
            object_name='extraction_checkpoints',
            lifecycle_status='created',
        )
    else:
        record_ownership_claim(
            bind,
            revision='004_text_search_and_extraction',
            revision_order=400,
            object_type='table',
            object_name='extraction_checkpoints',
            lifecycle_status='adopted',
        )

    # 5.5. Ensure media_events table exists before adding full-text and trigram indexes
    if not inspector.has_table('media_events'):
        op.create_table(
            'media_events',
            sa.Column('record_id', sa.String(255), primary_key=True),
            sa.Column('district', sa.String(100), nullable=True),
            sa.Column('event_type', sa.String(100), nullable=True),
            sa.Column('english_content', sa.Text(), nullable=True),
            sa.Column('event_timestamp', sa.DateTime(timezone=True), nullable=True),
            sa.Column('turnaround_time_mins', sa.Float(), nullable=True),
            sa.Column('sentiment_score', sa.Float(), nullable=True),
            sa.Column('crisis_resolved', sa.Boolean(), nullable=True),
        )
        op.create_index('ix_media_events_record_id', 'media_events', ['record_id'])
        op.create_index('ix_media_events_district', 'media_events', ['district'])
        op.create_index('ix_media_events_event_type', 'media_events', ['event_type'])
        record_ownership_claim(
            bind,
            revision='004_text_search_and_extraction',
            revision_order=400,
            object_type='table',
            object_name='media_events',
            lifecycle_status='created',
        )
    else:
        # Reconcile missing columns if pre-existing
        cols = {c['name'] for c in inspector.get_columns('media_events')}
        if 'english_content' not in cols:
            op.add_column('media_events', sa.Column('english_content', sa.Text(), nullable=True))
        record_ownership_claim(
            bind,
            revision='004_text_search_and_extraction',
            revision_order=400,
            object_type='table',
            object_name='media_events',
            lifecycle_status='adopted',
        )

    # 6. Postgres Full-Text Search ('simple' config) & pg_trgm GIN Indexes
    inspector = sa.inspect(bind)
    gin_specs = [
        ('media_events', 'ix_media_events_fts', "to_tsvector('simple', coalesce(english_content, ''))"),
        ('media_events', 'ix_media_events_trgm', "english_content gin_trgm_ops"),
        ('normalized_records', 'ix_normalized_records_fts', "to_tsvector('simple', coalesce(title, '') || ' ' || coalesce(cleaned_text, ''))"),
        ('normalized_records', 'ix_normalized_records_trgm', "cleaned_text gin_trgm_ops"),
        ('fact_check_tickets', 'ix_fact_check_tickets_fts', "to_tsvector('simple', coalesce(claim_text, ''))"),
        ('fact_check_tickets', 'ix_fact_check_tickets_trgm', "claim_text gin_trgm_ops"),
        ('clippings', 'ix_clippings_fts', "to_tsvector('simple', coalesce(headline, '') || ' ' || coalesce(summary, ''))"),
        ('clippings', 'ix_clippings_trgm', "headline gin_trgm_ops"),
        ('transcript_segments', 'ix_transcript_segments_fts', "to_tsvector('simple', coalesce(text, ''))"),
        ('transcript_segments', 'ix_transcript_segments_trgm', "text gin_trgm_ops"),
        ('tv_clips', 'ix_tv_clips_fts', "to_tsvector('simple', coalesce(transcript_text, ''))"),
        ('tv_clips', 'ix_tv_clips_trgm', "transcript_text gin_trgm_ops"),
    ]

    if is_postgres:
        for tbl, idx_name, expr in gin_specs:
            if not inspector.has_table(tbl):
                continue
            existing_indexes = {i['name']: i for i in inspector.get_indexes(tbl)}
            if idx_name not in existing_indexes:
                op.execute(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {tbl} USING gin ({expr});")
                record_ownership_claim(
                    bind,
                    revision='004_text_search_and_extraction',
                    revision_order=400,
                    object_type='index',
                    parent_object=tbl,
                    object_name=idx_name,
                    lifecycle_status='created',
                )
            else:
                # Check access method compatibility
                am_row = bind.execute(sa.text("""
                    SELECT am.amname 
                    FROM pg_class i 
                    JOIN pg_am am ON am.oid = i.relam 
                    JOIN pg_namespace n ON n.oid = i.relnamespace 
                    WHERE n.nspname = 'public' AND i.relname = :idx_name;
                """), {"idx_name": idx_name}).fetchone()
                if am_row and am_row[0] != 'gin':
                    raise RuntimeError(
                        f"Incompatible index '{idx_name}' already exists on '{tbl}' with access method '{am_row[0]}'. "
                        "Migration 004 requires a GIN index. Cannot proceed without operator resolution."
                    )
                record_ownership_claim(
                    bind,
                    revision='004_text_search_and_extraction',
                    revision_order=400,
                    object_type='index',
                    parent_object=tbl,
                    object_name=idx_name,
                    lifecycle_status='adopted',
                )


def downgrade() -> None:
    bind = op.get_bind()
    is_postgres = bind.dialect.name == "postgresql"
    inspector = sa.inspect(bind)

    ensure_ledger_tables(bind)
    log_migration_telemetry("MIGRATION_START", "004_text_search_and_extraction", "DOWNGRADE_STARTED")

    gin_indexes = [
        ('tv_clips', 'ix_tv_clips_trgm'),
        ('tv_clips', 'ix_tv_clips_fts'),
        ('transcript_segments', 'ix_transcript_segments_trgm'),
        ('transcript_segments', 'ix_transcript_segments_fts'),
        ('clippings', 'ix_clippings_trgm'),
        ('clippings', 'ix_clippings_fts'),
        ('fact_check_tickets', 'ix_fact_check_tickets_trgm'),
        ('fact_check_tickets', 'ix_fact_check_tickets_fts'),
        ('normalized_records', 'ix_normalized_records_trgm'),
        ('normalized_records', 'ix_normalized_records_fts'),
        ('media_events', 'ix_media_events_trgm'),
        ('media_events', 'ix_media_events_fts'),
    ]

    if is_postgres:
        for tbl, idx_name in gin_indexes:
            claim = get_active_claim(bind, 'index', idx_name, parent_object=tbl)
            status = claim['lifecycle_status'] if claim else 'unknown'
            if status == 'created':
                op.execute(f"DROP INDEX IF EXISTS {idx_name};")
                revert_ownership_claim(bind, '004_text_search_and_extraction', 'index', idx_name, 'DOWNGRADE_DROP', parent_object=tbl)
            else:
                # Preserve adopted or unknown indexes
                revert_ownership_claim(bind, '004_text_search_and_extraction', 'index', idx_name, 'DOWNGRADE_PRESERVE', parent_object=tbl)

    # Extraction tables: Zero-Drop default policy
    for tbl in ['extraction_checkpoints', 'extracted_relations', 'entity_mentions', 'extracted_entities']:
        if not inspector.has_table(tbl):
            continue
        claim = get_active_claim(bind, 'table', tbl)
        status = claim['lifecycle_status'] if claim else 'unknown'
        if status == 'created':
            # Check explicit destruction authorization token
            if verify_destruction_authorization(bind, '003_meeting_changes_foundation', f"public.table..{tbl}"):
                op.drop_table(tbl)
                revert_ownership_claim(bind, '004_text_search_and_extraction', 'table', tbl, 'DOWNGRADE_DROP')
            else:
                # Zero-drop default preservation
                revert_ownership_claim(bind, '004_text_search_and_extraction', 'table', tbl, 'DOWNGRADE_PRESERVE')
        else:
            # Preserved adopted or unknown tables
            revert_ownership_claim(bind, '004_text_search_and_extraction', 'table', tbl, 'DOWNGRADE_PRESERVE')
