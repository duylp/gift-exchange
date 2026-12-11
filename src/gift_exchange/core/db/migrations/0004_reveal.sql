-- Party reveal: the organiser walks the room through every gift on a big screen, one card
-- at a time. Only the current position is stored; the cards are worked out from the
-- matches each time (see core/db/reveal.py), so nothing here lists who got whom.

-- Which reveal card is on screen (0 = the first), or NULL before the reveal starts. Can
-- only be set once the guessing game is closed, so the reveal can't show answers while
-- people can still change their guesses.
ALTER TABLE events ADD COLUMN reveal_step INTEGER CHECK (reveal_step >= 0);

CREATE TRIGGER events_reveal_after_game
BEFORE UPDATE OF reveal_step ON events
WHEN NEW.reveal_step IS NOT NULL AND NEW.game_closed_at IS NULL
BEGIN
    SELECT RAISE(ABORT, 'the reveal starts after the guessing game closes');
END;
