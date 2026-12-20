package io.globex.commerce.marketing;

import io.globex.commerce.events.Event;
import io.globex.commerce.events.EventStore;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.UUID;

/** Redis调用在数据库事务之外；MySQL中的状态/库存/券/回执一起提交。 */
@Component
public class ClaimConsumer {
    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;
    private final RedisReservations reservations;
    private final EventStore events;
    public ClaimConsumer(JdbcTemplate jdbc,TransactionTemplate transactions,RedisReservations reservations,EventStore events) {
        this.jdbc=jdbc;this.transactions=transactions;this.reservations=reservations;this.events=events;
    }
    public void handle(Event event) {
        if(!"CLAIM_REQUESTED".equals(event.type())) { throw new IllegalArgumentException("Unknown event type"); }
        Claim before=load(event.aggregateId(),false);
        if("ACCEPTED".equals(before.status())) {
            Integer remaining=jdbc.queryForObject("SELECT remaining FROM coupon_template WHERE template_id=?",Integer.class,before.template());
            // 缓存拒绝结果不作为最终发券依据，避免缓存漂移误拒绝；数据库再次判定。
            reservations.reserve(before.template(),before.buyer(),before.id(),remaining==null ? 0 : remaining);
        }
        Claim settled=transactions.execute(tx -> {
            Claim claim=load(event.aggregateId(),true);
            if(!"ACCEPTED".equals(claim.status())) { return claim; }
            int updated=jdbc.update("UPDATE coupon_template SET remaining=remaining-1 WHERE template_id=? AND remaining>0 AND expires_at>?",claim.template(),Timestamp.from(Instant.now()));
            if(updated==0) {
                jdbc.update("UPDATE claim_request SET status='REJECTED',error_code='SOLD_OUT_OR_EXPIRED' WHERE request_id=?",claim.id());
                return load(claim.id(),false);
            }
            jdbc.update("INSERT INTO user_coupon(coupon_id,buyer_id,template_id,grant_request_id,status,expires_at) SELECT ?,?,?,?,'AVAILABLE',expires_at FROM coupon_template WHERE template_id=?",
                    UUID.randomUUID().toString(),claim.buyer(),claim.template(),claim.id(),claim.template());
            jdbc.update("UPDATE claim_request SET status='GRANTED' WHERE request_id=?",claim.id());
            jdbc.update("INSERT INTO consumer_receipt(event_id) VALUES(?) ON DUPLICATE KEY UPDATE event_id=event_id",event.eventId());
            return load(claim.id(),false);
        });
        // 即便DB已提交后Redis更新失败，也抛给投递器重试；重放只投影，不再次发券。
        reservations.settle(settled.template(),settled.buyer(),settled.id(),"GRANTED".equals(settled.status()));
        if("GRANTED".equals(settled.status())) {
            jdbc.query("SELECT coupon_id,expires_at FROM user_coupon WHERE grant_request_id=?",r -> {
                reservations.index(settled.buyer(),r.getString(1),r.getTimestamp(2).toInstant().toEpochMilli());
            },settled.id());
        }
    }
    private Claim load(String id,boolean lock) {
        return jdbc.queryForObject("SELECT request_id,buyer_id,template_id,status FROM claim_request WHERE request_id=?"+(lock ? " FOR UPDATE" : ""),
                (r,n) -> new Claim(r.getString(1),r.getString(2),r.getString(3),r.getString(4)),id);
    }
    private record Claim(String id,String buyer,String template,String status) { }
}
