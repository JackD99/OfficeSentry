-- How a PDF is made: Summary or Detailed, and with or without the covering letter and the legal wording
-- (reports/pdf_choice.py). '' is as usual: what the report settings say for the client.
ALTER TABLE email_schedules ADD COLUMN pdf TEXT NOT NULL DEFAULT '';
ALTER TABLE report_plans ADD COLUMN pdf TEXT NOT NULL DEFAULT '';
ALTER TABLE report_drafts ADD COLUMN pdf TEXT NOT NULL DEFAULT '';
-- The two ticks a person last changed in a Download menu.
ALTER TABLE users ADD COLUMN pdf TEXT NOT NULL DEFAULT '';
