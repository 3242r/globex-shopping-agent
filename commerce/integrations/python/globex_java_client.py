"""Java业务HTTP适配器：买家令牌由服务端绑定，不向模型暴露确认/支付能力。

这个独立文件可以接入Globex工厂；不会自动改写原项目或双写旧交易库。
"""
from __future__ import annotations
import asyncio
import json
import urllib.error
import urllib.request
from dataclasses import dataclass


class JavaCommerceError(ValueError):
    def __init__(self,status,body):
        super().__init__(body.get("message",body.get("code","Java commerce request failed")))
        self.status,self.code=status,body.get("code","HTTP_ERROR")


@dataclass(frozen=True)
class JavaCommerceClient:
    base_url: str
    buyer_token: str

    def _request(self,method,path,body=None,key=None):
        headers={"Authorization":"Bearer "+self.buyer_token,"Content-Type":"application/json"}
        if key: headers["Idempotency-Key"]=key
        request=urllib.request.Request(self.base_url.rstrip("/")+path,
            data=json.dumps(body).encode() if body is not None else None,headers=headers,method=method)
        try:
            with urllib.request.urlopen(request,timeout=10) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            raise JavaCommerceError(error.code,json.load(error)) from None

    async def sku(self,sku_id):
        from urllib.parse import quote
        return await asyncio.to_thread(self._request,"GET","/api/v1/skus/"+quote(sku_id,safe=""))

    async def coupons(self):
        return await asyncio.to_thread(self._request,"GET","/api/v1/coupons")

    async def quote(self,session_id,sku_id,quantity,coupon_id=None):
        return await asyncio.to_thread(self._request,"POST","/api/v1/quotes",{
            "sessionId":session_id,"skuId":sku_id,"quantity":quantity,"couponId":coupon_id})

    async def prepare_order(self,session_id,sku_id,quantity,operation_id,coupon_id=None):
        return await asyncio.to_thread(self._request,"POST","/api/v1/order-confirmations",{
            "sessionId":session_id,"skuId":sku_id,"quantity":quantity,"couponId":coupon_id},operation_id)

    async def order(self,order_id):
        from urllib.parse import quote
        return await asyncio.to_thread(self._request,"GET","/api/v1/orders/"+quote(order_id,safe=""))


def build_agent_tools(client,session_id,operation_id_factory):
    """把函数交给现有AgentScope工具注册入口；上下文由服务端提供。

    operation_id_factory必须将tool_call_id映射到持久且可重放的操作ID，不能每次重试新建UUID。
    """
    async def java_sku(sku_id: str):
        """查询Java权威商品价格和库存。"""
        return await client.sku(sku_id)
    async def java_coupons():
        """查询当前买家优惠券，是否可用仍须通过报价核验。"""
        return await client.coupons()
    async def java_quote(sku_id: str,quantity: int,coupon_id: str=""):
        """计算商品金额和优惠，不包含运费与税费。"""
        return await client.quote(session_id,sku_id,quantity,coupon_id or None)
    async def java_prepare_order(sku_id: str,quantity: int,coupon_id: str=""):
        """仅准备订单确认，不能替买家批准或支付。"""
        return await client.prepare_order(session_id,sku_id,quantity,operation_id_factory(),coupon_id or None)
    return [java_sku,java_coupons,java_quote,java_prepare_order]
