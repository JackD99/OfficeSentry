-- When a finding that was already open last got more severe (findings.sync), so a month-end review can say which problems
-- got worse since the client's last report. NULL: it hasn't, or it isn't known, as for anything before this update.
ALTER TABLE findings ADD COLUMN worse_at TEXT;
