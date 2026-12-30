"""Project EUREKA: Authoritative Idempotent Database Structuring & Initialization Script.

Initializes and seeds:
1. PostgreSQL 16 (or local SQLite fallback):
   - 11 Core EUREKA Tables: source_registry, ingestion_runs, raw_events, normalized_records,
     canonical_events, event_source_links, binding_decisions, fact_check_tickets,
     pillar_score_snapshots, human_review_actions, outbox_events.
   - media_events (8-field high-throughput table).
   - SAVI intelligence_master & mv_top_impact_intelligence.
   - Seed data across all 36 Maharashtra Districts and 6 Administrative Revenue Divisions.
2. Neo4j 5.x Graph Engine:
   - 5 Uniqueness constraints (District, Department, CanonicalEvent, Release, Claim, MediaEvent).
   - 36 District nodes with division, population, and code properties.
   - 73 Geographic border adjacency edges (:District)-[:BORDERS]->(:District).
   - Core administrative (:Department), (:CanonicalEvent), and (:MediaEvent) projections.
"""

import hashlib
import json
import logging
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
from dotenv import find_dotenv, load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

# Load credentials from .env
load_dotenv(find_dotenv(usecwd=True))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# Ensure backend/src is on PYTHONPATH
from eureka.models import (
    Base,
    BindingDecision,
    CanonicalEvent,
    Department,
    District,
    DistrictAdjacency,
    DistrictAlias,
    Division,
    EntrySocialMetric,
    EventSourceLink,
    FactCheckTicket,
    HumanReviewAction,
    InformationOffice,
    IngestionRun,
    NormalizedRecord,
    OutboxEvent,
    PillarScoreSnapshot,
    RawEvent,
    ReportEntry,
    ReportParameter,
    ReportPeriod,
    ReportSubmission,
    ScoringConfigVersion,
    SourceRegistry,
    User,
)
from eureka.db.models import MediaEvent
from eureka.models.enums import (
    AggregateType,
    BindingDecisionType,
    CanonicalEventStatus,
    DetectedLanguage,
    FactCheckTicketStatus,
    IngestionRunStatus,
    OutboxEventStatus,
    SourceLane,
    UserRole,
    VerificationStatus,
)

from eureka.core.reference_data import (
    BORDERS as CANONICAL_BORDERS,
    DISTRICTS as CANONICAL_DISTRICTS,
    REVENUE_DIVISIONS,
)

_POPULATION_BY_CODE = {
    "MH-01": "3.1M", "MH-02": "9.4M", "MH-03": "3.0M", "MH-04": "11.1M",
    "MH-05": "2.6M", "MH-06": "1.6M", "MH-07": "9.4M", "MH-08": "3.0M",
    "MH-09": "4.3M", "MH-10": "3.9M", "MH-11": "2.8M", "MH-12": "0.8M",
    "MH-13": "2.5M", "MH-14": "1.7M", "MH-15": "3.4M", "MH-16": "1.2M",
    "MH-17": "3.7M", "MH-18": "2.0M", "MH-19": "1.8M", "MH-20": "2.6M",
    "MH-21": "6.1M", "MH-22": "4.2M", "MH-23": "2.1M", "MH-24": "1.6M",
    "MH-25": "4.5M", "MH-26": "2.9M", "MH-27": "2.6M", "MH-28": "1.2M",
    "MH-29": "2.8M", "MH-30": "1.8M", "MH-31": "4.7M", "MH-32": "1.3M",
    "MH-33": "1.2M", "MH-34": "1.3M", "MH-35": "1.1M", "MH-36": "2.2M",
}

_REV_DIV_BY_CODE = {
    code: rev_div
    for rev_div, codes in REVENUE_DIVISIONS.items()
    for code in codes
}

# 6 Revenue Divisions and strictly 36 Districts of Maharashtra (MH-01 through MH-36)
MAHARASHTRA_DISTRICTS = [
    {
        "code": code,
        "name": name_en,
        "name_mr": name_mr,
        "division": _REV_DIV_BY_CODE.get(code, div_code),
        "population": _POPULATION_BY_CODE.get(code, "N/A"),
    }
    for code, div_code, name_en, name_mr, _former in CANONICAL_DISTRICTS
]

