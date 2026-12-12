#!/usr/bin/env python3
"""Project EUREKA / DGIPR Command Center: Standalone Demo Dashboard Seeder.

Idempotently seeds synthetic governance and media-monitoring records across all 36
Maharashtra districts for the Meeting Changes data foundation tables:
1. TickerItem: 14 statewide broadcast bulletins (ALERT, HEADLINE, ANNOUNCEMENT)
2. DistrictPosition: All 10 PositionCategory values per district (360 total)
3. SchemeHoarding: 3 active field publicity hoardings per district (108 total)
4. Clipping: 4 press clippings per district (144 total)
5. SocialPost: 4 social media listening posts per district (144 total)
6. TvClip: 2 broadcast TV monitoring clips per district (72 total)

Usage:
    python scripts/seed_demo_dashboard.py [--force]
"""

from __future__ import annotations

import logging
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

# Ensure backend/src is importable whether invoked from backend/ or repository root.
BACKEND_DIR = Path(__file__).resolve().parent.parent
BACKEND_SRC = BACKEND_DIR / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from eureka.core.config import get_settings
from eureka.core.database import is_sqlite_fallback_allowed
from eureka.core.reference_data import DISTRICTS
from eureka.models.base import Base
from eureka.models.entities import (
    Clipping,
    DistrictPosition,
    SchemeHoarding,
    SocialPost,
    TickerItem,
    TvClip,
)
from eureka.models.enums import PositionCategory, TickerKind

logger = logging.getLogger("eureka.scripts.seed_demo_dashboard")

FIRST_NAMES_M = [
    "Anand", "Ramesh", "Vikram", "Sunil", "Suresh", "Prakash", "Sachin", "Vijay",
    "Nitin", "Mahesh", "Ganesh", "Ashok", "Sanjay", "Dattatray", "Pradeep", "Hemant",
]
FIRST_NAMES_F = [
    "Pooja", "Snehal", "Anita", "Sunita", "Swati", "Rashmi", "Kavita", "Archana",
    "Meena", "Shilpa", "Deepali", "Neeta", "Manasi", "Pradnya", "Supriya", "Vidya",
]
LAST_NAMES = [
    "Deshmukh", "Patil", "Kadam", "Shinde", "Jadhav", "More", "Pawar", "Chavan",
    "Gaikwad", "Thorat", "Bhosale", "Kulkarni", "Deshpande", "Salunkhe", "Mane", "Wagh",
]

DISTRICT_COORDS = {
    "MH-01": (18.96, 72.82),  # Mumbai City
    "MH-02": (19.08, 72.88),  # Mumbai Suburban
    "MH-03": (19.70, 72.77),  # Palghar
    "MH-04": (19.20, 72.97),  # Thane
    "MH-05": (18.64, 72.88),  # Raigad
    "MH-06": (16.99, 73.30),  # Ratnagiri
    "MH-07": (18.52, 73.86),  # Pune
    "MH-08": (17.68, 74.02),  # Satara
    "MH-09": (17.66, 75.91),  # Solapur
    "MH-10": (16.70, 74.24),  # Kolhapur
    "MH-11": (16.85, 74.57),  # Sangli
    "MH-12": (16.01, 73.69),  # Sindhudurg
    "MH-13": (18.40, 76.58),  # Latur
    "MH-14": (18.18, 76.04),  # Dharashiv
    "MH-15": (19.15, 77.32),  # Nanded
    "MH-16": (19.72, 77.15),  # Hingoli
    "MH-17": (19.88, 75.34),  # Chhatrapati Sambhajinagar
    "MH-18": (19.84, 75.88),  # Jalna
    "MH-19": (19.27, 76.77),  # Parbhani
    "MH-20": (18.99, 75.76),  # Beed
    "MH-21": (20.00, 73.79),  # Nashik
    "MH-22": (21.00, 75.57),  # Jalgaon
    "MH-23": (20.90, 74.77),  # Dhule
    "MH-24": (21.37, 74.24),  # Nandurbar
    "MH-25": (19.09, 74.74),  # Ahilyanagar
    "MH-26": (20.93, 77.75),  # Amravati
    "MH-27": (20.53, 76.18),  # Buldhana
    "MH-28": (20.11, 77.13),  # Washim
    "MH-29": (20.39, 78.12),  # Yavatmal
    "MH-30": (20.71, 77.00),  # Akola
    "MH-31": (21.15, 79.09),  # Nagpur
    "MH-32": (20.74, 78.60),  # Wardha
    "MH-33": (21.17, 79.65),  # Bhandara
    "MH-34": (21.46, 80.19),  # Gondia
    "MH-35": (20.18, 80.00),  # Gadchiroli
    "MH-36": (19.96, 79.30),  # Chandrapur
}

