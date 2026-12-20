# Globex Java 营销交易后端（可运行第一版）

业务示例：买家让 Python Agent 查到一个 200 元的背包，领取满 100 减 30 元优惠券。Agent 调 Java 得到商品金额 170 元，生成确认单；买家点击同意后 Java 扣库存、锁券并创建待支付订单。模拟支付核销优惠券；取消或超时关闭归还库存和优惠券。

金额统一使用人民币“分”的整数。报价只含商品，不含运费、税费；未接真实商家、物流和支付。

## 当前结构

```text
浏览器演示页 / Python async 工具适配器
                    ↓ HTTP
Spring Boot 3.5.9 / Java 17
 ├─ marketing：券模板、领券申请、发券、用户券
 ├─ trade：权威试算、确认单、库存、订单、模拟支付/取消
 ├─ events：MySQL Outbox、租约领取、本地投递或 RocketMQ
 └─ MySQL 8.4（业务事实） + Redis 7（Lua预占、到期索引）
```

一个 Java 进程，分业务包；没有先拆多个微服务。Python 负责模型决策，Java 负责金额与交易状态。MyBatis-Plus 用于 SKU 基础持久化，事务条件更新、锁定与 Outbox 使用 JdbcTemplate，二者共享 Spring 本地事务。

**本仓库的 `../agent` 已通过 JavaTradeStore 接入本服务。** 原桌面项目保留不变。Python 工具和用户确认路由统一调用 `/agent/v1` 桥接接口，Python 不双写订单库；真实模型工具选择仍未完成外部联调。请优先按仓库根 README 启动（Java 18083 / Python 18084），下文保留独立 Java 模块说明。

## 启动

需要 JDK 17、Maven、Docker Desktop Linux containers、Python 3.10+。

PowerShell 进入本目录后：

```powershell
.\scripts\setup.ps1
.\scripts\dev.ps1
```

脚本生成本工程 `.env`，随机开发令牌和数据库密码，不读取旧项目密钥，不覆盖已有 `.env`。Maven 使用本目录镜像配置，不修改全局 Maven 配置。

启动后打开 <http://127.0.0.1:18081/>。从本地 `.env` 分别复制 `GLOBEX_ADMIN_TOKEN` 与 `GLOBEX_ALICE_TOKEN` 到页面对应输入框，点击“创建演示商品和券”。令牌仅保存在页面内存中。演示种子是一次性创建，重复初始化会因主键冲突返回 409。

依次点击领券 → 查询领取结果（等待 GRANTED）→ 查询我的券 → 生成确认 → 阅读金额并确认 → 查询订单 → 取消，或使用管理员模拟支付。模拟支付不是实际扣款。

服务默认仅绑定 `127.0.0.1:18081`；MySQL、Redis 同样只映射本机端口。停止 Java 用 Ctrl+C；停止开发容器用 `docker compose stop`，保留数据。

### RocketMQ 模式

```powershell
.\scripts\dev.ps1 -RocketMQ
```

该模式额外启动本地 NameServer/Broker，切换真正的 MQ Producer/Consumer。Broker 的 `127.0.0.1` 广播配置仅适用于 Java 跑宿主机的演示方式。修改事件通路前先停止现有 Java 进程；不要同时运行两个使用同端口的应用。默认 local 模式的 Outbox 会直接调用本进程消费者，它不是 MQ。

## 测试

```powershell
mvn -s build-settings.xml test
python scripts/smoke.py
```

第一条使用 Testcontainers 新建独立 MySQL、Redis 容器，测试结束自动清理，不操作开发库。第二条要求开发服务已启动，在开发库创建带随机名称的演示数据，并在 `.local/http-smoke.json` 保存不含凭证的摘要。

23 项集成测试覆盖数据库迁移、权限、请求幂等、重复消息、最后一张券竞争、缓存丢失后重放、最后库存竞争、重复确认、同券重复使用、确认指纹与会话、确认超时、取消回补、订单过期、支付/取消竞争、Lua 重复预占与释放、Outbox 投递失败保留任务、未知订单404等。结果见 `verification/`；没有吞吐量或生产收益测量。

本机实际验证：`mvn verify` 的23项全部通过、零失败/错误/跳过；启动服务后分别以 local 和 RocketMQ 模式运行 Python HTTP 端到端脚本均为 PASS。真实 MQ 使用官方 `apache/rocketmq:5.3.2` NameServer/Broker。首次启动的数据卷权限问题已通过仅针对该卷的初始化容器修正，Broker 以官方非root用户运行。浏览器检查了页面可打开、布局及缺少开发令牌时的交互提示；已登录业务链路由 HTTP 脚本验证，没有声称逐个浏览器按钮均做了自动回归。

验证环境：JDK17.0.18、Maven3.9.9、Docker Desktop Linux containers、MySQL8.4、Redis7-alpine，2026-12-20。版本仅表示这次本机验证组合；未做依赖漏洞审计或生产认证。

## 一次领券的真实时序

