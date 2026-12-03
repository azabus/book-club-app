-- One-time demo data for this educational application; existing choices are preserved.
INSERT INTO users (id, name)
SELECT id, 'user' || id FROM generate_series(1, 1000) AS id
ON CONFLICT DO NOTHING;

INSERT INTO clubs (id, name)
SELECT id, 'club' || id FROM generate_series(1, 80) AS id
ON CONFLICT DO NOTHING;

INSERT INTO memberships (club_id, user_id)
SELECT club, (club - 1) * 12 + member
FROM generate_series(1, 80) AS club
CROSS JOIN generate_series(1, 12) AS member
ON CONFLICT DO NOTHING;

INSERT INTO polls (id, club_id, title, closes_at)
SELECT id, (id - 1) / 12 + 1, 'poll' || id, now() + interval '2 days'
FROM generate_series(1, 960) AS id
ON CONFLICT DO NOTHING;

INSERT INTO options (id, poll_id, book)
SELECT id, (id - 1) / 4 + 1, 'book' || id
FROM generate_series(1, 3840) AS id
ON CONFLICT DO NOTHING;
