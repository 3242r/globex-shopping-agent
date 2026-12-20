# 从一次买背包的请求看源码

先看 `src/main/java/io/globex/commerce/api/CommerceController.java`。这里是前端和 Python 都能访问的 HTTP 入口；然后顺着调用进入 `marketing/CouponService.java` 或 `trade/OrderService.java`。不要一开始钻消息队列内部。

## 1. 创建商品：价格从哪里来

管理员调用 `POST /admin/v1/skus`，例如：

```json
{"skuId":"demo-backpack","productId":"demo-product","merchantId":"demo-merchant","title":"演示轻便背包","priceMinor":20000,"currency":"CNY","stock":10}
```

`Contracts.SkuInput` 检查字段；`AuthFilter` 检查管理员令牌；`OrderService.createSku` 把数据通过 MyBatis-Plus `SkuMapper.insert` 写进 `sku_inventory`。

20000 是 200 元，不是 20000 元。以后模型说“这个商品多少钱”，必须调用 `java_sku`/`java_quote` 从 Java 读，不能自己决定金额。

## 2. 领取优惠券：为什么先返回申请编号

买家调用 `POST /api/v1/coupon-claims`，请求体只含 `templateId`。Alice/Bob 身份由令牌确定，请求不接收买家编号。

`CouponService.claim` 经 `Idempotency.run` 开启事务，一起保存：

```text
request_dedup：这次请求的键、请求体指纹、响应
claim_request：请求编号、买家、模板、ACCEPTED
outbox_event：CLAIM_REQUESTED、对应请求编号、PENDING
```

三条记录一起提交，失败一起回滚。返回 ACCEPTED 只表示已保存这项工作；尚未领取成功。

`OutboxRelay` 定时读待处理事件，锁住这一批记录，写 owner 和租约，然后提交事务。接着才调用本地消费者或 RocketMQ。外部调用没有占着数据库事务等。

`ClaimConsumer.handle` 处理事件，先执行 Redis Lua 预占，再在数据库事务中锁定这条申请。预算扣减的关键 SQL 是：

```sql
UPDATE coupon_template SET remaining=remaining-1
WHERE template_id=? AND remaining>0 AND expires_at>?
```

影响一行才继续发券；零行表示卖完或过期。插入 `user_coupon`，申请变为 GRANTED，随后提交。券表上的买家/模板唯一约束阻止重复发券。

若提交后响应丢失，再次消费会读到 GRANTED，只补 Redis 投影，不再扣预算。最终结果由 GET 申请状态查询，不靠猜测或“HTTP 没报错”。

## 3. 报价：200 元为什么变成 170 元

Python 调用 `JavaCommerceClient.quote`，发给 Java：

```json
{"sessionId":"session-1","skuId":"demo-backpack","quantity":1,"couponId":"实际用户券编号"}
```

`OrderService.quote` 读取数据库中的价格、库存、券归属与规则，检查券属于当前买家、没被锁/使用、没过期、商家相同、达到门槛。然后用整数算：

```text
商品金额 grossMinor = 20000 × 1
优惠 discountMinor = 3000
商品应付 totalMinor = 17000
```

它不是含运费税费的总到手价。报价也没有预留库存，因此报价后可能被别人买走。

## 4. 准备确认：模型还没有下单

`OrderService.prepare` 把这份报价保存到 `order_confirmation.payload_json`，计算内容指纹存 `snapshot_hash`，记录买家、会话、过期时间，状态为 PENDING。

指纹就是“这份确认内容的摘要编号”。前端同意时带回它，后端用它检查用户批准的是不是原来的报价。SHA-256 在这里只做内容一致性校验，不代替身份鉴权。

这时库存仍是 10，券仍为 AVAILABLE，尚无新订单。前端展示待确认报价，用户自己点确认。

## 5. 真正下单：为什么不用模型直接改数据库

前端调用 `/order-confirmations/{id}/resolve`，带 `sessionId`、原 `snapshotHash` 和 `approved:true`。

`OrderService.resolve` 在请求幂等事务内：

1. `SELECT ... FOR UPDATE` 锁定确认记录。
2. 核对所属买家、会话、指纹和过期时间。
3. 再查当前价格与优惠，变价则要求重新确认。
4. `UPDATE sku_inventory ... WHERE stock>=? AND price_minor=? ...` 扣库存。
5. `UPDATE user_coupon ... WHERE status='AVAILABLE' AND version=? ...` 锁券到这张订单。
6. 插入 PENDING_PAYMENT 订单，把确认单改为 ACCEPTED。

库存扣完、但锁券失败怎么办？它们共享同一事务，抛业务异常后库存扣减也回滚。不能先提交扣库存，再祈祷锁券成功。

同一确认重复点击会锁住同一条记录，第二个请求看到已 ACCEPTED，返回原订单。数据库的订单确认编号唯一约束也是一道保护。

## 6. 模拟支付、取消、超时

`demoPay`、`cancel`、`closeExpired` 都锁定同一张订单。支付把券 LOCKED→USED，订单变 PAID；取消/超时只处理待支付订单，归还库存、释放本订单锁住的券。

如果支付和取消同时来，谁先获得订单行锁就先完成状态变更，后来的请求读到新状态再决定允许还是拒绝。不能两个请求都按旧状态各执行一遍。

券到期后再释放会变 EXPIRED，不会重新变成可使用的券。这部分看 `OrderService.close`。

## 7. Python Agent 在哪

`integrations/python/globex_java_client.py` 是给原 Agent 工厂接入的适配器。`build_agent_tools` 返回四个 async 工具函数：查询商品、查券、报价、准备确认。`asyncio.to_thread` 把标准库阻塞 HTTP 调用放到线程，避免直接堵住 Agent 的事件循环；当前每次调用10秒超时。

适配器不是一个会思考的新 Agent，也没有训练新模型。它只是把 Java HTTP 接口包装成模型可调用的函数。是否选用哪个工具仍由原主/交易 Agent 决定。当前独立 HTTP 测试直接调用这些函数，没有声称跑过真实模型的自动选工具。

业务数据由 Java MySQL 管；Python 原有的会话、长期偏好、检索索引继续属于 Python。完整接入时，要统一商品标识和确认卡路由，并关闭被替换的旧交易写路径。
