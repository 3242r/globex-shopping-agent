import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

import pytest
from agentscope.permission import PermissionBehavior
from app.infrastructure.mcp_tools import MCPServerConfig, load_mcp_tools


def config(tmp_path, **kwargs):
    row = {"name": "shipping", "url": "http://127.0.0.1:18080/mcp",
           "tools": ["quote_shipping"], **kwargs}
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps({"servers": [row]}), encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("changes", [
    {"url": "file:///tmp/mcp"}, {"url": "http://u:secret@localhost/mcp"},
    {"url": "http://localhost/mcp?token=secret"}, {"tools": []},
    {"tools": ["a", "a"]}, {"tools": ["unsafe.tool"]},
    {"read_only_tools": ["not_allowed"]}, {"timeout_seconds": 0},
])
def test_invalid_config(changes):
    with pytest.raises(ValueError):
        MCPServerConfig.model_validate({"name": "shipping", "url": "http://localhost/mcp",
                                       "tools": ["quote_shipping"], **changes})


async def test_disabled_never_creates_client(tmp_path):
    registry = await load_mcp_tools("", project_root=tmp_path,
        client_factory=lambda **kw: pytest.fail("disabled MCP connected"))
    assert registry.build_tools([]) == []


async def test_missing_auth_fails_before_network(tmp_path, monkeypatch):
    monkeypatch.delenv("GLOBEX_TEST_MISSING_TOKEN", raising=False)
    with pytest.raises(ValueError, match="认证环境变量"):
        await load_mcp_tools(config(tmp_path, headers_from_env={"Authorization": "GLOBEX_TEST_MISSING_TOKEN"}),
            project_root=tmp_path, client_factory=lambda **kw: pytest.fail("connected without auth"))


async def test_discovery_failure_redacts_remote_exception(tmp_path):
    class FailedClient:
        def __init__(self, **kwargs):
            pass
        async def list_tools(self):
            raise RuntimeError("secret-token")
    with pytest.raises(RuntimeError) as error:
        await load_mcp_tools(config(tmp_path), project_root=tmp_path, client_factory=FailedClient)
    assert "secret-token" not in str(error.value)


@pytest.fixture
def mcp_server(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    root = Path(__file__).resolve().parents[1]
    with (tmp_path / "server.log").open("w") as log:
        process = subprocess.Popen([sys.executable, "-m", "scripts.mcp_shipping_demo", "--port", str(port)],
            cwd=root, stdout=log, stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        try:
            yield port, process
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


async def test_real_http_discovery_call_permission_and_isolation(tmp_path, mcp_server):
    port, process = mcp_server
    for _ in range(100):
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.close()
            await writer.wait_closed()
            break
        except OSError:
            assert process.poll() is None
            await asyncio.sleep(.1)
    else:
        pytest.fail("MCP demo server did not start")
    path = config(tmp_path, url=f"http://127.0.0.1:{port}/mcp",
                  read_only_tools=["quote_shipping"])
    registry = await load_mcp_tools(path, project_root=tmp_path)
    first, = registry.build_tools([])
    second, = registry.build_tools([])
    assert first is not second
    assert first.name == "mcp__shipping__quote_shipping"
    assert "weight_kg" in first.input_schema["properties"]
    assert (await first.check_permissions()).behavior == PermissionBehavior.ALLOW
    result = await first.call(destination="Shanghai", weight_kg=2)
    text = " ".join(getattr(block, "text", "") for block in result.content)
    assert "20" in text and "simulated" in text
    # 远端即使声明只读，本地没有授权也必须 ASK。
    guarded = await load_mcp_tools(config(tmp_path, url=f"http://127.0.0.1:{port}/mcp"), project_root=tmp_path)
    assert (await guarded.build_tools([])[0].check_permissions()).behavior == PermissionBehavior.ASK
    with pytest.raises(ValueError, match="未提供"):
        await load_mcp_tools(config(tmp_path, url=f"http://127.0.0.1:{port}/mcp", tools=["missing"]), project_root=tmp_path)


async def test_discovery_timeout_is_bounded(tmp_path):
    class HangingClient:
        def __init__(self, **kwargs):
            pass
        async def list_tools(self):
            await asyncio.sleep(60)
    with pytest.raises(RuntimeError, match="工具发现失败"):
        await asyncio.wait_for(load_mcp_tools(config(tmp_path, timeout_seconds=.01),
            project_root=tmp_path, client_factory=HangingClient), timeout=1)


async def test_main_agent_registers_mcp_with_existing_guards(tmp_path):
    from dataclasses import replace
    from agentscope.mcp import MCPClient, HttpMCPConfig
    from agentscope.tool import MCPTool
    from mcp.types import Tool
    from app.application.agents.main_agent import MainAgentFactory
    from app.application.agents.search_agent import SearchAgentFactory
    from app.application.agents.trade_agent import TradeAgentFactory
    from app.infrastructure.mcp_tools import MCPToolRegistry
    from app.infrastructure.eventbus import TradeEventBus
    from app.infrastructure.resilience import CircuitBreakerRegistry, ToolResilienceMiddleware
    from app.infrastructure.harness_middleware import HarnessToolMiddleware
    from app.infrastructure.throttle import GatewayThrottle
    from app.infrastructure.prompt_registry import toolset_contract
    from tests.test_retrieval import _settings
    # 无网络的工具模板，只检查真正的工厂与注册链路。
    client = MCPClient(name="demo", is_stateful=False,
                       mcp_config=HttpMCPConfig(url="http://127.0.0.1:1/mcp"))
    tool = MCPTool("demo", Tool(name="quote", inputSchema={"type": "object"}),
                   client_gen=client._get_client_gen)
    registry = MCPToolRegistry([tool])
    settings = replace(_settings(tmp_path), llm_base_url="https://fixture.invalid/v1",
                       llm_api_key="test", llm_model="fixture", harness_enabled=True)
    bus, circuit, throttle = TradeEventBus(), CircuitBreakerRegistry(), GatewayThrottle(1, 0)
    search = SearchAgentFactory(settings, None, bus, None, circuit, throttle)
    trade = TradeAgentFactory(settings, None, None, None, bus, circuit, throttle)
    factory = MainAgentFactory(settings, search, trade, bus, None, circuit, throttle,
                               mcp_tools=registry)
    agent = factory.build()
    try:
        tools = agent.toolkit.tool_groups[0].tools
        external = next(t for t in tools if t.name == "mcp__demo__quote")
        assert any(t.name == "product_search_tool" for t in tools)
        assert isinstance(external._middlewares[0], HarnessToolMiddleware)
        assert isinstance(external._middlewares[1], ToolResilienceMiddleware)
        assert (await external.check_permissions()).behavior == PermissionBehavior.ASK
        root = Path(__file__).resolve().parents[1]
        contract = toolset_contract(root, mcp_contract=registry.contract())
        assert contract["mcp_tools"][0]["name"] == external.name
    finally:
        await agent.model.client.close()
