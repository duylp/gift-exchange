"""Database access: every query the app runs, returning dataclasses.

All SQL lives in this package; the UI calls these functions. Import the package and use
its names (`from gift_exchange.core import db; db.join_event(...)`).

Modules: `connection` (connect, transactions, migrations folder), `errors`, `models`,
`events`, `signups`, `exclusions`, `matches`, `guesses`, `game`, `reveal`. The schema is in `migrations/`.

Match secrecy: only `matches.get_giftee` and the party reveal (`reveal`, one card at a
time) read the `matches` table.
"""

from gift_exchange.core.db.connection import MIGRATIONS_DIR, connect, transaction
from gift_exchange.core.db.errors import (
    AlreadyJoined,
    DbError,
    EventClosed,
    GameClosed,
    GuessingClosed,
    NicknameTaken,
    NotFound,
    QuestionsChanged,
    QuestionsLocked,
    RevealNotReady,
    SlugTaken,
)
from gift_exchange.core.db.events import (
    create_event,
    delete_event,
    get_event,
    get_event_by_slug,
    list_events,
    list_events_joined_by,
    update_event,
)
from gift_exchange.core.db.exclusions import add_exclusion, list_exclusions, remove_exclusion
from gift_exchange.core.db.game import (
    close_game,
    count_finished_players,
    game_cards,
    game_options,
    game_progress,
    get_game_picks,
    save_game,
)
from gift_exchange.core.db.guesses import (
    close_guessing,
    count_guesses,
    get_my_guess,
    guess_options,
    save_guess,
)
from gift_exchange.core.db.matches import event_feasibility, get_giftee, run_matching
from gift_exchange.core.db.models import (
    DEFAULT_THEME,
    POINTS_GAME,
    POINTS_GIFTEE,
    POINTS_START,
    REVEAL_QUESTIONS,
    SECTION_KINDS,
    SECTION_TITLES,
    THEMES,
    Event,
    GameCard,
    Giftee,
    GuessOption,
    Participant,
    RevealCard,
    RevealKind,
    Section,
    SectionKind,
    make_sections,
    pair_answers,
)
from gift_exchange.core.db.reveal import (
    move_reveal,
    restart_reveal,
    reveal_card,
    start_reveal,
)
from gift_exchange.core.db.signups import (
    count_participants,
    get_participant,
    join_event,
    list_participants,
    remove_participant,
    update_signup,
)

__all__ = [
    "DEFAULT_THEME",
    "MIGRATIONS_DIR",
    "POINTS_GAME",
    "POINTS_GIFTEE",
    "POINTS_START",
    "REVEAL_QUESTIONS",
    "SECTION_KINDS",
    "SECTION_TITLES",
    "THEMES",
    "AlreadyJoined",
    "DbError",
    "Event",
    "EventClosed",
    "GameCard",
    "GameClosed",
    "Giftee",
    "GuessOption",
    "GuessingClosed",
    "NicknameTaken",
    "NotFound",
    "Participant",
    "QuestionsChanged",
    "QuestionsLocked",
    "RevealCard",
    "RevealKind",
    "RevealNotReady",
    "Section",
    "SectionKind",
    "SlugTaken",
    "add_exclusion",
    "close_game",
    "close_guessing",
    "connect",
    "count_finished_players",
    "count_guesses",
    "count_participants",
    "create_event",
    "delete_event",
    "event_feasibility",
    "game_cards",
    "game_options",
    "game_progress",
    "get_event",
    "get_event_by_slug",
    "get_game_picks",
    "get_giftee",
    "get_my_guess",
    "get_participant",
    "guess_options",
    "join_event",
    "list_events",
    "list_events_joined_by",
    "list_exclusions",
    "list_participants",
    "make_sections",
    "move_reveal",
    "pair_answers",
    "remove_exclusion",
    "remove_participant",
    "restart_reveal",
    "reveal_card",
    "run_matching",
    "save_game",
    "save_guess",
    "start_reveal",
    "transaction",
    "update_event",
    "update_signup",
]
