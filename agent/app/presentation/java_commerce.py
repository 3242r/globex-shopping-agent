"""Python 作为买家入口代理营销查询/领券；不保存第二套交易账本。"""
from fastapi import HTTPException, Query, Request
from app.presentation.identity import require_buyer
from app.presentation.confirmations import confirmation_error
from app.infrastructure.java_trade_store import JavaTradeStore
import hashlib
from urllib.parse import quote


def register_java_commerce_routes(api, container):
    def store():
        value = container().trade_store
        if not isinstance(value, JavaTradeStore):
            raise HTTPException(404, 'Java交易模式未启用')
        return value

    @api.get('/commerce/coupons/templates')
    async def templates(request: Request, buyer_id: str = Query(min_length=1)):
        buyer = await require_buyer(request, buyer_id)
        try:
            data = await store()._request('GET','/agent/v1/coupon-templates',buyer_id=buyer)
            return {'templates':[{'template_id':x['templateId'],'threshold':x['thresholdMinor'],
                'discount':x['discountMinor'],'currency':x['currency'],'remaining':x['remaining'],
                'expires_at':x['expiresAt']} for x in data['items']]}
        except ValueError as error:
            raise confirmation_error(error) from error

    @api.get('/commerce/coupons')
    async def coupons(request: Request, buyer_id: str = Query(min_length=1)):
        buyer = await require_buyer(request, buyer_id)
        try:
            return {'coupons': await store().coupons(buyer)}
        except ValueError as error:
            raise confirmation_error(error) from error

    @api.post('/commerce/coupons/{template_id}/claim',status_code=202)
    async def claim(template_id: str, request: Request, buyer_id: str = Query(min_length=1)):
        buyer = await require_buyer(request, buyer_id)
        # 一人同模板只领一次；同一申请重试保持稳定键。
        key = 'agent-claim:' + hashlib.sha256(template_id.encode()).hexdigest()[:40]
        try:
            data = await store()._request('POST','/api/v1/coupon-claims',buyer_id=buyer,
                body={'templateId':template_id},key=key)
            return {'request_id':data['requestId'],'status':data['status'],'error_code':data.get('errorCode')}
        except ValueError as error:
            raise confirmation_error(error) from error

    @api.get('/commerce/coupon-claims/{request_id}')
    async def claim_status(request_id: str, request: Request, buyer_id: str = Query(min_length=1)):
        buyer = await require_buyer(request, buyer_id)
        try:
            data = await store()._request('GET','/api/v1/coupon-claims/'+quote(request_id,safe=''),buyer_id=buyer)
            return {'request_id':data['requestId'],'status':data['status'],'error_code':data.get('errorCode')}
        except ValueError as error:
            raise confirmation_error(error) from error