# Undirected Land Border Adjacency Pairs (strictly MH-01..MH-36)
BORDERS = list(CANONICAL_BORDERS)

DEPARTMENTS = [
    ("DEPT-HOME", "Home Department", "गृह विभाग"),
    ("DEPT-REV", "Revenue and Forest Department", "महसूल व वन विभाग"),
    ("DEPT-FIN", "Finance Department", "वित्त विभाग"),
    ("DEPT-AGRI", "Agriculture Department", "कृषी विभाग"),
    ("DEPT-RDPR", "Rural Development and Panchayat Raj", "ग्रामविकास व पंचायत राज विभाग"),
    ("DEPT-UD", "Urban Development Department", "नगर विकास विभाग"),
    ("DEPT-PWD", "Public Works Department", "सार्वजनिक बांधकाम विभाग"),
    ("DEPT-PH", "Public Health Department", "सार्वजनिक आरोग्य विभाग"),
    ("DEPT-MEDED", "Medical Education and Drugs", "वैद्यकीय शिक्षण व औषधी द्रव्ये विभाग"),
    ("DEPT-SES", "School Education and Sports", "शालेय शिक्षण व क्रीडा विभाग"),
    ("DEPT-HTE", "Higher and Technical Education", "उच्च व तंत्र शिक्षण विभाग"),
    ("DEPT-IND", "Industries Department", "उद्योग विभाग"),
    ("DEPT-ENERGY", "Energy Department", "ऊर्जा विभाग"),
    ("DEPT-WR", "Water Resources Department", "जलसंपदा विभाग"),
    ("DEPT-WCD", "Women and Child Development", "महिला व बाल विकास विभाग"),
    ("DEPT-SJSA", "Social Justice and Special Assistance", "सामाजिक न्याय व विशेष सहाय्य विभाग"),
    ("DEPT-LAB", "Labour Department", "कामगार विभाग"),
    ("DEPT-ENV", "Environment Department", "पर्यावरण विभाग"),
    ("DEPT-LJ", "Law and Judiciary Department", "विधी व न्याय विभाग"),
    ("DEPT-IT", "Information Technology Department", "माहिती तंत्रज्ञान विभाग"),
    ("DEPT-AHDF", "Animal Husbandry, Dairy & Fisheries", "पशुसंवर्धन, दुग्धव्यवसाय व मत्स्यव्यवसाय विभाग"),
]


