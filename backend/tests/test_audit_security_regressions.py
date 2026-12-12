import asyncio
import importlib
import socket
import sys
import types
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from eureka.api.auth import create_access_token, get_current_user
from eureka.copilot.memory import CopilotMemoryManager
from eureka.api.auth import TokenData, enforce_district_scope
from eureka.hermes.agent_tools import tool_execute_dm_signoff, tool_stage_dm_rebuttal
from eureka.models.entities import CanonicalEvent, FactCheckTicket
from eureka.models.enums import UserRole
from eureka.quad_ingestion.api_connectors import BaseApiConnector
from eureka.quad_ingestion.crawl4ai_scraper import Crawl4AIScraperService
from eureka.quad_ingestion.url_safety import validate_public_http_url
from eureka.tasks.quad_tasks import scrape_url_task


def _public_dns_result():
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]


def test_scrape_url_rejects_non_public_ip_literals():
    for url in (
        "http://127.0.0.1/admin",
        "http://10.0.0.5/internal",
        "http://172.16.4.2/metrics",
        "http://192.168.1.10/router",
        "http://169.254.169.254/latest/meta-data",
        "http://100.64.0.1/tailnet",
        "http://[::1]/",
        "http://[fc00::1]/",
        "http://[fd12:3456:789a::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "file:///etc/passwd",
    ):
        with pytest.raises(ValueError):
            validate_public_http_url(url)


def test_scrape_url_rejects_private_dns_results():
    private_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.4", 443))]
    with patch("eureka.quad_ingestion.url_safety.socket.getaddrinfo", return_value=private_dns):
        with pytest.raises(ValueError, match="public IP"):
            validate_public_http_url("https://example.test")


@pytest.mark.parametrize(
    "redirect_target",
    [
        "http://127.0.0.1/internal",
        "http://10.0.0.8/secret",
        "http://172.16.0.12/status",
        "http://192.168.1.50/admin",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/",
        "http://[fc00::1]/",
    ],
)
def test_scraper_revalidates_redirect_destination(redirect_target):
    class RedirectClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, headers):
            return httpx.Response(
                302,
                headers={"location": redirect_target},
                request=httpx.Request("GET", url),
            )

    async def run():
        with patch("eureka.quad_ingestion.crawl4ai_scraper.httpx.AsyncClient", return_value=RedirectClient()):
            with patch("eureka.quad_ingestion.url_safety.socket.getaddrinfo", return_value=_public_dns_result()):
                with pytest.raises(ValueError, match="public IP"):
                    await Crawl4AIScraperService()._fallback_scrape_async("https://example.test")

    asyncio.run(run())


@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://127.0.0.1/admin",
        "http://10.0.0.1/internal",
        "http://172.16.10.5/metrics",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/",
        "http://[fc00::1]/",
    ],
)
def test_crawl4ai_page_route_blocks_private_redirect_even_on_abort_exception(blocked_url):
    events = {"aborted": [], "continued": []}

    class FakeStrategy:
        def __init__(self):
            self.hooks = {}

        def set_hook(self, name, fn):
            self.hooks[name] = fn

    class FakeCrawler:
        def __init__(self, **_kwargs):
            self.crawler_strategy = FakeStrategy()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def arun(self, url, config):
            routes = []

            class FakePage:
                async def route(self, _pattern, handler):
                    routes.append(handler)

            await self.crawler_strategy.hooks["on_page_context_created"](FakePage(), None)

            class FakeRoute:
                def __init__(self, req_url):
                    self.request = SimpleNamespace(url=req_url)

                async def continue_(self):
                    events["continued"].append(self.request.url)

                async def abort(self):
                    events["aborted"].append(self.request.url)

            await routes[0](FakeRoute(url))
            await routes[0](FakeRoute(blocked_url))
            raise RuntimeError("Page.goto: net::ERR_FAILED")

    fake_crawl4ai = types.ModuleType("crawl4ai")
    fake_crawl4ai.AsyncWebCrawler = FakeCrawler
    fake_crawl4ai.CrawlerRunConfig = lambda **kwargs: SimpleNamespace(**kwargs)

    async def run():
        with patch.dict(sys.modules, {"crawl4ai": fake_crawl4ai}):
            with patch("eureka.quad_ingestion.url_safety.socket.getaddrinfo", return_value=_public_dns_result()):
                with pytest.raises(ValueError, match="non-public destination"):
                    await Crawl4AIScraperService().scrape_with_crawl4ai_async("https://example.test/start")

    asyncio.run(run())
    assert events["continued"] == ["https://example.test/start"]
    assert events["aborted"] == [blocked_url]


