"""管理员配置的远程 MCP 工具，使用每次调用独立的 HTTP 会话。"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from agentscope.mcp import MCPClient, HttpMCPConfig
from agentscope.tool import ToolBase
from pydantic import BaseModel, ConfigDict, Field, model_validator


class MCPServerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,24}$")
    url: str
    tools: list[str] = Field(min_length=1, max_length=32)
    read_only_tools: list[str] = Field(default_factory=list)
    headers_from_env: dict[str, str] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=20, gt=0, le=25)

    @model_validator(mode="after")
    def validate_server(self):
        url = urlsplit(self.url)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("MCP 地址必须是无凭据、查询参数和片段的 HTTP(S) URL")
        if len(set(self.tools)) != len(self.tools) or not set(self.read_only_tools) <= set(self.tools):
            raise ValueError("MCP 工具不能重复，只读工具必须包含在 tools 中")
        for name in self.tools:
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", name) or len(f"mcp__{self.name}__{name}") > 64:
                raise ValueError("MCP 工具名必须为字母数字下划线或短横线，完整名称不超过64字符")
        return self


class MCPToolRegistry:
    def __init__(self, templates=()):
        self._templates = tuple(templates)

    def contract(self):
        # 不含认证信息，工具 schema 或本地权限变化会生成新的提示词契约。
        return [{"name": t.name, "description": t.description,
                 "input_schema": t.input_schema, "read_only": t.is_read_only}
                for t in self._templates]

    def build_tools(self, middlewares):
        # 每个会话持有独立工具对象和中间件，共用无状态客户端。
        result = []
        for template in self._templates:
            tool = copy.copy(template)
            ToolBase.__init__(tool, middlewares=list(middlewares))
            result.append(tool)
        return result


async def load_mcp_tools(config_file: str, *, project_root: Path, client_factory=MCPClient):
    if not config_file:
        return MCPToolRegistry()
    path = Path(config_file)
    if not path.is_absolute():
        path = project_root / path
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {"servers"} or not isinstance(data["servers"], list) or len(data["servers"]) > 8:
        raise ValueError("MCP 配置必须只包含 servers 数组，最多8个服务")
    configs = [MCPServerConfig.model_validate(row) for row in data["servers"]]
    if len({c.name for c in configs}) != len(configs):
        raise ValueError("MCP 服务名称不能重复")
    templates = []
    for config in configs:
        headers = {}
        for header, variable in config.headers_from_env.items():
            value = os.getenv(variable)
            if not value:
                raise ValueError(f"MCP {config.name} 缺少认证环境变量")
            headers[header] = value
        client = client_factory(name=config.name, is_stateful=False,
            mcp_config=HttpMCPConfig(url=config.url, headers=headers, timeout=config.timeout_seconds),
            enable_tools=config.tools, execution_timeout=config.timeout_seconds)
        try:
            discovered = await asyncio.wait_for(client.list_tools(), config.timeout_seconds)
        except Exception:
            # 不把认证头、服务端异常正文或 URL 写入启动错误。
            raise RuntimeError(f"MCP {config.name} 工具发现失败，请检查服务和认证配置") from None
        by_name = {tool.name: tool for tool in discovered}
        for original in config.tools:
            name = f"mcp__{config.name}__{original}"
            if name not in by_name:
                raise ValueError(f"MCP {config.name} 未提供配置的工具 {original}")
            tool = by_name[name]
            # 只信任本地管理员的声明，不让远端 readOnlyHint 绕过确认。
            tool.is_read_only = original in config.read_only_tools
            templates.append(tool)
    return MCPToolRegistry(templates)
