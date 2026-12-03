-- Supports lookup of a participant's clubs and membership checks on user deletion.
CREATE INDEX memberships_user_idx ON memberships(user_id);
