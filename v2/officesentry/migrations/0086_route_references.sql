-- A finding about a route to admin rights names nobody: it carries a reference that Routes to admin shows beside the
-- route (route_finder.reference). The reference is worked out from who and what with this random key, so somebody who
-- can't open the report can't work out from it whose route it is.
INSERT INTO settings (key, value) VALUES ('routes.key', lower(hex(randomblob(32))));
