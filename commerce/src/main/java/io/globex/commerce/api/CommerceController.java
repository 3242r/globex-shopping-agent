package io.globex.commerce.api;

import io.globex.commerce.api.Contracts.*;
import io.globex.commerce.marketing.CouponService;
import io.globex.commerce.persistence.Sku;
import io.globex.commerce.trade.OrderService;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;

@RestController
public class CommerceController {
    private final OrderService orders;
    private final CouponService coupons;
    public CommerceController(OrderService orders,CouponService coupons) { this.orders=orders;this.coupons=coupons; }
    private String buyer(HttpServletRequest request) { return (String)request.getAttribute(AuthFilter.BUYER_ATTRIBUTE); }
    @PostMapping("/admin/v1/skus")
    public Sku createSku(@Valid @RequestBody SkuInput input,@RequestHeader("Idempotency-Key") String key) { return orders.createSku(input,key); }
    @PostMapping("/admin/v1/coupon-templates")
    public TemplateView createTemplate(@Valid @RequestBody TemplateInput input,@RequestHeader("Idempotency-Key") String key) { return coupons.create(input,key); }
    @GetMapping("/api/v1/skus/{id}")
    public Sku sku(@PathVariable String id) { return orders.sku(id); }
    @GetMapping("/api/v1/coupon-templates/{id}")
    public TemplateView template(@PathVariable String id) { return coupons.template(id); }
    @PostMapping("/api/v1/coupon-claims")
    @ResponseStatus(HttpStatus.ACCEPTED)
    public ClaimView claim(HttpServletRequest request,@Valid @RequestBody ClaimInput input,@RequestHeader("Idempotency-Key") String key) { return coupons.claim(buyer(request),input,key); }
    @GetMapping("/api/v1/coupon-claims/{id}")
    public ClaimView claimStatus(HttpServletRequest request,@PathVariable String id) { return coupons.claimStatus(buyer(request),id); }
    @GetMapping("/api/v1/coupons")
    public Page<CouponView> coupons(HttpServletRequest request) { return new Page<>(coupons.list(buyer(request))); }
    @PostMapping("/api/v1/quotes")
    public Quote quote(HttpServletRequest request,@Valid @RequestBody QuoteInput input) { return orders.quote(buyer(request),input); }
    @PostMapping("/api/v1/order-confirmations")
    public ConfirmationView prepare(HttpServletRequest request,@Valid @RequestBody QuoteInput input,@RequestHeader("Idempotency-Key") String key) { return orders.prepare(buyer(request),input,key); }
    @GetMapping("/api/v1/order-confirmations/{id}")
    public ConfirmationView confirmation(HttpServletRequest request,@PathVariable String id) { return orders.confirmation(buyer(request),id); }
    @PostMapping("/api/v1/order-confirmations/{id}/resolve")
    public ConfirmationView resolve(HttpServletRequest request,@PathVariable String id,@Valid @RequestBody Decision input,@RequestHeader("Idempotency-Key") String key) { return orders.resolve(buyer(request),id,input,key); }
    @GetMapping("/api/v1/orders/{id}")
    public OrderView order(HttpServletRequest request,@PathVariable String id) { return orders.order(buyer(request),id); }
    @PostMapping("/api/v1/orders/{id}/cancel")
    public OrderView cancel(HttpServletRequest request,@PathVariable String id,@RequestHeader("Idempotency-Key") String key) { return orders.cancel(buyer(request),id,key); }
    @PostMapping("/dev/v1/orders/{id}/pay")
    public OrderView demoPay(@PathVariable String id) { return orders.demoPay(id); }
}
