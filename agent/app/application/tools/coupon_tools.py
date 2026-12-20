"""查券只读工具；领券、批准、付款由明确HTTP用户动作触发。"""
from app.application.tools.order_tools import _identity, _ok, _fail


def build_coupon_query_tool(store,bus):
    async def query_coupons_tool():
        """查询当前买家的真实优惠券。需要用券下单时将coupon_id传给create_order_tool。

        AVAILABLE仅是当前状态，能否使用须由准备确认及下单事务再次校验。
        """
        try:
            buyer,session=_identity()
            value={'coupons':await store.coupons(buyer)}
            bus.publish(session,'tool.result',{'tool':'query_coupons_tool',**value})
            return _ok(value)
        except ValueError as error:
            return _fail(str(error))
    return query_coupons_tool
