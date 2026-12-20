package io.globex.commerce.api;

import jakarta.validation.constraints.*;
import java.time.Instant;
import java.util.List;

public final class Contracts {
    private Contracts() { }
    public record SkuInput(@NotBlank @Size(max=64) String skuId, @NotBlank @Size(max=64) String productId,
                           @NotBlank @Size(max=64) String merchantId, @NotBlank @Size(max=200) String title,
                           @Min(0) @Max(1000000000) long priceMinor, @NotBlank @Pattern(regexp="CNY") String currency,
                           @Min(0) int stock) { }
    public record TemplateInput(@NotBlank @Size(max=64) String templateId, @NotBlank @Size(max=64) String merchantId,
                                @Min(1) long thresholdMinor, @Min(1) long discountMinor,
                                @Min(1) int budget, @NotNull @Future Instant expiresAt) { }
    public record ClaimInput(@NotBlank @Size(max=64) String templateId) { }
    public record ClaimView(String requestId, String status, String errorCode) { }
    public record TemplateView(String templateId, String merchantId, long thresholdMinor,
                               long discountMinor, String currency, int remaining, Instant expiresAt) { }
    public record CouponView(String couponId, String templateId, String status, String lockOrderId,
                             Instant expiresAt, long thresholdMinor, long discountMinor) { }
    public record QuoteInput(@NotBlank @Size(max=64) String sessionId, @NotBlank @Size(max=64) String skuId,
                             @Min(1) @Max(100) int quantity, @Size(max=64) String couponId) { }
    public record Quote(String skuId, String merchantId, int quantity, long unitPriceMinor, long grossMinor,
                        long discountMinor, long totalMinor, String currency, String couponId,
                        long skuVersion, long couponVersion, String amountScope) { }
    public record ConfirmationView(String confirmationId, String status, String snapshotHash,
                                   Instant expiresAt, Quote quote, String orderId) { }
    public record Decision(@NotBlank @Size(max=64) String sessionId,
                           @NotBlank @Pattern(regexp="[a-f0-9]{64}") String snapshotHash,
                           @NotNull Boolean approved) { }
    public record OrderView(String orderId, String buyerId, String confirmationId, String skuId,
                            int quantity, String couponId, long grossMinor, long discountMinor,
                            long totalMinor, String currency, String status, Instant expiresAt) { }
    public record Page<T>(List<T> items) { }
}
