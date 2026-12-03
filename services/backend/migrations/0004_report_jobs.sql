CREATE TABLE report_jobs (
    id uuid PRIMARY KEY,
    poll_id int NOT NULL REFERENCES polls(id),
    requested_by int NOT NULL REFERENCES users(id),
    payload jsonb NOT NULL,
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    attempt int NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    claim_token uuid,
    lease_until timestamptz,
    process_count int NOT NULL DEFAULT 0 CHECK (process_count BETWEEN 0 AND 1),
    result jsonb,
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    CHECK ((status = 'running') = (lease_until IS NOT NULL)),
    CHECK ((status = 'succeeded') = (result IS NOT NULL)),
    CHECK ((status = 'succeeded') = (process_count = 1)),
    CHECK ((status IN ('succeeded', 'failed')) = (finished_at IS NOT NULL))
);
CREATE INDEX report_jobs_pending_idx ON report_jobs(created_at, id)
    WHERE status IN ('queued', 'running');
