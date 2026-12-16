# Parrot

A bot for the people I like <3

## Requirements

- Python >= 3.14 (3.15 is recommended)
- A configured Discord bot application and token
- MongoDB and Redis configuration for persistence and caching
- Optional Lavalink configuration for music features

Install `uv` with the [official installer](https://astral.sh/uv/install.sh), then install the locked dependencies:

```bash
uv sync --locked --all-extras
```

Configure environment variables in `.env` as required by the bot and database modules. Do not commit secrets.

## Running locally

```bash
uv run --frozen --all-extras python main.py
```

> NOTE: MongoDB and Redis must be running locally or accessible remotely for the bot to function properly.

## License

Parrot is licensed under the [Parrot Custom No-Derivatives License (PCNDL) v1.0](LICENSE.md).

You are free to copy, use, and commercially operate the original software with appropriate attribution.

Private modifications are permitted, but distributing modified versions requires prior written permission from the copyright holder.
