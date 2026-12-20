package io.globex.commerce;

import io.globex.commerce.api.Contracts.*;
import io.globex.commerce.events.*;
import io.globex.commerce.marketing.*;
import io.globex.commerce.persistence.*;
import io.globex.commerce.trade.*;
import org.junit.jupiter.api.*;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.transaction.support.TransactionTemplate;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.containers.MySQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.*;
import static org.assertj.core.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest
@AutoConfigureMockMvc
@Testcontainers
class CommerceIntegrationTest {
    static { System.setProperty("api.version","1.44"); }
    @Container static final MySQLContainer<?> MYSQL=new MySQLContainer<>("mysql:8.4");
    @Container static final GenericContainer<?> REDIS=new GenericContainer<>("redis:7-alpine").withExposedPorts(6379);
    private static final String ADMIN=UUID.randomUUID()+"-admin";
    private static final String ALICE=UUID.randomUUID()+"-alice";
    private static final String BOB=UUID.randomUUID()+"-bob";
    @DynamicPropertySource static void config(DynamicPropertyRegistry properties) {
        properties.add("spring.datasource.url",MYSQL::getJdbcUrl);
        properties.add("spring.datasource.username",MYSQL::getUsername);
        properties.add("spring.datasource.password",MYSQL::getPassword);
        properties.add("spring.data.redis.host",REDIS::getHost);
        properties.add("spring.data.redis.port",() -> REDIS.getMappedPort(6379));
        properties.add("app.admin-token",() -> ADMIN);properties.add("app.alice-token",() -> ALICE);properties.add("app.bob-token",() -> BOB);
        properties.add("app.jobs-enabled",() -> false);properties.add("app.demo-payments-enabled",() -> true);
    }
    @Autowired OrderService orders;
    @Autowired CouponService coupons;
    @Autowired ClaimConsumer consumer;
    @Autowired OutboxRelay relay;
    @Autowired OrderExpiryJob expiry;
    @Autowired JdbcTemplate jdbc;
    @Autowired TransactionTemplate transactions;
    @Autowired StringRedisTemplate redis;
    @Autowired MockMvc http;
    @Autowired JsonCodec json;
    @Autowired AgentTradeBridge bridge;

    @BeforeEach void clean() {
        for(String table:List.of("agent_confirmation","consumer_receipt","outbox_event","trade_order","order_confirmation","request_dedup","user_coupon","claim_request","coupon_template","sku_inventory")) { jdbc.update("DELETE FROM "+table); }
        // 仅清理本测试创建的独立Redis容器。
        try(var connection=redis.getConnectionFactory().getConnection()) { connection.serverCommands().flushDb(); }
    }
    private String key() { return UUID.randomUUID().toString(); }
    private void sku(int stock) { orders.createSku(new SkuInput("sku1","p1","m1","Demo backpack",20000,"CNY",stock),key()); }
    private void template(int budget) { coupons.create(new TemplateInput("t1","m1",10000,3000,budget,Instant.now().plusSeconds(3600)),key()); }
    private String grant(String buyer) {
        ClaimView claim=coupons.claim(buyer,new ClaimInput("t1"),key());relay.dispatchOnce();
        assertThat(coupons.claimStatus(buyer,claim.requestId()).status()).isEqualTo("GRANTED");
        return coupons.list(buyer).get(0).couponId();
    }
    private ConfirmationView prepare(String buyer,String coupon) { return orders.prepare(buyer,new QuoteInput("s1","sku1",1,coupon),key()); }
    private ConfirmationView accept(String buyer,ConfirmationView view) { return orders.resolve(buyer,view.confirmationId(),new Decision("s1",view.snapshotHash(),true),key()); }

