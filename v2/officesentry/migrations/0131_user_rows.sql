-- How tall the rows of lists and tables are (web/appearance.py ROWS). NULL is the layout's own height.
ALTER TABLE users ADD COLUMN row_height TEXT CHECK (row_height IN ('tight', 'roomy'));
