"""真实本机HTTP＋实际Python业务工具联调；不调用LLM，不接真实支付。"""
from pathlib import Path
import asyncio
import json
import sqlite3
import sys
import time
import uuid
from dotenv import dotenv_values
import httpx

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'agent'))
from app.infrastructure.settings import load_settings
from app.infrastructure.java_trade_store import JavaTradeStore
from app.infrastructure.persistence.in_memory_repositories import InMemoryProductRepository
from app.infrastructure.persistence.context_evidence import ContextEvidenceStore
from app.infrastructure.context import ShoppingContext, ShoppingContextSnapshot
from app.infrastructure.eventbus import TradeEventBus
from app.application.usecases.confirmation_service import ConfirmationService
from app.application.usecases.order_usecases import PlaceOrderUseCase, QueryOrderUseCase, CancelOrderUseCase
from app.application.tools.order_tools import build_create_order_tool, build_query_order_tool, build_cancel_order_tool


async def main():
    settings=load_settings(require_llm_key=False)
    env=dotenv_values(ROOT/'commerce/.env')
    access=json.loads((ROOT/'.local/demo-access.json').read_text())
    session=uuid.uuid4().hex
    store=JavaTradeStore(settings.java_commerce_url,settings.java_commerce_buyer_tokens)
    repo=InMemoryProductRepository();await store.initialize_inventory(await repo.list_all())
    repo.bind_inventory(store.get_inventory);repo.bind_quotes(store.get_quotes)
    service=ConfirmationService(repo,store)
    evidence=ContextEvidenceStore(ROOT/'.local/smoke-evidence.db')
    await evidence.save('alice',session,'products',{'hits':[{'product_id':'P1018','default_sku_id':'P1018-S1','skus':[{'sku_id':'P1018-S1'}]}]})
    bus=TradeEventBus()
    create=build_create_order_tool(PlaceOrderUseCase(service),bus,evidence)
    query=build_query_order_tool(QueryOrderUseCase(store),bus)
    cancel=build_cancel_order_tool(CancelOrderUseCase(service),bus)
    address=dict(recipient_name='Synthetic buyer',country='CN',state='',city='Shanghai',address_line='Synthetic test address',postal_code='',phone='')
    sku='P1018-S1';initial=(await store.get_inventory([sku]))[sku]
    headers={'Authorization':'Bearer '+access['alice']}
    async with httpx.AsyncClient(base_url='http://127.0.0.1:18084',timeout=20,trust_env=False) as client:
        async def call(path,body=None,*,buyer='alice',expected=200):
            path+=('&' if '?' in path else '?')+'buyer_id='+buyer
            response=await client.request('GET' if body is None else 'POST','/commerce'+path,json=body,
                headers={'Authorization':'Bearer '+access[buyer]})
            assert response.status_code==expected,(path,response.status_code,response.text[:250])
            return response.json()
        # HTTP入口拒绝未认证调用。
        assert (await client.get('/commerce/coupons?buyer_id=alice')).status_code==401
        # 创建会话和第一张确认，然后拒绝：不能扣库存。
        first=await call('/confirmations/orders',dict(buyer_id='alice',session_id=session,
            items=[dict(product_id='P1018',sku_id=sku,quantity=1)],shipping_address=address))
        c=first['confirmation']
        await call('/confirmations/'+c['confirmation_id']+'/resolve',dict(buyer_id='alice',session_id=session,snapshot_hash=c['snapshot_hash'],approved=False))
        assert (await store.get_inventory([sku]))[sku]==initial
        # 每次冒烟新建合成券模板，避免更改或清空历史开发数据。
        template='smoke-'+uuid.uuid4().hex[:12]
        async with httpx.AsyncClient(base_url=settings.java_commerce_url,timeout=20,trust_env=False) as java:
            from datetime import datetime,timezone,timedelta
            admin={'Authorization':'Bearer '+env['GLOBEX_ADMIN_TOKEN'],'Idempotency-Key':template}
            r=await java.post('/admin/v1/coupon-templates',headers=admin,json={'templateId':template,'merchantId':'demo-shop','thresholdMinor':10000,'discountMinor':3000,'budget':2,'expiresAt':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()})
            r.raise_for_status()
            claim=await call('/coupons/'+template+'/claim',{},expected=202)
            for _ in range(30):
                claimed=await call('/coupon-claims/'+claim['request_id'])
                if claimed['status']!='ACCEPTED':break
                await asyncio.sleep(.2)
            assert claimed['status']=='GRANTED',claimed
            coupons=(await call('/coupons'))['coupons']
            coupon=next(x['coupon_id'] for x in coupons if x['template_id']==template)
            token=ShoppingContext.set(ShoppingContextSnapshot(session,'alice','zh-CN','CNY'))
            try:
                def value(chunk):
                    assert chunk.state.value=='success',str(chunk)
                    return json.loads(chunk.content[0].text)
                prepared=value(await create(product_id='P1018',sku_id=sku,shipping_address=address,coupon_id=coupon))['confirmation']
                assert prepared['payload']['discount_minor']==3000
                assert (await store.get_inventory([sku]))[sku]==initial
                decision=dict(buyer_id='alice',session_id=session,snapshot_hash=prepared['snapshot_hash'],approved=True)
                path='/confirmations/'+prepared['confirmation_id']+'/resolve'
                await call(path,{**decision,'snapshot_hash':'0'*64},expected=409)
                # 同一确认并发批准，只能创建一个订单并扣一次库存。
                a,b=await asyncio.gather(call(path,decision),call(path,decision))
                order=a['order']['order_id'];assert b['order']['order_id']==order
                assert a['order']['status']=='PENDING_PAYMENT'
                assert (await store.get_inventory([sku]))[sku]==initial-1
                assert value(await query(order))['status']=='PENDING_PAYMENT'
                await call('/orders/'+order,buyer='bob',expected=404)
                cancellation=value(await cancel(order,'Synthetic cancellation'))['confirmation']
                await call('/confirmations/'+cancellation['confirmation_id']+'/resolve',dict(buyer_id='alice',session_id=session,snapshot_hash=cancellation['snapshot_hash'],approved=True))
                assert (await store.get_inventory([sku]))[sku]==initial
                assert next(x for x in await store.coupons('alice') if x['coupon_id']==coupon)['status']=='AVAILABLE'
                # 新确认使用已释放的券，模拟支付后重放批准必须返回当前PAID状态。
                second=value(await create(product_id='P1018',sku_id=sku,shipping_address=address,coupon_id=coupon))['confirmation']
                path='/confirmations/'+second['confirmation_id']+'/resolve'
                decision=dict(buyer_id='alice',session_id=session,snapshot_hash=second['snapshot_hash'],approved=True)
                approved=await call(path,decision);paid_order=approved['order']['order_id']
                paid=await java.post('/dev/v1/orders/'+paid_order+'/pay',headers=admin);paid.raise_for_status()
                replay=await call(path,decision);assert replay['order']['status']=='PAID'
                assert next(x for x in await store.coupons('alice') if x['coupon_id']==coupon)['status']=='USED'
                assert (await call('/orders?status=PAID'))['total']>=1
            finally:ShoppingContext.reset(token)
    # Python会话数据库里不能存在已创建的本地交易。
    db=sqlite3.connect(ROOT/'agent/.local/java-demo/sessions.db')
    local_counts={}
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        if 'order' in name or 'inventory' in name or 'confirmation' in name:
            local_counts[name]=db.execute('SELECT COUNT(*) FROM "'+name+'"').fetchone()[0]
    assert all(n==0 for n in local_counts.values()),local_counts
    summary={'status':'PASS','real_http':True,'python_business_tools':True,'real_model':False,'real_payment':False,
        'cases':['signed_identity','reject_no_write','coupon_outbox','tool_prepare','wrong_hash','concurrent_approval','buyer_isolation','cancel_inventory_coupon_release','payment_replay_current_state','python_no_trade_double_write'],
        'python_trade_table_rows':local_counts}
    out=ROOT/'verification/http-smoke.json';out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False))


if __name__=='__main__':asyncio.run(main())
