"""Dataclasses returned by the db functions, and row → dataclass mappers."""

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

THEMES = ("christmas", "plain")
"""Theme names an event can use (each is styled in `ui/themes.py`)."""
DEFAULT_THEME = THEMES[0]
"""Theme for new events, and for pages not tied to one event."""


SectionKind = Literal["about", "wish", "reveal"]
"""Which of the three fixed question sections: who sees the answers depends on it."""

SECTION_KINDS: tuple[SectionKind, ...] = ("about", "wish", "reveal")
"""Every event has exactly these sections, in this order."""

SECTION_TITLES: dict[SectionKind, str] = {
    "about": "About you",
    "wish": "Your wish gift",
    "reveal": "Reveal (hidden from your Santa) 🤫",
}
"""Section headings. They come from here, never from the stored questions."""

REVEAL_QUESTIONS: tuple[str, ...] = (
    "When your Santa gives you the present, what should they say?",
    "When your Santa gives you the present, what pose should they do?",
    "When you give your present, what should your giftee say?",
    "When you give your present, what pose should your giftee do?",
)
"""The fixed questions of the reveal section, for every new event.

Each event stores the questions it asked, so changing these doesn't affect past events.
"""


@dataclass(frozen=True)
class Section:
    """One of an event's three fixed groups of sign-up questions.

    - about: shown to the Santa as clues.
    - wish: clues about the gift they'd like, shown to the Santa.
    - reveal: kept for the party reveal, never shown to the Santa.

    Attributes:
        kind: Which section this is, one of `SECTION_KINDS`.
        questions: The questions, in order.
    """

    kind: SectionKind
    questions: tuple[str, ...]

    @property
    def title(self) -> str:
        """The heading shown above the questions."""
        return SECTION_TITLES[self.kind]

    @property
    def hidden(self) -> bool:
        """True if the answers are never shown to the Santa (the reveal section)."""
        return self.kind == "reveal"


@dataclass(frozen=True)
class Event:
    """A gift exchange.

    Attributes:
        id: Row ID.
        slug: URL part, e.g. "xmas-2026" for /e/xmas-2026.
        title: Display title.
        budget: Gift budget in whole S$.
        sections: Clue question groups asked at sign-up, in order.
        status: "open" (sign-ups open) or "matched" (final).
        matched_at: UTC ISO-8601 time matching ran, or None.
        theme: Look of the event page, one of `THEMES`.
        guesses_closed_at: UTC ISO-8601 time the organiser closed giftee guessing, or
            None while it's open (or before matching).
        game_closed_at: UTC ISO-8601 time the organiser closed the guessing game, or None.
        reveal_step: Which party-reveal card is on screen (0 = first), or None before the
            reveal starts.
    """

    id: int
    slug: str
    title: str
    budget: int
    sections: tuple[Section, ...]
    status: str
    matched_at: str | None
    theme: str = DEFAULT_THEME
    guesses_closed_at: str | None = None
    game_closed_at: str | None = None
    reveal_step: int | None = None

    @property
    def is_open(self) -> bool:
        return self.status == "open"

    @property
    def guessing_open(self) -> bool:
        """True if Santas can guess their giftee now: matched, and not closed yet."""
        return self.status == "matched" and self.guesses_closed_at is None

    @property
    def game_open(self) -> bool:
        """True if the guessing game is live: giftee guessing closed, game not closed yet."""
        return self.guesses_closed_at is not None and self.game_closed_at is None

    @property
    def reveal_started(self) -> bool:
        """True once the organiser has started the party reveal."""
        return self.reveal_step is not None

    @property
    def game_started(self) -> bool:
        """True once the guessing game has opened (it may be closed since)."""
        return self.guesses_closed_at is not None

    @property
    def questions(self) -> tuple[str, ...]:
        """Every question across the sections, in order (answers line up with these)."""
        return tuple(q for s in self.sections for q in s.questions)


@dataclass(frozen=True)
class Participant:
    """A person's sign-up for one event.

    Attributes:
        id: Row ID (the ID used for exclusions and matching).
        event_id: The event.
        email: Lowercased email; identifies the person (they log in with it).
        name: Real name (organiser view and reveal only).
        nickname: Anonymous name shown to their Santa.
        answers: Answers in the same order as the event's questions (all sections).
    """

    id: int
    event_id: int
    email: str
    name: str
    nickname: str
    answers: tuple[str, ...]


