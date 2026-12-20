package io.globex.commerce.events;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import java.util.UUID;

@Component
public class EventStore {
    private final JdbcTemplate jdbc;
    public EventStore(JdbcTemplate jdbc) { this.jdbc=jdbc; }
    /** 调用方在业务事务中写Outbox，发送发生在另一个事务之外。 */
    public void append(String type,String aggregateId) {
        jdbc.update("INSERT INTO outbox_event(event_id,event_type,aggregate_id) VALUES(?,?,?)",UUID.randomUUID().toString(),type,aggregateId);
    }
}
