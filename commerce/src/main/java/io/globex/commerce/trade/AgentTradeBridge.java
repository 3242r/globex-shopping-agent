package io.globex.commerce.trade;

import io.globex.commerce.BusinessException;
import io.globex.commerce.api.Contracts.*;
import io.globex.commerce.persistence.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import jakarta.validation.constraints.*;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.*;

/** Python TradeStore 端口的 Java 实现。所有金额、决议、库存、券仍由 MySQL 负责。 */
@Service
public class AgentTradeBridge {
    public record Prepare(@NotBlank @Size(max=64) String operation_id,
            @NotBlank @Size(max=64) String session_id,
            @NotBlank @Pattern(regexp="create|cancel") String action,
            @NotNull Map<String,Object> payload, @NotNull Instant expires_at) { }
    public record Resolve(@NotBlank @Size(max=64) String session_id,
            @NotBlank @Pattern(regexp="[a-f0-9]{64}") String snapshot_hash,
            @NotNull Boolean approved) { }
    private final JdbcTemplate jdbc;
    private final OrderService orders;
    private final JsonCodec json;
    private final Idempotency dedup;
    public AgentTradeBridge(JdbcTemplate jdbc,OrderService orders,JsonCodec json,Idempotency dedup) {
        this.jdbc=jdbc;this.orders=orders;this.json=json;this.dedup=dedup;
    }
    private BusinessException invalid(String message) { return new BusinessException("INVALID_ARGUMENT",message); }
    private String text(Map<String,Object> object,String field) {
        if(!(object.get(field) instanceof String value) || value.isBlank() || value.length()>300) {
            throw invalid("Missing or invalid "+field);
        }
        return value;
    }
    @SuppressWarnings("unchecked")
    private Map<String,Object> object(Object value) {
        if(!(value instanceof Map<?,?>)) { throw invalid("Expected an object"); }
        return (Map<String,Object>)value;
    }
    private Map<String,Object> line(Sku sku,int quantity) {
        return Map.of("product_id",sku.productId,"sku_id",sku.skuId,"title",sku.title,
                "unit_price_minor",sku.priceMinor,"currency",sku.currency,"quantity",quantity);
    }
    private Map<String,Object> amountPayload(Sku sku,int quantity,long gross,long discount,long total) {
        Map<String,Object> payload=new LinkedHashMap<>();
        payload.put("items",List.of(line(sku,quantity)));
        payload.put("currency",sku.currency);payload.put("gross_amount_minor",gross);
        payload.put("discount_minor",discount);payload.put("total_amount_minor",total);
        payload.put("amount_scope","merchandise_only");payload.put("order_kind","checkout_demo");
        return payload;
    }
    @Transactional(rollbackFor=Exception.class)
    public Map<String,Object> prepare(String buyer,Prepare input) {
        // 幂等表锁与准备确认共用事务；重试返回实时读取的确认，不返回旧订单状态。
        String id=dedup.run(buyer,"agent-prepare:"+input.operation_id(),input,String.class,() -> {
            Instant expiry=input.expires_at().isBefore(Instant.now().plusSeconds(300))
                    ? input.expires_at() : Instant.now().plusSeconds(300);
            if(!expiry.isAfter(Instant.now())) { throw invalid("Confirmation already expired"); }
            Map<String,Object> payload;
            String legacy=null;
            if("create".equals(input.action())) {
                Object raw=input.payload().get("items");
                if(!(raw instanceof List<?> lines) || lines.size()!=1) {
                    throw invalid("Java checkout currently supports exactly one SKU per order");
                }
                Map<String,Object> item=object(lines.get(0));
                Sku sku=orders.sku(text(item,"sku_id"));
                if(!sku.productId.equals(text(item,"product_id"))) { throw invalid("SKU does not belong to product"); }
                Object quantity=item.get("quantity");
                if(!(quantity instanceof Integer qty) || qty<1 || qty>100) { throw invalid("Quantity must be an integer from 1 to 100"); }
                Map<String,Object> address=object(input.payload().get("shipping_address"));
                for(String field:List.of("recipient_name","country","city","address_line")) { text(address,field); }
                if(!"CN".equals(address.get("country"))) { throw invalid("Demo Java checkout only supports CN addresses"); }
                Map<String,Object> safeAddress=new LinkedHashMap<>();
                for(String field:List.of("recipient_name","country","state","city","address_line","postal_code","phone")) {
                    Object value=address.getOrDefault(field,"");
                    if(!(value instanceof String s) || s.length()>300) { throw invalid("Invalid address field"); }
                    safeAddress.put(field,value);
                }
                Object coupon=input.payload().get("coupon_id");
                if(coupon!=null && (!(coupon instanceof String s) || s.length()>64)) { throw invalid("Invalid coupon"); }
                ConfirmationView view=orders.prepare(buyer,new QuoteInput(input.session_id(),sku.skuId,qty,(String)coupon),input.operation_id());
                legacy=view.confirmationId();
                Quote q=view.quote();
                payload=amountPayload(sku,qty,q.grossMinor(),q.discountMinor(),q.totalMinor());
                // 价格从同一次权威 quote 返回，不信任 Python/模型传来的金额。
                Map<String,Object> quotedLine=new LinkedHashMap<>(line(sku,qty));
                quotedLine.put("unit_price_minor",q.unitPriceMinor());
                payload.put("items",List.of(quotedLine));
                payload.put("shipping_address",safeAddress);payload.put("coupon_id",q.couponId());
                if(view.expiresAt().isBefore(expiry)) { expiry=view.expiresAt(); }
            } else {
                String orderId=text(input.payload(),"order_id");
                OrderView order=orders.order(buyer,orderId);
                if(!"PENDING_PAYMENT".equals(order.status())) { throw new BusinessException("ORDER_STATE_CONFLICT","Only pending orders can be cancelled"); }
                payload=payloadForOrder(buyer,order);
                payload.put("order_id",orderId);payload.put("reason",text(input.payload(),"reason"));
                payload.put("order_status",order.status());
            }
            String confirmationId=UUID.randomUUID().toString();
            String hash=json.hash(List.of(buyer,input.session_id(),input.action(),payload,expiry.toString()));
            jdbc.update("INSERT INTO agent_confirmation(confirmation_id,operation_id,buyer_id,session_id,action,payload_json,snapshot_hash,legacy_confirmation_id,expires_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    confirmationId,input.operation_id(),buyer,input.session_id(),input.action(),json.encode(payload),hash,legacy,Timestamp.from(expiry));
            return confirmationId;
        });
        return confirmation(buyer,input.session_id(),id);
    }
    private Map<String,Object> row(String buyer,String session,String id,boolean lock) {
        List<Map<String,Object>> rows=jdbc.queryForList("SELECT * FROM agent_confirmation WHERE confirmation_id=? AND buyer_id=? AND session_id=?"+(lock?" FOR UPDATE":""),id,buyer,session);
        if(rows.isEmpty()) { throw new BusinessException("NOT_FOUND","Confirmation not found in this buyer/session"); }
        return rows.get(0);
    }
    private Map<String,Object> payloadForOrder(String buyer,OrderView order) {
        List<String> payloads=jdbc.query("SELECT payload_json FROM agent_confirmation WHERE buyer_id=? AND legacy_confirmation_id=? AND action='create'",(r,n)->r.getString(1),buyer,order.confirmationId());
        if(payloads.isEmpty()) { throw new BusinessException("NOT_FOUND","Order has no Agent confirmation snapshot"); }
        return new LinkedHashMap<>(json.decode(payloads.get(0),Map.class));
    }
    private Map<String,Object> orderSnapshot(String buyer,OrderView view) {
        Map<String,Object> payload=payloadForOrder(buyer,view);
        List<?> raw=(List<?>)payload.get("items");
        Map<String,Object> first=object(raw.get(0));
        Map<String,Object> line=new LinkedHashMap<>(first);
        line.put("unit_price_major",view.grossMinor()/100.0/view.quantity());
        Map<String,Object> result=new LinkedHashMap<>();
        result.put("order_id",view.orderId());result.put("buyer_id",buyer);result.put("status",view.status());
        result.put("currency",view.currency());result.put("total_amount_minor",view.totalMinor());
        result.put("total_amount_major",view.totalMinor()/100.0);result.put("gross_amount_minor",view.grossMinor());
        result.put("discount_minor",view.discountMinor());result.put("coupon_id",view.couponId());
        result.put("shipping_address",payload.get("shipping_address"));result.put("lines",List.of(line));
        result.put("amount_scope","merchandise_only");result.put("order_kind","checkout_demo");
        result.put("expires_at",view.expiresAt().toString());result.put("cancel_reason",null);
        return result;
    }
    public Map<String,Object> order(String buyer,String id) { return orderSnapshot(buyer,orders.order(buyer,id)); }
    public Map<String,Object> confirmation(String buyer,String session,String id) {
        Map<String,Object> row=row(buyer,session,id,false);
        Map<String,Object> result=new LinkedHashMap<>();
        for(String key:List.of("confirmation_id","operation_id","buyer_id","session_id","action","snapshot_hash","status")) { result.put(key,row.get(key)); }
        result.put("payload",json.decode(row.get("payload_json").toString(),Map.class));
        for(String key:List.of("expires_at","created_at","resolved_at")) {
            Object value=row.get(key);result.put(key,value==null?null:((Timestamp)value).toInstant().toString());
        }
        result.put("expired","pending".equals(row.get("status")) && !((Timestamp)row.get("expires_at")).toInstant().isAfter(Instant.now()));
        result.put("result",row.get("order_id")==null?null:order(buyer,row.get("order_id").toString()));
        return result;
    }
    public List<Map<String,Object>> confirmations(String buyer,String session,int limit) {
        if(limit<1 || limit>20) { throw invalid("Invalid limit"); }
        return jdbc.query("SELECT confirmation_id FROM agent_confirmation WHERE buyer_id=? AND session_id=? ORDER BY created_at DESC,confirmation_id DESC LIMIT ?",
                (r,n)->r.getString(1),buyer,session,limit).stream().map(id->confirmation(buyer,session,id)).toList();
    }
    @Transactional(rollbackFor=Exception.class)
    public Map<String,Object> resolve(String buyer,String id,Resolve input) {
        Map<String,Object> row=row(buyer,input.session_id(),id,true);
        if(!input.snapshot_hash().equals(row.get("snapshot_hash"))) { throw new BusinessException("SNAPSHOT_MISMATCH","Review the unchanged confirmation before deciding"); }
        String desired=input.approved()?"approved":"rejected";
        if(!"pending".equals(row.get("status"))) {
            if(!desired.equals(row.get("status"))) { throw new BusinessException("DECISION_CONFLICT","Confirmation already resolved differently"); }
            return confirmation(buyer,input.session_id(),id);
        }
        if(!((Timestamp)row.get("expires_at")).toInstant().isAfter(Instant.now())) { throw new BusinessException("CONFIRMATION_EXPIRED","Prepare a fresh confirmation"); }
        String orderId=null;
        if(input.approved()) {
            if("create".equals(row.get("action"))) {
                String legacy=row.get("legacy_confirmation_id").toString();
                ConfirmationView existing=orders.confirmation(buyer,legacy);
                ConfirmationView accepted=orders.resolve(buyer,legacy,new Decision(input.session_id(),existing.snapshotHash(),true),"agent:"+id);
                if(!"ACCEPTED".equals(accepted.status())) { throw new BusinessException("CONFIRMATION_EXPIRED","Underlying quote expired"); }
                orderId=accepted.orderId();
            } else {
                Map<String,Object> payload=json.decode(row.get("payload_json").toString(),Map.class);
                orderId=orders.cancel(buyer,text(payload,"order_id"),"agent:"+id).orderId();
            }
        }
        jdbc.update("UPDATE agent_confirmation SET status=?,order_id=?,resolved_at=? WHERE confirmation_id=?",desired,orderId,Timestamp.from(Instant.now()),id);
        return confirmation(buyer,input.session_id(),id);
    }
    public Map<String,Object> listOrders(String buyer,String status,int offset,int limit) {
        if(offset<0 || limit<1 || limit>100 || (status!=null && !Set.of("PENDING_PAYMENT","PAID","CANCELLED","CLOSED").contains(status))) { throw invalid("Invalid order query"); }
        String where=" WHERE o.buyer_id=? AND EXISTS(SELECT 1 FROM agent_confirmation a WHERE a.buyer_id=o.buyer_id AND a.legacy_confirmation_id=o.confirmation_id)";
        List<Object> args=new ArrayList<>();args.add(buyer);
        if(status!=null) { where+=" AND o.status=?";args.add(status); }
        long total=jdbc.queryForObject("SELECT COUNT(*) FROM trade_order o"+where,Long.class,args.toArray());
        args.add(limit);args.add(offset);
        List<Map<String,Object>> items=jdbc.query("SELECT o.order_id FROM trade_order o"+where+" ORDER BY o.create_time DESC,o.order_id DESC LIMIT ? OFFSET ?",(r,n)->r.getString(1),args.toArray()).stream().map(id->order(buyer,id)).toList();
        return Map.of("orders",items,"total",total,"offset",offset,"limit",limit);
    }
}
