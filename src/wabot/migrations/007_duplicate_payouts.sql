-- One site was saved twice (tester report 2.9.3: Niarja 21.09 02:27, timers 3 and 4), so
-- it counted twice in History and Ranking. Only exact copies go: same server, system,
-- payout minute and pilot, neither cancelled; the lowest id stays. The removed rows are
-- kept in removed_duplicate_timers so they can be checked or restored by hand.
CREATE TABLE removed_duplicate_timers AS
    SELECT t.*, (
        SELECT MIN(k.id) FROM timers k
        WHERE k.guild_id = t.guild_id AND k.system = t.system
          AND k.payout_at / 60 = t.payout_at / 60 AND k.author_id = t.author_id
          AND k.status <> 'cancelled'
    ) AS kept_id
    FROM timers t WHERE t.status <> 'cancelled';
DELETE FROM removed_duplicate_timers WHERE id = kept_id;
-- A board site that pointed at a removed copy points at the kept one.
UPDATE board_sites SET timer_id = (
    SELECT kept_id FROM removed_duplicate_timers WHERE id = board_sites.timer_id
) WHERE timer_id IN (SELECT id FROM removed_duplicate_timers);
DELETE FROM timers WHERE id IN (SELECT id FROM removed_duplicate_timers);
