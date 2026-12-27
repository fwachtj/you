from __future__ import annotations

import asyncio
import os
import random
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, time as datetime_time, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import aiohttp
import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
PHOTOS_DIR = BASE_DIR / "fotos"
MEDIA_DIR = BASE_DIR / "multimedia"
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".m4v"}
TEXT_EXTENSIONS = {".txt"}
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS
# Formatos que acepta /enviar_multimedia al subir archivos. Se mantiene aparte de
# MEDIA_EXTENSIONS a propósito: /multimedia elige un archivo al azar de la carpeta
# multimedia/, y si MEDIA_EXTENSIONS incluyera .txt podría publicar por error el
# LEEME.txt que hay en esa carpeta.
UPLOAD_MEDIA_EXTENSIONS = MEDIA_EXTENSIONS | TEXT_EXTENSIONS
MAX_ATTACHMENTS = 10
# El bot acepta archivos de hasta 250 MiB, sujeto siempre al límite real de Discord.
# Para evitar peticiones enormes y consumo excesivo de disco, la suma por comando
# también queda limitada a 250 MiB.
MAX_FILE_BYTES = 250 * 1024 * 1024
MAX_TOTAL_BYTES = 250 * 1024 * 1024

load_dotenv(BASE_DIR / ".env")
TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
GUILD_ID_RAW = os.getenv("GUILD_ID", "").strip()
CHANNEL_ID_RAW = os.getenv("CHANNEL_ID", "").strip()
INVITES_CHANNEL_ID_RAW = os.getenv("INVITES_CHANNEL_ID", "").strip()

if not TOKEN:
    raise SystemExit("Falta DISCORD_TOKEN. Configúralo en las variables de entorno del hosting o en el archivo .env.")
if not GUILD_ID_RAW.isdigit():
    raise SystemExit("GUILD_ID no es válido. Configura el ID de tu servidor de Discord (17 a 20 dígitos) en las variables de entorno del hosting o en .env.")

GUILD_ID = int(GUILD_ID_RAW)
intents = discord.Intents.default()
# Saber quién entra requiere el intent privilegiado "Server Members".
intents.members = True


class PhotoBot(discord.Client):
    def __init__(self) -> None:
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def connect(self, *, reconnect: bool = True) -> None:
        try:
            await super().connect(reconnect=reconnect)
        except discord.PrivilegedIntentsRequired:
            print(
                "❌ Activa 'Server Members Intent' en el Developer Portal de Discord "
                "(tu app > Bot > Privileged Gateway Intents).",
                flush=True,
            )
            raise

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
    photo_path = random.choice(photos)
    ensure_local_file_size(photo_path)
    await channel.send(file=discord.File(photo_path))
    return getattr(channel, "mention", f"canal {channel_id}")


async def send_random_media(channel_id_text: str) -> str:
    channel_id = parse_channel_id(channel_id_text)
    if channel_id is None:
        raise ValueError("El ID del canal no es válido. Pega el ID de 17 a 20 dígitos.")
    media = media_paths()
    if not media:
        raise ValueError("No hay imágenes ni videos compatibles en la carpeta multimedia/.")
    channel = await get_text_channel(channel_id)
    media_path = random.choice(media)
    ensure_local_file_size(media_path)
    await channel.send(file=discord.File(media_path))
    return getattr(channel, "mention", f"canal {channel_id}")


def format_mib(size_bytes: int) -> str:
    return f"{size_bytes / (1024 * 1024):.1f} MiB"


def ensure_local_file_size(path: Path) -> None:
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ValueError(
            f"El archivo {path.name} pesa {format_mib(size)}. "
            f"El máximo configurado por el bot es {format_mib(MAX_FILE_BYTES)}."
        )


def discord_upload_limit_error(exc: discord.HTTPException) -> bool:
    return getattr(exc, "status", None) == 413 or getattr(exc, "code", None) == 40005


def discord_upload_limit_message() -> str:
    return (
        "Discord rechazó el archivo por superar el límite real del canal de destino. "
        "Aunque el bot permite hasta 250 MiB, el servidor debe tener habilitado "
        "ese tamaño de subida. Revisa sus ventajas de archivos y vuelve a intentarlo."
    )


