"""Java边界合同：身份、失败关闭和权限边界；不访问真实服务或模型。"""
import json
from datetime import datetime, timezone, timedelta

import httpx
import pytest

from app.domain.order.ports.trade_store import TradeStoreError
from app.infrastructure.java_trade_store import JavaTradeStore


TOKEN = 'test-only-' + 'a' * 32


def store(handler):
    return JavaTradeStore('http://127.0.0.1:18083', {'alice': TOKEN}, transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_unknown_buyer_never_uses_another_buyers_token():
    calls=[]
    s=store(lambda r: calls.append(r))
    with pytest.raises(TradeStoreError, match='没有绑定'):
        await s.get_order('o1',buyer_id='bob')
    assert calls == []


@pytest.mark.asyncio
async def test_configured_token_identity_is_verified_at_startup():
    s=store(lambda r: httpx.Response(200,json={'buyer_id':'bob'}))
    with pytest.raises(ValueError,match='实际身份'):
        await s.initialize_inventory([])


@pytest.mark.asyncio
async def test_timeout_never_creates_a_local_order_or_retries():
    calls=[]
    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout('response lost',request=request)
    with pytest.raises(TradeStoreError,match='结果可能未知'):
        await store(handler).prepare_confirmation(operation_id='operation-1',buyer_id='alice',session_id='s1',
            action='create',payload={},expires_at=datetime.now(timezone.utc)+timedelta(minutes=1))
    assert len(calls)==1
    assert json.loads(calls[0].content)['operation_id']=='operation-1'


@pytest.mark.asyncio
@pytest.mark.parametrize('response',[
    httpx.Response(302,headers={'location':'https://example.com/steal'}),
    httpx.Response(200,text='not json'),
    httpx.Response(200,json=[]),
    httpx.Response(503,text='unavailable'),
])
async def test_invalid_or_redirect_response_is_not_success(response):
    with pytest.raises(TradeStoreError):
        await store(lambda r:response).get_order('o1',buyer_id='alice')


@pytest.mark.asyncio
async def test_order_response_must_belong_to_current_buyer():
    bad={'buyer_id':'bob','order_id':'o1','status':'PAID','total_amount_minor':17000,'currency':'CNY','lines':[{}]}
    with pytest.raises(TradeStoreError,match='归属异常'):
        await store(lambda r:httpx.Response(200,json=bad)).get_order('o1',buyer_id='alice')


@pytest.mark.asyncio
async def test_java_business_error_is_propagated_without_backend_response_body():
    with pytest.raises(TradeStoreError) as error:
        await store(lambda r:httpx.Response(409,json={'code':'RECONFIRM_REQUIRED','message':'private backend details'})).get_order('o1',buyer_id='alice')
    assert error.value.code=='RECONFIRM_REQUIRED'
    assert 'private backend' not in str(error.value)


@pytest.mark.asyncio
async def test_mock_stock_does_not_replace_missing_java_stock():
    s=store(lambda r:httpx.Response(200,json={'items':[{'skuId':'s1','stock':2,'priceMinor':20000,'currency':'CNY'}]}))
    assert await s.get_inventory(['s1','unknown'])=={'s1':2,'unknown':0}
    assert (await s.get_quotes(['s1']))['s1']['unit_price_minor']==20000


def test_remote_plain_http_and_embedded_credentials_are_rejected():
    for url in ['http://example.com','https://user:password@example.com','https://example.com?token=x']:
        with pytest.raises(ValueError):
            JavaTradeStore(url,{'alice':TOKEN})
