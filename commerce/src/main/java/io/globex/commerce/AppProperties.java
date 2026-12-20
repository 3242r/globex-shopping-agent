package io.globex.commerce;

import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties("app")
public record AppProperties(String adminToken, String aliceToken, String bobToken,
                            String eventTransport, String rocketNameserver,
                            boolean reservationEnabled, boolean jobsEnabled, boolean demoPaymentsEnabled,
                            int confirmationTtlSeconds, int orderTtlSeconds) { }
