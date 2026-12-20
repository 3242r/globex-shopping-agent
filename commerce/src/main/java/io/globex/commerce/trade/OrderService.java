package io.globex.commerce.trade;

import io.globex.commerce.AppProperties;
import io.globex.commerce.BusinessException;
import io.globex.commerce.api.Contracts.*;
import io.globex.commerce.persistence.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.List;
import java.util.UUID;

/** 单SKU/单币种本地交易；HTTP确认和模型工具严格分开。 */
@Service
public class OrderService {
    private final JdbcTemplate jdbc;
    private final SkuMapper skus;
    private final Idempotency dedup;
    private final JsonCodec json;
    private final AppProperties settings;
    public OrderService(JdbcTemplate jdbc,SkuMapper skus,Idempotency dedup,JsonCodec json,AppProperties settings) {
        this.jdbc=jdbc;this.skus=skus;this.dedup=dedup;this.json=json;this.settings=settings;
    }
    public Sku sku(String id) {
        Sku sku=skus.selectById(id);
        if(sku==null) { throw new BusinessException("NOT_FOUND","SKU not found"); }
        return sku;
    }
    public Sku createSku(SkuInput input,String key) {
        return dedup.run("admin","sku:"+key,input,Sku.class,() -> {
            Sku sku=new Sku();sku.skuId=input.skuId();sku.productId=input.productId();sku.merchantId=input.merchantId();
            sku.title=input.title();sku.priceMinor=input.priceMinor();sku.currency=input.currency();sku.stock=input.stock();sku.version=0L;
            skus.insert(sku);return sku;
        });
    }
    public Quote quote(String buyer,QuoteInput input) {
        Sku sku=sku(input.skuId());
        if(sku.stock<input.quantity()) { throw new BusinessException("OUT_OF_STOCK","Insufficient stock"); }
        long gross=Math.multiplyExact(sku.priceMinor,(long)input.quantity());
        long discount=0,couponVersion=0;
        String couponId=input.couponId();
        if(couponId!=null && !couponId.isBlank()) {
            List<CouponTerms> matches=jdbc.query("SELECT c.status,c.expires_at,c.version,t.merchant_id,t.currency,t.threshold_minor,t.discount_minor FROM user_coupon c JOIN coupon_template t ON t.template_id=c.template_id WHERE c.coupon_id=? AND c.buyer_id=?",
                    (r,n) -> new CouponTerms(r.getString(1),r.getTimestamp(2).toInstant(),r.getLong(3),r.getString(4),r.getString(5),r.getLong(6),r.getLong(7)),couponId,buyer);
            if(matches.isEmpty()) { throw new BusinessException("NOT_FOUND","Coupon not found"); }
            CouponTerms terms=matches.get(0);
            if(!"AVAILABLE".equals(terms.status()) || !terms.expiry().isAfter(Instant.now())) { throw new BusinessException("COUPON_UNAVAILABLE","Coupon is locked, used or expired"); }
            if(!sku.merchantId.equals(terms.merchant()) || !sku.currency.equals(terms.currency()) || gross<terms.threshold()) { throw new BusinessException("COUPON_NOT_APPLICABLE","Coupon merchant, currency or threshold mismatch"); }
            discount=terms.discount();couponVersion=terms.version();
        } else { couponId=null; }
        return new Quote(sku.skuId,sku.merchantId,input.quantity(),sku.priceMinor,gross,discount,gross-discount,
                sku.currency,couponId,sku.version,couponVersion,"merchandise_only_excludes_shipping_tax");
    }
    public ConfirmationView prepare(String buyer,QuoteInput input,String key) {
        return dedup.run(buyer,"prepare:"+key,input,ConfirmationView.class,() -> {
            Quote quote=quote(buyer,input);
            String id=UUID.randomUUID().toString(),hash=json.hash(quote);
            Instant expiry=Instant.now().plusSeconds(settings.confirmationTtlSeconds());
            jdbc.update("INSERT INTO order_confirmation(confirmation_id,buyer_id,session_id,payload_json,snapshot_hash,status,expires_at) VALUES(?,?,?,?,?,'PENDING',?)",
                    id,buyer,input.sessionId(),json.encode(quote),hash,Timestamp.from(expiry));
            return new ConfirmationView(id,"PENDING",hash,expiry,quote,null);
        });
    }
    public ConfirmationView confirmation(String buyer,String id) {
        return loadConfirmation(buyer,id,false).view();
    }
    private Confirmation loadConfirmation(String buyer,String id,boolean lock) {
        List<Confirmation> rows=jdbc.query("SELECT * FROM order_confirmation WHERE confirmation_id=? AND buyer_id=?"+(lock ? " FOR UPDATE" : ""),
                (r,n) -> new Confirmation(r.getString("session_id"),new ConfirmationView(id,r.getString("status"),r.getString("snapshot_hash"),
                        r.getTimestamp("expires_at").toInstant(),json.decode(r.getString("payload_json"),Quote.class),r.getString("order_id"))),id,buyer);
        if(rows.isEmpty()) { throw new BusinessException("NOT_FOUND","Confirmation not found"); }
        return rows.get(0);
    }
    public ConfirmationView resolve(String buyer,String id,Decision decision,String key) {
        return dedup.run(buyer,"resolve:"+key,List.of(id,decision),ConfirmationView.class,() -> {
            Confirmation confirmation=loadConfirmation(buyer,id,true);
            ConfirmationView view=confirmation.view();
            if(!confirmation.session().equals(decision.sessionId())) { throw new BusinessException("FORBIDDEN","Session mismatch"); }
            if(!view.snapshotHash().equals(decision.snapshotHash())) { throw new BusinessException("SNAPSHOT_CHANGED","Approval hash differs"); }
            if(!"PENDING".equals(view.status())) { return view; }
            if(!view.expiresAt().isAfter(Instant.now())) { return finishConfirmation(buyer,id,"EXPIRED",null); }
            if(!decision.approved()) { return finishConfirmation(buyer,id,"REJECTED",null); }
            Quote saved=view.quote();
            Quote current=quote(buyer,new QuoteInput(confirmation.session(),saved.skuId(),saved.quantity(),saved.couponId()));
            if(!sameTerms(saved,current)) { throw new BusinessException("RECONFIRM_REQUIRED","Price or discount changed; prepare a new confirmation"); }
            String order=UUID.randomUUID().toString();
            int updated=jdbc.update("UPDATE sku_inventory SET stock=stock-?,version=version+1 WHERE sku_id=? AND stock>=? AND price_minor=? AND currency=? AND merchant_id=?",
                    saved.quantity(),saved.skuId(),saved.quantity(),saved.unitPriceMinor(),saved.currency(),saved.merchantId());
            if(updated!=1) { throw new BusinessException("OUT_OF_STOCK_OR_REPRICED","Stock or price changed"); }
            if(saved.couponId()!=null) {
                int locked=jdbc.update("UPDATE user_coupon SET status='LOCKED',lock_order_id=?,version=version+1 WHERE coupon_id=? AND buyer_id=? AND status='AVAILABLE' AND expires_at>? AND version=?",
                        order,saved.couponId(),buyer,Timestamp.from(Instant.now()),saved.couponVersion());
                if(locked!=1) { throw new BusinessException("COUPON_CONFLICT","Coupon was changed; transaction rolled back"); }
            }
            jdbc.update("INSERT INTO trade_order(order_id,buyer_id,confirmation_id,sku_id,quantity,coupon_id,gross_minor,discount_minor,total_minor,currency,status,expires_at) VALUES(?,?,?,?,?,?,?,?,?,?,'PENDING_PAYMENT',?)",
                    order,buyer,id,saved.skuId(),saved.quantity(),saved.couponId(),saved.grossMinor(),saved.discountMinor(),saved.totalMinor(),saved.currency(),Timestamp.from(Instant.now().plusSeconds(settings.orderTtlSeconds())));
            return finishConfirmation(buyer,id,"ACCEPTED",order);
        });
    }
    private boolean sameTerms(Quote a,Quote b) {
        return a.skuId().equals(b.skuId()) && a.merchantId().equals(b.merchantId()) && a.quantity()==b.quantity()
                && a.unitPriceMinor()==b.unitPriceMinor() && a.discountMinor()==b.discountMinor() && a.currency().equals(b.currency())
                && a.couponVersion()==b.couponVersion();
    }
    private ConfirmationView finishConfirmation(String buyer,String id,String status,String order) {
        jdbc.update("UPDATE order_confirmation SET status=?,order_id=? WHERE confirmation_id=?",status,order,id);
        return confirmation(buyer,id);
    }
    public OrderView order(String buyer,String id) { return loadOrder(buyer,id,false); }
    private OrderView loadOrder(String buyer,String id,boolean lock) {
        List<OrderView> rows=jdbc.query("SELECT * FROM trade_order WHERE order_id=? AND buyer_id=?"+(lock ? " FOR UPDATE" : ""),
                (r,n) -> new OrderView(r.getString("order_id"),buyer,r.getString("confirmation_id"),r.getString("sku_id"),r.getInt("quantity"),r.getString("coupon_id"),
                        r.getLong("gross_minor"),r.getLong("discount_minor"),r.getLong("total_minor"),r.getString("currency"),r.getString("status"),r.getTimestamp("expires_at").toInstant()),id,buyer);
        if(rows.isEmpty()) { throw new BusinessException("NOT_FOUND","Order not found"); }
        return rows.get(0);
    }
    public OrderView cancel(String buyer,String id,String key) {
        return dedup.run(buyer,"cancel:"+key,id,OrderView.class,() -> {
            OrderView order=loadOrder(buyer,id,true);
            if("CANCELLED".equals(order.status()) || "CLOSED".equals(order.status())) { return order; }
            if(!"PENDING_PAYMENT".equals(order.status())) { throw new BusinessException("ORDER_STATE_CONFLICT","Paid order cannot be cancelled by this endpoint"); }
            return close(order,"CANCELLED");
        });
    }
    @Transactional(rollbackFor=Exception.class)
    public OrderView demoPay(String id) {
        if(!settings.demoPaymentsEnabled()) { throw new BusinessException("FORBIDDEN","Demo payments are disabled"); }
        List<String> buyers=jdbc.query("SELECT buyer_id FROM trade_order WHERE order_id=?",(r,n) -> r.getString(1),id);
        if(buyers.isEmpty()) { throw new BusinessException("NOT_FOUND","Order not found"); }
        String buyer=buyers.get(0);
        OrderView order=loadOrder(buyer,id,true);
        if("PAID".equals(order.status())) { return order; }
        if(!"PENDING_PAYMENT".equals(order.status())) { throw new BusinessException("ORDER_STATE_CONFLICT","Order is terminal"); }
        if(!order.expiresAt().isAfter(Instant.now())) { return close(order,"CLOSED"); }
        if(order.couponId()!=null) {
            int used=jdbc.update("UPDATE user_coupon SET status='USED',version=version+1 WHERE coupon_id=? AND buyer_id=? AND status='LOCKED' AND lock_order_id=?",order.couponId(),buyer,id);
            if(used!=1) { throw new BusinessException("COUPON_CONFLICT","Order does not own the locked coupon"); }
        }
        jdbc.update("UPDATE trade_order SET status='PAID',version=version+1 WHERE order_id=?",id);
        return order(buyer,id);
    }
    @Transactional(rollbackFor=Exception.class)
    public void closeExpired(String buyer,String id) {
        OrderView order=loadOrder(buyer,id,true);
        if("PENDING_PAYMENT".equals(order.status()) && !order.expiresAt().isAfter(Instant.now())) { close(order,"CLOSED"); }
    }
    private OrderView close(OrderView order,String status) {
        jdbc.update("UPDATE trade_order SET status=?,version=version+1 WHERE order_id=?",status,order.orderId());
        jdbc.update("UPDATE sku_inventory SET stock=stock+?,version=version+1 WHERE sku_id=?",order.quantity(),order.skuId());
        if(order.couponId()!=null) {
            int released=jdbc.update("UPDATE user_coupon SET status=CASE WHEN expires_at>? THEN 'AVAILABLE' ELSE 'EXPIRED' END,lock_order_id=NULL,version=version+1 WHERE coupon_id=? AND buyer_id=? AND status='LOCKED' AND lock_order_id=?",
                    Timestamp.from(Instant.now()),order.couponId(),order.buyerId(),order.orderId());
            if(released!=1) { throw new BusinessException("COUPON_CONFLICT","Coupon ownership changed; release rolled back"); }
        }
        return order(order.buyerId(),order.orderId());
    }
    private record Confirmation(String session,ConfirmationView view) { }
    private record CouponTerms(String status,Instant expiry,long version,String merchant,String currency,long threshold,long discount) { }
}
