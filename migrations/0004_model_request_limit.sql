ALTER TABLE user_daily_usage ADD COLUMN model_requests bigint NOT NULL DEFAULT 0
    CHECK (model_requests >= 0);
