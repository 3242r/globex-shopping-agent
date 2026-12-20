package io.globex.commerce.events;

import io.globex.commerce.AppProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.List;
import java.util.UUID;

@Component
public class OutboxRelay {
    private static final Logger LOG=LoggerFactory.getLogger(OutboxRelay.class);
    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;
    private final EventTransport transport;
    private final AppProperties settings;
    public OutboxRelay(JdbcTemplate jdbc,TransactionTemplate transactions,EventTransport transport,AppProperties settings) {
        this.jdbc=jdbc;this.transactions=transactions;this.transport=transport;this.settings=settings;
    }
    @Scheduled(fixedDelay=1000)
    public void tick() { if(settings.jobsEnabled()) { dispatchOnce(); } }
    public int dispatchOnce() {
        String owner=UUID.randomUUID().toString();
        Instant now=Instant.now();
        List<Event> rows=transactions.execute(tx -> {
            List<Event> found=jdbc.query("SELECT event_id,event_type,aggregate_id FROM outbox_event WHERE (status='PENDING' AND next_retry_at<=?) OR (status='SENDING' AND lease_until<?) ORDER BY create_time LIMIT 20 FOR UPDATE SKIP LOCKED",
                    (r,n) -> new Event(r.getString(1),r.getString(2),r.getString(3)),Timestamp.from(now),Timestamp.from(now));
            for(Event event:found) { jdbc.update("UPDATE outbox_event SET status='SENDING',owner=?,lease_until=?,attempts=attempts+1 WHERE event_id=?",owner,Timestamp.from(now.plusSeconds(30)),event.eventId()); }
            return found;
        });
        for(Event event:rows) {
            try {
                transport.send(event);
                jdbc.update("UPDATE outbox_event SET status='SENT',owner=NULL,lease_until=NULL,last_error=NULL WHERE event_id=? AND status='SENDING' AND owner=?",event.eventId(),owner);
            } catch(Exception error) {
                jdbc.update("UPDATE outbox_event SET status=CASE WHEN attempts>=8 THEN 'DEAD' ELSE 'PENDING' END,owner=NULL,lease_until=NULL,next_retry_at=?,last_error=? WHERE event_id=? AND status='SENDING' AND owner=?",
                        Timestamp.from(Instant.now().plusSeconds(5)),error.getClass().getSimpleName(),event.eventId(),owner);
                LOG.warn("Outbox delivery failed event={} error={}",event.eventId(),error.getClass().getSimpleName());
            }
        }
        return rows.size();
    }
}
