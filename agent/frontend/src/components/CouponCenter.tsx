import {useState} from "react";
type Request=(path:string,method?:string,body?:Record<string,unknown>)=>Promise<any>;
export default function CouponCenter({request}:{request:Request}){
 const [templates,setTemplates]=useState<any[]>([]),[coupons,setCoupons]=useState<any[]>([]),[claims,setClaims]=useState<Record<string,string>>({}),[message,setMessage]=useState(""),[busy,setBusy]=useState(false);
 async function refresh(){setBusy(true);try{const [a,b]=await Promise.all([request('/coupons/templates'),request('/coupons')]);setTemplates(a.templates);setCoupons(b.coupons);setMessage("");}catch(e){setMessage(e instanceof Error?e.message:"暂时无法查询优惠券");}finally{setBusy(false);}}
 async function claim(id:string){setBusy(true);try{const r=await request(`/coupons/${encodeURIComponent(id)}/claim`,'POST',{});setClaims(v=>({...v,[r.request_id]:r.status}));setMessage("领取申请已受理，请查询最终结果。");}catch(e){setMessage(e instanceof Error?e.message:"领取未完成");}finally{setBusy(false);}}
 async function poll(){setBusy(true);try{for(const id of Object.keys(claims)){const r=await request(`/coupon-claims/${id}`);setClaims(v=>({...v,[id]:r.status}));}const r=await request('/coupons');setCoupons(r.coupons);}catch(e){setMessage(e instanceof Error?e.message:"领取结果未知");}finally{setBusy(false);}}
 return <details className="order-detail"><summary>优惠券中心</summary><p>领取后可在对话中让智能体查询优惠券并生成优惠后的确认卡；最终适用性由服务端校验。</p><button disabled={busy} onClick={()=>void refresh()}>查询可领券与我的券</button><button disabled={busy||!Object.keys(claims).length} onClick={()=>void poll()}>查询领取结果</button>{message&&<p role="status">{message}</p>}
 {templates.map(t=><p key={t.template_id}>{t.template_id} · 满{t.threshold/100}减{t.discount/100} {t.currency} · 展示剩余{t.remaining}张（可能有缓存延迟） <button disabled={busy} onClick={()=>void claim(t.template_id)}>领取</button></p>)}
 {Object.entries(claims).map(([id,status])=><p key={id}>领取申请 {id}：{status}</p>)}
 {coupons.map(c=><p key={c.coupon_id}>优惠券ID <code>{c.coupon_id}</code> · {c.status} · 有效至{new Date(c.expires_at).toLocaleString('zh-CN')}</p>)}
 </details>;
}
