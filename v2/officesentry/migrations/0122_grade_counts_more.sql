-- From this release a grade counts every critical or high security problem, wherever it was found (grades.py). On an
-- install that has clients already, that waits until somebody has seen whose grade changes and says so (web/grade.py):
-- an empty value is waiting, and the time it was started is written here then. A new install counts them from the start,
-- and has no row.
INSERT INTO settings (key, value)
SELECT 'grade.counts_more_from', '' WHERE EXISTS (SELECT 1 FROM tenants);
