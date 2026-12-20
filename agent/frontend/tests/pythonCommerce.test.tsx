// @vitest-environment jsdom
import {act} from 'react';
import {createRoot} from 'react-dom/client';
import {it,expect,vi} from 'vitest';
import {readConfirmations,mergeConfirmations} from '../src/lib/confirmations';
import CouponCenter from '../src/components/CouponCenter';
import ConfirmationCards from '../src/components/ConfirmationCards';
import type {TradeConfirmation} from '../src/types';

const card:TradeConfirmation={confirmation_id:'c1',operation_id:'op1',buyer_id:'alice',session_id:'s1',action:'create',status:'pending',snapshot_hash:'a'.repeat(64),expires_at:'2099-01-01T00:00:00Z',expired:false,result:null,
 payload:{items:[{product_id:'P1001',sku_id:'P1001-S1',title:'背包',unit_price_minor:18900,quantity:1,currency:'CNY'}],shipping_address:{recipient_name:'演示买家',country:'CN',state:'',city:'杭州',address_line:'演示地址',postal_code:'',phone:''},total_amount_minor:15900,gross_amount_minor:18900,discount_minor:3000,currency:'CNY',amount_scope:'merchandise_only',order_kind:'checkout_demo'}};

it('优惠后确认必须满足原额减优惠等于应付，不能把折扣当作结构异常',()=>{
 expect(readConfirmations([card])).toHaveLength(1);
 expect(readConfirmations([{...card,payload:{...card.payload,total_amount_minor:1}}])).toHaveLength(0);
 expect(readConfirmations([{...card,payload:{...card.payload,gross_amount_minor:20000}}])).toHaveLength(0);
 expect(readConfirmations([{...card,payload:{...card.payload,discount_minor:19000}}])).toHaveLength(0);
});

it.each(['PENDING_PAYMENT','PAID','CLOSED','CANCELLED'] as const)('识别真实结算状态%s',status=>{
 expect(readConfirmations([{...card,status:'approved',result:{order_id:'o1',status,total_amount_minor:15900,total_amount_major:159,currency:'CNY',cancel_reason:null}}])).toHaveLength(1);
});

it('迟到的已确认事件不能把已支付订单降回待支付',()=>{
 const paid:TradeConfirmation={...card,status:'approved',result:{order_id:'o1',status:'PAID',total_amount_minor:15900,total_amount_major:159,currency:'CNY',cancel_reason:null}};
 const pending:TradeConfirmation={...paid,result:{...paid.result!,status:'PENDING_PAYMENT'}};
 expect(mergeConfirmations([paid],[pending])[0].result?.status).toBe('PAID');
});

it('领取后先显示受理，查询终态后展示真实券，不自动批准订单',async()=>{
 (globalThis as any).IS_REACT_ACT_ENVIRONMENT=true;
 const host=document.createElement('div');document.body.append(host);const root=createRoot(host);
 const request=vi.fn(async(path:string)=>path==='/coupons/templates'?{templates:[{template_id:'t1',threshold:10000,discount:3000,currency:'CNY',remaining:2}]}:path==='/coupons'?{coupons:[{coupon_id:'coupon1',status:'AVAILABLE',expires_at:'2099-01-01'}]}:path.includes('/claim')?{request_id:'r1',status:'ACCEPTED'}:{request_id:'r1',status:'GRANTED'});
 const click=async(name:string)=>{await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent===name)!.click());};
 try{
  await act(async()=>root.render(<CouponCenter request={request}/>));
  await click('查询可领券与我的券');await click('领取');
  expect(host.textContent).toContain('ACCEPTED');expect(host.textContent).not.toContain('GRANTED');
  // 查询路由须按申请编号区分，而不是仅匹配claim一词。
  request.mockImplementation(async(path:string)=>path.startsWith('/coupon-claims/')?{request_id:'r1',status:'GRANTED'}:{coupons:[{coupon_id:'coupon1',status:'AVAILABLE',expires_at:'2099-01-01'}]});
  await click('查询领取结果');expect(host.textContent).toContain('GRANTED');
  expect(request.mock.calls.some(c=>c[0].includes('/resolve'))).toBe(false);
 }finally{await act(async()=>root.unmount());host.remove();}
});

it('新确认卡显示优惠额，只有点击确认才提交用户决议',async()=>{
 (globalThis as any).IS_REACT_ACT_ENVIRONMENT=true;
 const host=document.createElement('div');document.body.append(host);const root=createRoot(host);const resolve=vi.fn();
 try{
  await act(async()=>root.render(<ConfirmationCards confirmations={[card]} busy={false} error={null} onResolve={resolve} onCancelOrder={()=>{}} onRefresh={()=>{}}/>));
  expect(resolve).not.toHaveBeenCalled();expect(host.textContent).toContain('优惠');
  await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='确认创建待支付订单')!.click());
  expect(resolve).toHaveBeenCalledWith(card,true);
 }finally{await act(async()=>root.unmount());host.remove();}
});