SCHEMES = [
    {
        "en": "Mukhyamantri Majhi Ladki Bahin Yojana",
        "mr": "मुख्यमंत्री माझी लाडकी बहीण योजना",
        "dept": "WCD",
        "ann_en": "Monthly financial assistance of Rs. 1,500 transferred directly to eligible women beneficiaries across Maharashtra.",
        "ann_mr": "महाराष्ट्रातील पात्र महिलांच्या आधार लिंक बँक खात्यात दरमहा ₹१,५०० थेट आर्थिक साहाय्य जमा.",
    },
    {
        "en": "Maha Agri Solar Feeder Scheme (Mukhyamantri Saur Krushi Vahini 2.0)",
        "mr": "मुख्यमंत्री सौर कृषी वाहिनी योजना २.०",
        "dept": "ENERGY",
        "ann_en": "Daytime reliable solar power for agricultural water pumps; empowering Maharashtra farmers with green energy.",
        "ann_mr": "शेतकऱ्यांना दिवसा खात्रीशीर वीजपुरवठा; सौर ऊर्जेवर आधारित कृषी पंपांचे जाळे राज्यभर विस्तारत.",
    },
    {
        "en": "Hinduhridaysamrat Balasaheb Thackeray Aapla Davakhana",
        "mr": "हिंदूहृदयसम्राट बाळासाहेब ठाकरे आपला दवाखाना",
        "dept": "HEALTH",
        "ann_en": "Free medical consultations, essential diagnostic tests, and generic medicines near your doorstep.",
        "ann_mr": "नागरिकांना घराशेजारी मोफत वैद्यकीय तपासणी, मूलभूत निदान चाचण्या आणि औषधोपचार उपलब्ध.",
    },
    {
        "en": "Jalyukt Shivar Abhiyan 2.0",
        "mr": "जलयुक्त शिवार अभियान २.०",
        "dept": "WATER",
        "ann_en": "Decentralized water conservation and groundwater recharge works across drought-prone villages.",
        "ann_mr": "टंचाईमुक्त महाराष्ट्रासाठी विकेंद्रित जलसंधारण आणि भूजल पुनर्भरण कामांना गती.",
    },
    {
        "en": "Lek Ladki Yojana (Empowering the Girl Child)",
        "mr": "लेक लाडकी योजना (मुलींचे सक्षमीकरण)",
        "dept": "WCD",
        "ann_en": "Financial support at birth, school admissions, and upon reaching 18 years to promote girl education.",
        "ann_mr": "मुलींच्या जन्मापासून ते वयाच्या १८ व्या वर्षापर्यंत टप्प्याटप्प्याने आर्थिक अनुदान व शिक्षण प्रोत्साहन.",
    },
]

NEWSPAPERS = ["Lokmat", "Sakal", "Maharashtra Times", "Pudhari", "Loksatta", "Divya Marathi"]
CHANNELS = ["ABP Majha", "Zee 24 Taas", "TV9 Marathi", "News18 Lokmat", "Saam TV"]
PROGRAMMES = ["Maha News Bulletin", "Maharashtra Desh", "Jilhyacha Aawaj", "Vishesh Khabar", "Ground Report 360"]


def normalize_database_url(raw_url: str) -> str:
    """Normalize PostgreSQL and SQLite DSNs for synchronous SQLAlchemy + psycopg."""
    url = raw_url.strip()
    if url.startswith("sqlite+aiosqlite://"):
        return url.replace("sqlite+aiosqlite://", "sqlite://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql+psycopg2://"):
        return url.replace("postgresql+psycopg2://", "postgresql+psycopg://", 1)
    return url


