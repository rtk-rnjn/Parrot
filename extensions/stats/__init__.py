# extensions/stats/__init__.py

from __future__ import annotations

from typing import TYPE_CHECKING

from .cog import Statistics

if TYPE_CHECKING:
    from core import Bot


async def setup(bot: Bot) -> None:
    await bot.add_cog(Statistics(bot))
