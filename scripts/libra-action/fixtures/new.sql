-- A fan-out: five ids appear twice, as a bad JOIN would leave them.
SELECT range AS id, range * 1.5 AS amount FROM range(100)
UNION ALL
SELECT range AS id, 0.0 AS amount FROM range(5)