@dataclass(frozen=True)
class Giftee:
    """What a Santa sees about the person they give to.

    Attributes:
        nickname: The giftee's anonymous nickname (never their real name).
        clues: (section title, ((question, answer), ...)) for the about and wish
            sections, in order. The reveal section is left out.
        budget: The event's gift budget in whole S$.
    """

    nickname: str
    clues: tuple[tuple[str, tuple[tuple[str, str], ...]], ...]
    budget: int


@dataclass(frozen=True)
class GameCard:
    """One nickname in the guessing game, as a player sees it.

    Attributes:
        target_id: The participant behind the nickname. Server-side only: never send it to
            the browser, where it would pair the nickname with a real name.
        nickname: Their nickname.
        about: ((question, answer), ...) from their "About you" section only.
        is_me: True for the player's own card (always counted right, never stored).
    """

    target_id: int
    nickname: str
    about: tuple[tuple[str, str], ...]
    is_me: bool


RevealKind = Literal[
    "intro", "turn", "guess", "who", "wish", "handover", "standings", "scores", "awards"
]
"""What a party-reveal card shows. Per gift, in order: turn (Santa + giftee's nickname and
"About you"), guess (Santa's giftee guess), who (the giftee's real name), wish (Santa
explains the gift, with the giftee's wish answers), handover (say/pose lines), standings
(the scores so far). Then the final "Best detective" ranking (scores) and, last, the
fun awards (awards)."""

POINTS_START = 1
"""Points everyone starts with: their own card, always guessed right."""
POINTS_GIFTEE = 3
"""Points for a right giftee guess."""
POINTS_GAME = 1
"""Points for each other nickname guessed right in the game."""


@dataclass(frozen=True)
class RevealCard:
    """The one party-reveal card on screen now. Fields a kind doesn't use stay empty.

    Attributes:
        kind: What the card shows (see `RevealKind`).
        step: This card's position (0 = first).
        total: How many cards the reveal has.
        gift: 1-based number of the gift this card is about (gift cards only).
        gifts: How many gifts there are (one per participant).
        santa: The giver's real name.
        giftee: The receiver's real name.
        nickname: The receiver's nickname.
        about: The receiver's "About you" (question, answer) pairs (turn card).
        wish: The receiver's "Your wish gift" (question, answer) pairs (wish card).
        guess: The real name the Santa guessed for their giftee, or None (no guess).
        guess_right: Whether that guess was right.
        players_right: How many participants (other than the giftee) picked the giftee
            right: the Santa by their giftee guess, everyone else in the game.
        players: How many could have (everyone but the giftee).
        santa_lines: (label, answer) pairs the giftee wrote for their Santa: "say"/"pose"
            for the standard reveal questions, else the question text.
        giftee_lines: (label, answer) pairs the Santa wrote for their giftee, likewise.
        scores: (rank, name, score, gained) for everyone, best first; ties share a rank.
            `gained` is what this gift's reveal added (standings), 0 on the final card.
        awards: (title, winner, detail) per award (awards card), e.g. ("🥸 Master of
            Disguise", "Pebble (Gus)", "only 1 of 8 saw through it").
    """

    kind: RevealKind
    step: int
    total: int
    gifts: int
    gift: int | None = None
    santa: str = ""
    giftee: str = ""
    nickname: str = ""
    about: tuple[tuple[str, str], ...] = ()
    wish: tuple[tuple[str, str], ...] = ()
    guess: str | None = None
    guess_right: bool = False
    players_right: int = 0
    players: int = 0
    santa_lines: tuple[tuple[str, str], ...] = ()
    giftee_lines: tuple[tuple[str, str], ...] = ()
    scores: tuple[tuple[int, str, int, int], ...] = ()
    awards: tuple[tuple[str, str, str], ...] = ()


@dataclass(frozen=True)
class GuessOption:
    """A person a Santa can pick when guessing who their giftee really is.

    Attributes:
        id: The participant's row ID (what a guess stores).
        name: Their real name.
    """

    id: int
    name: str


PARTICIPANT_SELECT = """
    SELECT p.id, p.event_id, p.email, p.name, p.nickname, p.answers FROM participants AS p
"""


