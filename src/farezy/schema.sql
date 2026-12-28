CREATE TABLE IF NOT EXISTS airports (
    iata      char(3) PRIMARY KEY,
    name      text NOT NULL,
    city      text NOT NULL,
    country   text NOT NULL,
    latitude  double precision NOT NULL,
    longitude double precision NOT NULL,
    timezone  text NOT NULL,
    aliases   text[] NOT NULL DEFAULT '{}'
);

-- One row is one airline's one-way fare for one adult on one date.
-- A round trip is an outbound row paired with a return row.
CREATE TABLE IF NOT EXISTS fares (
    id               text PRIMARY KEY,
    origin           char(3) NOT NULL REFERENCES airports,
    destination      char(3) NOT NULL REFERENCES airports,
    depart_date      date NOT NULL,            -- local date at the origin
    depart_at        timestamptz NOT NULL,
    duration_minutes integer NOT NULL CHECK (duration_minutes > 0),
    airline          text NOT NULL,
    flight_number    text NOT NULL,
    stops            smallint NOT NULL CHECK (stops >= 0),
    price            numeric(12, 2) NOT NULL CHECK (price > 0),
    currency         char(3) NOT NULL,
    cabin_bag_kg     smallint NOT NULL,
    checked_bag_kg   smallint NOT NULL,        -- 0 means not included
    checked_bag_fee  numeric(12, 2),           -- cost to add one when not included
    change_fee       numeric(12, 2),           -- null means changes are not allowed
    refundable       boolean NOT NULL,
    is_sample        boolean NOT NULL,
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CHECK (origin <> destination)
);
CREATE INDEX IF NOT EXISTS fares_route_date_price
    ON fares (origin, destination, depart_date, price);

CREATE TABLE IF NOT EXISTS faq (
    id        text PRIMARY KEY,
    topic     text NOT NULL,
    question  text NOT NULL,
    keywords  text NOT NULL,
    answer    text NOT NULL,
    is_sample boolean NOT NULL,
    search    tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('english', keywords), 'A') ||
        setweight(to_tsvector('english', question), 'B')
    ) STORED
);
CREATE INDEX IF NOT EXISTS faq_search ON faq USING gin (search);

-- A request for a human agent to finalize. It is never a confirmed booking.
CREATE TABLE IF NOT EXISTS booking_requests (
    reference    text PRIMARY KEY,
    name         text NOT NULL,
    contact      text NOT NULL,
    language     text NOT NULL,
    passengers   smallint NOT NULL CHECK (passengers BETWEEN 1 AND 9),
    itinerary_id text NOT NULL,
    itinerary    jsonb NOT NULL,               -- what the traveler was quoted
    total_price  numeric(12, 2) NOT NULL,
    currency     char(3) NOT NULL,
    notes        text NOT NULL DEFAULT '',
    status       text NOT NULL DEFAULT 'new'
                 CHECK (status IN ('new', 'in_progress', 'done', 'cancelled')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);
-- A retried call updates the open request instead of creating a second one.
CREATE UNIQUE INDEX IF NOT EXISTS booking_requests_open
    ON booking_requests (contact, itinerary_id) WHERE status = 'new';

CREATE TABLE IF NOT EXISTS handoffs (
    reference         text PRIMARY KEY,
    reason            text NOT NULL,
    name              text,
    contact           text,
    language          text NOT NULL,
    booking_reference text REFERENCES booking_requests,
    status            text NOT NULL DEFAULT 'new'
                      CHECK (status IN ('new', 'in_progress', 'done')),
    created_at        timestamptz NOT NULL DEFAULT now()
);

-- Typed conversations, so any server can continue one. They hold names and
-- contacts, so they are deleted 30 days after the last message.
CREATE TABLE IF NOT EXISTS chats (
    id         text PRIMARY KEY,
    messages   jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- Chat messages sent in each period, to limit each visitor. The visitor is a
-- network address, so rows are deleted a day after the period starts.
CREATE TABLE IF NOT EXISTS message_counts (
    visitor text NOT NULL,
    period  text NOT NULL,
    started timestamptz NOT NULL,
    count   integer NOT NULL,
    PRIMARY KEY (visitor, period, started)
);

-- What happened in each test, for the log page. Contacts are hidden before a row is saved. Rows are deleted after 30 days.
CREATE TABLE IF NOT EXISTS test_log (
    id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at       timestamptz NOT NULL DEFAULT now(),
    kind     text NOT NULL CHECK (kind IN ('chat', 'listen', 'speak')),
    chat_id  text,
    spoken   boolean,
    language text,
    said     text,                              -- what the traveler wrote, or what was heard
    answer   text,
    outcome  text NOT NULL,                     -- ok, fallback, nothing_heard or an error code
    problem  text,
    steps    jsonb NOT NULL,                    -- each AI call and tool call, with its result and seconds
    seconds  double precision NOT NULL
);
CREATE INDEX IF NOT EXISTS test_log_at ON test_log (at);
