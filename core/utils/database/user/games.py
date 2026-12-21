from __future__ import annotations

from typing import Literal, TypedDict

from bson import ObjectId

VALID_GAMES = Literal[
    "WORDLE",
    "2048",
    "TYPING_TEST",
    "TIC_TAC_TOE",
    "HANGMAN",
    "CONNECT4",
    "REACTION_TEST",
    "BLACKJACK",
]


class WordleMetadata(TypedDict):
    guesses: list[str]
    solution: str
    solved: bool
    attempts: int


class Twenty48Metadata(TypedDict):
    score: int
    board: list[list[int]]
    moves: int


class TypingTestMetadata(TypedDict):
    wpm: float
    accuracy: float
    time_taken: float
    text: str
    user_input: str


class TicTacToeMetadata(TypedDict):
    board: list[list[str]]
    symbol: Literal["X", "O"]
    winner: Literal["X", "O", "DRAW", None]


class HangmanMetadata(TypedDict):
    word: str
    guessed_letters: list[str]
    incorrect_guesses: int
    max_incorrect_guesses: int


class Connect4Metadata(TypedDict):
    board: list[list[str]]
    symbol: Literal["R", "Y"]
    winner: Literal["R", "Y", "DRAW", None]


class ReactionTestMetadata(TypedDict):
    reaction_time: float
    emoji: str


class BlackjackMetadata(TypedDict):
    player_hand: list[str]
    dealer_hand: list[str]
    player_score: int
    dealer_score: int
    result: Literal["WIN", "LOSE", "DRAW"]


class Game[
    T: WordleMetadata
    | Twenty48Metadata
    | TypingTestMetadata
    | TicTacToeMetadata
    | HangmanMetadata
    | Connect4Metadata
    | ReactionTestMetadata
    | BlackjackMetadata
](TypedDict):
    _id: ObjectId
    game: VALID_GAMES
    user_id: int
    metadata: T


class WordleGame(Game[WordleMetadata]):
    game: Literal["WORDLE"]


class Twenty48Game(Game[Twenty48Metadata]):
    game: Literal["2048"]


class TypingTestGame(Game[TypingTestMetadata]):
    game: Literal["TYPING_TEST"]


class TicTacToeGame(Game[TicTacToeMetadata]):
    game: Literal["TIC_TAC_TOE"]


class HangmanGame(Game[HangmanMetadata]):
    game: Literal["HANGMAN"]


class Connect4Game(Game[Connect4Metadata]):
    game: Literal["CONNECT4"]


class ReactionTestGame(Game[ReactionTestMetadata]):
    game: Literal["REACTION_TEST"]


class BlackjackGame(Game[BlackjackMetadata]):
    game: Literal["BLACKJACK"]