def test_crawl4ai_revalidates_final_redirected_url_and_allows_public():
    class FakeStrategy:
        def set_hook(self, _name, _fn):
            return None

    class FakeCrawler:
        def __init__(self, **_kwargs):
            self.crawler_strategy = FakeStrategy()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def arun(self, url, config):
            return SimpleNamespace(
                success=True,
                markdown="ok",
                cleaned_html="<p>ok</p>",
                metadata={"title": "OK"},
                links=[],
                status_code=200,
                redirected_url="http://192.168.1.1/internal",
            )

    fake_crawl4ai = types.ModuleType("crawl4ai")
    fake_crawl4ai.AsyncWebCrawler = FakeCrawler
    fake_crawl4ai.CrawlerRunConfig = lambda **kwargs: SimpleNamespace(**kwargs)

    async def run():
        with patch.dict(sys.modules, {"crawl4ai": fake_crawl4ai}):
            with patch("eureka.quad_ingestion.url_safety.socket.getaddrinfo", return_value=_public_dns_result()):
                with pytest.raises(ValueError, match="public IP"):
                    await Crawl4AIScraperService().scrape_with_crawl4ai_async("https://example.test/start")

    asyncio.run(run())


def test_api_connector_rejects_redirect_to_metadata_ip():
    class RedirectClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def get(self, url, headers=None, params=None):
            return httpx.Response(
                302,
                headers={"location": "http://169.254.169.254/latest/meta-data"},
                request=httpx.Request("GET", url),
            )

    with patch("eureka.quad_ingestion.api_connectors.httpx.Client", RedirectClient):
        with patch("eureka.quad_ingestion.url_safety.socket.getaddrinfo", return_value=_public_dns_result()):
            with pytest.raises(ValueError, match="public IP"):
                BaseApiConnector().fetch_json("https://example.test/api")


def test_scrape_url_task_rejects_private_target_without_retry():
    with pytest.raises(ValueError):
        scrape_url_task.apply(args=["http://169.254.169.254/latest/meta-data"]).get()


def test_memory_add_only_sends_fixed_validated_preference_values():
    manager = CopilotMemoryManager()
    manager.settings.COPILOT_MEMORY_ENABLED = True
    memory = MagicMock()
    async def run():
        with patch.object(manager, "_get_mem0", return_value=memory):
            await manager.add_preference_async(
                "officer", "DIO Desk", "en",
                "Please respond in Marathi with a concise table about incident 12345",
            )
            await asyncio.sleep(0.05)

    asyncio.run(run())

    messages = memory.add.call_args.kwargs["messages"]
    stored_text = messages[0]["content"]
    assert "marathi" in stored_text.lower()
    assert "concise" in stored_text
    assert "table" in stored_text
    assert "incident" not in stored_text
    assert "12345" not in stored_text


def test_memory_delete_refuses_ids_not_owned_by_user():
    manager = CopilotMemoryManager()
    memory = MagicMock()
    memory.get_all.return_value = [{"id": "owned-memory"}]
    async def run():
        with patch.object(manager, "_get_mem0", return_value=memory):
            return await manager.delete_user_memory("officer", "someone-elses-memory")

    deleted = asyncio.run(run())
    assert deleted is False
    memory.delete.assert_not_called()


def test_destructive_seeding_is_blocked_outside_test_and_demo(monkeypatch):
    from eureka.db import seeder

    monkeypatch.setenv("ENVIRONMENT", "production")
    with patch("eureka.db.seeder.create_engine") as create_engine:
        with pytest.raises(RuntimeError, match="only in test/demo"):
            seeder.seed_database(clear_existing=True)
    create_engine.assert_not_called()


