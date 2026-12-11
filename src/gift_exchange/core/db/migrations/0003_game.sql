-- Guessing game: once giftee guessing is closed, everyone guesses which participant (real
-- name) is behind each nickname, from their "About you" answers. The organiser closes the
-- game just before the party reveal.
--
-- Match secrecy: this table never refers to `matches`, and nothing checks a guess against
-- the matches before the reveal. Any participant is a valid guess for any nickname.

-- When the organiser closed the game (UTC ISO-8601), or NULL. The game is open while
-- giftee guessing is closed and this is NULL. Closing is final (triggers below).
ALTER TABLE events ADD COLUMN game_closed_at TEXT;

-- One guess per guesser per nickname (target = the participant behind the nickname).
-- The guesser's own card isn't stored (it's always right), and a blank pick is no row.
CREATE TABLE game_guesses (
    event_id   INTEGER NOT NULL,
    guesser_id INTEGER NOT NULL,      -- who is playing
    target_id  INTEGER NOT NULL,      -- whose nickname they're guessing
    guessed_id INTEGER NOT NULL,      -- who they think it is (anyone, themselves included)
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (guesser_id, target_id),
    CHECK (guesser_id <> target_id),
    -- No ON DELETE action: matched participants can't be deleted anyway.
    FOREIGN KEY (event_id, guesser_id) REFERENCES participants(event_id, id),
    FOREIGN KEY (event_id, target_id) REFERENCES participants(event_id, id),
    FOREIGN KEY (event_id, guessed_id) REFERENCES participants(event_id, id)
) STRICT;

CREATE INDEX game_guesses_event ON game_guesses(event_id);

-- Game guesses can be added, changed or removed only while the game is open.

CREATE TRIGGER game_guesses_insert_only_while_open
BEFORE INSERT ON game_guesses
WHEN NOT EXISTS (
    SELECT 1 FROM events
    WHERE id = NEW.event_id AND guesses_closed_at IS NOT NULL AND game_closed_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'the game is not open');
END;

CREATE TRIGGER game_guesses_update_only_while_open
BEFORE UPDATE ON game_guesses
WHEN NOT EXISTS (
    SELECT 1 FROM events
    WHERE id = NEW.event_id AND guesses_closed_at IS NOT NULL AND game_closed_at IS NULL
)
OR NEW.event_id IS NOT OLD.event_id
BEGIN
    SELECT RAISE(ABORT, 'the game is not open');
END;

CREATE TRIGGER game_guesses_delete_only_while_open
BEFORE DELETE ON game_guesses
WHEN NOT EXISTS (
    SELECT 1 FROM events
    WHERE id = OLD.event_id AND guesses_closed_at IS NOT NULL AND game_closed_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'the game is not open');
END;

CREATE TRIGGER events_game_close_after_guesses
BEFORE UPDATE OF game_closed_at ON events
WHEN NEW.game_closed_at IS NOT NULL AND NEW.guesses_closed_at IS NULL
BEGIN
    SELECT RAISE(ABORT, 'the game can only close after giftee guessing closes');
END;

CREATE TRIGGER events_game_closed_is_final
BEFORE UPDATE OF game_closed_at ON events
WHEN OLD.game_closed_at IS NOT NULL AND NEW.game_closed_at IS NOT OLD.game_closed_at
BEGIN
    SELECT RAISE(ABORT, 'the game is closed for good');
END;
