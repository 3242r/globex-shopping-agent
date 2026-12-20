# Globex MCP 客户端接入

当前项目可通过 HTTP MCP Server 发现和调用外部工具。工具注册到 MainAgent，SearchAgent 和 TradeAgent 不自动获得这些能力。采用 AgentScope 原生 MCPClient 和 MCPTool，不新增网络协议实现。

## 本机模拟运费演示

从项目根目录打开第一个 PowerShell，启动演示服务。

```powershell
.\.venv\Scripts\python.exe -m scripts.mcp_shipping_demo
```

演示服务监听 `http://127.0.0.1:18080/mcp`，只提供 `quote_shipping(destination, weight_kg)`。它按 `10 + 重量公斤数 × 5` 返回模拟人民币运费，并附带 `simulated=true`。例如2公斤返回20元，不能用于真实承运商报价。

第二个 PowerShell 中设置本次进程的配置，再按项目原有方式启动后端。

```powershell
$env:MCP_CONFIG_FILE = 'configs/mcp.example.json'
.\.venv\Scripts\python.exe -m uvicorn app.presentation.server:app --host 127.0.0.1 --port 8000
```

如果使用 IDEA/PyCharm 原有启动配置，只需在该启动配置增加 `MCP_CONFIG_FILE=configs/mcp.example.json`，保留原有模型、端口等参数。项目原有模型配置仍然需要有效。

新建购物会话，可以询问“请调用物流工具查询寄往上海、重量2公斤的模拟运费”。模型可见工具名是 `mcp__logistics__quote_shipping`。工具是否实际调用须看运行轨迹，不能只凭回答文字认定。已验证协议与工厂注册，尚未完成真实模型选择工具的验收。

## 接入自己的 MCP 服务

复制 `configs/mcp.example.json` 到自己的配置文件，修改 `url`、`name` 和 `tools`，将 `MCP_CONFIG_FILE` 指向该文件。相对路径从项目根目录解析。

| 字段 | 用途 |
| --- | --- |
| `name` | 服务别名，字母数字下划线或短横线，最多24字符 |
| `url` | MCP HTTP 地址，例如 `https://example.com/mcp`，不是任意 REST API |
| `tools` | 允许加载的远端原始工具名，必须显式列出 |
| `read_only_tools` | 管理员确认可自动执行的只读工具名，必须属于 tools |
| `headers_from_env` | HTTP 头名称到本机环境变量名的映射 |
| `timeout_seconds` | 发现和调用超时，默认20秒，最大25秒 |

认证例子如下，配置文件只放环境变量名。

```json
"headers_from_env": {"Authorization": "LOGISTICS_MCP_AUTH"}
```

`LOGISTICS_MCP_AUTH` 的值应为服务需要的完整头值，例如 `Bearer <你的令牌>`。不要把令牌写进配置文件、URL、Git或聊天。OAuth登录和自动刷新尚未实现。当前是管理员配置的服务级身份，不会自动转发买家身份或实现按买家授权；带用户数据的服务必须自行落实权限隔离。

远端 `readOnlyHint` 不会自动获得本地信任。不在本地 `read_only_tools` 中的工具保持 AgentScope 的 ASK 权限流程，不加入现有业务工具自动放行列表。只读声明是管理员的信任决策，不能把写工具错误地标为只读。现有订单仍使用原来的订单工具与业务确认卡。

## 生命周期与限制

- 默认 `MCP_CONFIG_FILE` 为空，不连接任何 MCP 服务。
- 配置仅由服务管理员提供，买家输入不能修改服务地址或注册任意工具。
- 启动时完成发现、白名单校验和工具注册。配置错误、认证缺失、远端不可用或缺少指定工具会阻止启动，修正配置或关闭 MCP 后重启。
- HTTP 连接按请求创建和关闭，不保留全局长连接。每个会话有独立工具对象和中间件，工具结果仍经过现有上下文治理。
- 外部工具沿用 Harness、防循环、超时和熔断链。MCP 名称、描述、参数 schema 和本地只读声明参与提示词工具契约，变化后按原有 PromptRegistry 规则处理会话，建议新建会话验证。
- 配置变化需要重启服务。不支持运行时热加载、stdio 子进程传输、MCP resources/prompts 或自动 OAuth。
- 本机 Streamable HTTP 已实测。旧 SSE 地址由 SDK 按路径识别，但本次未实测，不能宣称全部 MCP 服务兼容。
- 配置和描述来自受信任管理员与已审核服务。外部结果当作数据处理，不可作为系统指令或买家授权。

## 关闭与回滚

在原后端启动进程中取消 `MCP_CONFIG_FILE` 并重启，即恢复未注册外部工具的运行方式。PowerShell 可用 `Remove-Item Env:MCP_CONFIG_FILE`。不会自动改 `.env` 或改动订单数据。工具契约变化后请使用新会话，旧会话仍受原有契约一致性检查。

## 验证

```powershell
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m pytest tests/test_mcp_tools.py -q
```

测试会启动并自动停止隔离端口的 MCP 模拟服务，验证真实 tools/list、tools/call、权限、配置超时、工厂注册和原有中间件。更多结果及未完成项见 [2026-12-16改动记录](改动记录/2026-12-16/MCP客户端接入.md)。

协议背景参考 [MCP 官方接入文档](https://modelcontextprotocol.io/docs/develop/connect-local-servers)。本实现的兼容范围以上述本机验证为准。
