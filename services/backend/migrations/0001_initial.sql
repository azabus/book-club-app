-- IF NOT EXISTS preserves the known schema created before migration tracking was added.
CREATE TABLE IF NOT EXISTS users (id int PRIMARY KEY, name text NOT NULL);
CREATE TABLE IF NOT EXISTS clubs (id int PRIMARY KEY, name text NOT NULL);
CREATE TABLE IF NOT EXISTS memberships (club_id int REFERENCES clubs(id), user_id int REFERENCES users(id), PRIMARY KEY (club_id, user_id));
CREATE TABLE IF NOT EXISTS polls (id int PRIMARY KEY, club_id int REFERENCES clubs(id), title text, closes_at timestamptz NOT NULL);
CREATE TABLE IF NOT EXISTS options (id int PRIMARY KEY, poll_id int REFERENCES polls(id), book text NOT NULL);
CREATE INDEX IF NOT EXISTS options_poll_idx ON options(poll_id);
CREATE TABLE IF NOT EXISTS votes (
  poll_id int NOT NULL REFERENCES polls(id),
  user_id int NOT NULL REFERENCES users(id),
  option_id int NOT NULL REFERENCES options(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (poll_id, user_id)          -- один голос на человека: основа идемпотентности
);
CREATE INDEX IF NOT EXISTS votes_poll_option_idx ON votes(poll_id, option_id);
