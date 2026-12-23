-- Where Office Sentry's own security alerts reach a person (portal_alerts.py), such as a sign-in from a new
-- address. Set by each Administrator on their Account page; empty for everyone else.
ALTER TABLE users ADD COLUMN alert_email TEXT;
