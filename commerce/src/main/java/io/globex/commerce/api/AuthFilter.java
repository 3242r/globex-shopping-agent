package io.globex.commerce.api;

import io.globex.commerce.AppProperties;
import jakarta.servlet.*;
import jakarta.servlet.http.*;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HashSet;
import java.util.List;

/** 本机联调静态令牌，不伪装成生产OAuth。身份不接受请求体或模型覆盖。 */
@Component
public class AuthFilter extends OncePerRequestFilter {
    public static final String BUYER_ATTRIBUTE="globex.buyer";
    private final AppProperties settings;
    public AuthFilter(AppProperties settings) {
        this.settings=settings;
        List<String> values=java.util.Arrays.asList(settings.adminToken(),settings.aliceToken(),settings.bobToken());
        if(values.stream().anyMatch(s -> s==null || s.length()<24) || new HashSet<>(values).size()!=3) {
            throw new IllegalArgumentException("Configure three distinct GLOBEX_*_TOKEN values of at least 24 characters");
        }
    }
    private boolean matches(String actual,String expected) {
        return MessageDigest.isEqual(actual.getBytes(StandardCharsets.UTF_8),expected.getBytes(StandardCharsets.UTF_8));
    }
    @Override
    protected void doFilterInternal(HttpServletRequest request,HttpServletResponse response,FilterChain chain)
            throws ServletException,IOException {
        String path=request.getRequestURI();
        if("/actuator/health".equals(path) || ("GET".equals(request.getMethod()) && ("/".equals(path) || "/index.html".equals(path) || "/app.js".equals(path)))) { chain.doFilter(request,response); return; }
        String header=request.getHeader("Authorization");
        String token=header!=null && header.startsWith("Bearer ") ? header.substring(7) : "";
        String buyer=matches(token,settings.aliceToken()) ? "alice" : matches(token,settings.bobToken()) ? "bob" : null;
        boolean admin=matches(token,settings.adminToken());
        if(buyer==null && !admin) { reject(response,401,"UNAUTHORIZED"); return; }
        if(request.getRequestURI().startsWith("/admin/") || request.getRequestURI().startsWith("/dev/")) {
            if(!admin) { reject(response,403,"ADMIN_REQUIRED"); return; }
        } else if(admin) { reject(response,403,"BUYER_REQUIRED"); return; }
        request.setAttribute(BUYER_ATTRIBUTE,buyer);
        chain.doFilter(request,response);
    }
    private void reject(HttpServletResponse response,int status,String code) throws IOException {
        response.setStatus(status);response.setContentType("application/json");
        response.getWriter().write("{\"code\":\""+code+"\"}");
    }
}
