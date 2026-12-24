-- Sign-ins read through the day (daytime.py). every: minutes between the reads of this client's sign-in log since
-- Microsoft asked for fewer; NULL for the usual.
ALTER TABLE day_reads ADD COLUMN every INTEGER;