    private AgentTradeBridge.Prepare bridgeInput(String operation,String action,Map<String,Object> payload) {
        return new AgentTradeBridge.Prepare(operation,"s1",action,payload,Instant.now().plusSeconds(240));
    }
    private Map<String,Object> bridgePayload(String coupon) {
        Map<String,Object> result=new HashMap<>();
        result.put("items",List.of(Map.of("product_id","p1","sku_id","sku1","quantity",1,"unit_price_minor",1)));
        result.put("shipping_address",Map.of("recipient_name","Demo","country","CN","city","Shanghai","address_line","Test address"));
        if(coupon!=null) result.put("coupon_id",coupon);
        return result;
    }
    private Map<String,Object> resolveBridge(String buyer,Map<String,Object> view,boolean approved) {
        return bridge.resolve(buyer,view.get("confirmation_id").toString(),new AgentTradeBridge.Resolve("s1",view.get("snapshot_hash").toString(),approved));
    }
    @Test void agentUsesAuthoritativePriceAndAcceptsOnlyOnce() {
        sku(3);var input=bridgeInput(key(),"create",bridgePayload(null));
        var prepared=bridge.prepare("alice",input);
        assertThat(bridge.prepare("alice",input).get("confirmation_id")).isEqualTo(prepared.get("confirmation_id"));
        assertThat(((Map<?,?>)prepared.get("payload")).get("total_amount_minor")).isEqualTo(20000);
        assertThat(orders.sku("sku1").stock).isEqualTo(3);
        var accepted=resolveBridge("alice",prepared,true);
        assertThat(((Map<?,?>)accepted.get("result")).get("status")).isEqualTo("PENDING_PAYMENT");
        assertThat(resolveBridge("alice",prepared,true).get("result")).isEqualTo(accepted.get("result"));
        assertThat(orders.sku("sku1").stock).isEqualTo(2);
        assertThatThrownBy(()->resolveBridge("alice",prepared,false)).isInstanceOf(BusinessException.class);
    }
    @Test void agentCouponAndPaymentReplayReadsCurrentState() {
        sku(2);template(1);String coupon=grant("alice");
        var prepared=bridge.prepare("alice",bridgeInput(key(),"create",bridgePayload(coupon)));
        var accepted=resolveBridge("alice",prepared,true);
        var result=(Map<?,?>)accepted.get("result");
        assertThat(result.get("total_amount_minor")).isEqualTo(17000L);
        orders.demoPay(result.get("order_id").toString());
        assertThat(((Map<?,?>)resolveBridge("alice",prepared,true).get("result")).get("status")).isEqualTo("PAID");
    }
    @Test void agentCancelNeedsSeparateApprovalAndReturnsInventory() {
        sku(2);var prepared=bridge.prepare("alice",bridgeInput(key(),"create",bridgePayload(null)));
        String id=((Map<?,?>)resolveBridge("alice",prepared,true).get("result")).get("order_id").toString();
        var cancel=bridge.prepare("alice",bridgeInput(key(),"cancel",Map.of("order_id",id,"reason","Changed my mind")));
        assertThat(orders.sku("sku1").stock).isEqualTo(1);
        resolveBridge("alice",cancel,true);resolveBridge("alice",cancel,true);
        assertThat(orders.sku("sku1").stock).isEqualTo(2);
        assertThat(bridge.order("alice",id).get("status")).isEqualTo("CANCELLED");
    }
    @Test void agentRejectDoesNotWriteOrder() {
        sku(2);var view=bridge.prepare("alice",bridgeInput(key(),"create",bridgePayload(null)));
        resolveBridge("alice",view,false);
        assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM trade_order",Integer.class)).isZero();
        assertThat(orders.sku("sku1").stock).isEqualTo(2);
    }
    @Test void agentIdentitySessionHashAndExpiryAreChecked() {
        sku(2);var view=bridge.prepare("alice",bridgeInput(key(),"create",bridgePayload(null)));
        String id=view.get("confirmation_id").toString(),hash=view.get("snapshot_hash").toString();
        assertThatThrownBy(()->bridge.confirmation("bob","s1",id)).isInstanceOf(BusinessException.class);
        assertThatThrownBy(()->bridge.resolve("alice",id,new AgentTradeBridge.Resolve("other",hash,true))).isInstanceOf(BusinessException.class);
        assertThatThrownBy(()->bridge.resolve("alice",id,new AgentTradeBridge.Resolve("s1","0".repeat(64),true))).isInstanceOf(BusinessException.class);
        jdbc.update("UPDATE agent_confirmation SET expires_at=? WHERE confirmation_id=?",Timestamp.from(Instant.now().minusSeconds(1)),id);
        assertThatThrownBy(()->resolveBridge("alice",view,true)).isInstanceOf(BusinessException.class);
        assertThat(orders.sku("sku1").stock).isEqualTo(2);
    }
    @Test void agentRejectsUnsupportedMultipleItemsAndProductMismatch() {
        sku(2);var payload=bridgePayload(null);
        payload.put("items",List.of(Map.of("product_id","other","sku_id","sku1","quantity",1)));
        assertThatThrownBy(()->bridge.prepare("alice",bridgeInput(key(),"create",payload))).isInstanceOf(BusinessException.class);
        payload.put("items",List.of(Map.of("product_id","p1","sku_id","sku1","quantity",1),Map.of("product_id","p1","sku_id","sku1","quantity",1)));
        assertThatThrownBy(()->bridge.prepare("alice",bridgeInput(key(),"create",payload))).isInstanceOf(BusinessException.class);
    }
    @Test void agentConcurrentApprovalHasOneOrder() throws Exception {
        sku(2);var view=bridge.prepare("alice",bridgeInput(key(),"create",bridgePayload(null)));
        var pool=Executors.newFixedThreadPool(2);
        try {
            var a=pool.submit(()->resolveBridge("alice",view,true));var b=pool.submit(()->resolveBridge("alice",view,true));
            assertThat(a.get().get("result")).isEqualTo(b.get().get("result"));
            assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM trade_order",Integer.class)).isEqualTo(1);
            assertThat(orders.sku("sku1").stock).isEqualTo(1);
        } finally {pool.shutdownNow();}
    }
    @Test void agentCannotReadOtherBuyerOrderAndListIsScoped() {
        sku(2);var view=bridge.prepare("alice",bridgeInput(key(),"create",bridgePayload(null)));
        String id=((Map<?,?>)resolveBridge("alice",view,true).get("result")).get("order_id").toString();
        assertThatThrownBy(()->bridge.order("bob",id)).isInstanceOf(BusinessException.class);
        assertThat((List<?>)bridge.listOrders("alice",null,0,20).get("orders")).hasSize(1);
        assertThat((List<?>)bridge.listOrders("bob",null,0,20).get("orders")).isEmpty();
    }

