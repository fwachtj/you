"""Punto de entrada principal para Railway."""

import discord

from bot import TOKEN, bot


def main() -> None:
    try:
        bot.run(TOKEN, log_handler=None)
    except discord.LoginFailure:
        raise SystemExit(
            "Token incorrecto. Corrige DISCORD_TOKEN en Railway > Variables."
        ) from None


if __name__ == "__main__":
    main()
