-- Agent 确认快照与旧交易表共用 MySQL 本地事务，不复制到 Python 交易库。
CREATE TABLE agent_confirmation (
  confirmation_id VARCHAR(64) PRIMARY KEY,
  operation_id VARCHAR(64) NOT NULL,
  buyer_id VARCHAR(64) NOT NULL,
  session_id VARCHAR(64) NOT NULL,
  action VARCHAR(12) NOT NULL,
  payload_json JSON NOT NULL,
  snapshot_hash VARCHAR(64) NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'pending',
  legacy_confirmation_id VARCHAR(64),
  order_id VARCHAR(64),
  expires_at TIMESTAMP(6) NOT NULL,
  created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  resolved_at TIMESTAMP(6),
  UNIQUE KEY uk_agent_operation (buyer_id, operation_id),
  KEY idx_agent_session (buyer_id, session_id, created_at)
);
