"""仅创建本项目演示商品和券；已有数据不更新、不重置库存。"""
from pathlib import Path
from datetime import datetime,timezone,timedelta
from dotenv import dotenv_values
import httpx
from app.infrastructure.persistence.seed_products import build_seed_products


def main():
    root=Path(__file__).resolve().parents[2]
    env=dotenv_values(root/'commerce/.env')
    base='http://127.0.0.1:'+env.get('GLOBEX_JAVA_PORT','18083')
    admin={'Authorization':'Bearer '+env['GLOBEX_ADMIN_TOKEN']}
    buyer={'Authorization':'Bearer '+env['GLOBEX_ALICE_TOKEN']}
    with httpx.Client(base_url=base,timeout=15,trust_env=False) as client:
        for product in build_seed_products():
            if product.product_id not in {'P1001','P1018','P1049'}:continue
            for sku in product.skus:
                if sku.price.currency!='CNY':continue
                existing=client.get('/api/v1/skus/'+sku.sku_id,headers=buyer)
                if existing.status_code==200:continue
                existing.raise_for_status() if existing.status_code!=404 else None
                body={'skuId':sku.sku_id,'productId':product.product_id,'merchantId':'demo-shop',
                    'title':product.title,'priceMinor':sku.price.amount_in_minor_units,'currency':'CNY','stock':20}
                result=client.post('/admin/v1/skus',headers={**admin,'Idempotency-Key':'seed-'+sku.sku_id},json=body)
                result.raise_for_status()
        existing=client.get('/api/v1/coupon-templates/welcome-java',headers=buyer)
        if existing.status_code==404:
            result=client.post('/admin/v1/coupon-templates',headers={**admin,'Idempotency-Key':'seed-welcome-java'},json={
                'templateId':'welcome-java','merchantId':'demo-shop','thresholdMinor':10000,'discountMinor':3000,
                'budget':100,'expiresAt':(datetime.now(timezone.utc)+timedelta(days=30)).isoformat()})
            result.raise_for_status()
        else:existing.raise_for_status()
    print('Java demo catalog and coupon ready; existing stock and prices preserved.')


if __name__=='__main__':main()