def _resolve_engine() -> Engine:
    """Resolve database engine from get_settings(), normalizing PostgreSQL URLs to psycopg."""
    settings = get_settings()
    raw_url = (settings.DATABASE_URL or "").strip()
    if not raw_url:
        raw_url = (
            f"postgresql+psycopg://{settings.POSTGRES_USER}:{settings.POSTGRES_PASSWORD}@"
            f"{settings.POSTGRES_HOST}:{settings.POSTGRES_PORT}/{settings.POSTGRES_DB}"
        )

    db_url = normalize_database_url(raw_url)
    if db_url.startswith("sqlite"):
        return create_engine(db_url, connect_args={"check_same_thread": False})

    # Attempt primary normalized postgresql+psycopg:// connection first.
    last_exc: Optional[Exception] = None
    candidate_urls = [db_url]
    if "+psycopg://" in db_url:
        candidate_urls.append(db_url.replace("+psycopg://", "+psycopg2://", 1))

    for candidate in candidate_urls:
        try:
            engine = create_engine(candidate, pool_pre_ping=True)
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return engine
        except Exception as exc:
            last_exc = exc

    if is_sqlite_fallback_allowed():
        sqlite_path = BACKEND_DIR / "eureka.db"
        logger.warning(
            "PostgreSQL unreachable during demo seeding (%s); using local SQLite at %s",
            last_exc,
            sqlite_path,
        )
        return create_engine(
            f"sqlite:///{sqlite_path.as_posix()}",
            connect_args={"check_same_thread": False},
        )

    raise RuntimeError(f"Unable to connect to configured database for seeding: {last_exc}")


