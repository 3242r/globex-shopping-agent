package io.globex.commerce.events;

import io.globex.commerce.AppProperties;
import io.globex.commerce.marketing.ClaimConsumer;
import io.globex.commerce.persistence.JsonCodec;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import org.apache.rocketmq.client.consumer.DefaultMQPushConsumer;
import org.apache.rocketmq.client.consumer.listener.ConsumeConcurrentlyStatus;
import org.apache.rocketmq.client.consumer.listener.MessageListenerConcurrently;
import org.apache.rocketmq.client.producer.DefaultMQProducer;
import org.apache.rocketmq.client.producer.SendStatus;
import org.apache.rocketmq.common.consumer.ConsumeFromWhere;
import org.apache.rocketmq.common.message.Message;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import java.nio.charset.StandardCharsets;

@Component
@ConditionalOnProperty(name="app.event-transport",havingValue="rocketmq")
public class RocketTransport implements EventTransport {
    private static final String TOPIC="globex_coupon_claims";
    private final AppProperties settings;
    private final ClaimConsumer handler;
    private final JsonCodec json;
    private DefaultMQProducer producer;
    private DefaultMQPushConsumer consumer;
    public RocketTransport(AppProperties settings,ClaimConsumer handler,JsonCodec json) { this.settings=settings;this.handler=handler;this.json=json; }
    @PostConstruct
    public void start() throws Exception {
        producer=new DefaultMQProducer("globex-claim-producer");
        producer.setNamesrvAddr(settings.rocketNameserver());producer.setVipChannelEnabled(false);producer.start();
        consumer=new DefaultMQPushConsumer("globex-claim-consumer");
        consumer.setNamesrvAddr(settings.rocketNameserver());consumer.setVipChannelEnabled(false);
        consumer.setConsumeFromWhere(ConsumeFromWhere.CONSUME_FROM_FIRST_OFFSET);
        consumer.setConsumeMessageBatchMaxSize(1);consumer.setMaxReconsumeTimes(5);
        consumer.subscribe(TOPIC,"*");
        consumer.registerMessageListener((MessageListenerConcurrently)(messages,context) -> {
            try {
                for(var message:messages) { handler.handle(json.decode(new String(message.getBody(),StandardCharsets.UTF_8),Event.class)); }
                return ConsumeConcurrentlyStatus.CONSUME_SUCCESS;
            } catch(Exception error) { return ConsumeConcurrentlyStatus.RECONSUME_LATER; }
        });
        consumer.start();
    }
    public void send(Event event) throws Exception {
        Message message=new Message(TOPIC,event.type(),event.eventId(),json.encode(event).getBytes(StandardCharsets.UTF_8));
        if(producer.send(message,5000).getSendStatus()!=SendStatus.SEND_OK) { throw new IllegalStateException("Broker did not confirm delivery"); }
    }
    @PreDestroy
    public void stop() {
        if(consumer!=null) { consumer.shutdown(); }
        if(producer!=null) { producer.shutdown(); }
    }
}