@pytest.mark.parametrize(
    ("claim", "expected_role"),
    [
        ("dg_admin", UserRole.DG_STATE_ADMIN),
        ("Admin", UserRole.DG_STATE_ADMIN),
        ("Collector", UserRole.DISTRICT_COLLECTOR),
        ("DIO", UserRole.DIO_DESK),
        ("CMO/Cabinet Observer", UserRole.CABINET_OBSERVER),
        ("Division Head", UserRole.DIVISION_HEAD),
        ("Service Principal", UserRole.SERVICE_PRINCIPAL),
    ],
)
def test_operational_jwt_role_aliases_are_parsed_without_elevation(claim, expected_role):
    token = create_access_token(username="operator", role=claim, division_code="DIV-KON")
    user = get_current_user(
        credentials=SimpleNamespace(credentials=token),
    )
    assert user.role == expected_role
    assert user.division_code == "DIV-KON"


def test_division_and_service_roles_require_explicit_scope():
    division_head = TokenData(
        username="division-head",
        role=UserRole.DIVISION_HEAD,
        division_code="DIV-KON",
    )
    assert enforce_district_scope(division_head, "MH-03") == "MH-03"
    with pytest.raises(HTTPException) as exc_info:
        enforce_district_scope(division_head, "MH-07")
    assert exc_info.value.status_code == 403

    unscoped_division_head = TokenData(username="unscoped", role=UserRole.DIVISION_HEAD)
    with pytest.raises(HTTPException) as missing_scope:
        enforce_district_scope(unscoped_division_head, "MH-03")
    assert missing_scope.value.status_code == 403

    service_principal = TokenData(username="worker", role=UserRole.SERVICE_PRINCIPAL)
    with pytest.raises(HTTPException) as denied:
        enforce_district_scope(service_principal, "MH-03")
    assert denied.value.status_code == 403


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_production_environment_alias_disallows_sqlite(environment, monkeypatch):
    from eureka.core.database import is_sqlite_fallback_allowed
    from eureka.core.config import get_settings

    monkeypatch.setenv("APP_ENV", environment)
    monkeypatch.setenv("JWT_SECRET_KEY", "a-production-secret-with-at-least-32-chars")
    monkeypatch.setenv("ALLOW_SQLITE_FALLBACK", "false")
    monkeypatch.setenv("DATABASE_URL", "postgresql://test:test@127.0.0.1:5432/test")
    get_settings.cache_clear()
    assert is_sqlite_fallback_allowed() is False
    get_settings.cache_clear()


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_demo_seeding_is_blocked_by_app_env(environment, monkeypatch):
    from eureka.core.config import get_settings

    seed_dashboard_path = Path(__file__).resolve().parents[2] / "scripts" / "seed_demo_dashboard.py"
    spec = importlib.util.spec_from_file_location("root_seed_demo_dashboard", seed_dashboard_path)
    seed_demo_dashboard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed_demo_dashboard)

    monkeypatch.setenv("APP_ENV", environment)
    monkeypatch.setenv("JWT_SECRET_KEY", "a-production-secret-with-at-least-32-chars")
    get_settings.cache_clear()
    try:
        assert get_settings().is_production_or_staging
        with patch.object(
            seed_demo_dashboard,
            "get_target_engine",
            side_effect=AssertionError("seeder reached database setup"),
        ):
            with pytest.raises(RuntimeError, match="Demo dashboard seeding is prohibited"):
                seed_demo_dashboard.seed_demo_data()
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    "module_name",
    [
        "eureka.api.routers.foundation_router",
        "eureka.api.routers.webauthn_router",
        "eureka.api.routers.transcription_router",
    ],
)
def test_router_sqlite_fallbacks_fail_closed(module_name):
    module = importlib.import_module(module_name)
    module._target_engine = None
    module._SessionLocal = None
    unavailable_engine = MagicMock()
    unavailable_engine.connect.side_effect = RuntimeError("database unavailable")

    with patch("eureka.core.database.sync_engine", unavailable_engine):
        with patch.object(module, "is_sqlite_fallback_allowed", return_value=False):
            with pytest.raises(HTTPException) as exc_info:
                module.get_engine()

    assert exc_info.value.status_code == 503
    assert module._target_engine is None