def _build_district_positions(
    d_code: str,
    name_en: str,
    name_mr: str,
    now: datetime,
) -> list[DistrictPosition]:
    """Generate all 10 PositionCategory entries for a district."""
    code_num = int(d_code.split("-")[1])
    rand = random.Random(code_num * 100)
    created_at = now - timedelta(days=60)

    def pick_name(male_only: bool = False) -> str:
        pool = FIRST_NAMES_M if male_only else (FIRST_NAMES_M + FIRST_NAMES_F)
        return f"{rand.choice(pool)} {rand.choice(LAST_NAMES)}"

    specs = [
        (
            f"POS-{d_code}-MIN",
            PositionCategory.MINISTER.value,
            f"Guardian Minister ({name_en})",
            f"पालकमंत्री ({name_mr})",
            pick_name(male_only=True),
            "Chairing District Planning Committee (DPC), state welfare scheme oversight, disaster relief coordination.",
            "जिल्हा नियोजन समिती (DPC) चे अध्यक्षपद, शासकीय कल्याणकारी योजनांचा आढावा, आपत्कालीन मदत व पुनर्वसन समन्वय.",
            f"+91 22 2202 {rand.randint(1000, 9999)}",
            f"guardian.minister.{d_code.lower()}@sample-maha.gov.in",
        ),
        (
            f"POS-{d_code}-MP",
            PositionCategory.MP.value,
            f"Member of Parliament (Lok Sabha - {name_en})",
            f"खासदार (लोकसभा - {name_mr})",
            pick_name(),
            "Parliamentary constituency representation, DISHA committee co-chair, central infrastructure oversight.",
            "मतदारसंघाचे संसदेत प्रतिनिधित्व, दिशा (DISHA) समिती समन्वय, केंद्र पुरस्कृत योजनांचे संनियंत्रण.",
            f"+91 11 2301 {rand.randint(1000, 9999)}",
            f"mp.{d_code.lower()}@sample-sansad.nic.in",
        ),
        (
            f"POS-{d_code}-MLA",
            PositionCategory.MLA.value,
            f"Member of Legislative Assembly ({name_en})",
            f"आमदार (विधानसभा - {name_mr})",
            pick_name(),
            "Legislative representation, constituency development funds (MLA-LAD), public grievance redressal.",
            "विधानसभेत प्रतिनिधित्व, स्थानिक विकास निधी (आमदार निधी), लोकगाऱ्हाणी निवारण.",
            f"+91 22 2281 {rand.randint(1000, 9999)}",
            f"mla.{d_code.lower()}@sample-maha.gov.in",
        ),
        (
            f"POS-{d_code}-MLC",
            PositionCategory.MLC.value,
            f"Member of Legislative Council ({name_en})",
            f"विधान परिषद सदस्य ({name_mr})",
            pick_name(),
            "Upper House regional coordination, graduates and local self-government constituency liaison.",
            "विधान परिषद क्षेत्रीय समन्वय, पदवीधर व स्थानिक स्वराज्य संस्था मतदारसंघ संपर्क.",
            f"+91 22 2282 {rand.randint(1000, 9999)}",
            f"mlc.{d_code.lower()}@sample-maha.gov.in",
        ),
        (
            f"POS-{d_code}-COL",
            PositionCategory.COLLECTOR.value,
            f"District Collector & District Magistrate ({name_en})",
            f"जिल्हाधिकारी तथा जिल्हा दंडाधिकारी ({name_mr})",
            f"Dr. {pick_name()}, IAS",
            "Executive district administration, revenue management, statutory law & order, 90-min crisis SLA sign-off.",
            "जिल्हा प्रशासन, महसूल नियंत्रण, कायदा व सुव्यवस्था, ९०-मिनिटे संकट निवारण स्वाक्षरी प्राधिकारी.",
            f"+91 {rand.randint(20, 26)} {rand.randint(220000, 229999)}",
            f"collector.{d_code.lower()}@sample-maha.gov.in",
        ),
        (
            f"POS-{d_code}-SP",
            PositionCategory.SP.value,
            f"Superintendent of Police ({name_en})",
            f"पोलीस अधीक्षक ({name_mr})",
            f"{pick_name()}, IPS",
            "District policing, cyber cell oversight, communal harmony maintenance, disinformation deterrence.",
            "जिल्ह्यातील कायदा व सुव्यवस्था, सायबर सेल संनियंत्रण, शांतता रक्षण, अफवा नियंत्रण.",
            f"+91 {rand.randint(20, 26)} {rand.randint(230000, 239999)}",
            f"sp.{d_code.lower()}@sample-mahapolice.gov.in",
        ),
        (
            f"POS-{d_code}-ZP",
            PositionCategory.ZP_CEO.value,
            f"Chief Executive Officer, Zilla Parishad ({name_en})",
            f"मुख्य कार्यकारी अधिकारी, जिल्हा परिषद ({name_mr})",
            f"{pick_name()}, IAS",
            "Rural administration, primary health centers (PHC), ZP school education, rural water & sanitation.",
            "ग्रामीण विकास, प्राथमिक आरोग्य केंद्र, जिल्हा परिषद शिक्षण, ग्रामीण पाणीपुरवठा व स्वच्छता.",
            f"+91 {rand.randint(20, 26)} {rand.randint(240000, 249999)}",
            f"ceo.zp.{d_code.lower()}@sample-maha.gov.in",
        ),
        (
            f"POS-{d_code}-MC",
            PositionCategory.MUNICIPAL.value,
            f"Municipal Commissioner ({name_en} Municipal Corporation)",
            f"महानगरपालिका आयुक्त ({name_mr} महापालिका)",
            f"{pick_name()}, IAS",
            "Urban civic governance, sanitation drives, municipal planning, town roads and drainage works.",
            "नागरी प्रशासन, शहर स्वच्छता मोहीम, नगर रचना, रस्ते व जलनिस्सारण कामे.",
            f"+91 {rand.randint(20, 26)} {rand.randint(250000, 259999)}",
            f"commissioner.mc.{d_code.lower()}@sample-maha.gov.in",
        ),
        (
            f"POS-{d_code}-DIO",
            PositionCategory.DIO.value,
            f"District Information Officer ({name_en})",
            f"जिल्हा माहिती अधिकारी ({name_mr})",
            pick_name(),
            "DGIPR district bureau head, press releases, media monitoring, rumor rebuttal dissemination.",
            "माहिती व जनसंपर्क महासंचालनालय जिल्हा प्रमुख, शासकीय प्रसिद्धीपत्रके, माध्यम संनियंत्रण, अफवा खंडन प्रसिद्धी.",
            f"+91 {rand.randint(20, 26)} {rand.randint(260000, 269999)}",
            f"dio.{d_code.lower()}@sample-dgipr.gov.in",
        ),
        (
            f"POS-{d_code}-OTH",
            PositionCategory.OTHER.value,
            f"District Disaster Management Officer ({name_en})",
            f"जिल्हा आपत्ती व्यवस्थापन अधिकारी ({name_mr})",
            pick_name(),
            "District emergency operations center coordination, monsoon alert preparedness, inter-agency response.",
            "जिल्हा आपत्ती नियंत्रण कक्ष समन्वय, मान्सून पूर्वतयारी व तात्काळ प्रतिसाद व्यवस्थापन.",
            f"+91 {rand.randint(20, 26)} {rand.randint(270000, 279999)}",
            f"ddmo.{d_code.lower()}@sample-maha.gov.in",
        ),
    ]

    return [
        DistrictPosition(
            id=pos_id,
            district_code=d_code,
            category=category,
            designation_en=des_en,
            designation_mr=des_mr,
            person_name=person_name,
            responsibilities_en=resp_en,
            responsibilities_mr=resp_mr,
            phone=phone,
            email=email,
            provenance="synthetic",
            created_at=created_at,
        )
        for pos_id, category, des_en, des_mr, person_name, resp_en, resp_mr, phone, email in specs
    ]


