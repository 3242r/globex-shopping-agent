CREATE TABLE sku_inventory (
    sku_id VARCHAR(64) PRIMARY KEY,
    product_id VARCHAR(64) NOT NULL,
    merchant_id VARCHAR(64) NOT NULL,
    title VARCHAR(200) NOT NULL,
    price_minor BIGINT NOT NULL,
    currency VARCHAR(8) NOT NULL,
    stock INT NOT NULL,
    version BIGINT NOT NULL DEFAULT 0,
    create_time TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    CHECK (price_minor >= 0), CHECK (stock >= 0)
);
CREATE TABLE coupon_template (
    template_id VARCHAR(64) PRIMARY KEY,
    merchant_id VARCHAR(64) NOT NULL,
    threshold_minor BIGINT NOT NULL,
    discount_minor BIGINT NOT NULL,
    currency VARCHAR(8) NOT NULL,
    remaining INT NOT NULL,
    total_budget INT NOT NULL,
    expires_at TIMESTAMP(6) NOT NULL,
    create_time TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    CHECK (remaining >= 0), CHECK (discount_minor > 0), CHECK (threshold_minor >= discount_minor)
);
CREATE TABLE claim_request (
    request_id VARCHAR(64) PRIMARY KEY,
    buyer_id VARCHAR(64) NOT NULL,
    template_id VARCHAR(64) NOT NULL,
    status VARCHAR(24) NOT NULL,
    error_code VARCHAR(64),
    create_time TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    update_time TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    UNIQUE KEY uk_claim_buyer_template (buyer_id, template_id),
    KEY idx_claim_status_time (status, update_time)
);
CREATE TABLE user_coupon (
    coupon_id VARCHAR(64) PRIMARY KEY,
    buyer_id VARCHAR(64) NOT NULL,
    template_id VARCHAR(64) NOT NULL,
    grant_request_id VARCHAR(64) NOT NULL,
    status VARCHAR(24) NOT NULL,
    lock_order_id VARCHAR(64),
    expires_at TIMESTAMP(6) NOT NULL,
    version BIGINT NOT NULL DEFAULT 0,
    create_time TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uk_coupon_buyer_template (buyer_id, template_id),
    UNIQUE KEY uk_coupon_request (grant_request_id),
    KEY idx_coupon_buyer_expiry (buyer_id, status, expires_at)
);
CREATE TABLE order_confirmation (
    confirmation_id VARCHAR(64) PRIMARY KEY,
    buyer_id VARCHAR(64) NOT NULL,
    session_id VARCHAR(64) NOT NULL,
    payload_json JSON NOT NULL,
    snapshot_hash VARCHAR(64) NOT NULL,
    status VARCHAR(24) NOT NULL,
    expires_at TIMESTAMP(6) NOT NULL,
    order_id VARCHAR(64),
    create_time TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
);
CREATE TABLE trade_order (
    order_id VARCHAR(64) PRIMARY KEY,
    buyer_id VARCHAR(64) NOT NULL,
    confirmation_id VARCHAR(64) NOT NULL,
    sku_id VARCHAR(64) NOT NULL,
    quantity INT NOT NULL,
    coupon_id VARCHAR(64),
    gross_minor BIGINT NOT NULL,
    discount_minor BIGINT NOT NULL,
    total_minor BIGINT NOT NULL,
    currency VARCHAR(8) NOT NULL,
    status VARCHAR(24) NOT NULL,
    expires_at TIMESTAMP(6) NOT NULL,
    version BIGINT NOT NULL DEFAULT 0,
    create_time TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uk_order_confirmation (confirmation_id),
    KEY idx_order_status_expiry (status, expires_at),
    KEY idx_order_buyer_time (buyer_id, create_time),
    CHECK (quantity > 0), CHECK (total_minor >= 0)
);
CREATE TABLE request_dedup (
    buyer_id VARCHAR(64) NOT NULL,
    request_key VARCHAR(128) NOT NULL,
    payload_hash VARCHAR(64) NOT NULL,
    result_json JSON,
    create_time TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (buyer_id, request_key)
);
CREATE TABLE outbox_event (
    event_id VARCHAR(64) PRIMARY KEY,
    event_type VARCHAR(64) NOT NULL,
    aggregate_id VARCHAR(64) NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'PENDING',
    attempts INT NOT NULL DEFAULT 0,
    owner VARCHAR(64),
    lease_until TIMESTAMP(6),
    next_retry_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    last_error VARCHAR(100),
    create_time TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    KEY idx_outbox_status_retry (status, next_retry_at)
);
CREATE TABLE consumer_receipt (
    event_id VARCHAR(64) PRIMARY KEY,
    create_time TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
);
