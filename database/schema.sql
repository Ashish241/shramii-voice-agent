CREATE TABLE IF NOT EXISTS customers (
    customer_id text PRIMARY KEY,
    do_not_call boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS technicians (
    technician_id text PRIMARY KEY,
    display_name text NOT NULL
);

CREATE TABLE IF NOT EXISTS visits (
    service_date date NOT NULL,
    visit_id text NOT NULL,
    customer_id text NOT NULL REFERENCES customers,
    original_technician_id text NOT NULL REFERENCES technicians,
    original_slot time NOT NULL,
    PRIMARY KEY (service_date, visit_id)
);

CREATE TABLE IF NOT EXISTS waiting_list (
    service_date date NOT NULL,
    waiting_id text NOT NULL,
    customer_id text NOT NULL REFERENCES customers,
    priority_rank integer NOT NULL CHECK (priority_rank > 0),
    preferred_slots time[] NOT NULL,
    preapproved boolean NOT NULL,
    PRIMARY KEY (service_date, waiting_id)
);

CREATE TABLE IF NOT EXISTS call_responses (
    service_date date NOT NULL,
    visit_id text NOT NULL,
    keypad_value text,
    outcome text NOT NULL CHECK (
        outcome IN ('confirm', 'cancel', 'reschedule', 'wrong_key', 'no_answer', 'suppressed')
    ),
    action text NOT NULL,
    reason text NOT NULL,
    PRIMARY KEY (service_date, visit_id),
    FOREIGN KEY (service_date, visit_id) REFERENCES visits (service_date, visit_id)
);

CREATE TABLE IF NOT EXISTS final_schedule (
    service_date date NOT NULL,
    technician_id text NOT NULL REFERENCES technicians,
    slot time NOT NULL CHECK (slot IN ('10:00', '12:00', '14:00', '16:00')),
    customer_id text NOT NULL REFERENCES customers,
    visit_id text,
    waiting_id text,
    status text NOT NULL CHECK (status IN ('scheduled', 'held', 'waitlist')),
    reason text NOT NULL,
    PRIMARY KEY (service_date, technician_id, slot),
    UNIQUE (service_date, customer_id),
    FOREIGN KEY (service_date, visit_id) REFERENCES visits (service_date, visit_id),
    FOREIGN KEY (service_date, waiting_id) REFERENCES waiting_list (service_date, waiting_id),
    CHECK (
        (status = 'waitlist' AND waiting_id IS NOT NULL AND visit_id IS NULL)
        OR (status IN ('scheduled', 'held') AND visit_id IS NOT NULL AND waiting_id IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS audit_outbox (
    event_id text PRIMARY KEY,
    service_date date NOT NULL,
    payload jsonb NOT NULL,
    delivered_at timestamptz
);
