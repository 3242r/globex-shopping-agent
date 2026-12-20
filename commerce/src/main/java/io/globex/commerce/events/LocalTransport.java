package io.globex.commerce.events;

import io.globex.commerce.marketing.ClaimConsumer;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/** 开发模式同进程投递，明确不是RocketMQ；与远程模式共用消费者和Outbox。 */
@Component
@ConditionalOnProperty(name="app.event-transport",havingValue="local",matchIfMissing=true)
public class LocalTransport implements EventTransport {
    private final ClaimConsumer consumer;
    public LocalTransport(ClaimConsumer consumer) { this.consumer=consumer; }
    public void send(Event event) { consumer.handle(event); }
}