    @Test void unauthenticatedCannotReadBusiness() throws Exception { http.perform(get("/api/v1/skus/x")).andExpect(status().isUnauthorized()); }
    @Test void buyerCannotCreateInventory() throws Exception {
        http.perform(post("/admin/v1/skus").header("Authorization","Bearer "+ALICE).header("Idempotency-Key",key()).contentType("application/json")
                .content(json.encode(new SkuInput("x","p","m","title",100,"CNY",1)))).andExpect(status().isForbidden());
    }
    @Test void adminCannotMasqueradeAsBuyer() throws Exception { http.perform(get("/api/v1/coupons").header("Authorization","Bearer "+ADMIN)).andExpect(status().isForbidden()); }
    @Test void missingOrderInDemoPaymentReturnsNotFound() throws Exception {
        http.perform(post("/dev/v1/orders/missing/pay").header("Authorization","Bearer "+ADMIN)).andExpect(status().isNotFound());
    }
    @Test void realHttpCanCreateAndReadSku() throws Exception {
        http.perform(post("/admin/v1/skus").header("Authorization","Bearer "+ADMIN).header("Idempotency-Key",key()).contentType("application/json")
                .content(json.encode(new SkuInput("x","p","m","title",100,"CNY",1)))).andExpect(status().isOk());
        http.perform(get("/api/v1/skus/x").header("Authorization","Bearer "+ALICE)).andExpect(status().isOk()).andExpect(jsonPath("$.stock").value(1));
    }
    @Test void sameKeyDifferentBodyRejected() {
        sku(3);String key=key();
        orders.prepare("alice",new QuoteInput("s1","sku1",1,null),key);
        assertThatThrownBy(() -> orders.prepare("alice",new QuoteInput("s1","sku1",2,null),key)).isInstanceOf(BusinessException.class).hasMessageContaining("different input");
    }
    @Test void acceptedClaimIsNotGrantedBeforeConsumer() {
        template(1);ClaimView claim=coupons.claim("alice",new ClaimInput("t1"),key());
        assertThat(claim.status()).isEqualTo("ACCEPTED");assertThat(coupons.list("alice")).isEmpty();
        assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM outbox_event WHERE status='PENDING'",Integer.class)).isEqualTo(1);
    }
    @Test void duplicateClaimAndMessageDoNotDoubleGrant() {
        template(3);String key=key();ClaimView first=coupons.claim("alice",new ClaimInput("t1"),key);
        assertThat(coupons.claim("alice",new ClaimInput("t1"),key).requestId()).isEqualTo(first.requestId());
        assertThat(coupons.claim("alice",new ClaimInput("t1"),key()).requestId()).isEqualTo(first.requestId());
        relay.dispatchOnce();
        consumer.handle(new Event(key(),"CLAIM_REQUESTED",first.requestId()));
        assertThat(coupons.list("alice")).hasSize(1);assertThat(coupons.template("t1").remaining()).isEqualTo(2);
        assertThat(redis.opsForZSet().zCard("buyer:alice:coupons")).isEqualTo(1L);
    }
    @Test void lastCouponUnderConcurrentConsumersNeverOversells() throws Exception {
        template(1);ClaimView a=coupons.claim("alice",new ClaimInput("t1"),key()),b=coupons.claim("bob",new ClaimInput("t1"),key());
        parallel(() -> consumer.handle(new Event(key(),"CLAIM_REQUESTED",a.requestId())),() -> consumer.handle(new Event(key(),"CLAIM_REQUESTED",b.requestId())));
        assertThat(coupons.list("alice").size()+coupons.list("bob").size()).isEqualTo(1);
        assertThat(coupons.template("t1").remaining()).isZero();
        assertThat(List.of(coupons.claimStatus("alice",a.requestId()).status(),coupons.claimStatus("bob",b.requestId()).status())).containsExactlyInAnyOrder("GRANTED","REJECTED");
    }
    @Test void redisLossDoesNotReplayGrantedCoupon() {
        template(2);ClaimView claim=coupons.claim("alice",new ClaimInput("t1"),key());relay.dispatchOnce();
        try(var connection=redis.getConnectionFactory().getConnection()) { connection.serverCommands().flushDb(); }
        consumer.handle(new Event(key(),"CLAIM_REQUESTED",claim.requestId()));
        assertThat(coupons.list("alice")).hasSize(1);assertThat(coupons.template("t1").remaining()).isEqualTo(1);
    }
    @Test void buyerCannotReadAnotherClaim() {
        template(1);ClaimView claim=coupons.claim("alice",new ClaimInput("t1"),key());
        assertThatThrownBy(() -> coupons.claimStatus("bob",claim.requestId())).isInstanceOf(BusinessException.class);
    }
    @Test void deliveryFailureRetainsDurableWork() {
        template(1);ClaimView claim=coupons.claim("alice",new ClaimInput("t1"),key());
        EventTransport broken=e -> { throw new java.io.IOException("simulated broker outage"); };
        AppProperties settings=new AppProperties(ADMIN,ALICE,BOB,"local","",true,false,false,300,900);
        new OutboxRelay(jdbc,transactions,broken,settings).dispatchOnce();
        assertThat(jdbc.queryForObject("SELECT status FROM outbox_event",String.class)).isEqualTo("PENDING");
        assertThat(coupons.claimStatus("alice",claim.requestId()).status()).isEqualTo("ACCEPTED");
        jdbc.update("UPDATE outbox_event SET next_retry_at=?",Timestamp.from(Instant.now().minusSeconds(1)));
        relay.dispatchOnce();assertThat(coupons.claimStatus("alice",claim.requestId()).status()).isEqualTo("GRANTED");
    }
    @Test void orderLocksCouponAndDemoPaymentUsesItOnce() {
        sku(3);template(1);String coupon=grant("alice");ConfirmationView ready=prepare("alice",coupon);
        assertThat(ready.quote().totalMinor()).isEqualTo(17000);assertThat(orders.sku("sku1").stock).isEqualTo(3);
        ConfirmationView done=accept("alice",ready);assertThat(orders.sku("sku1").stock).isEqualTo(2);
        assertThat(coupons.list("alice").get(0).status()).isEqualTo("LOCKED");
        assertThat(orders.demoPay(done.orderId()).status()).isEqualTo("PAID");
        assertThat(orders.demoPay(done.orderId()).status()).isEqualTo("PAID");
        assertThat(coupons.list("alice").get(0).status()).isEqualTo("USED");
    }
    @Test void repeatedResolveCreatesOnlyOneOrder() throws Exception {
        sku(2);ConfirmationView ready=prepare("alice",null);
        parallel(() -> accept("alice",ready),() -> accept("alice",ready));
        assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM trade_order",Integer.class)).isEqualTo(1);
        assertThat(orders.sku("sku1").stock).isEqualTo(1);
    }
    @Test void oneStockTwoBuyersOnlyOneOrder() throws Exception {
        sku(1);ConfirmationView a=prepare("alice",null),b=prepare("bob",null);
        parallel(() -> allowBusinessConflict(() -> accept("alice",a)),() -> allowBusinessConflict(() -> accept("bob",b)));
        assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM trade_order",Integer.class)).isEqualTo(1);
        assertThat(orders.sku("sku1").stock).isZero();
    }
    @Test void concurrentOrdersCannotSpendCouponTwice() throws Exception {
        sku(3);template(1);String coupon=grant("alice");ConfirmationView a=prepare("alice",coupon),b=prepare("alice",coupon);
        parallel(() -> allowBusinessConflict(() -> accept("alice",a)),() -> allowBusinessConflict(() -> accept("alice",b)));
        assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM trade_order",Integer.class)).isEqualTo(1);
        assertThat(orders.sku("sku1").stock).isEqualTo(2);
    }
    @Test void changedSnapshotAndSessionAreRejected() {
        sku(1);ConfirmationView ready=prepare("alice",null);
        assertThatThrownBy(() -> orders.resolve("alice",ready.confirmationId(),new Decision("s1","0".repeat(64),true),key())).isInstanceOf(BusinessException.class);
        assertThatThrownBy(() -> orders.resolve("alice",ready.confirmationId(),new Decision("other",ready.snapshotHash(),true),key())).isInstanceOf(BusinessException.class);
        assertThat(orders.sku("sku1").stock).isEqualTo(1);
    }
    @Test void expiredConfirmationDoesNotCreateOrder() {
        sku(1);ConfirmationView ready=prepare("alice",null);
        jdbc.update("UPDATE order_confirmation SET expires_at=?",Timestamp.from(Instant.now().minusSeconds(1)));
        assertThat(accept("alice",ready).status()).isEqualTo("EXPIRED");
        assertThat(orders.sku("sku1").stock).isEqualTo(1);
    }
    @Test void cancellationReturnsInventoryAndCouponOnlyOnce() {
        sku(2);template(1);String coupon=grant("alice");String order=accept("alice",prepare("alice",coupon)).orderId();
        orders.cancel("alice",order,key());orders.cancel("alice",order,key());
        assertThat(orders.sku("sku1").stock).isEqualTo(2);assertThat(coupons.list("alice").get(0).status()).isEqualTo("AVAILABLE");
    }
    @Test void overdueOrderIsClosedAndExpiredCouponNotRevived() {
        sku(2);template(1);String coupon=grant("alice");String order=accept("alice",prepare("alice",coupon)).orderId();
        jdbc.update("UPDATE trade_order SET expires_at=?",Timestamp.from(Instant.now().minusSeconds(1)));
        jdbc.update("UPDATE user_coupon SET expires_at=?",Timestamp.from(Instant.now().minusSeconds(1)));
        expiry.scan();expiry.scan();
        assertThat(orders.order("alice",order).status()).isEqualTo("CLOSED");
        assertThat(orders.sku("sku1").stock).isEqualTo(2);assertThat(coupons.list("alice").get(0).status()).isEqualTo("EXPIRED");
    }
    @Test void paymentVersusCancellationHasOneConsistentTerminalState() throws Exception {
        sku(2);template(1);String coupon=grant("alice");String id=accept("alice",prepare("alice",coupon)).orderId();
        parallel(() -> allowBusinessConflict(() -> orders.demoPay(id)),() -> allowBusinessConflict(() -> orders.cancel("alice",id,key())));
        OrderView result=orders.order("alice",id);
        if("PAID".equals(result.status())) { assertThat(orders.sku("sku1").stock).isEqualTo(1);assertThat(coupons.list("alice").get(0).status()).isEqualTo("USED"); }
        else { assertThat(result.status()).isEqualTo("CANCELLED");assertThat(orders.sku("sku1").stock).isEqualTo(2);assertThat(coupons.list("alice").get(0).status()).isEqualTo("AVAILABLE"); }
    }
    @Test void orderResourceOwnershipIsChecked() {
        sku(2);String id=accept("alice",prepare("alice",null)).orderId();
        assertThatThrownBy(() -> orders.order("bob",id)).isInstanceOf(BusinessException.class);
        assertThatThrownBy(() -> orders.cancel("bob",id,key())).isInstanceOf(BusinessException.class);
    }
    @Test void realRedisLuaReservationIsIdempotentAndReversible() {
        AppProperties settings=new AppProperties(ADMIN,ALICE,BOB,"local","",true,false,false,300,900);
        RedisReservations ledger=new RedisReservations(redis,settings);
        assertThat(ledger.reserve("t","alice","r1",1)).isEqualTo(1);
        assertThat(ledger.reserve("t","alice","r1",1)).isEqualTo(1);
        assertThat(ledger.reserve("t","bob","r2",1)).isEqualTo(-2);
        ledger.settle("t","alice","r1",false);ledger.settle("t","alice","r1",false);
        assertThat(redis.opsForValue().get("coupon:{t}:stock")).isEqualTo("1");
        assertThat(ledger.reserve("t","bob","r2",1)).isEqualTo(1);
    }
    private void allowBusinessConflict(Runnable task) { try { task.run(); } catch(BusinessException expected) { } }
    private void parallel(Runnable a,Runnable b) throws Exception {
        ExecutorService pool=Executors.newFixedThreadPool(2);CountDownLatch start=new CountDownLatch(1);
        try {
            Future<?> first=pool.submit(() -> { await(start);a.run(); });Future<?> second=pool.submit(() -> { await(start);b.run(); });
            start.countDown();first.get(20,TimeUnit.SECONDS);second.get(20,TimeUnit.SECONDS);
        } finally { pool.shutdownNow(); }
    }
    private void await(CountDownLatch latch) { try { latch.await(); } catch(InterruptedException error) { Thread.currentThread().interrupt();throw new RuntimeException(error); } }
}
