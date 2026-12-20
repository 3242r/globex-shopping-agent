package io.globex.commerce.persistence;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.stereotype.Component;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HexFormat;

@Component
public class JsonCodec {
    private final ObjectMapper mapper;
    public JsonCodec(ObjectMapper mapper) { this.mapper=mapper; }
    public String encode(Object value) {
        try { return mapper.writeValueAsString(value); }
        catch(JsonProcessingException error) { throw new IllegalStateException("Serialization failed",error); }
    }
    public <T> T decode(String value,Class<T> type) {
        try { return mapper.readValue(value,type); }
        catch(JsonProcessingException error) { throw new IllegalStateException("Invalid persisted data",error); }
    }
    public String hash(Object value) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(encode(value).getBytes(StandardCharsets.UTF_8))); }
        catch(java.security.NoSuchAlgorithmException error) { throw new IllegalStateException(error); }
    }
}
