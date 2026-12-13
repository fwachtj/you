from __future__ import annotations

import os
import random
from datetime import time as datetime_time, timezone
from pathlib import Path
from urllib.parse import urlparse

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
PHOTOS_DIR = BASE_DIR / "fotos"
MEDIA_DIR = BASE_DIR / "multimedia"
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".m4v"}
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS
MAX_ATTACHMENTS = 10
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 23 * 1024 * 1024

load_dotenv(BASE_DIR / ".env")
TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
GUILD_ID_RAW = os.getenv("GUILD_ID", "").strip()
CHANNEL_ID_RAW = os.getenv("CHANNEL_ID", "").strip()

if not TOKEN:
    raise SystemExit("Falta DISCORD_TOKEN. Configúralo en las variables de entorno del hosting o en el archivo .env.")
if not GUILD_ID_RAW.isdigit():
    raise SystemExit("GUILD_ID no es válido. Configura el ID de tu servidor de Discord (17 a 20 dígitos) en las variables de entorno del hosting o en .env.")

GUILD_ID = int(GUILD_ID_RAW)
intents = discord.Intents.default()


class PhotoBot(discord.Client):
    def __init__(self) -> None:
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self) -> None:
        guild = discord.Object(id=GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        synced = await self.tree.sync(guild=guild)
        print(f"Comandos sincronizados en el servidor: {len(synced)}", flush=True)
        if CHANNEL_ID_RAW.isdigit():
            daily_photo.start()
        else:
            print("Foto diaria desactivada (no configuraste CHANNEL_ID).", flush=True)


bot = PhotoBot()


def photo_paths() -> list[Path]:
    if not PHOTOS_DIR.exists():
        return []
    return [
        path for path in PHOTOS_DIR.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    ]


def media_paths() -> list[Path]:
    if not MEDIA_DIR.exists():
        return []
    return [
        path for path in MEDIA_DIR.iterdir()
        if path.is_file() and path.suffix.lower() in MEDIA_EXTENSIONS
    ]


def parse_channel_id(value: str) -> int | None:
    cleaned = value.strip()
    if cleaned.startswith("<#") and cleaned.endswith(">"):
        cleaned = cleaned[2:-1]
    return int(cleaned) if cleaned.isdigit() and 17 <= len(cleaned) <= 20 else None


async def get_text_channel(channel_id: int):
    channel = bot.get_channel(channel_id)
    if channel is None:
        channel = await bot.fetch_channel(channel_id)
    if not hasattr(channel, "send"):
        raise ValueError("El ID corresponde a un lugar donde no se pueden enviar mensajes.")
    return channel


async def send_error(interaction: discord.Interaction, message: str) -> None:
    if interaction.response.is_done():
        await interaction.followup.send(f"❌ {message}", ephemeral=True)
    else:
        await interaction.response.send_message(f"❌ {message}", ephemeral=True)


async def send_random_photo(channel_id_text: str) -> str:
    channel_id = parse_channel_id(channel_id_text)
    if channel_id is None:
        raise ValueError("El ID del canal no es válido. Pega el ID de 17 a 20 dígitos.")
    photos = photo_paths()
    if not photos:
        raise ValueError("No hay imágenes en la carpeta fotos/.")
    channel = await get_text_channel(channel_id)
    await channel.send(file=discord.File(random.choice(photos)))
    return getattr(channel, "mention", f"canal {channel_id}")


async def send_random_media(channel_id_text: str) -> str:
    channel_id = parse_channel_id(channel_id_text)
    if channel_id is None:
        raise ValueError("El ID del canal no es válido. Pega el ID de 17 a 20 dígitos.")
    media = media_paths()
    if not media:
        raise ValueError("No hay imágenes ni videos compatibles en la carpeta multimedia/.")
    channel = await get_text_channel(channel_id)
    await channel.send(file=discord.File(random.choice(media)))
    return getattr(channel, "mention", f"canal {channel_id}")


async def send_uploaded_attachments(
    interaction: discord.Interaction,
    channel_text: str,
    attachments: list[discord.Attachment],
    allowed_extensions: set[str],
    media_label: str,
    message: str | None,
) -> None:
    channel_id = parse_channel_id(channel_text)
    if channel_id is None:
        await interaction.response.send_message("❌ El ID del canal no es válido.", ephemeral=True)
        return
    if not attachments:
        await interaction.response.send_message("❌ Adjunta al menos un archivo.", ephemeral=True)
        return
    if len(attachments) > MAX_ATTACHMENTS:
        await interaction.response.send_message(
            f"❌ Puedes adjuntar hasta {MAX_ATTACHMENTS} archivos por comando.",
            ephemeral=True,
        )
        return

    unsupported = [
        item.filename for item in attachments
        if Path(item.filename).suffix.lower() not in allowed_extensions
    ]
    if unsupported:
        extensions = ", ".join(sorted(allowed_extensions))
        await interaction.response.send_message(
            f"❌ Formato no compatible: {', '.join(unsupported)}. Formatos aceptados: {extensions}.",
            ephemeral=True,
        )
        return
    if any(item.size > MAX_FILE_BYTES for item in attachments):
        await interaction.response.send_message(
            "❌ Cada archivo debe pesar como máximo 20 MiB.", ephemeral=True
        )
        return
    if sum(item.size for item in attachments) > MAX_TOTAL_BYTES:
        await interaction.response.send_message(
            "❌ El total de los archivos no puede superar 23 MiB.", ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    files: list[discord.File] = []
    try:
        channel = await get_text_channel(channel_id)
        for attachment in attachments:
            files.append(await attachment.to_file(use_cached=True))
        await channel.send(
            content=message or None,
            files=files,
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.Forbidden:
        await send_error(
            interaction,
            "No tengo permiso para ver el canal, enviar mensajes o adjuntar archivos allí.",
        )
    except discord.NotFound:
        await send_error(
            interaction,
            "No encuentro ese canal. Revisa el ID y que el bot esté en el servidor.",
        )
    except (discord.HTTPException, OSError) as exc:
        await send_error(interaction, f"No se pudieron publicar los {media_label}: {exc}")
    else:
        await interaction.followup.send(
            f"✅ Se publicaron {len(attachments)} archivo(s) ({media_label}) en <#{channel_id}>.",
            ephemeral=True,
        )
    finally:
        for file in files:
            file.close()


@bot.tree.command(name="foto", description="Publica una foto aleatoria de la carpeta fotos")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.describe(canal_id="ID del canal donde se publicará la foto")
async def foto(interaction: discord.Interaction, canal_id: str) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        destination = await send_random_photo(canal_id)
    except discord.Forbidden:
        await send_error(interaction, "No tengo permiso para ver el canal o enviar archivos allí.")
    except discord.NotFound:
        await send_error(interaction, "No encuentro ese canal. Revisa el ID y que el bot esté en el servidor.")
    except (ValueError, discord.HTTPException) as exc:
        await send_error(interaction, str(exc) or "No se pudo publicar la foto.")
    else:
        await interaction.followup.send(f"✅ Foto enviada a {destination}.", ephemeral=True)


@bot.tree.command(name="multimedia", description="Publica una imagen o video aleatorio de multimedia/")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.describe(canal_id="ID del canal donde se publicará el archivo")
async def multimedia(interaction: discord.Interaction, canal_id: str) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        destination = await send_random_media(canal_id)
    except discord.Forbidden:
        await send_error(interaction, "No tengo permiso para ver el canal o enviar archivos allí.")
    except discord.NotFound:
        await send_error(interaction, "No encuentro ese canal. Revisa el ID y que el bot esté en el servidor.")
    except (ValueError, discord.HTTPException) as exc:
        await send_error(interaction, str(exc) or "No se pudo publicar el archivo.")
    else:
        await interaction.followup.send(f"✅ Archivo multimedia enviado a {destination}.", ephemeral=True)


@bot.tree.command(name="foto_url", description="Publica una imagen desde un enlace")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.describe(
    canal_id="ID del canal donde se publicará la imagen",
    url="Enlace http(s) de la imagen",
    mensaje="Texto opcional para acompañar la imagen",
)
async def foto_url(
    interaction: discord.Interaction,
    canal_id: str,
    url: str,
    mensaje: str | None = None,
) -> None:
    channel_id = parse_channel_id(canal_id)
    parsed_url = urlparse(url.strip())
    if channel_id is None:
        await interaction.response.send_message("❌ El ID del canal no es válido.", ephemeral=True)
        return
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
        await interaction.response.send_message("❌ El enlace debe comenzar con http:// o https://.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        channel = await get_text_channel(channel_id)
        embed = discord.Embed()
        embed.set_image(url=url.strip())
        await channel.send(
            content=mensaje or None,
            embed=embed,
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.Forbidden:
        await send_error(interaction, "No tengo permiso para ver el canal o enviar mensajes allí.")
    except discord.NotFound:
        await send_error(interaction, "No encuentro ese canal. Revisa el ID.")
    except discord.HTTPException as exc:
        await send_error(interaction, f"Discord no pudo publicar la imagen: {exc}")
    else:
        await interaction.followup.send(f"✅ Imagen enviada a <#{channel_id}>.", ephemeral=True)


@bot.tree.command(name="enviar_foto", description="Envía de 1 a 10 imágenes adjuntas al canal indicado")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.describe(
    canal_id="ID del canal donde se publicarán las imágenes",
    foto_1="Primera imagen (obligatoria)",
    foto_2="Segunda imagen (opcional)",
    foto_3="Tercera imagen (opcional)",
    foto_4="Cuarta imagen (opcional)",
    foto_5="Quinta imagen (opcional)",
    foto_6="Sexta imagen (opcional)",
    foto_7="Séptima imagen (opcional)",
    foto_8="Octava imagen (opcional)",
    foto_9="Novena imagen (opcional)",
    foto_10="Décima imagen (opcional)",
    mensaje="Texto opcional para acompañar las imágenes",
)
async def enviar_foto(
    interaction: discord.Interaction,
    canal_id: str,
    foto_1: discord.Attachment,
    foto_2: discord.Attachment | None = None,
    foto_3: discord.Attachment | None = None,
    foto_4: discord.Attachment | None = None,
    foto_5: discord.Attachment | None = None,
    foto_6: discord.Attachment | None = None,
    foto_7: discord.Attachment | None = None,
    foto_8: discord.Attachment | None = None,
    foto_9: discord.Attachment | None = None,
    foto_10: discord.Attachment | None = None,
    mensaje: str | None = None,
) -> None:
    attachments = [item for item in (
        foto_1, foto_2, foto_3, foto_4, foto_5,
        foto_6, foto_7, foto_8, foto_9, foto_10,
    ) if item is not None]
    await send_uploaded_attachments(
        interaction, canal_id, attachments, IMAGE_EXTENSIONS, "imágenes", mensaje
    )



@bot.tree.command(name="enviar_multimedia", description="Envía imágenes y videos mezclados (hasta 10 archivos)")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.describe(
    canal_id="ID del canal donde se publicarán los archivos",
    archivo_1="Primera imagen o video (obligatorio)",
    archivo_2="Imagen o video opcional",
    archivo_3="Imagen o video opcional",
    archivo_4="Imagen o video opcional",
    archivo_5="Imagen o video opcional",
    archivo_6="Imagen o video opcional",
    archivo_7="Imagen o video opcional",
    archivo_8="Imagen o video opcional",
    archivo_9="Imagen o video opcional",
    archivo_10="Imagen o video opcional",
    mensaje="Texto opcional para acompañar los archivos",
)
async def enviar_multimedia(
    interaction: discord.Interaction,
    canal_id: str,
    archivo_1: discord.Attachment,
    archivo_2: discord.Attachment | None = None,
    archivo_3: discord.Attachment | None = None,
    archivo_4: discord.Attachment | None = None,
    archivo_5: discord.Attachment | None = None,
    archivo_6: discord.Attachment | None = None,
    archivo_7: discord.Attachment | None = None,
    archivo_8: discord.Attachment | None = None,
    archivo_9: discord.Attachment | None = None,
    archivo_10: discord.Attachment | None = None,
    mensaje: str | None = None,
) -> None:
    attachments = [item for item in (
        archivo_1, archivo_2, archivo_3, archivo_4, archivo_5,
        archivo_6, archivo_7, archivo_8, archivo_9, archivo_10,
    ) if item is not None]
    await send_uploaded_attachments(
        interaction, canal_id, attachments, MEDIA_EXTENSIONS, "imágenes/videos", mensaje
    )


@bot.tree.command(name="enviar_video", description="Envía de 1 a 10 videos adjuntos al canal indicado")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.describe(
    canal_id="ID del canal donde se publicarán los videos",
    video_1="Primer video (obligatorio)",
    video_2="Video opcional",
    video_3="Video opcional",
    video_4="Video opcional",
    video_5="Video opcional",
    video_6="Video opcional",
    video_7="Video opcional",
    video_8="Video opcional",
    video_9="Video opcional",
    video_10="Video opcional",
    mensaje="Texto opcional para acompañar los videos",
)
async def enviar_video(
    interaction: discord.Interaction,
    canal_id: str,
    video_1: discord.Attachment,
    video_2: discord.Attachment | None = None,
    video_3: discord.Attachment | None = None,
    video_4: discord.Attachment | None = None,
    video_5: discord.Attachment | None = None,
    video_6: discord.Attachment | None = None,
    video_7: discord.Attachment | None = None,
    video_8: discord.Attachment | None = None,
    video_9: discord.Attachment | None = None,
    video_10: discord.Attachment | None = None,
    mensaje: str | None = None,
) -> None:
    attachments = [item for item in (
        video_1, video_2, video_3, video_4, video_5,
        video_6, video_7, video_8, video_9, video_10,
    ) if item is not None]
    await send_uploaded_attachments(
        interaction, canal_id, attachments, VIDEO_EXTENSIONS, "videos", mensaje
    )


@tasks.loop(time=datetime_time(hour=12, minute=0, tzinfo=timezone.utc))
async def daily_photo() -> None:
    if not CHANNEL_ID_RAW.isdigit():
        return
    try:
        destination = await send_random_photo(CHANNEL_ID_RAW)
        print(f"[foto diaria] enviada a {destination}", flush=True)
    except Exception as exc:
        print(f"[foto diaria] error: {exc}", flush=True)


@daily_photo.before_loop
async def before_daily_photo() -> None:
    await bot.wait_until_ready()


@bot.event
async def on_ready() -> None:
    print("=" * 54)
    print(f"Bot encendido como: {bot.user}", flush=True)
    print("Listo. Déjalo abierto para que los comandos funcionen.", flush=True)
    print("Para apagarlo, detén el proceso desde el panel de tu hosting.", flush=True)
    print("=" * 54)


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
    original = getattr(error, "original", error)
    message = f"No se pudo ejecutar el comando: {original}"
    try:
        await send_error(interaction, message)
    except discord.HTTPException:
        print(message)


if __name__ == "__main__":
    try:
        bot.run(TOKEN, log_handler=None)
    except discord.LoginFailure:
        raise SystemExit("Token incorrecto. Revisa DISCORD_TOKEN en las variables de entorno o en .env.")