def seed_demo_data(force: bool = False, engine: Optional[Engine] = None) -> None:
    """Idempotently seed synthetic foundation records across all 36 Maharashtra districts."""
    if get_settings().is_production_or_staging:
        raise RuntimeError("Demo dashboard seeding is prohibited in production and staging.")

    random.seed(42)
    target_engine = engine or _resolve_engine()

    # Compatible with Alembic 001..006 (no-op on existing tables, creates missing tables in fresh test DBs).
    Base.metadata.create_all(bind=target_engine, checkfirst=True)
    session_factory = sessionmaker(bind=target_engine, autocommit=False, autoflush=False)
    db = session_factory()

    try:
        if db.query(DistrictPosition).count() > 0 and not force:
            return

        # Clear foundation tables before seeding (handles both --force and partial empty state cleanly).
        db.query(TickerItem).delete()
        db.query(TvClip).delete()
        db.query(SocialPost).delete()
        db.query(Clipping).delete()
        db.query(SchemeHoarding).delete()
        db.query(DistrictPosition).delete()
        db.flush()

        now = datetime.now(timezone.utc)

        positions: list[DistrictPosition] = []
        hoardings: list[SchemeHoarding] = []
        clippings: list[Clipping] = []
        social_posts: list[SocialPost] = []
        tv_clips: list[TvClip] = []

        sizes = ["20x10 ft", "30x15 ft", "40x20 ft"]
        landmarks = [
            ("Zilla Parishad Chowk, Main Boulevard", "जिल्हा परिषद चौक, मुख्य मार्ग"),
            ("Central Bus Station Complex, Station Road", "मध्यवर्ती बस स्थानक परिसर, स्टेशन रोड"),
            ("Collectorate Bypass Circle, Ring Road", "जिल्हाधिकारी कार्यालय बायपास सर्कल, रिंग रोड"),
        ]
        clipping_topics = [
            ("शेतकऱ्यांसाठी सौर कृषी पंप योजनेचा लाभ थेट खात्यात", "Solar pump subsidies distributed smoothly to farmers in {} district."),
            ("जिल्हा रुग्णालयात मोफत आरोग्य तपासणी शिबिरास उत्स्फूर्त प्रतिसाद", "Over 2,500 citizens screened in free mega health camp at {} civil hospital."),
            ("लाडकी बहीण योजनेच्या हप्त्यांचे यशस्वी वितरण पूर्ण", "Majhi Ladki Bahin Yojana monthly disbursement successfully reaches beneficiaries in {}."),
            ("रस्ते व जलसंधारण कामांना गती देण्याचे जिल्हाधिकाऱ्यांचे निर्देश", "District administration reviews monsoon preparedness and watershed structures in {}."),
        ]
        platforms = ["X", "Facebook", "Instagram", "X"]

        for d_code, _div_code, name_en, name_mr, _alt in DISTRICTS:
            code_num = int(d_code.split("-")[1])

            # 1. All 10 DistrictPosition categories per district (360 total)
            positions.extend(_build_district_positions(d_code, name_en, name_mr, now))

            # 2. 3 Active SchemeHoarding records per district (108 total)
            c_lat, c_lon = DISTRICT_COORDS.get(d_code, (19.0, 74.0))
            rand_h = random.Random(code_num * 200)
            for h_idx in range(1, 4):
                scheme = SCHEMES[(code_num + h_idx) % len(SCHEMES)]
                offset_lat = round(rand_h.uniform(-0.04, 0.04), 4)
                offset_lon = round(rand_h.uniform(-0.04, 0.04), 4)
                lm_en, lm_mr = landmarks[h_idx - 1]
                hoardings.append(
                    SchemeHoarding(
                        id=f"HOARD-{d_code}-{h_idx:03d}",
                        district_code=d_code,
                        scheme_name_en=scheme["en"],
                        scheme_name_mr=scheme["mr"],
                        department_code=scheme["dept"],
                        lat=c_lat + offset_lat,
                        lon=c_lon + offset_lon,
                        address=f"{lm_en}, {name_en} ({lm_mr})",
                        size=sizes[h_idx - 1],
                        installed_on=(now - timedelta(days=rand_h.randint(30, 180))).strftime("%Y-%m-%d"),
                        expires_on=(now + timedelta(days=rand_h.randint(90, 270))).strftime("%Y-%m-%d"),
                        status="ACTIVE",
                        announcement_en=scheme["ann_en"],
                        announcement_mr=scheme["ann_mr"],
                        image_url=f"/images/hoardings/sample-hoarding-{(code_num % 3) + 1}.jpg",
                        provenance="synthetic",
                        created_at=now - timedelta(days=rand_h.randint(10, 40)),
                    )
                )

            # 3. 4 Clipping records per district (144 total)
            rand_c = random.Random(code_num * 300)
            for c_idx in range(1, 5):
                topic_mr, topic_en = clipping_topics[c_idx - 1]
                outlet = rand_c.choice(NEWSPAPERS)
                pub_time = now - timedelta(days=rand_c.randint(1, 14), hours=rand_c.randint(1, 12))
                c_id = f"CLIP-{d_code}-{c_idx:03d}"
                clippings.append(
                    Clipping(
                        id=c_id,
                        district_code=d_code,
                        headline=f"{name_mr}: {topic_mr}",
                        outlet=outlet,
                        language="mr",
                        published_at=pub_time,
                        source_url=f"/sources/clipping/{c_id}",
                        clipping_image_url=f"/images/clippings/sample-clipping-{(c_idx % 2) + 1}.jpg",
                        summary=topic_en.format(name_en),
                        provenance="synthetic",
                        created_at=pub_time,
                    )
                )

            # 4. 4 SocialPost records per district (144 total)
            rand_s = random.Random(code_num * 400)
            for s_idx in range(1, 5):
                plat = platforms[s_idx - 1]
                clean_name = name_en.replace(" ", "")
                handle = f"@Collector_{clean_name}" if s_idx % 2 == 1 else f"@MahaDGIPR_{clean_name}"
                post_time = now - timedelta(days=rand_s.randint(0, 5), hours=rand_s.randint(1, 20))
                s_id = f"SOC-{d_code}-{s_idx:03d}"
                social_posts.append(
                    SocialPost(
                        id=s_id,
                        district_code=d_code,
                        platform=plat,
                        handle=handle,
                        post_url=f"/sources/social/{s_id}",
                        text=(
                            f"जिल्हाधिकारी कार्यालयात {name_mr} जिल्ह्यातील विकासकामांचा आढावा संपन्न. "
                            f"सर्व शासकीय योजनांचा लाभ सर्वसामान्य नागरिकांपर्यंत पारदर्शकपणे पोहोचवण्याचे निर्देश. #MahaGov #{clean_name}"
                        ),
                        posted_at=post_time,
                        engagement=rand_s.randint(450, 4800),
                        provenance="synthetic",
                        created_at=post_time,
                    )
                )

            # 5. 2 TvClip records per district (72 total)
            rand_t = random.Random(code_num * 500)
            for t_idx in range(1, 3):
                channel = rand_t.choice(CHANNELS)
                prog = rand_t.choice(PROGRAMMES)
                air_time = now - timedelta(days=rand_t.randint(1, 8), hours=rand_t.randint(2, 18))
                t_id = f"TV-{d_code}-{t_idx:03d}"
                tv_clips.append(
                    TvClip(
                        id=t_id,
                        district_code=d_code,
                        channel=channel,
                        programme=prog,
                        clip_url=f"/sources/tv/{t_id}",
                        aired_at=air_time,
                        start_offset_sec=rand_t.randint(30, 420),
                        transcript_text=(
                            f"{name_mr} येथून थेट वार्तांकन: जिल्ह्यातील पाणीपुरवठा व आरोग्य सुविधांचा सविस्तर आढावा आणि शासकीय योजनांचा प्रत्यक्ष प्रभाव."
                        ),
                        provenance="synthetic",
                        created_at=air_time,
                    )
                )

        # 6. 14 Statewide TickerItem bulletins
        ticker_specs = [
            ("TCK-001", TickerKind.ALERT.value,
             "WEATHER ADVISORY: IMD issues yellow alert for Konkan & Vidarbha districts; Disaster Management teams placed on standby.",
             "हवामान इशारा: कोकण व विदर्भ जिल्ह्यांना 'येलो अलर्ट'; आपत्ती व्यवस्थापन यंत्रणा दक्ष.",
             "/sources/clipping/CLIP-MH-04-001", timedelta(minutes=25), timedelta(hours=24)),
            ("TCK-002", TickerKind.HEADLINE.value,
             "Majhi Ladki Bahin Yojana: Over 1.85 crore women receive direct financial transfer across 36 Maharashtra districts.",
             "मुख्यमंत्री माझी लाडकी बहीण योजना: राज्यातील १.८५ कोटींहून अधिक भगिनींच्या खात्यात थेट अनुदान हस्तांतरित.",
             "/sources/clipping/CLIP-MH-01-001", timedelta(hours=1), timedelta(hours=48)),
            ("TCK-003", TickerKind.ANNOUNCEMENT.value,
             "DGIPR Command Center activates 24x7 fact-check desk to counter election and policy misinformation in real time.",
             "माहिती व जनसंपर्क महासंचालनालयाचे २४x७ फॅक्ट-चेक नियंत्रण कक्ष कार्यान्वित; अफवांचे तत्काळ खंडन.",
             "/sources/social/SOC-MH-07-001", timedelta(hours=2), timedelta(hours=72)),
            ("TCK-004", TickerKind.HEADLINE.value,
             "Thane district achieves 95.45 composite index, ranking #1 in state governance & public service delivery.",
             "ठाणे जिल्हा ९५.४५ गुणांसह राज्यात प्रथम क्रमांकावर; उत्कृष्ट संनियंत्रण कामगिरी.",
             "/sources/clipping/CLIP-MH-04-002", timedelta(hours=3), timedelta(hours=24)),
            ("TCK-005", TickerKind.ALERT.value,
             "FACT-CHECK: Clarification issued regarding stamp duty rumours; official portal guidelines remain unchanged.",
             "सत्यता पडताळणी: मुद्रांक शुल्काबाबत समाजमाध्यमांवरील संदेश दिशाभूल करणारे; अधिकृत पोर्टलवरील नियम कायम.",
             "/sources/social/SOC-MH-02-001", timedelta(hours=4), timedelta(hours=18)),
            ("TCK-006", TickerKind.ANNOUNCEMENT.value,
             "Maha Agri Solar Feeder 2.0 crosses 7,000 MW capacity benchmark for daytime agricultural power supply.",
             "सौर कृषी वाहिनी २.०: शेतकऱ्यांना दिवसा अखंड वीजपुरवठ्यासाठी ७,००० मेगावॅटचे उद्दिष्ट दृष्टिक्षेपात.",
             "/sources/clipping/CLIP-MH-21-001", timedelta(hours=5), timedelta(hours=36)),
            ("TCK-007", TickerKind.HEADLINE.value,
             "Hinduhridaysamrat Balasaheb Thackeray Aapla Davakhana serves over 25 lakh citizens free of cost.",
             "आपला दवाखाना: राज्यातील २५ लाखांहून अधिक नागरिकांना घराजवळ मोफत वैद्यकीय उपचार व औषधे उपलब्ध.",
             "/sources/tv/TV-MH-01-001", timedelta(hours=6), timedelta(hours=48)),
            ("TCK-008", TickerKind.ALERT.value,
             "CRISIS SLA AUDIT: 100% of high-priority disinformation tickets verified within statutory 90-minute window today.",
             "संकट निवारण एसएलए: आज प्राप्त सर्व महत्त्वाच्या अफवांचे ९० मिनिटांच्या आत यशस्वी खंडन व निरसन.",
             "/sources/social/SOC-MH-04-001", timedelta(hours=7), timedelta(hours=12)),
            ("TCK-009", TickerKind.ANNOUNCEMENT.value,
             "Jalyukt Shivar Abhiyan 2.0 sanctions 5,400 village water recharge structures for summer resilience.",
             "जलयुक्त शिवार २.०: आगामी उन्हाळ्याच्या पार्श्वभूमीवर ५,४०० गावांमधील जलसंधारण कामांना प्रशासकीय मंजुरी.",
             "/sources/clipping/CLIP-MH-17-001", timedelta(hours=8), timedelta(hours=48)),
            ("TCK-010", TickerKind.HEADLINE.value,
             "State IT & Cyber Cell coordinates with DGIPR to monitor cross-platform deepfake content.",
             "माहिती तंत्रज्ञान व सायबर सेलचे महासंचालनालयासोबत समन्वय; डीपफेक व खोट्या चित्रफितींवर करडी नजर.",
             "/sources/tv/TV-MH-07-001", timedelta(hours=9), timedelta(hours=36)),
            ("TCK-011", TickerKind.ANNOUNCEMENT.value,
             "Lek Ladki Scheme enrolment camps initiated in all Zilla Parishad schools across Marathwada.",
             "लेक लाडकी योजना: मराठवाड्यातील सर्व जिल्हा परिषद शाळांमध्ये विशेष नोंदणी शिबिरांना सुरुवात.",
             "/sources/clipping/CLIP-MH-13-001", timedelta(hours=10), timedelta(hours=60)),
            ("TCK-012", TickerKind.HEADLINE.value,
             "Chief Secretary reviews district governance dashboards; commends rapid public grievance redressal.",
             "मुख्य सचिवांकडून जिल्हा संनियंत्रण डॅशबोर्डचा आढावा; गतिमान प्रशासनासाठी सूचना.",
             "/sources/clipping/CLIP-MH-05-001", timedelta(hours=11), timedelta(hours=48)),
            ("TCK-013", TickerKind.ANNOUNCEMENT.value,
             "Samruddhi Mahamarg smart highway telemetry and emergency ambulance response hubs operational across 10 districts.",
             "समृद्धी महामार्ग: १० जिल्ह्यांमध्ये स्मार्ट वाहतूक संनियंत्रण व तात्काळ वैद्यकीय प्रतिसाद केंद्रे कार्यान्वित.",
             "/sources/tv/TV-MH-31-001", timedelta(hours=12), timedelta(hours=48)),
            ("TCK-014", TickerKind.HEADLINE.value,
             "DGIPR completes quarterly digital hoarding audit and geolocation verification across all 36 districts.",
             "माहिती व जनसंपर्क महासंचालनालयामार्फत सर्व ३६ जिल्ह्यांतील शासकीय होर्डिंग्जचे भू-स्थानिक ऑडिट पूर्ण.",
             "/sources/clipping/CLIP-MH-26-001", timedelta(hours=13), timedelta(hours=48)),
        ]

        ticker_items = [
            TickerItem(
                id=t_id,
                kind=kind,
                text_en=text_en,
                text_mr=text_mr,
                link_url=link_url,
                created_at=now - age_delta,
                expires_at=now + ttl_delta,
                provenance="synthetic",
            )
            for t_id, kind, text_en, text_mr, link_url, age_delta, ttl_delta in ticker_specs
        ]

        db.add_all(positions)
        db.add_all(hoardings)
        db.add_all(clippings)
        db.add_all(social_posts)
        db.add_all(tv_clips)
        db.add_all(ticker_items)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    force_seed = "--force" in sys.argv
    seed_demo_data(force=force_seed)
