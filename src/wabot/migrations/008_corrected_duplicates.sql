-- 007 removed duplicate payouts. Where an admin had already set that pilot's count by hand,
-- the count then ended too low. A count set by hand is the truth: it comes back, plus the
-- sites finished since. Counts an admin has put right after 007 already add up.
INSERT INTO statistics_adjustments
    (guild_id, author_id, author_name, system, before_count, after_count, delta, created_at)
SELECT guild_id, author_id, author_name, system,
       MAX(total, 0), MAX(total, 0) + missing, missing, created_at
FROM (
    SELECT s.*, MIN(s.copies, s.after_count + s.since - s.total) AS missing
    FROM (
        SELECT a.*,
            (SELECT COUNT(*) FROM removed_duplicate_timers r
             WHERE r.guild_id = a.guild_id AND r.author_id = a.author_id
               AND r.system = a.system AND r.created_at <= a.created_at) AS copies,
            (SELECT COUNT(*) FROM timers t
             WHERE t.guild_id = a.guild_id AND t.author_id = a.author_id
               AND t.system = a.system AND t.created_at > a.created_at
               AND t.status <> 'cancelled') AS since,
            (SELECT c.count FROM completion_totals c
             WHERE c.guild_id = a.guild_id AND c.author_id = a.author_id
               AND c.system = a.system) AS total
        FROM statistics_adjustments a
        WHERE a.id = (SELECT MAX(b.id) FROM statistics_adjustments b
                      WHERE b.guild_id = a.guild_id AND b.author_id = a.author_id
                        AND b.system = a.system)
    ) s
)
WHERE missing > 0;
