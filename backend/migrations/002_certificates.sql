-- Duration certificates: pair entry numbers with exit stamps and certify stays.
CREATE TABLE desk_sessions (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE,
    run_id uuid NOT NULL REFERENCES runs(id),
    checksum char(64) NOT NULL,
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE desk_session_entries (
    session_id uuid NOT NULL REFERENCES desk_sessions(id),
    number text NOT NULL,
    entry_at timestamptz NOT NULL,
    PRIMARY KEY (session_id, number)
);

CREATE TABLE desk_session_exits (
    session_id uuid NOT NULL REFERENCES desk_sessions(id),
    stamp text NOT NULL,
    exit_at timestamptz NOT NULL,
    PRIMARY KEY (session_id, stamp)
);

-- A late "double ticket" asserts that one entry number belongs to one exit stamp.
CREATE TABLE desk_session_pins (
    session_id uuid NOT NULL REFERENCES desk_sessions(id),
    number text NOT NULL,
    stamp text NOT NULL,
    ticket_ref text,
    recorded_by uuid NOT NULL REFERENCES users(id),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, number),
    UNIQUE (session_id, stamp)
);

CREATE TABLE duration_certificates (
    certificate_number text PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES desk_sessions(id),
    number text NOT NULL,
    stamp text NOT NULL,
    dwell_seconds double precision NOT NULL CHECK (dwell_seconds > 0),
    issued_share double precision NOT NULL CHECK (issued_share > 0 AND issued_share <= 1),
    status text NOT NULL DEFAULT 'valid' CHECK (status IN ('valid','voided')),
    voided_at timestamptz,
    void_reason text,
    issued_by uuid NOT NULL REFERENCES users(id),
    issued_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((status='valid') = (voided_at IS NULL AND void_reason IS NULL))
);

-- A certificate number fixes one (session, number, stamp) triple for all time.
-- A number may hold several historical certificates, but at most one is valid.
CREATE UNIQUE INDEX one_valid_certificate
    ON duration_certificates (session_id, number) WHERE status='valid';
CREATE INDEX certificate_voided ON duration_certificates (session_id, voided_at)
    WHERE status='voided';

-- Retried issuance requests reuse the numbers they first produced.
CREATE TABLE certificate_requests (
    session_id uuid NOT NULL REFERENCES desk_sessions(id),
    request_key text NOT NULL,
    created_by uuid NOT NULL REFERENCES users(id),
    certificate_numbers text[] NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, request_key)
);
