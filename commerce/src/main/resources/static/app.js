const $ = id => document.getElementById(id);
let confirmation = null;
let claimId = null;
let claimKey = crypto.randomUUID();
async function request(path, body, admin = false, key = crypto.randomUUID()) {
  const token = $(admin ? 'admin' : 'buyer').value.trim();
  if (!token) throw new Error('请填写对应的开发令牌');
  const response = await fetch(path, {method: body === undefined ? 'GET' : 'POST',
    headers: {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json', 'Idempotency-Key': key},
    body: body === undefined ? undefined : JSON.stringify(body)});
  const result = await response.json();
  if (!response.ok) throw new Error(`${response.status}: ${result.code || result.error} ${result.message || ''}`);
  return result;
}
function action(id, fn) {
  $(id).onclick = async () => {
    $(id).disabled = true;
    try { const result = await fn(); $('output').textContent = JSON.stringify(result, null, 2); $('status').textContent = '请求完成'; }
    catch (error) { $('status').textContent = error.message; }
    finally { $(id).disabled = false; }
  };
}
$('buyer').onchange = () => { confirmation=null;claimId=null;claimKey=crypto.randomUUID();$('coupon').value='';$('order').value='';$('output').textContent='';$('orderView').textContent='';$('confirmation').textContent='身份已切换，请重新生成确认'; };
action('seed', async () => {
  const sku=await request('/admin/v1/skus',{skuId:'demo-backpack',productId:'demo-product',merchantId:'demo-merchant',title:'演示轻便背包',priceMinor:20000,currency:'CNY',stock:10},true);
  const template=await request('/admin/v1/coupon-templates',{templateId:'demo-coupon',merchantId:'demo-merchant',thresholdMinor:10000,discountMinor:3000,budget:5,expiresAt:new Date(Date.now()+86400000).toISOString()},true);
  return {sku,template};
});
action('claim', async () => {const result=await request('/api/v1/coupon-claims',{templateId:'demo-coupon'},false,claimKey);claimId=result.requestId;$('claimHint').textContent='请求已接受；请查询最终结果，ACCEPTED不等于发券成功';return result;});
action('claimStatus', async () => {if(!claimId)throw new Error('请先领取');const result=await request('/api/v1/coupon-claims/'+claimId);$('claimHint').textContent=result.status;return result;});
action('coupons', async () => {const result=await request('/api/v1/coupons');const usable=result.items.find(c=>c.status==='AVAILABLE'&&Date.parse(c.expiresAt)>Date.now());if(usable)$('coupon').value=usable.couponId;return result;});
action('prepare', async () => {
  confirmation=await request('/api/v1/order-confirmations',{sessionId:'browser-demo',skuId:$('sku').value.trim(),quantity:Number($('quantity').value),couponId:$('coupon').value.trim()||null});
  $('confirmation').textContent=JSON.stringify(confirmation,null,2);return confirmation;
});
action('approve', async () => {
  if(!confirmation)throw new Error('请先查看订单确认');
  const result=await request('/api/v1/order-confirmations/'+confirmation.confirmationId+'/resolve',{sessionId:'browser-demo',snapshotHash:confirmation.snapshotHash,approved:true});
  if(result.orderId)$('order').value=result.orderId;$('confirmation').textContent=JSON.stringify(result,null,2);return result;
});
action('readOrder', async () => {const result=await request('/api/v1/orders/'+encodeURIComponent($('order').value));$('orderView').textContent=JSON.stringify(result,null,2);return result;});
action('cancel', async () => {const result=await request('/api/v1/orders/'+encodeURIComponent($('order').value)+'/cancel',{});$('orderView').textContent=JSON.stringify(result,null,2);return result;});
action('pay', async () => {const result=await request('/dev/v1/orders/'+encodeURIComponent($('order').value)+'/pay',{},true);$('orderView').textContent=JSON.stringify(result,null,2);return result;});
