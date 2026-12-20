package io.globex.commerce.trade;

import io.globex.commerce.AppProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import java.sql.Timestamp;
import java.time.Instant;

@Component
public class OrderExpiryJob {
    private static final Logger LOG=LoggerFactory.getLogger(OrderExpiryJob.class);
    private final JdbcTemplate jdbc;
    private final OrderService service;
    private final AppProperties settings;
    public OrderExpiryJob(JdbcTemplate jdbc,OrderService service,AppProperties settings) { this.jdbc=jdbc;this.service=service;this.settings=settings; }
    @Scheduled(fixedDelay=5000)
    public void tick() { if(settings.jobsEnabled()) { scan(); } }
    public void scan() {
        var orders=jdbc.query("SELECT buyer_id,order_id FROM trade_order WHERE status='PENDING_PAYMENT' AND expires_at<=? ORDER BY expires_at LIMIT 100",
                (r,n) -> new Candidate(r.getString(1),r.getString(2)),Timestamp.from(Instant.now()));
        for(Candidate order:orders) {
            try { service.closeExpired(order.buyer(),order.order()); }
            catch(Exception error) { LOG.warn("Order close failed order={} error={}",order.order(),error.getClass().getSimpleName()); }
        }
    }
    private record Candidate(String buyer,String order) { }
}
