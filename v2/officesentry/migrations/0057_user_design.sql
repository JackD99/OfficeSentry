-- Which portal layout staff chose (Account, Appearance; web/appearance.py): the previous UI, or Compare and
-- inspect. Only that person's screen changes. The public demo keeps the choice in this browser, not on the
-- shared demo user.
ALTER TABLE users ADD COLUMN design TEXT NOT NULL DEFAULT 'compare' CHECK (design IN ('previous', 'compare'));
