package io.globex.commerce.persistence;

import io.globex.commerce.BusinessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;
import java.util.function.Supplier;

/** 锁定操作键，和业务写入共享事务；不同请求体不能复用同一个键。 */
@Component
public class Idempotency {
    private final JdbcTemplate jdbc;
    private final JsonCodec json;
    public Idempotency(JdbcTemplate jdbc,JsonCodec json) { this.jdbc=jdbc;this.json=json; }
    @Transactional(rollbackFor=Exception.class)
    public <T> T run(String buyer,String key,Object payload,Class<T> type,Supplier<T> work) {
        if(key==null || key.isBlank() || key.length()>128) { throw new BusinessException("INVALID_KEY","Provide an idempotency key up to 128 characters"); }
        String hash=json.hash(payload);
        jdbc.update("INSERT INTO request_dedup(buyer_id,request_key,payload_hash) VALUES(?,?,?) ON DUPLICATE KEY UPDATE request_key=request_key",buyer,key,hash);
        Entry entry=jdbc.queryForObject("SELECT payload_hash,result_json FROM request_dedup WHERE buyer_id=? AND request_key=? FOR UPDATE",
                (r,n) -> new Entry(r.getString(1),r.getString(2)),buyer,key);
        if(!hash.equals(entry.hash())) { throw new BusinessException("IDEMPOTENCY_CONFLICT","Key used with different input"); }
        if(entry.result()!=null) { return json.decode(entry.result(),type); }
        T result=work.get();
        jdbc.update("UPDATE request_dedup SET result_json=? WHERE buyer_id=? AND request_key=?",json.encode(result),buyer,key);
        return result;
    }
    private record Entry(String hash,String result) { }
}
