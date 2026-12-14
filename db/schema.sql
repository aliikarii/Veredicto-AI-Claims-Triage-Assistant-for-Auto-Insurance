-- Veredicto schema. Idempotent: safe to run on every seed.

CREATE TABLE IF NOT EXISTS customers (
    id          SERIAL PRIMARY KEY,
    full_name   TEXT        NOT NULL,
    email       TEXT        NOT NULL UNIQUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS policies (
    id                    SERIAL PRIMARY KEY,
    customer_id           INTEGER       NOT NULL REFERENCES customers (id),
    policy_number         TEXT          NOT NULL UNIQUE,
    start_date            DATE          NOT NULL,
    -- For cancelled policies, end_date is the cancellation date.
    end_date              DATE          NOT NULL,
    status                TEXT          NOT NULL CHECK (status IN ('active', 'expired', 'cancelled')),
    coverage_collision    BOOLEAN       NOT NULL,
    coverage_theft        BOOLEAN       NOT NULL,
    coverage_third_party  BOOLEAN       NOT NULL,
    deductible            NUMERIC(10,2) NOT NULL CHECK (deductible >= 0),
    coverage_limit        NUMERIC(12,2) NOT NULL CHECK (coverage_limit > 0),
    CHECK (end_date > start_date)
);

CREATE TABLE IF NOT EXISTS vehicles (
    id         SERIAL PRIMARY KEY,
    policy_id  INTEGER NOT NULL REFERENCES policies (id),
    make       TEXT    NOT NULL,
    model      TEXT    NOT NULL,
    year       INTEGER NOT NULL,
    plate      TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS claims (
    id                 SERIAL PRIMARY KEY,
    customer_id        INTEGER       NOT NULL REFERENCES customers (id),
    policy_id          INTEGER       NOT NULL REFERENCES policies (id),
    incident_date      DATE          NOT NULL,
    reported_date      DATE          NOT NULL,
    description        TEXT          NOT NULL,
    estimated_amount   NUMERIC(12,2) NOT NULL CHECK (estimated_amount >= 0),
    status             TEXT          NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'in_review', 'approved', 'rejected')),
    ai_recommendation  TEXT          CHECK (ai_recommendation IN ('fast_track', 'needs_review', 'possible_fraud')),
    ai_reasoning       TEXT,
    reviewed_by        TEXT,
    reviewed_at        TIMESTAMPTZ,
    CHECK (reported_date >= incident_date)
);

CREATE TABLE IF NOT EXISTS claim_drafts (
    id                 SERIAL PRIMARY KEY,
    claim_id           INTEGER     NOT NULL REFERENCES claims (id),
    draft_text         TEXT        NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    approved_by_human  BOOLEAN     NOT NULL DEFAULT FALSE
);

CREATE INDEX IF NOT EXISTS idx_policies_customer ON policies (customer_id);
CREATE INDEX IF NOT EXISTS idx_vehicles_policy ON vehicles (policy_id);
CREATE INDEX IF NOT EXISTS idx_claims_customer ON claims (customer_id);
CREATE INDEX IF NOT EXISTS idx_claims_status ON claims (status);
CREATE INDEX IF NOT EXISTS idx_claim_drafts_claim ON claim_drafts (claim_id);

CREATE TABLE IF NOT EXISTS llm_usage (
    id                     SERIAL PRIMARY KEY,
    claim_id               INTEGER       NOT NULL REFERENCES claims (id),
    model                  TEXT          NOT NULL,
    -- input_tokens includes the cache_read and cache_creation tokens.
    input_tokens           INTEGER       NOT NULL,
    cache_read_tokens      INTEGER       NOT NULL,
    cache_creation_tokens  INTEGER       NOT NULL,
    output_tokens          INTEGER       NOT NULL,
    model_calls            INTEGER       NOT NULL,
    tool_calls             INTEGER       NOT NULL,
    latency_ms             INTEGER       NOT NULL,
    -- NULL when the model has no entry in config.PRICES_PER_MILLION.
    cost_usd               NUMERIC(10,6),
    succeeded              BOOLEAN       NOT NULL,
    created_at             TIMESTAMPTZ   NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_llm_usage_claim ON llm_usage (claim_id);
