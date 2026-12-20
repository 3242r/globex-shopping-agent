"""Java 权威交易端口。Python 只保存会话/检索证据，不复制订单和库存账本。"""
from __future__ import annotations

from datetime import datetime
from urllib.parse import quote, urlencode, urlsplit

import httpx
from opentelemetry.propagate import inject

from app.domain.order.ports.trade_store import TradeStore, TradeStoreError


class JavaTradeStore(TradeStore):
    def __init__(self, base_url: str, buyer_tokens: dict[str, str], *, timeout: float = 10, transport=None):
        parsed = urlsplit(base_url)
        if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('JAVA_COMMERCE_URL 必须是无凭据、无查询参数的 HTTP 服务地址')
        if parsed.scheme == 'http' and parsed.hostname not in {'127.0.0.1', 'localhost', '::1'}:
            raise ValueError('非本机 Java 交易服务必须使用 HTTPS')
        if not buyer_tokens or any(not isinstance(k, str) or not k or not isinstance(v, str) or len(v) < 24 for k,v in buyer_tokens.items()):
            raise ValueError('JAVA_COMMERCE_BUYER_TOKENS 必须配置买家到服务端凭据的映射')
        self._url, self._tokens = base_url.rstrip('/'), dict(buyer_tokens)
        self._timeout, self._transport = timeout, transport
        self._sku_ids: list[str] = []

    async def _request(self, method, path, *, buyer_id=None, body=None, key=None):
        if buyer_id is None:
            buyer_id = next(iter(self._tokens))  # 无身份读取仅用于公开商品目录。
        token = self._tokens.get(buyer_id)
        if token is None:
            raise TradeStoreError('FORBIDDEN', '当前买家没有绑定 Java 交易身份')
        headers = {'Authorization': 'Bearer ' + token}
        if key:
            headers['Idempotency-Key'] = key
        inject(headers)  # 传播技术链路字段；不传提示词或买家原文。
        try:
            async with httpx.AsyncClient(base_url=self._url, timeout=self._timeout, transport=self._transport,
                                         follow_redirects=False, trust_env=False) as client:
                response = await client.request(method, path, headers=headers, json=body)
        except httpx.RequestError:
            # 写请求可能已经提交，不降级到本地重做；使用同一操作ID查询/重试。
            raise TradeStoreError('JAVA_UNAVAILABLE', 'Java交易请求超时或连接失败；结果可能未知，请查询原操作，不能改走本地创建') from None
        if not 200 <= response.status_code < 300:
            try:
                code = response.json().get('code', 'JAVA_HTTP_ERROR')
            except (ValueError, AttributeError):
                code = 'JAVA_HTTP_ERROR'
            raise TradeStoreError(str(code), 'Java交易拒绝本次操作：' + str(code))
        try:
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except ValueError:
            raise TradeStoreError('JAVA_INVALID_RESPONSE', 'Java返回格式异常，不能按成功处理') from None

    async def initialize_inventory(self, products):
        self._sku_ids = [sku.sku_id for p in products for sku in p.skus]
        for buyer in self._tokens:
            identity = await self._request('GET', '/agent/v1/identity', buyer_id=buyer)
            if identity.get('buyer_id') != buyer:
                raise ValueError('Java凭据实际身份与配置的买家不一致')
        # 启动只读，不把 Python 商品种子写入 Java 或重置库存。
        await self._catalog()

    async def _catalog(self):
        data = await self._request('GET', '/agent/v1/catalog')
        items = data.get('items')
        if not isinstance(items, list) or any(not isinstance(x, dict) or not isinstance(x.get('skuId'), str)
                or type(x.get('stock')) is not int or x['stock'] < 0
                or type(x.get('priceMinor')) is not int or x['priceMinor'] < 0
                or x.get('currency') != 'CNY' for x in items):
            raise TradeStoreError('JAVA_INVALID_RESPONSE', 'Java商品目录结构异常')
        return items

    async def get_inventory(self, sku_ids=None):
        stocks = {x['skuId']: x['stock'] for x in await self._catalog()}
        ids = sku_ids if sku_ids is not None else self._sku_ids
        return {sku: stocks.get(sku, 0) for sku in ids}

    async def get_quotes(self, sku_ids):
        return {x['skuId']: {'unit_price_minor': x['priceMinor'], 'currency': x['currency'],
                            'stock': x['stock']}
                for x in await self._catalog() if x['skuId'] in sku_ids}

    @staticmethod
    def _confirmation(data, buyer_id, session_id):
        if (data.get('buyer_id') != buyer_id or data.get('session_id') != session_id
                or data.get('status') not in {'pending','approved','rejected'}
                or data.get('action') not in {'create','cancel'}
                or not isinstance(data.get('payload'),dict)
                or not isinstance(data.get('snapshot_hash'),str) or len(data['snapshot_hash']) != 64):
            raise TradeStoreError('JAVA_INVALID_RESPONSE','Java确认快照结构或归属异常')
        if data['status'] == 'approved':
            JavaTradeStore._order(data.get('result'), buyer_id)
        return data

    @staticmethod
    def _order(data, buyer_id):
        if (not isinstance(data,dict) or data.get('buyer_id') != buyer_id
                or data.get('status') not in {'PENDING_PAYMENT','PAID','CANCELLED','CLOSED'}
                or not isinstance(data.get('order_id'),str) or not data['order_id']
                or type(data.get('total_amount_minor')) is not int or data['total_amount_minor'] < 0
                or data.get('currency') != 'CNY' or not isinstance(data.get('lines'),list) or not data['lines']):
            raise TradeStoreError('JAVA_INVALID_RESPONSE','Java订单状态、金额或归属异常')
        return data

    async def prepare_confirmation(self, *, operation_id, buyer_id, session_id, action, payload, expires_at: datetime):
        data = await self._request('POST','/agent/v1/confirmations',buyer_id=buyer_id,
            body={'operation_id': operation_id,'session_id':session_id,'action':action,
                  'payload':payload,'expires_at':expires_at.isoformat()})
        return self._confirmation(data,buyer_id,session_id)

    async def get_confirmation(self, confirmation_id, *, buyer_id, session_id):
        data = await self._request('GET','/agent/v1/confirmations/'+quote(confirmation_id,safe='')+'?'+urlencode({'session_id':session_id}),buyer_id=buyer_id)
        return self._confirmation(data,buyer_id,session_id)

    async def list_confirmations(self, *, buyer_id, session_id, limit=20):
        data=await self._request('GET','/agent/v1/confirmations?'+urlencode({'session_id':session_id,'limit':limit}),buyer_id=buyer_id)
        if not isinstance(data.get('confirmations'),list):
            raise TradeStoreError('JAVA_INVALID_RESPONSE','Java确认列表异常')
        return [self._confirmation(x,buyer_id,session_id) for x in data['confirmations']]

    async def resolve_confirmation(self, confirmation_id, *, buyer_id, session_id, snapshot_hash, approved):
        if type(approved) is not bool:
            raise TradeStoreError('INVALID_ARGUMENT','确认动作必须是布尔值')
        data=await self._request('POST','/agent/v1/confirmations/'+quote(confirmation_id,safe='')+'/resolve',
            buyer_id=buyer_id,body={'session_id':session_id,'snapshot_hash':snapshot_hash,'approved':approved})
        return self._confirmation(data,buyer_id,session_id)

    async def get_order(self, order_id, *, buyer_id):
        return self._order(await self._request('GET','/agent/v1/orders/'+quote(order_id,safe=''),buyer_id=buyer_id),buyer_id)

    async def list_orders(self, *, buyer_id, status=None, offset=0, limit=20):
        params={'offset':offset,'limit':limit}
        if status is not None: params['status']=status
        data=await self._request('GET','/agent/v1/orders?'+urlencode(params),buyer_id=buyer_id)
        if not isinstance(data.get('orders'),list):
            raise TradeStoreError('JAVA_INVALID_RESPONSE','Java订单列表异常')
        data['orders']=[self._order(x,buyer_id) for x in data['orders']]
        return data

    async def coupons(self,buyer_id):
        data=await self._request('GET','/api/v1/coupons',buyer_id=buyer_id)
        if not isinstance(data.get('items'),list):
            raise TradeStoreError('JAVA_INVALID_RESPONSE','Java优惠券列表异常')
        return [{'coupon_id':x['couponId'],'template_id':x['templateId'],'status':x['status'],
                 'threshold':x['thresholdMinor'],'discount':x['discountMinor'],'currency':'CNY',
                 'expires_at':x['expiresAt'],'lock_order_id':x.get('lockOrderId')} for x in data['items']]
