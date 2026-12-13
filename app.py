"""Punto de entrada alternativo para hostings que ejecuten `python app.py`.

En Pella configura `bot.py` como archivo de inicio, porque bot.py ya contiene
el bloque de ejecución directa.
"""

import discord

from bot import TOKEN, bot


def main() -> None:
    try:
        bot.run(TOKEN, log_handler=None)
    except discord.LoginFailure:
        raise SystemExit(
            "Token incorrecto. Corrige DISCORD_TOKEN en las variables de entorno o en .env."
        ) from None


if __name__ == "__main__":
    main()
