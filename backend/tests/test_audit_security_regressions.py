import asyncio
import socket
import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest

from eureka.copilot.memory import CopilotMemoryManager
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


def test_role_parsing_and_division_head_scoping():
    from eureka.api.auth import enforce_district_scope, parse_user_role, TokenData
    from eureka.models.enums import UserRole

    assert parse_user_role("division_head") == UserRole.DIVISION_HEAD
    assert parse_user_role("Division Head") == UserRole.DIVISION_HEAD
    assert parse_user_role("dg_admin") == UserRole.DG_STATE_ADMIN
    assert parse_user_role("collector") == UserRole.DISTRICT_COLLECTOR
    assert parse_user_role("dio_desk") == UserRole.DIO_DESK

    konkan_head = TokenData(username="div_konkan", role=UserRole.DIVISION_HEAD, division="Konkan")
    assert enforce_district_scope(konkan_head, "MH-03") == "MH-03"
    assert enforce_district_scope(konkan_head, "MH-12") == "MH-12"
    with pytest.raises(Exception):
        enforce_district_scope(konkan_head, "MH-07")


def test_hermes_stats_placeholder_never_emits_hardcoded_41_or_9535():
    import asyncio
    from eureka.api.routers import hermes_router

    with patch("eureka.api.routers.hermes_router.sync_db_context", side_effect=RuntimeError("db down")):
        res = asyncio.run(hermes_router.get_hermes_stats())
    assert res["source_status"] == "fallback_placeholder"
    assert res["is_live_data"] is False
    assert res["total_resolved_within_90m"] == 0
    assert res["statewide_sla_compliance_rate"] is None


def test_ticket_mutation_refuses_nonexistent_ticket_without_first_fallback():
    from contextlib import contextmanager
    from eureka.hermes.agent_tools import tool_execute_dm_signoff, tool_stage_dm_rebuttal

    session = MagicMock()
    session.query.return_value.filter.return_value.first.return_value = None

    @contextmanager
    def fake_ctx():
        yield session

    with patch("eureka.hermes.agent_tools.sync_db_context", fake_ctx):
        res_stage = tool_stage_dm_rebuttal("MISSING-TKT-999", "MH-04", "Draft")
        res_signoff = tool_execute_dm_signoff("MISSING-TKT-999", "admin", "DG State Admin", "MH-04")
    assert res_stage["status"] == "error"
    assert res_signoff["status"] == "error"