def event_from_row(row: sqlite3.Row) -> Event:
    return Event(
        id=row["id"],
        slug=row["slug"],
        title=row["title"],
        budget=row["budget"],
        sections=decode_sections(row["questions"]),
        status=row["status"],
        matched_at=row["matched_at"],
        theme=row["theme"],
        guesses_closed_at=row["guesses_closed_at"],
        game_closed_at=row["game_closed_at"],
        reveal_step=row["reveal_step"],
    )


def participant_from_row(row: sqlite3.Row) -> Participant:
    return Participant(
        id=row["id"],
        event_id=row["event_id"],
        email=row["email"],
        name=row["name"],
        nickname=row["nickname"],
        answers=tuple(json.loads(row["answers"])),
    )


def decode_sections(text: str) -> tuple[Section, ...]:
    """Parse the `events.questions` JSON into the three sections.

    Reads both stored formats:

    - Current: [{"kind", "title", "questions", "hidden"}, ...] (see `encode_sections`).
    - Older (before sections were fixed): [{"title", "questions", "hidden"}, ...] with
      three sections, only the last hidden. They are about, wish and reveal, in that
      order. The stored title is ignored.

    Args:
        text: The stored JSON.

    Returns:
        The about, wish and reveal sections, with the questions as stored.

    Raises:
        ValueError: If the sections aren't exactly about, wish and reveal, in order.
    """
    items = json.loads(text)
    if any("kind" in item for item in items):
        kinds = tuple(item.get("kind") for item in items)  # a missing kind fails below
    elif [bool(item.get("hidden", False)) for item in items] == [False, False, True]:
        kinds = SECTION_KINDS
    else:
        kinds = None
    if kinds != SECTION_KINDS:
        raise ValueError(f"Unexpected question sections in the database: {text[:200]}")
    return tuple(
        Section(kind, tuple(item["questions"])) for kind, item in zip(kinds, items, strict=True)
    )


def encode_sections(sections: Sequence[Section]) -> str:
    """The `events.questions` JSON for these sections (see `decode_sections`).

    Also stores each section's title and hidden flag, so older code that knew only
    those keys can still read events saved by this code.

    Args:
        sections: The about, wish and reveal sections, from `make_sections`.

    Returns:
        The JSON text to store.

    Raises:
        ValueError: If the sections aren't valid (see `make_sections`).
    """
    _check_sections(sections)
    return json.dumps(
        [
            {"kind": s.kind, "title": s.title, "questions": list(s.questions), "hidden": s.hidden}
            for s in sections
        ],
        ensure_ascii=False,
    )


def make_sections(about: Sequence[str], wish: Sequence[str]) -> tuple[Section, ...]:
    """Build an event's three sections from the organiser's questions.

    Args:
        about: The "About you" questions.
        wish: The "Your wish gift" questions.

    Returns:
        The about, wish and reveal sections, in that order. Questions are stripped and
        blank ones dropped; the reveal section gets `REVEAL_QUESTIONS`.

    Raises:
        ValueError: If `about` or `wish` has no question left after cleaning.
    """
    sections = (
        Section("about", _clean_questions(about)),
        Section("wish", _clean_questions(wish)),
        Section("reveal", REVEAL_QUESTIONS),
    )
    _check_sections(sections)
    return sections


def _clean_questions(questions: Sequence[str]) -> tuple[str, ...]:
    return tuple(q.strip() for q in questions if q.strip())


def _check_sections(sections: Sequence[Section]) -> None:
    if tuple(s.kind for s in sections) != SECTION_KINDS:
        raise ValueError("An event needs exactly the about, wish and reveal sections.")
    for s in sections:
        if not s.questions:
            raise ValueError(f'Add at least one question to "{s.title}".')
        if any(not q or q != q.strip() for q in s.questions):
            raise ValueError("Questions can't be blank or start or end with spaces.")
    if sections[2].questions != REVEAL_QUESTIONS:
        raise ValueError("The reveal questions are fixed.")


def pair_answers(
    sections: Sequence[Section], answers: Sequence[str]
) -> list[tuple[Section, tuple[tuple[str, str], ...]]]:
    """Split a flat answer list back into (section, ((question, answer), ...)) groups."""
    groups, i = [], 0
    for s in sections:
        n = len(s.questions)
        groups.append((s, tuple(zip(s.questions, answers[i : i + n], strict=False))))
        i += n
    return groups
