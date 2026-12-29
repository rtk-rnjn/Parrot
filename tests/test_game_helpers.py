import asyncio
import unittest
from unittest.mock import AsyncMock

from extensions.games.games.utils import end_guess_game, watch_idle


class GameHelpersTests(unittest.IsolatedAsyncioTestCase):
    async def test_end_guess_game_sets_outcome_and_pushes_once(self) -> None:
        game = type("Game", (), {})()
        game._lock = asyncio.Lock()
        game.outcome = None
        game._push = AsyncMock()

        await end_guess_game(game, "timeout", rerender=True)
        await end_guess_game(game, "lost", rerender=False)

        self.assertEqual(game.outcome, "timeout")
        game._push.assert_awaited_once_with(None, rerender=True)

    async def test_watch_idle_ends_with_timeout_outcome(self) -> None:
        game = type("Game", (), {})()
        game._last_active = asyncio.get_running_loop().time()
        game._idle_timeout = 0
        game.end = AsyncMock()

        await watch_idle(game, "timeout")

        game.end.assert_awaited_once_with("timeout")