1. 身份过滤器从开发令牌确定买家，拒绝模型提交 `buyer_id` 冒充用户。
2. 一个 MySQL 事务写请求幂等记录、`claim_request=ACCEPTED`、Outbox；HTTP 202 仅代表受理。
3. Relay 用短事务领取 Outbox，生成 owner 和 30 秒租约，提交事务后发送消息。
4. 消费者先在 Redis 执行 Lua 预占，再用 MySQL 事务锁定申请、条件扣减券预算、插入用户券、标记 GRANTED。缓存拒绝不是最终业务拒绝，数据库再次判定剩余量和有效期。
5. MySQL 提交后更新 Redis 预占和到期索引；投影更新失败允许重投，申请终态防止再次扣预算/发券。

与完整目标设计的区别：本版 Lua 在消费侧执行，**不是 HTTP 入口的高并发削峰闸门**。MySQL 的条件更新、唯一约束和状态承担正确性。Redis 缓存重建与全量对账尚未完成，不能宣传成已实现高并发秒杀链路。Redis 不可用时记录的任务等待重试，不会静默丢弃。

Outbox 最多尝试 8 次后进入 DEAD，需运营排查；MQ 消费重试最多 5 次后由 Broker 死信机制处理。目前没有死信管理页面与自动告警。Outbox SENT 代表发送成功，最终发券结果必须查询 `claim_request`。

## 一次下单的真实时序

1. Agent 请求 `/quotes` 获取 Java 的价格和优惠；再请求 `/order-confirmations` 保存金额快照与 SHA-256 内容指纹。
2. 模型只能准备确认，Python 工具列表不包含批准/支付接口。
3. 买家在页面确认，提交会话、确认 ID 与原指纹；服务端核对身份、会话、有效期，再查询当前报价。
4. 价格或优惠改变要求重新确认。库存变化用数据库 `stock >= quantity` 条件扣减处理，不因单纯库存版本变化强制重新确认价格。
5. 同一本地事务扣 SKU、将券 AVAILABLE→LOCKED、生成 PENDING_PAYMENT 订单、确认单改 ACCEPTED。任一环节冲突全部回滚。
6. 模拟支付与取消都先锁定订单行；只有待支付状态可转换。券状态更新还需匹配持有它的订单，避免归还/核销他人锁住的券。
7. 每 5 秒扫描过期订单，按同一状态机关闭；本版使用 Spring Scheduler，尚未接 XXL-Job。

`Idempotency-Key` 与请求体指纹在同一数据库事务保存。同键异参拒绝；同键重放返回保存的响应。响应可能是当时的 ACCEPTED/PENDING 快照，当前状态用 GET 查询。幂等键和结果当前未设置清理任务。

## 主要接口

| 接口 | 执行者 | 用途 |
|---|---|---|
| POST `/admin/v1/skus` | 管理员 | 创建演示 SKU |
| POST `/admin/v1/coupon-templates` | 管理员 | 创建券模板及预算 |
| POST `/api/v1/coupon-claims` | 买家 | 受理领券申请 |
| GET `/api/v1/coupon-claims/{id}` | 所属买家 | 查询最终领取状态 |
| GET `/api/v1/coupons` | 买家/受限工具 | 查询最多100张券 |
| GET `/api/v1/skus/{id}` | 买家/受限工具 | 权威商品价格库存 |
| POST `/api/v1/quotes` | 买家/受限工具 | 校验券规则、试算 |
| POST `/api/v1/order-confirmations` | 买家/受限工具 | 准备待买家确认的报价 |
| POST `/api/v1/order-confirmations/{id}/resolve` | 买家页面 | 接受/拒绝确认 |
| GET `/api/v1/orders/{id}` | 所属买家 | 查询订单 |
| POST `/api/v1/orders/{id}/cancel` | 所属买家 | 取消未支付订单 |
| POST `/dev/v1/orders/{id}/pay` | 开发管理员 | 模拟支付；默认关闭 |

写接口除模拟支付要求 `Idempotency-Key`。HTTP 鉴权使用 Authorization Bearer；开发管理员不可冒充买家。测试开发令牌是本地身份替身，不是正式 OAuth/SSO，也不是生产服务委托凭证。

## 接入原 Python 项目前还需做什么

`integrations/python/globex_java_client.py` 封装真实异步 HTTP 调用和四个模型工具：商品查询、我的券、报价、准备确认。`scripts/smoke.py` 演示工具函数调用；并不证明真实模型一定会选择正确工具。

完整接入要在原 Globex 工厂注册这些工具，建立检索商品 ID→Java SKU 的映射，把准备确认事件变成 AG-UI 确认卡，买家确认路由统一到 Java，并关闭该链路的旧 Python 写订单入口。不要在 Python 算一套价格、Java 再维护另一套。工具操作 ID 必须由 Runtime 持久化绑定本次 tool_call_id，重试复用原键。当前绑定两个固定开发买家，生产接入需要买家/会话/能力受限委托凭证，不能把真实买家全权限令牌直接交给模型或不受信任工具。

## 后续实施清单

- 原 Globex AgentScope/AG-UI 全链路集成与真实模型验证。
- Gateway、Nacos、正式身份与服务间委托授权。
- EasyExcel 批量发券、XXL-Job、批次恢复管理。
- Redisson 缓存重建协调、ZSet/Pipeline 读路径与对账；当前只写到期索引，列表直接查 MySQL。
- 有业务规模依据后再引入分片、BloomFilter；当前没有分库分表。
- 审计、限流、监控告警、死信人工处理与有依据的性能测试。

目前没有集成上述组件，也没有真实退款/物流/支付。完整目标设计见相邻目录 `globex-java-design/README.md`。
