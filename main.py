# main.py

from __future__ import annotations

import asyncio
import os

from core import Bot
from core.logging_config import logger, setup_logging


async def runner() -> None:
    logger.info("Starting bot runner...")
    async with Bot() as bot:
        await bot.start()


def main() -> None:
    with setup_logging():
        if os.name == "nt":
            # *kiss kiss* to Windows
            asyncio.run(runner())
        else:
            try:
                import uvloop  # noqa: PLC0415

                uvloop.run(runner())
            except ImportError:
                asyncio.run(runner())


if __name__ == "__main__":
    main()
