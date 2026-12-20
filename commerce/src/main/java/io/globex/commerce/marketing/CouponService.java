package io.globex.commerce.marketing;

import io.globex.commerce.BusinessException;
import io.globex.commerce.api.Contracts.*;
import io.globex.commerce.events.EventStore;
import io.globex.commerce.persistence.Idempotency;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.List;
import java.util.UUID;

@Service
public class CouponService {
    private final JdbcTemplate jdbc;
    private final Idempotency dedup;
    private final EventStore events;
    public CouponService(JdbcTemplate jdbc,Idempotency dedup,EventStore events) { this.jdbc=jdbc;this.dedup=dedup;this.events=events; }
    public TemplateView create(TemplateInput input,String key) {
        if(input.discountMinor()>input.thresholdMinor()) { throw new BusinessException("INVALID_COUPON","Discount exceeds threshold"); }
        return dedup.run("admin","template:"+key,input,TemplateView.class,() -> {
            jdbc.update("INSERT INTO coupon_template(template_id,merchant_id,threshold_minor,discount_minor,currency,remaining,total_budget,expires_at) VALUES(?,?,?,?,'CNY',?,?,?)",
                    input.templateId(),input.merchantId(),input.thresholdMinor(),input.discountMinor(),input.budget(),input.budget(),Timestamp.from(input.expiresAt()));
            return template(input.templateId());
        });
    }
    public TemplateView template(String id) {
        List<TemplateView> rows=jdbc.query("SELECT * FROM coupon_template WHERE template_id=?",(r,n) -> new TemplateView(
                r.getString("template_id"),r.getString("merchant_id"),r.getLong("threshold_minor"),r.getLong("discount_minor"),
                r.getString("currency"),r.getInt("remaining"),r.getTimestamp("expires_at").toInstant()),id);
        if(rows.isEmpty()) { throw new BusinessException("NOT_FOUND","Template not found"); }
        return rows.get(0);
    }
    public ClaimView claim(String buyer,ClaimInput input,String key) {
        return dedup.run(buyer,"claim:"+key,input,ClaimView.class,() -> {
            TemplateView template=template(input.templateId());
            if(!template.expiresAt().isAfter(Instant.now())) { throw new BusinessException("EXPIRED","Template expired"); }
            String id=UUID.randomUUID().toString();
            jdbc.update("INSERT INTO claim_request(request_id,buyer_id,template_id,status) VALUES(?,?,?,'ACCEPTED') ON DUPLICATE KEY UPDATE request_id=request_id",id,buyer,input.templateId());
            ClaimView result=jdbc.queryForObject("SELECT request_id,status,error_code FROM claim_request WHERE buyer_id=? AND template_id=? FOR UPDATE",
                    (r,n) -> new ClaimView(r.getString(1),r.getString(2),r.getString(3)),buyer,input.templateId());
            if(id.equals(result.requestId())) { events.append("CLAIM_REQUESTED",id); }
            return result;
        });
    }
    public ClaimView claimStatus(String buyer,String id) {
        List<ClaimView> rows=jdbc.query("SELECT request_id,status,error_code FROM claim_request WHERE request_id=? AND buyer_id=?",
                (r,n) -> new ClaimView(r.getString(1),r.getString(2),r.getString(3)),id,buyer);
        if(rows.isEmpty()) { throw new BusinessException("NOT_FOUND","Claim not found"); }
        return rows.get(0);
    }
    public List<CouponView> list(String buyer) {
        return jdbc.query("SELECT c.*,t.threshold_minor,t.discount_minor FROM user_coupon c JOIN coupon_template t ON c.template_id=t.template_id WHERE c.buyer_id=? ORDER BY c.expires_at,c.coupon_id LIMIT 100",
                (r,n) -> new CouponView(r.getString("coupon_id"),r.getString("template_id"),r.getString("status"),r.getString("lock_order_id"),
                        r.getTimestamp("expires_at").toInstant(),r.getLong("threshold_minor"),r.getLong("discount_minor")),buyer);
    }
}
