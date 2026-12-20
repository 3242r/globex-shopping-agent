package io.globex.commerce.api;

import io.globex.commerce.trade.AgentTradeBridge;
import io.globex.commerce.persistence.Sku;
import io.globex.commerce.persistence.SkuMapper;
import io.globex.commerce.marketing.CouponService;
import org.springframework.jdbc.core.JdbcTemplate;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.*;
import java.util.*;

@RestController
@RequestMapping("/agent/v1")
public class AgentCommerceController {
    private final AgentTradeBridge bridge;
    private final SkuMapper skus;
    private final JdbcTemplate jdbc;
    private final CouponService coupons;
    public AgentCommerceController(AgentTradeBridge bridge,SkuMapper skus,JdbcTemplate jdbc,CouponService coupons) { this.bridge=bridge;this.skus=skus;this.jdbc=jdbc;this.coupons=coupons; }
    private String buyer(HttpServletRequest request) { return (String)request.getAttribute(AuthFilter.BUYER_ATTRIBUTE); }
    @GetMapping("/identity")
    public Map<String,Object> identity(HttpServletRequest request) { return Map.of("buyer_id",buyer(request)); }
    @GetMapping("/catalog")
    public Map<String,Object> catalog() { return Map.of("items",skus.selectList(null)); }
    @GetMapping("/coupon-templates")
    public Map<String,Object> templates() {
        return Map.of("items",jdbc.query("SELECT template_id FROM coupon_template WHERE expires_at>CURRENT_TIMESTAMP ORDER BY create_time DESC LIMIT 100",(r,n)->r.getString(1)).stream().map(coupons::template).toList());
    }
    @PostMapping("/confirmations")
    public Map<String,Object> prepare(HttpServletRequest r,@Valid @RequestBody AgentTradeBridge.Prepare input) { return bridge.prepare(buyer(r),input); }
    @GetMapping("/confirmations")
    public Map<String,Object> confirmations(HttpServletRequest r,@RequestParam String session_id,@RequestParam(defaultValue="20") int limit) { return Map.of("confirmations",bridge.confirmations(buyer(r),session_id,limit)); }
    @GetMapping("/confirmations/{id}")
    public Map<String,Object> confirmation(HttpServletRequest r,@PathVariable String id,@RequestParam String session_id) { return bridge.confirmation(buyer(r),session_id,id); }
    @PostMapping("/confirmations/{id}/resolve")
    public Map<String,Object> resolve(HttpServletRequest r,@PathVariable String id,@Valid @RequestBody AgentTradeBridge.Resolve input) { return bridge.resolve(buyer(r),id,input); }
    @GetMapping("/orders/{id}")
    public Map<String,Object> order(HttpServletRequest r,@PathVariable String id) { return bridge.order(buyer(r),id); }
    @GetMapping("/orders")
    public Map<String,Object> orders(HttpServletRequest r,@RequestParam(required=false) String status,@RequestParam(defaultValue="0") int offset,@RequestParam(defaultValue="20") int limit) { return bridge.listOrders(buyer(r),status,offset,limit); }
}
