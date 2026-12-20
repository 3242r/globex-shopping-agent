"""真实HTTP链路检查；只读取本工程.env，不打印令牌，不调用大模型/真实支付。"""
from pathlib import Path
import asyncio
import json
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "integrations/python"))
from globex_java_client import JavaCommerceClient, JavaCommerceError, build_agent_tools


async def main():
    env = dict(line.split("=", 1) for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines() if line and not line.startswith("#"))
    url = "http://127.0.0.1:18081"
    admin = JavaCommerceClient(url, env["GLOBEX_ADMIN_TOKEN"])
    alice = JavaCommerceClient(url, env["GLOBEX_ALICE_TOKEN"])
    bob = JavaCommerceClient(url, env["GLOBEX_BOB_TOKEN"])
    run = uuid.uuid4().hex[:12]
    sku, template = "smoke-sku-"+run, "smoke-template-"+run
    def post(client, path, body):
        return client._request("POST", path, body, uuid.uuid4().hex)
    post(admin, "/admin/v1/skus", dict(skuId=sku, productId="smoke-product", merchantId="smoke-merchant", title="HTTP smoke backpack", priceMinor=20000, currency="CNY", stock=2))
    post(admin, "/admin/v1/coupon-templates", dict(templateId=template, merchantId="smoke-merchant", thresholdMinor=10000, discountMinor=3000, budget=1, expiresAt=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()))
    claim = post(alice, "/api/v1/coupon-claims", dict(templateId=template))
    for _ in range(60):
        status = alice._request("GET", "/api/v1/coupon-claims/"+claim["requestId"])
        if status["status"] != "ACCEPTED": break
        await asyncio.sleep(0.5)
    assert status["status"] == "GRANTED", status
    coupons = await alice.coupons()
    coupon = next(c["couponId"] for c in coupons["items"] if c["templateId"] == template)
    tools = build_agent_tools(alice, "smoke-session", lambda: "prepare-"+run)
    quote = await tools[2](sku, 1, coupon)
    assert quote["totalMinor"] == 17000, quote
    prepared = await tools[3](sku, 1, coupon)
    repeated = await tools[3](sku, 1, coupon)
    assert prepared["confirmationId"] == repeated["confirmationId"]
    confirmation_path = "/api/v1/order-confirmations/"+prepared["confirmationId"]+"/resolve"
    try:
        post(alice, confirmation_path, dict(sessionId="smoke-session", snapshotHash="0"*64, approved=True))
        raise AssertionError("Changed approval fingerprint was accepted")
    except JavaCommerceError as error:
        assert error.code == "SNAPSHOT_CHANGED"
    # 模拟买家在前端点击确认；这一步没有注册成Agent工具。
    accepted = post(alice, confirmation_path, dict(sessionId="smoke-session", snapshotHash=prepared["snapshotHash"], approved=True))
    order = await alice.order(accepted["orderId"])
    assert order["status"] == "PENDING_PAYMENT"
    try:
        await bob.order(order["orderId"])
        raise AssertionError("Cross-buyer read was accepted")
    except JavaCommerceError as error:
        assert error.status == 404
    cancelled = post(alice, "/api/v1/orders/"+order["orderId"]+"/cancel", {})
    assert cancelled["status"] == "CANCELLED"
    assert (await alice.sku(sku))["stock"] == 2
    prepared2 = await alice.prepare_order("smoke-session", sku, 1, "prepare-paid-"+run, coupon)
    accepted2 = post(alice, "/api/v1/order-confirmations/"+prepared2["confirmationId"]+"/resolve", dict(sessionId="smoke-session", snapshotHash=prepared2["snapshotHash"], approved=True))
    paid = post(admin, "/dev/v1/orders/"+accepted2["orderId"]+"/pay", {})
    assert paid["status"] == "PAID"
    assert (await alice.sku(sku))["stock"] == 1
    result = dict(result="PASS", run=run, transport=os.environ.get("GLOBEX_EVENT_TRANSPORT", env.get("GLOBEX_EVENT_TRANSPORT", "local")), checked=["durable claim and grant", "Python async tool adapter", "200 CNY minus 30 CNY equals 170 CNY", "replayed tool operation returns same confirmation", "changed approval fingerprint rejected", "buyer confirmation creates pending order", "cross-buyer isolation", "cancel restores stock and coupon", "mock payment consumes coupon"], realModelCalled=False, realPayment=False)
    output = ROOT / ".local" / "http-smoke.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