async def download_attachment_to_path(
    session: aiohttp.ClientSession,
    attachment: discord.Attachment,
    destination: Path,
) -> None:
    """Descarga un adjunto por bloques para no cargarlo entero en memoria."""
    downloaded = 0
    async with session.get(attachment.url) as response:
        response.raise_for_status()
        with destination.open("wb") as output:
            async for chunk in response.content.iter_chunked(1024 * 1024):
                downloaded += len(chunk)
                if downloaded > MAX_FILE_BYTES:
                    raise OSError(
                        f"La descarga de {attachment.filename} superó el máximo de "
                        f"{format_mib(MAX_FILE_BYTES)}."
                    )
                output.write(chunk)

    if downloaded != attachment.size:
        raise OSError(
            f"La descarga de {attachment.filename} quedó incompleta "
            f"({format_mib(downloaded)} de {format_mib(attachment.size)})."
        )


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
    oversized = [item for item in attachments if item.size > MAX_FILE_BYTES]
    if oversized:
        details = ", ".join(
            f"{item.filename} ({format_mib(item.size)})" for item in oversized
        )
        await interaction.response.send_message(
            f"❌ El bot admite como máximo {format_mib(MAX_FILE_BYTES)} por archivo. "
            f"Superan ese tamaño: {details}.",
            ephemeral=True,
        )
        return

    total_size = sum(item.size for item in attachments)
    if total_size > MAX_TOTAL_BYTES:
        await interaction.response.send_message(
            "❌ La suma de los archivos de un mismo comando no puede superar "
            f"{format_mib(MAX_TOTAL_BYTES)}.",
            ephemeral=True,
        )
        return

    # Discord informa el máximo de subida disponible en el contexto donde se
    # ejecutó el comando. Si es menor que el archivo, no se puede recibir aquí.
    source_limit = getattr(interaction, "filesize_limit", 0) or 0
    if source_limit > 0:
        too_large_for_source = [item for item in attachments if item.size > source_limit]
        if too_large_for_source:
            await interaction.response.send_message(
                "❌ Discord solo permite subir hasta "
                f"{format_mib(source_limit)} por archivo en este contexto. "
                "Ejecuta el comando en un servidor/canal donde tu cuenta tenga un "
                "límite de subida suficiente. El bot no puede saltarse ese límite.",
                ephemeral=True,
            )
            return

    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        channel = await get_text_channel(channel_id)
        # Se descarga por bloques a disco temporal: así no se carga un video
        # de 250 MiB completo en la memoria RAM del proceso.
        with tempfile.TemporaryDirectory(prefix="discord-media-") as temp_dir:
            files: list[discord.File] = []
            try:
                timeout = aiohttp.ClientTimeout(
                    total=None,
                    sock_connect=30,
                    sock_read=300,
                )
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    for index, attachment in enumerate(attachments, start=1):
                        safe_name = Path(attachment.filename).name or f"archivo_{index}"
                        local_path = Path(temp_dir) / f"{index}_{safe_name}"
                        await download_attachment_to_path(session, attachment, local_path)
                        files.append(discord.File(str(local_path), filename=safe_name))

                await channel.send(
                    content=message or None,
                    files=files,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            finally:
                # Cerrar antes de salir de TemporaryDirectory también permite
                # que el ZIP funcione en Windows, además de Railway/Linux.
                for file in files:
                    file.close()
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
    except (discord.HTTPException, aiohttp.ClientError, OSError) as exc:
        if isinstance(exc, discord.HTTPException) and discord_upload_limit_error(exc):
            await send_error(interaction, discord_upload_limit_message())
        else:
            await send_error(interaction, f"No se pudieron publicar los {media_label}: {exc}")
    else:
        await interaction.followup.send(
            f"✅ Se publicaron {len(attachments)} archivo(s) ({media_label}) en <#{channel_id}>.",
            ephemeral=True,
        )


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
        if isinstance(exc, discord.HTTPException) and discord_upload_limit_error(exc):
            await send_error(interaction, discord_upload_limit_message())
        else:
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
        if isinstance(exc, discord.HTTPException) and discord_upload_limit_error(exc):
            await send_error(interaction, discord_upload_limit_message())
        else:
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


@bot.tree.command(name="enviar_mensaje", description="Envía un mensaje de texto al canal indicado")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.describe(
    canal_id="ID del canal donde se publicará el mensaje",
    mensaje="Texto que enviará el bot (máximo 2000 caracteres)",
)
async def enviar_mensaje(
    interaction: discord.Interaction,
    canal_id: str,
    mensaje: str,
) -> None:
    channel_id = parse_channel_id(canal_id)
    if channel_id is None:
        await interaction.response.send_message(
            "❌ El ID del canal no es válido. Pega el ID de 17 a 20 dígitos.",
            ephemeral=True,
        )
        return

    if not mensaje.strip():
        await interaction.response.send_message(
            "❌ El mensaje no puede estar vacío.",
            ephemeral=True,
        )
        return

    if len(mensaje) > 2000:
        await interaction.response.send_message(
            "❌ El mensaje supera el límite de Discord de 2000 caracteres.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        channel = await get_text_channel(channel_id)
        # Evita que @everyone, @here o menciones pegadas accidentalmente
        # generen notificaciones a otros usuarios.
        await channel.send(
            content=mensaje,
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.Forbidden:
        await send_error(
            interaction,
            "No tengo permiso para ver el canal o enviar mensajes allí.",
        )
    except discord.NotFound:
        await send_error(
            interaction,
            "No encuentro ese canal. Revisa el ID y que el bot esté en el servidor.",
        )
    except discord.HTTPException as exc:
        await send_error(interaction, f"Discord no pudo publicar el mensaje: {exc}")
    except ValueError as exc:
        await send_error(interaction, str(exc))
    else:
        await interaction.followup.send(
            f"✅ Mensaje enviado a <#{channel_id}>.",
            ephemeral=True,
        )


@bot.tree.command(name="enviar_foto", description="Envía de 1 a 10 imágenes (hasta 250 MiB por archivo) al canal indicado")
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



@bot.tree.command(name="enviar_multimedia", description="Envía hasta 10 imágenes, videos o archivos .txt (máx. 250 MiB por archivo)")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
@app_commands.describe(
    canal_id="ID del canal donde se publicarán los archivos",
    archivo_1="Primer archivo: imagen, video o .txt (obligatorio)",
    archivo_2="Imagen, video o .txt opcional",
    archivo_3="Imagen, video o .txt opcional",
    archivo_4="Imagen, video o .txt opcional",
    archivo_5="Imagen, video o .txt opcional",
    archivo_6="Imagen, video o .txt opcional",
    archivo_7="Imagen, video o .txt opcional",
    archivo_8="Imagen, video o .txt opcional",
    archivo_9="Imagen, video o .txt opcional",
    archivo_10="Imagen, video o .txt opcional",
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
        interaction, canal_id, attachments, UPLOAD_MEDIA_EXTENSIONS, "imágenes/videos/.txt", mensaje
    )


@bot.tree.command(name="enviar_video", description="Envía de 1 a 10 videos (hasta 250 MiB por archivo) al canal indicado")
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


# ---------------------------------------------------------------------------
# Aviso de invitaciones: primero quién creó la invitación y después quién entró.
# Discord no dice qué invitación usó cada persona, así que se deduce guardando
# los usos de cada una y viendo cuál subió cuando alguien entra.
# ---------------------------------------------------------------------------
@dataclass
class InviteInfo:
    uses: int
    max_uses: int
    inviter: discord.User | None
    expires_at: datetime | None
    deleted_at: datetime | None = None


# {código: InviteInfo}. Es None mientras no se hayan podido leer.
invite_cache: dict[str, InviteInfo] | None = None
invite_lock = asyncio.Lock()


def invite_info(invite: discord.Invite) -> InviteInfo:
    expires_at = invite.expires_at
    if expires_at is None and invite.max_age and invite.created_at:
        expires_at = invite.created_at + timedelta(seconds=invite.max_age)
    return InviteInfo(invite.uses or 0, invite.max_uses or 0, invite.inviter, expires_at)


async def fetch_invites(guild: discord.Guild) -> dict[str, InviteInfo] | None:
    try:
        return {invite.code: invite_info(invite) for invite in await guild.invites()}
    except discord.HTTPException as exc:
        print(f"[invitaciones] no pude leerlas (¿tengo 'Gestionar servidor'?): {exc}", flush=True)
        return None


async def load_invites() -> None:
    global invite_cache
    guild = bot.get_guild(GUILD_ID)
    if guild is None:
        print("[invitaciones] el bot no está en el servidor de GUILD_ID.", flush=True)
        return
    async with invite_lock:
        invite_cache = await fetch_invites(guild)
    if invite_cache is not None:
        print(f"[invitaciones] activadas ({len(invite_cache)} leídas).", flush=True)


def find_used_invites(
    old: dict[str, InviteInfo], new: dict[str, InviteInfo], now: datetime
) -> list[str]:
    """Códigos que pudo haber usado la persona que acaba de entrar."""
    used = [
        code for code, info in new.items()
        if info.uses > (old[code].uses if code in old else 0)
    ]
    # Una invitación con límite de usos desaparece al gastar el último.
    used += [
        code for code, info in old.items()
        if code not in new
        and info.max_uses and info.uses == info.max_uses - 1
        and (info.expires_at is None or info.expires_at > now)
        and (info.deleted_at is None or now - info.deleted_at < timedelta(seconds=30))
    ]
    return used


async def consume_invite(guild: discord.Guild) -> tuple[str, InviteInfo] | None:
    """Devuelve la invitación usada en esta entrada, o None si no se puede saber."""
    global invite_cache
    async with invite_lock:  # Las entradas se revisan de a una.
        new = await fetch_invites(guild)
        if new is None:
            return None
        old, invite_cache = invite_cache, new
        if old is None:
            return None
        candidates = find_used_invites(old, new, discord.utils.utcnow())
        if len(candidates) != 1:
            return None
        code = candidates[0]
        info = new.get(code) or old[code]
        # Se cuenta un solo uso: si otra persona entró al mismo tiempo con el
        # mismo enlace, su aviso todavía podrá encontrarlo.
        info.uses = (old[code].uses if code in old else 0) + 1
        return code, info


@bot.event
async def on_invite_create(invite: discord.Invite) -> None:
    if not invite.guild or invite.guild.id != GUILD_ID:
        return
    if invite_cache is not None:
        invite_cache[invite.code] = invite_info(invite)
    await refresh_panel()


@bot.event
async def on_invite_delete(invite: discord.Invite) -> None:
    if invite_cache and invite.code in invite_cache:
        # No se borra todavía: puede ser una de un solo uso recién gastada.
        invite_cache[invite.code].deleted_at = discord.utils.utcnow()
    await refresh_panel()


@bot.event
async def on_member_join(member: discord.Member) -> None:
    if member.guild.id != GUILD_ID:
        return

    footer = ""
    if member.bot:
        creator = "📨 **Invitación creada por:** ninguna (es un bot)"
    else:
        used = await consume_invite(member.guild)
        if used and used[1].inviter:
            _, info = used
            creator = f"📨 **Invitación creada por:** {info.inviter.mention} (`{info.inviter.name}`)"
            footer = f"\n-# Invitados con esta invitación: {info.uses}"
        else:
            creator = "📨 **Invitación creada por:** no pude saberlo"

    channel_id = invites_channel_id()
    if channel_id is not None:
        try:
            channel = await get_text_channel(channel_id)
            await channel.send(
                f"{creator}\n👋 **Entró:** {member.mention} (`{member.name}`){footer}",
                # Muestra los nombres sin notificar a nadie.
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except (discord.HTTPException, ValueError) as exc:
            print(f"[invitaciones] no pude enviar el aviso: {exc}", flush=True)
    await refresh_panel()


# ---------------------------------------------------------------------------
# Panel público de invitaciones: un embed que el bot edita solo.
# ---------------------------------------------------------------------------
PANEL_TITLE = "Invitaciones del servidor"
panel_message: discord.Message | None = None
panel_lock = asyncio.Lock()
panel_pending = False
panel_channel_id: int | None = None  # Donde se usó /invitaciones.
CHANNEL_WORDS = ("invitacion", "invitación", "invites", "invitations")


def invites_channel_id() -> int | None:
    """INVITES_CHANNEL_ID; si no, un canal de invitaciones; si no, el del panel."""
    if INVITES_CHANNEL_ID_RAW.isdigit():
        return int(INVITES_CHANNEL_ID_RAW)
    guild = bot.get_guild(GUILD_ID)
    for channel in guild.text_channels if guild else []:
        permissions = channel.permissions_for(guild.me)
        if (any(word in channel.name.lower() for word in CHANNEL_WORDS)
                and permissions.view_channel and permissions.send_messages):
            return channel.id
    return panel_channel_id

# Formato de los avisos, para volver a leerlos: creador, su id y quién entró.
JOIN_MESSAGE = re.compile(
    r"creada por:\*\* (<@!?(\d+)> \(`[^`]+`\))\n👋 \*\*Entró:\*\* (<@!?\d+> \(`[^`]+`\))"
)


async def join_history() -> dict[int, tuple[str, list[str]]]:
    """Lee los avisos publicados: {id del creador: (creador, [quiénes entraron])}."""
    history: dict[int, tuple[str, list[str]]] = {}
    channel_id = invites_channel_id()
    if channel_id is None:
        return history
    channel = await get_text_channel(channel_id)
    async for message in channel.history(limit=500):
        match = JOIN_MESSAGE.search(message.content)
        if match and message.author.id == bot.user.id:
            creator, creator_id, member = match.groups()
            members = history.setdefault(int(creator_id), (creator, []))[1]
            if member not in members:
                members.append(member)
    return history


def join_names(members: list[str], total: int) -> str:
    if not members:
        return "sin nombres registrados" if total else "nadie todavía"
    shown = members[:10]
    extra = f" y {total - len(shown)} más" if total > len(shown) else ""
    return ", ".join(shown) + extra


async def build_panel(guild: discord.Guild) -> discord.Embed:
    creators: dict[int, str] = {}
    uses: dict[int, int] = {}
    for invite in await guild.invites():
        inviter = invite.inviter
        key = inviter.id if inviter else 0
        creators[key] = f"{inviter.mention} (`{inviter.name}`)" if inviter else "desconocido"
        uses[key] = uses.get(key, 0) + (invite.uses or 0)

    history: dict[int, tuple[str, list[str]]] = {}
    text = ""
    try:
        history = await join_history()
    except (discord.HTTPException, ValueError):
        text = "⚠️ No pude leer el canal de avisos (revisa 'Leer el historial de mensajes').\n\n"
    for key, (creator, _) in history.items():
        creators.setdefault(key, creator)

    # Usos según Discord, o nombres registrados si la invitación ya no existe.
    names = {key: history[key][1] if key in history else [] for key in creators}
    totals = {key: max(uses.get(key, 0), len(names[key])) for key in creators}
    text += f"**Total de invitados: {sum(totals.values())}**\n\n"
    order = sorted(creators, key=totals.get, reverse=True)
    for index, key in enumerate(order):
        word = "invitado" if totals[key] == 1 else "invitados"
        block = (
            f"📨 **Creada por:** {creators[key]} — **{totals[key]} {word}**\n"
            f"👋 **Entraron:** {join_names(names[key], totals[key])}"
        )
        # Discord limita el texto de un embed a 4096 caracteres.
        if len(text) + len(block) > 4000:
            text += f"… y {len(order) - index} más."
            break
        text += block + "\n\n"

    embed = discord.Embed(
        title=PANEL_TITLE,
        description=text.strip(),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_footer(text="Se actualiza solo")
    return embed


async def refresh_panel() -> None:
    """Edita el panel publicado, si hay uno."""
    global panel_message, panel_pending
    if panel_message is None or panel_pending:
        return
    panel_pending = True
    await asyncio.sleep(3)  # Junta cambios seguidos en una sola edición.
    panel_pending = False
    async with panel_lock:
        if panel_message is None:
            return
        try:
            await panel_message.edit(embed=await build_panel(panel_message.guild))
        except discord.NotFound:
            panel_message = None  # Alguien borró el panel.
        except discord.HTTPException as exc:
            print(f"[invitaciones] no pude actualizar el panel: {exc}", flush=True)


async def restore_panel() -> None:
    """Tras un reinicio, busca el panel que ya estaba publicado y lo actualiza."""
    global panel_message, panel_channel_id
    guild = bot.get_guild(GUILD_ID)
    if guild is None:
        return
    for channel in guild.text_channels:
        if panel_message is not None:
            break
        permissions = channel.permissions_for(guild.me)
        if not (permissions.view_channel and permissions.read_message_history):
            continue
        try:
            async for message in channel.history(limit=100):
                if (message.author.id == bot.user.id and message.embeds
                        and message.embeds[0].title == PANEL_TITLE):
                    panel_message, panel_channel_id = message, channel.id
                    break
        except discord.HTTPException:
            continue
    print(f"[invitaciones] canal de avisos (ID): {invites_channel_id() or 'ninguno'}", flush=True)
    await refresh_panel()


@bot.tree.command(name="invitaciones", description="Publica aquí el panel de invitaciones, que se actualiza solo")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
async def invitaciones(interaction: discord.Interaction) -> None:
    global panel_message, panel_channel_id
    await interaction.response.defer(ephemeral=True, thinking=True)
    panel_channel_id = interaction.channel.id
    try:
        async with panel_lock:
            old = panel_message
            panel_message = await interaction.channel.send(embed=await build_panel(interaction.guild))
    except discord.Forbidden:
        await send_error(
            interaction,
            "Me falta 'Gestionar servidor', o permiso para enviar mensajes e insertar enlaces aquí.",
        )
        return
    except discord.HTTPException as exc:
        await send_error(interaction, f"No pude publicar el panel: {exc}")
        return
    if old is not None:  # Solo queda un panel: el nuevo.
        try:
            await old.delete()
        except discord.HTTPException:
            pass
    await interaction.followup.send(
        f"✅ Panel publicado. Los avisos de entradas van a <#{invites_channel_id()}>.",
        ephemeral=True,
    )


@bot.event
async def on_ready() -> None:
    print("=" * 54)
    print(f"Bot encendido como: {bot.user}", flush=True)
    print("Listo. Déjalo abierto para que los comandos funcionen.", flush=True)
    print("Para apagarlo, detén el proceso desde el panel de tu hosting.", flush=True)
    print("=" * 54)
    await load_invites()
    await restore_panel()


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
