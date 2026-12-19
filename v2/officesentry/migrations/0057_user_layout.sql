-- NULL keeps the existing browser preference until staff save their own layout.
ALTER TABLE users ADD COLUMN layout TEXT CHECK (layout IN ('previous', 'compare'));
