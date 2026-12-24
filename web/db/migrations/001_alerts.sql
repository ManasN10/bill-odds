-- Email alerts and data-issue reports (D-15, D-19). Applied in file-name order by db/migrate.mjs.
-- Privacy (invariant 8): a subscriber is an email address and the bills it follows. Tokens are
-- stored only as SHA-256 hashes; rate limits key on salted hashes, never on an address or an IP.
CREATE EXTENSION IF NOT EXISTS citext;

CREATE TABLE subscribers (
  id                     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  email                  citext NOT NULL UNIQUE,
  status                 text NOT NULL CHECK (status IN ('pending', 'active', 'unsubscribed')),
  confirm_token_hash     text UNIQUE,
  confirm_expires_at     timestamptz,
  -- The unsubscribe token is an HMAC of (id, nonce) under TOKEN_SECRET, so each email can carry
  -- it without the token being stored; a new nonce (on re-subscribing) retires the old links.
  unsubscribe_nonce      text NOT NULL,
  unsubscribe_token_hash text NOT NULL UNIQUE,
  created_at             timestamptz NOT NULL DEFAULT now(),
  confirmed_at           timestamptz,
  unsubscribed_at        timestamptz,
  experiment_variant     text CHECK (experiment_variant IN ('control', 'test')),
  analytics_distinct_id  text
);

CREATE TABLE follows (
  subscriber_id bigint NOT NULL REFERENCES subscribers (id) ON DELETE CASCADE,
  kind          text NOT NULL CHECK (kind IN ('bill', 'topic')),
  key           text NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  -- Null until the address confirms: a follow added by someone else never sends anything.
  confirmed_at  timestamptz,
  PRIMARY KEY (subscriber_id, kind, key)
);

-- One digest per subscriber per day. Rows are inserted 'pending' with their batch fixed, so a
-- retry sends the same batch under the same Resend Idempotency-Key and nobody gets two.
CREATE TABLE sends (
  subscriber_id bigint NOT NULL REFERENCES subscribers (id) ON DELETE CASCADE,
  digest_date   date NOT NULL,
  batch_no      integer NOT NULL,
  items         jsonb NOT NULL,
  resend_id     text,
  status        text NOT NULL CHECK (status IN ('pending', 'sent', 'skipped', 'failed')),
  created_at    timestamptz NOT NULL DEFAULT now(),
  sent_at       timestamptz,
  PRIMARY KEY (subscriber_id, digest_date)
);
CREATE INDEX sends_pending ON sends (digest_date, batch_no) WHERE status = 'pending';

-- Every email counted against Resend's free cap (100 a day, confirmations included). The key is
-- the email's Idempotency-Key, so a retried send is never counted twice.
CREATE TABLE email_volume (
  day        date NOT NULL,
  key        text PRIMARY KEY,
  n          integer NOT NULL CHECK (n > 0),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX email_volume_day ON email_volume (day);

CREATE TABLE rate_limits (
  bucket       text NOT NULL,
  window_start timestamptz NOT NULL,
  hits         integer NOT NULL,
  PRIMARY KEY (bucket, window_start)
);

CREATE TABLE error_reports (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  bill_number text CHECK (bill_number ~ '^(HB|SB)[1-9][0-9]*$'),
  category    text NOT NULL CHECK (category IN ('status', 'outcome', 'patron', 'text', 'other')),
  message     text NOT NULL CHECK (char_length(message) BETWEEN 5 AND 2000),
  page_url    text NOT NULL CHECK (char_length(page_url) <= 300),
  created_at  timestamptz NOT NULL DEFAULT now(),
  status      text NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'read', 'fixed', 'closed'))
);
