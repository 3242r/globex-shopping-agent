"""同一交易工具/路由的本机演示入口；不调用模型，不模拟模型回答。"""
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
import json

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.infrastructure.settings import load_settings
from app.infrastructure.identity import IdentityPolicy
from app.infrastructure.java_trade_store import JavaTradeStore
from app.infrastructure.persistence.in_memory_repositories import InMemoryProductRepository
from app.infrastructure.persistence.sql.repositories import create_engine, bootstrap_schema, SqlSessionStore
from app.application.usecases.confirmation_service import ConfirmationService
from app.presentation.confirmations import register_confirmation_routes, confirmation_error, IdentityRequest
from app.presentation.java_commerce import register_java_commerce_routes
from app.presentation.identity import require_buyer, require_session
from app.infrastructure.tracing import TracingASGIMiddleware

ROOT=Path(__file__).resolve().parents[1]
state={}


@asynccontextmanager
async def lifespan(app):
    settings=load_settings(require_llm_key=False)
    if settings.identity_mode!='hmac':raise ValueError('Java演示也要求签名身份')
    store=JavaTradeStore(settings.java_commerce_url,settings.java_commerce_buyer_tokens)
    products=InMemoryProductRepository()
    await store.initialize_inventory(await products.list_all())
    products.bind_inventory(store.get_inventory);products.bind_quotes(store.get_quotes)
    data=ROOT/'.local/java-demo';data.mkdir(parents=True,exist_ok=True)
    engine=create_engine(f"sqlite+aiosqlite:///{data/'sessions.db'}")
    await bootstrap_schema(engine)
    app.state.identity_policy=IdentityPolicy.from_settings(settings)
    app.state.session_store=SqlSessionStore(engine)
    app.state.session_owner_binding=True
    state['container']=SimpleNamespace(trade_store=store,settings=settings)
    state['service']=ConfirmationService(products,store)
    # 仅写本机忽略文件，令牌不出现在日志、Git或演示页HTML中。
    access={buyer:app.state.identity_policy.issue(buyer) for buyer in settings.java_commerce_buyer_tokens}
    (ROOT.parent/'.local/demo-access.json').write_text(json.dumps(access),encoding='utf-8')
    try:yield
    finally:await engine.dispose()


app=FastAPI(lifespan=lifespan)
app.add_middleware(TracingASGIMiddleware)
register_confirmation_routes(app,lambda:state['service'])
register_java_commerce_routes(app,lambda:state['container'])


@app.get('/health')
async def health():return {'status':'ok','mode':'java-commerce-demo','real_model':False,'real_payment':False}


@app.get('/commerce/orders')
async def orders(request:Request,buyer_id:str=Query(min_length=1),status:str|None=None,offset:int=0,limit:int=20):
    buyer=await require_buyer(request,buyer_id)
    try:return await state['container'].trade_store.list_orders(buyer_id=buyer,status=status,offset=offset,limit=limit)
    except ValueError as error:raise confirmation_error(error) from error


@app.get('/commerce/orders/{order_id}')
async def order(order_id:str,request:Request,buyer_id:str=Query(min_length=1)):
    buyer=await require_buyer(request,buyer_id)
    try:return await state['container'].trade_store.get_order(order_id,buyer_id=buyer)
    except ValueError as error:raise confirmation_error(error) from error


class Cancel(IdentityRequest):
    reason:str


@app.post('/commerce/orders/{order_id}/cancel')
async def cancel(order_id:str,body:Cancel,request:Request):
    buyer=await require_buyer(request,body.buyer_id)
    await require_session(request,buyer,body.session_id)
    try:return await state['service'].prepare_cancel(buyer,body.session_id,order_id,body.reason)
    except ValueError as error:raise confirmation_error(error) from error


@app.api_route('/commerce/{rest:path}',methods=['GET','POST','PATCH','DELETE'])
async def unavailable(rest:str):raise HTTPException(503,'当前是Java交易联调入口，未连接模型；对话和其他功能请使用完整API。')


dist=ROOT/'frontend/dist'
if (dist/'assets').is_dir():app.mount('/assets',StaticFiles(directory=dist/'assets'),name='assets')


@app.get('/{rest:path}')
async def index(rest:str):
    if not (dist/'index.html').is_file():raise HTTPException(503,'请先在frontend运行npm run build')
    html=(dist/'index.html').read_text(encoding='utf-8')
    banner='<div style="background:#fff4d5;padding:8px 16px;color:#614500;font:14px sans-serif">Java＋Python交易联调：未连接大模型，未接真实支付。买家身份与访问令牌在本机 .local/demo-access.json。</div>'
    return HTMLResponse(html.replace('<body>','<body>'+banner))


if __name__=='__main__':
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=18084)
