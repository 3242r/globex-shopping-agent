package io.globex.commerce.marketing;

import io.globex.commerce.AppProperties;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.stereotype.Component;
import java.util.List;

/** Redis是预检/投影，MySQL约束始终兜底；所有脚本键使用同一Cluster hash tag。 */
@Component
public class RedisReservations {
    private final StringRedisTemplate redis;
    private final AppProperties settings;
    private static final DefaultRedisScript<Long> RESERVE=new DefaultRedisScript<>("""
        local old=redis.call('GET',KEYS[3])
        if old=='held' or old=='granted' then return 1 end
        if old=='released' then return -3 end
        local owner=redis.call('GET',KEYS[2])
        if owner and owner~=ARGV[1] then return -1 end
        if not redis.call('GET',KEYS[1]) then redis.call('SET',KEYS[1],ARGV[2]) end
        if tonumber(redis.call('GET',KEYS[1]))<1 then return -2 end
        redis.call('DECR',KEYS[1])
        redis.call('SET',KEYS[2],ARGV[1])
        redis.call('SET',KEYS[3],'held')
        return 1
        """,Long.class);
    private static final DefaultRedisScript<Long> SETTLE=new DefaultRedisScript<>("""
        if redis.call('GET',KEYS[3])~='held' then return 0 end
        if ARGV[2]=='granted' then
          redis.call('SET',KEYS[3],'granted','EX',86400)
        else
          if redis.call('EXISTS',KEYS[1])==1 then redis.call('INCR',KEYS[1]) end
          if redis.call('GET',KEYS[2])==ARGV[1] then redis.call('DEL',KEYS[2]) end
          redis.call('SET',KEYS[3],'released','EX',86400)
        end
        return 1
        """,Long.class);
    public RedisReservations(StringRedisTemplate redis,AppProperties settings) { this.redis=redis;this.settings=settings; }
    private List<String> keys(String template,String buyer,String request) {
        String prefix="coupon:{"+template+"}:";
        return List.of(prefix+"stock",prefix+"buyer:"+buyer,prefix+"request:"+request);
    }
    public long reserve(String template,String buyer,String request,int databaseRemaining) {
        if(!settings.reservationEnabled()) { return 0; }
        Long result=redis.execute(RESERVE,keys(template,buyer,request),request,Integer.toString(databaseRemaining));
        return result==null ? 0 : result;
    }
    public void settle(String template,String buyer,String request,boolean granted) {
        if(settings.reservationEnabled()) { redis.execute(SETTLE,keys(template,buyer,request),request,granted ? "granted" : "released"); }
    }
    public void index(String buyer,String coupon,long expiry) {
        if(settings.reservationEnabled()) { redis.opsForZSet().add("buyer:"+buyer+":coupons",coupon,expiry); }
    }
}