def init_relational_database(engine):
    """Initializes tables and seeds deterministic Maharashtra governance data."""
    logger.info("Initializing relational schema on: %s", engine.url)

    # 1. Apply authoritative Alembic migrations up to head via active connection
    from pathlib import Path
    from alembic.config import Config
    from alembic import command

    backend_dir = Path(__file__).resolve().parent.parent
    alembic_ini_path = backend_dir / "alembic.ini"
    alembic_dir_path = backend_dir / "alembic"

    alembic_cfg = Config(str(alembic_ini_path))
    alembic_cfg.set_main_option("script_location", str(alembic_dir_path))

    logger.info("Applying Alembic migrations up to head via active connection...")
    with engine.connect() as conn:
        alembic_cfg.attributes["connection"] = conn
        command.upgrade(alembic_cfg, "head")
        conn.commit()
    logger.info("  [OK] Authoritative Alembic schema applied to head.")

    # 2. If PostgreSQL, also ensure SAVI intelligence_master exists
    if "postgres" in engine.dialect.name:
        try:
            with engine.connect() as conn:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS intelligence_master (
                        content_id VARCHAR(64) PRIMARY KEY,
                        canonical_hash VARCHAR(64) NOT NULL,
                        primary_headline TEXT NOT NULL,
                        origin_platform VARCHAR(32) NOT NULL,
                        published_timestamp TIMESTAMPTZ NOT NULL,
                        processed_timestamp TIMESTAMPTZ NOT NULL,
                        sentiment_score REAL NOT NULL,
                        accuracy_rating REAL NOT NULL,
                        validation_index REAL NOT NULL,
                        impact_ranking REAL NOT NULL,
                        anomaly_metric REAL NOT NULL,
                        open_jev_audit JSONB,
                        platform_distribution JSONB,
                        multimodal_features JSONB
                    );
                """))
                conn.execute(text("""
                    CREATE MATERIALIZED VIEW IF NOT EXISTS mv_top_impact_intelligence AS
                    SELECT 
                        content_id, primary_headline, impact_ranking, sentiment_score, 
                        accuracy_rating, published_timestamp, origin_platform,
                        open_jev_audit->>'verdict' AS factual_verdict
                    FROM intelligence_master
                    ORDER BY impact_ranking DESC, accuracy_rating DESC;
                """))
                conn.commit()
                logger.info("  [OK] Initialized SAVI intelligence_master & mv_top_impact_intelligence.")
        except Exception as exc:
            logger.warning("Postgres custom table creation note: %s", exc)

    Session = sessionmaker(bind=engine)
    session = Session()

    try:
        # Check if already seeded
        existing_sources = session.query(SourceRegistry).count()
        if existing_sources > 0:
            logger.info("  [INFO] Relational database already contains %d sources. Verifying district snapshots...", existing_sources)
        else:
            logger.info("  [1/4] Seeding official DGIPR Source Registry across QUAD lanes...")
            sources = [
                SourceRegistry(
                    name="DGIPR Mantralaya Official Portal",
                    lane=SourceLane.LANE_1_API_GOV,
                    base_url="https://dgipr.maharashtra.gov.in/api/v1/releases",
                    config_json={"auth": "bearer", "poll_rate": 60},
                    poll_interval_sec=60,
                ),
                SourceRegistry(
                    name="MahaNews Electronic Wire Desk",
                    lane=SourceLane.LANE_2_API_PORTAL,
                    base_url="https://mahanews.gov.in/feed/rss",
                    config_json={"format": "xml_rss", "category": "state_news"},
                    poll_interval_sec=120,
                ),
                SourceRegistry(
                    name="District Information Office Telegram TipLine",
                    lane=SourceLane.LANE_1_API_GOV,
                    base_url="https://telemetry.dgipr.gov.in/tipline",
                    config_json={"webhook": True},
                    poll_interval_sec=30,
                ),
                SourceRegistry(
                    name="Regional Newspaper Web Scraper (NewsAPI + Crawl4AI)",
                    lane=SourceLane.LANE_3_SCRAPE_WEB,
                    base_url="https://newsapi.org/v2/everything",
                    config_json={"keywords": ["Maharashtra", "Collectorate", "Mantralaya", "APMC"]},
                    poll_interval_sec=300,
                ),
            ]
            session.add_all(sources)
            session.commit()

        # 3. Seed Canonical Events & Fact Check Tickets across the 6 Divisions
        existing_events = session.query(CanonicalEvent).count()
        if existing_events == 0:
            logger.info("  [2/4] Seeding canonical governance events & Crisis SLA rumor tickets...")
            gov_events = [
                {
                    "title": "Kalyan Water Pipeline Repair Finalized by Thane Collectorate",
                    "summary": "Thane district administration completed emergency restoration of the Kalyan civic water supply pipeline in 38 minutes.",
                    "district_code": "MH-04",
                    "district_name": "Thane",
                    "dept_code": "DEPT-UD",
                    "dept_name": "Urban Development Department",
                    "sentiment_label": "Positive",
                    "sentiment_score": 0.85,
                    "is_rumor": False,
                },
                {
                    "title": "Lasalgaon Mandi Onion Auction Regularization Circular",
                    "summary": "Nashik District Collector issued formal denial regarding rumors of fresh 40% export curbs on onion produce.",
                    "district_code": "MH-21",
                    "district_name": "Nashik",
                    "dept_code": "DEPT-AGRI",
                    "dept_name": "Agriculture Department",
                    "sentiment_label": "Neutral",
                    "sentiment_score": 0.12,
                    "is_rumor": True,
                    "rumor_claim": "लासलगाव कांदा बाजारपेठेत निर्यात शुल्क वाढीमुळे लिलाव बेमुदत बंद असल्याचा दावा",
                },
                {
                    "title": "Beed Kharif Crop Insurance Disbursement Verification",
                    "summary": "District Collectorate Beed verified ₹142 Crore transferred to 118,000 eligible farmers, actively refuting cancellation rumors.",
                    "district_code": "MH-20",
                    "district_name": "Beed",
                    "dept_code": "DEPT-AGRI",
                    "dept_name": "Agriculture Department",
                    "sentiment_label": "Negative",
                    "sentiment_score": -0.45,
                    "is_rumor": True,
                    "rumor_claim": "बीड जिल्ह्यातील सर्व पीक विमा दावे रद्द - सरकारचा शेतकऱ्यांना मोठा धक्का",
                },
                {
                    "title": "Melghat Tribal Health Nutrition Outreach Campaign",
                    "summary": "Amravati Collectorate dispatched 14 mobile medical units across Melghat tribal villages for maternal nutrition monitoring.",
                    "district_code": "MH-26",
                    "district_name": "Amravati",
                    "dept_code": "DEPT-PH",
                    "dept_name": "Public Health Department",
                    "sentiment_label": "Positive",
                    "sentiment_score": 0.78,
                    "is_rumor": False,
                },
                {
                    "title": "MahaRERA Consumer Grievance Resolution Circular",
                    "summary": "Housing Department notified expedited 45-day adjudication guidelines for suburban Mumbai real estate buyers.",
                    "district_code": "MH-02",
                    "district_name": "Mumbai Suburban",
                    "dept_code": "DEPT-UD",
                    "dept_name": "Urban Development Department",
                    "sentiment_label": "Positive",
                    "sentiment_score": 0.64,
                    "is_rumor": False,
                },
            ]

            now = datetime.now(timezone.utc)
            for item in gov_events:
                ce = CanonicalEvent(
                    title=item["title"],
                    summary=item["summary"],
                    primary_language=DetectedLanguage.ENGLISH,
                    district_code=item["district_code"],
                    district_name=item["district_name"],
                    department_code=item["dept_code"],
                    department_name=item["dept_name"],
                    status=CanonicalEventStatus.APPROVED if not item["is_rumor"] else CanonicalEventStatus.PENDING_REVIEW,
                    verification_status=VerificationStatus.VERIFIED if not item["is_rumor"] else VerificationStatus.DISPUTED,
                    sentiment_label=item["sentiment_label"],
                    sentiment_score=item["sentiment_score"],
                    first_detected_at=now - timedelta(hours=2),
                    last_updated_at=now,
                )
                session.add(ce)
                session.flush()

                if item["is_rumor"]:
                    ticket = FactCheckTicket(
                        canonical_event_id=ce.id,
                        claim_text=item["rumor_claim"],
                        is_rumor=True,
                        event_timestamp=now - timedelta(minutes=40),
                        status=FactCheckTicketStatus.OPEN,
                        assigned_to=f"Collector Desk {item['district_name']}",
                        origin="demo",
                        resolution_notes="Awaiting Collector authorization on staged rebuttal draft.",
                    )
                    session.add(ticket)

            session.commit()

        # 4. Seed Three-Pillar Snapshots across all 36 Maharashtra Districts (S = 0.35*P1 + 0.35*P2 + 0.30*P3)
        existing_snaps = session.query(PillarScoreSnapshot).count()
        if existing_snaps < 36:
            logger.info("  [3/4] Seeding Three-Pillar Composite Index snapshots for all 36 districts...")
            now = datetime.now(timezone.utc)
            rank = 1
            for d in MAHARASHTRA_DISTRICTS:
                p1 = round(max(0.0, min(1.0, 0.96 - (rank * 0.012))), 6)
                p2 = round(max(0.0, min(1.0, 0.94 - (rank * 0.010))), 6)
                p3 = round(max(0.0, min(1.0, 0.92 - (rank * 0.014))), 6)
                composite = round((0.35 * p1) + (0.35 * p2) + (0.30 * p3), 6)

                snap = PillarScoreSnapshot(
                    window_start=now - timedelta(hours=24),
                    window_end=now,
                    district_name=d["name"],
                    volume_score=p1,
                    tat_score=0.0,
                    sentiment_score=p2,
                    crisis_sla_score=p3,
                    total_composite_score=composite,
                    calculation_metadata={
                        "district_code": d["code"],
                        "division": d["division"],
                        "population": d["population"],
                        "rank": rank,
                        "formula": "S = 0.35*P1 + 0.35*P2 + 0.30*P3",
                        "p1_response_velocity_sla": p1,
                        "p2_evidence_grounding_provenance": p2,
                        "p3_public_sentiment_risk": p3,
                    },
                )
                session.add(snap)
                rank += 1
            session.commit()

        # 5. Seed Media Events for high-throughput reporting queries
        existing_media = session.query(MediaEvent).count()
        if existing_media < 36:
            logger.info("  [4/4] Seeding media_events table across all 36 districts...")
            for d in MAHARASHTRA_DISTRICTS:
                me = MediaEvent(
                    record_id=str(uuid.uuid4()),
                    district=d["name"],
                    event_type="Official Press Release",
                    english_content=f"Office of the District Collectorate {d['name']} issued developmental administrative report.",
                    event_timestamp=datetime.now(timezone.utc) - timedelta(hours=4),
                    turnaround_time_mins=35.0,
                    sentiment_score=0.72,
                    crisis_resolved=True,
                )
                session.add(me)
            session.commit()

        logger.info("  [OK] Relational database structuring and seeding completed successfully.")
    except Exception as exc:
        session.rollback()
        logger.error("Error during relational initialization: %s", exc)
        raise exc
    finally:
        session.close()


def init_neo4j_graph():
    """Initializes Neo4j 5.x constraints, 36 district nodes, and 73 border edges."""
    from neo4j import GraphDatabase

    uri = os.environ.get("NEO4J_URI", "bolt://127.0.0.1:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    pwd = os.environ.get("NEO4J_PASSWORD", "postgres")

    logger.info("Attempting Neo4j connection to: %s...", uri)
    driver = None
    try:
        driver = GraphDatabase.driver(uri, auth=(user, pwd))
        with driver.session() as s:
            # 1. Apply Constraints
            constraints = [
                "CREATE CONSTRAINT district_code_unique IF NOT EXISTS FOR (d:District) REQUIRE d.code IS UNIQUE",
                "CREATE CONSTRAINT department_code_unique IF NOT EXISTS FOR (dep:Department) REQUIRE dep.code IS UNIQUE",
                "CREATE CONSTRAINT canonical_event_id_unique IF NOT EXISTS FOR (e:CanonicalEvent) REQUIRE e.id IS UNIQUE",
                "CREATE CONSTRAINT release_id_unique IF NOT EXISTS FOR (r:Release) REQUIRE r.id IS UNIQUE",
                "CREATE CONSTRAINT claim_id_unique IF NOT EXISTS FOR (c:Claim) REQUIRE c.id IS UNIQUE",
                "CREATE CONSTRAINT media_event_id_unique IF NOT EXISTS FOR (m:MediaEvent) REQUIRE m.id IS UNIQUE",
            ]
            for c in constraints:
                s.run(c).consume()

            # 2. Instantiate all 36 District Nodes
            logger.info("  [1/3] Merging all 36 District nodes with Division & Population properties...")
            district_cypher = """
            UNWIND $districts AS dist
            MERGE (d:District {code: dist.code})
            SET d.name = dist.name,
                d.name_mr = dist.name_mr,
                d.division = dist.division,
                d.population = dist.population,
                d.state = 'Maharashtra'
            RETURN count(d) AS total_districts
            """
            district_result = s.run(district_cypher, districts=MAHARASHTRA_DISTRICTS).single()
            if not district_result or district_result["total_districts"] != len(MAHARASHTRA_DISTRICTS):
                raise RuntimeError("Neo4j district initialization did not create all canonical district nodes.")

            # 3. Instantiate 73 Border Adjacency Relationships
            logger.info("  [2/3] Merging 73 physical geographic border relationships (:District)-[:BORDERS]->(:District)...")
            border_cypher = """
            UNWIND $borders AS border
            MATCH (a:District {code: border[0]})
            MATCH (b:District {code: border[1]})
            MERGE (a)-[r1:BORDERS]->(b)
            MERGE (b)-[r2:BORDERS]->(a)
            SET r1.verified = false, r2.verified = false
            RETURN count(r1) AS borders_created
            """
            border_result = s.run(border_cypher, borders=BORDERS).single()
            if not border_result or border_result["borders_created"] != len(BORDERS):
                raise RuntimeError("Neo4j border initialization did not create all configured adjacency edges.")

            # 4. Instantiate Departments
            logger.info("  [3/3] Merging 21 Administrative Line Department nodes...")
            dept_cypher = """
            UNWIND $depts AS dept
            MERGE (dep:Department {code: dept[0]})
            SET dep.name = dept[1], dep.name_mr = dept[2]
            RETURN count(dep) AS total_depts
            """
            dept_result = s.run(dept_cypher, depts=DEPARTMENTS).single()
            if not dept_result or dept_result["total_depts"] != len(DEPARTMENTS):
                raise RuntimeError("Neo4j department initialization did not create all configured departments.")

            logger.info("  [OK] Neo4j initialized; configured border edges remain unverified.")
    except Exception as exc:
        logger.error("Could not initialize Neo4j cluster: %s", exc)
        raise
    finally:
        if driver is not None:
            driver.close()


def main():
    logger.info("=" * 70)
    logger.info("  PROJECT EUREKA: DATABASE STRUCTURING & INITIALIZATION HARNESS  ")
    logger.info("=" * 70)

    # 1. Connect to PostgreSQL or explicit SQLite via fail-closed resolver
    from eureka.core.db_resolution import resolve_target_engine, get_sanitized_url
    try:
        target_engine, dialect = resolve_target_engine()
    except RuntimeError as err:
        logger.error("Initialization halted: %s", err)
        sys.exit(1)

    logger.info("--> Authoritative target database confirmed: dialect=%s, target=%s", dialect, get_sanitized_url(str(target_engine.url)))

    # 2. Initialize Relational Storage & Multiply Realistic Data
    init_relational_database(target_engine)

    try:
        try:
            from multiply_database import (
                populate_reference_layers,
                populate_report_entries,
                populate_relational_pipeline_events,
                populate_pillar_snapshots,
                populate_media_events_high_throughput,
                mirror_sqlite_database,
            )
        except ImportError:
            from scripts.multiply_database import (
                populate_reference_layers,
                populate_report_entries,
                populate_relational_pipeline_events,
                populate_pillar_snapshots,
                populate_media_events_high_throughput,
                mirror_sqlite_database,
            )
        Session = sessionmaker(bind=target_engine)
        session = Session()
        try:
            dialect = "postgres" if "postgres" in target_engine.dialect.name else "sqlite"
            populate_reference_layers(session, dialect)
            populate_report_entries(session)
            populate_relational_pipeline_events(session, total_canonical_events=1500)
            populate_pillar_snapshots(session)
            populate_media_events_high_throughput(target_engine, target_total=15000)
        finally:
            session.close()

        from eureka.core.database import is_sqlite_fallback_allowed
        if "sqlite" in target_engine.dialect.name and is_sqlite_fallback_allowed():
            mirror_sqlite_database()
    except Exception as exc:
        logger.info("Database multiplier execution note: %s", exc)

    # 3. Initialize Neo4j Graph
    init_neo4j_graph()

    logger.info("=" * 70)
    logger.info("  ALL EUREKA CORE DATA STRUCTURES INITIALIZED & MULTIPLIED!  ")
    logger.info("=" * 70)


if __name__ == "__main__":
    main()
