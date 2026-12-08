-- Durable outbox: Redis ускоряет доставку, эта таблица восстанавливает потерянные задачи.
CREATE TABLE recognition_job (
    expense_id bigint PRIMARY KEY REFERENCES expense(id) ON DELETE CASCADE,
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'running', 'done')),
    lease_until timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX recognition_job_pending_idx ON recognition_job(state, lease_until);
