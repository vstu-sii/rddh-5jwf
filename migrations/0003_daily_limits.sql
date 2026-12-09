CREATE TABLE user_daily_usage (
    user_id bigint NOT NULL REFERENCES app_user(id),
    day date NOT NULL,
    requests bigint NOT NULL DEFAULT 0 CHECK (requests >= 0),
    tokens_charged bigint NOT NULL DEFAULT 0 CHECK (tokens_charged >= 0),
    tokens_reserved bigint NOT NULL DEFAULT 0 CHECK (tokens_reserved >= 0),
    PRIMARY KEY (user_id, day)
);

CREATE TABLE llm_token_reservation (
    id uuid PRIMARY KEY,
    user_id bigint NOT NULL REFERENCES app_user(id),
    day date NOT NULL,
    reserved_tokens bigint NOT NULL CHECK (reserved_tokens > 0),
    charged_tokens bigint CHECK (charged_tokens >= 0),
    state text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'settled')),
    created_at timestamptz NOT NULL DEFAULT now(),
    settled_at timestamptz,
    FOREIGN KEY (user_id, day) REFERENCES user_daily_usage(user_id, day)
);
CREATE INDEX llm_token_reservation_user_idx ON llm_token_reservation(user_id, day);
