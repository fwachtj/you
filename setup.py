from getpass import getpass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"


def ask_id(prompt: str, required: bool = True) -> str:
    while True:
        value = input(prompt).strip()
        if not value and not required:
            return ""
        if value.isdigit() and 17 <= len(value) <= 20:
            return value
        print("Escribe un ID válido de Discord (17 a 20 dígitos).")


def main() -> None:
    print("\nCONFIGURACIÓN DEL BOT DE FOTOS\n")
    print("El token se escribe oculto y se guarda solo en este PC, dentro de .env.\n")
    token = getpass("Token del bot: ").strip()
    while not token:
        print("El token no puede quedar vacío.")
        token = getpass("Token del bot: ").strip()

    guild_id = ask_id("ID del servidor de Discord: ")
    channel_id = ask_id("ID del canal para la foto diaria (Enter para desactivar): ", required=False)
    invites_channel_id = ask_id("ID del canal para avisos de invitaciones (Enter para desactivar): ", required=False)

    contents = (
        f'DISCORD_TOKEN="{token.replace(chr(34), chr(92) + chr(34))}"\n'
        f"GUILD_ID={guild_id}\n"
        f"CHANNEL_ID={channel_id}\n"
        f"INVITES_CHANNEL_ID={invites_channel_id}\n"
    )
    ENV_FILE.write_text(contents, encoding="utf-8")
    print("\n✅ Configuración guardada en .env")
    print("Ahora inicia el bot con INICIAR.bat.\n")


if __name__ == "__main__":
    main()
