# Globex Shopping Agent：Python Agent + Java 交易后端

面向商品查找、比较、优惠券和下单确认的学习项目。Python AgentScope 负责对话决策与工具调度，Spring Boot 负责权威报价、确认单、库存、优惠券和订单，React 展示服务端商品与确认卡。

```text
React / AG-UI
       ↓ 签名买家身份
FastAPI + MainAgent / SearchAgent / TradeAgent
       ↓ 工具 → UseCase → JavaTradeStore HTTP
Spring Boot + MyBatis-Plus / JdbcTemplate
       ↓ 同一个 MySQL 本地事务
确认单 / 库存 / 用户券 / 订单 / Outbox
       ↓
Redis Lua + 本地消费者（默认）/ RocketMQ（可选）
```

## 目录与边界

- `agent/`：Python Agent、检索、上下文、记忆、工具和 React 前端。
- `commerce/`：Java 17 / Spring Boot 3.5.9 交易服务，Flyway 管理表结构。
- `scripts/`：双端配置、启动和真实 HTTP 冒烟。
- `verification/`：本次验证摘要；原始运行日志与模型证据不上传。

默认 `TRADE_BACKEND=java`。Python 仍保存会话和检索证据，但不会调用本地交易存储创建订单；Java 不可用时返回错误，不能降级到 Python 再创建一单。SQLite 交易实现仅保留为显式兼容模式。

模型工具只能查询或准备确认；批准订单来自签名用户的 HTTP 动作。金额使用整数分，Java 确认时重新核验价格和券规则。同一确认单重复批准不会重复扣库存；相反决议冲突会被拒绝。

当前 Java 结算只支持**单 SKU、CNY、中国地址**，报价不含运费和税费。多商品、跨币种请求明确拒绝。没有真实商家、物流和支付，支付接口仅为开发模拟且不注册给模型。

## 本机启动（PowerShell）

需要 Java 17、Maven、Docker Desktop Linux containers、Python 3.11-3.13、Node.js。首次配置在仓库根目录运行：

```powershell
python scripts/setup.py
cd agent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
python -m pip install pytest pytest-asyncio
cd frontend
npm ci
npm run build
cd ../..
.\scripts\run-java.ps1
```

Java 启动后，在另一个终端激活 `agent/.venv`，进入 `agent/`：

```powershell
python -m scripts.seed_java
python -m scripts.java_commerce_demo
```

打开 http://127.0.0.1:18084 。该入口明确标注**未连接模型**，用于验证签名身份、优惠券和确认路由。买家 `alice` / `bob` 的短期访问令牌在仓库根 `.local/demo-access.json`，只用于本机，禁止提交。Java 服务凭据与签名密钥留在两个 `.env` 中，不放进前端构建。

默认端口：Java `18083`、Python `18084`、MySQL `13326`、Redis `16491`，仅绑定本机。开发数据使用独立 `globex-shopping-java` Compose 项目，重启不重置库存。

完整 Agent：在 `agent/.env` 配置自己的模型和 Embedding 服务，然后运行：

```powershell
python -m uvicorn app.presentation.server:app --host 127.0.0.1 --port 18084
```

先停止同端口演示入口。开发前端在 `agent/frontend` 运行 `$env:API_PROXY_TARGET='http://127.0.0.1:18084'; npm run dev`。不要将开发签名、静态令牌和本机部署直接当作生产身份体系。

## 验证

```powershell
cd commerce
mvn -s build-settings.xml test
cd ../agent
python -m pytest tests/test_java_trade_store.py -q
cd frontend
npm test
npm run build
cd ../..
python scripts/smoke.py
```

最后一项要求 Java 与 Python 演示入口已启动，会创建带随机标识的合成券和订单，不清空开发数据库。包含模拟支付，完全不涉及真实资金。

本次结果与限制见 [验证说明](verification/README.md)。真实模型的工具选择、回答正确性和性能收益须单独评测，HTTP 联通不能代替模型评测。没有声称生产级高并发或无人值守交易能力。

## 来源与许可证

Python Agent 基于已有 Globex 工程整理，新增 Java 权威交易适配、营销代理接口与跨端回归。保留依赖和协议测试资料中的原始版权信息；本次整理没有替第三方代码重新指定开源许可证。