def test_reports_sqlite_fallback_fails_closed():
    module = importlib.import_module("eureka.api.reports_router")
    with patch.object(module, "create_engine", side_effect=RuntimeError("database unavailable")):
        with patch.object(module, "is_sqlite_fallback_allowed", return_value=False):
            with pytest.raises(HTTPException) as exc_info:
                module.get_district_performance_report()
    assert exc_info.value.status_code == 503


def _local_ticket_session():
    engine = create_engine("sqlite:///:memory:")
    CanonicalEvent.__table__.create(engine)
    FactCheckTicket.__table__.create(engine)
    return engine, sessionmaker(bind=engine, expire_on_commit=False)()


def _ticket(session, district_code, *, resolved_at=None, within_sla=False, status="open"):
    now = datetime.now(timezone.utc)
    event = CanonicalEvent(
        title=f"Event {district_code}",
        summary="Test event",
        district_code=district_code,
        first_detected_at=now,
        last_updated_at=now,
    )
    session.add(event)
    session.flush()
    ticket = FactCheckTicket(
        canonical_event=event,
        claim_text="Test claim",
        event_timestamp=now - timedelta(minutes=20),
        refuted_at=resolved_at,
        refuted_within_sla_90m=within_sla,
        status=status,
    )
    session.add(ticket)
    session.commit()
    return ticket


def test_hermes_stats_use_database_sla_rows_and_report_empty_as_unavailable():
    from eureka.api.routers import hermes_router

    engine, session = _local_ticket_session()
    now = datetime.now(timezone.utc)
    _ticket(session, "MH-13", resolved_at=now, within_sla=True, status="approved")
    _ticket(session, "MH-14", resolved_at=now + timedelta(minutes=80), within_sla=False, status="approved")
    _ticket(session, "MH-35", status="open")

    @contextmanager
    def local_db():
        yield session

    with patch.object(hermes_router, "sync_db_context", local_db):
        stats = hermes_router.get_hermes_stats()

    assert stats["active_rumor_tickets"] == 1
    assert stats["total_resolved_within_90m"] == 1
    assert stats["total_sla_breaches"] == 1
    assert stats["statewide_sla_compliance_rate"] == 50.0
    assert stats["average_dm_turnaround_minutes"] == pytest.approx(60.0, abs=1.0)
    session.close()
    engine.dispose()

    empty_engine, empty_session = _local_ticket_session()

    @contextmanager
    def empty_db():
        yield empty_session

    with patch.object(hermes_router, "sync_db_context", empty_db):
        empty_stats = hermes_router.get_hermes_stats()
    assert empty_stats["total_resolved_within_90m"] is None
    assert empty_stats["total_sla_breaches"] is None
    assert empty_stats["statewide_sla_compliance_rate"] is None
    empty_session.close()
    empty_engine.dispose()


def test_hermes_ticket_mutation_requires_exact_uuid_and_district():
    engine, session = _local_ticket_session()
    ticket = _ticket(session, "MH-13")
    other_ticket = _ticket(session, "MH-14")

    @contextmanager
    def local_db():
        yield session

    with patch("eureka.hermes.agent_tools.sync_db_context", local_db):
        denied = tool_stage_dm_rebuttal(str(ticket.id), "MH-14", "wrong district")
        malformed = tool_stage_dm_rebuttal("TKT-MH-13", "MH-13", "not a UUID")
        allowed = tool_stage_dm_rebuttal(str(ticket.id), "MH-13", "exact match")
        signoff_denied = tool_execute_dm_signoff(
            str(other_ticket.id),
            reviewer_id="collector",
            role="Collector",
            district_code="MH-13",
        )

    assert denied["status"] == "error"
    assert malformed["status"] == "error"
    assert allowed["status"] == "success"
    assert session.get(FactCheckTicket, ticket.id).resolution_notes == "exact match"
    assert session.get(FactCheckTicket, other_ticket.id).status == "open"
    assert signoff_denied["status"] == "error"
    session.close()
    engine.dispose()
