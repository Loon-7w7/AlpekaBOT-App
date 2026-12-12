"""Conexión a Twitch: chat entrante por EventSub WebSocket y salida por la API Helix."""

from __future__ import annotations

import asyncio
import functools
import logging
import time
import zoneinfo
from datetime import datetime, timedelta, timezone

from twitchAPI.eventsub.websocket import EventSubWebsocket
from twitchAPI.helper import first
from twitchAPI.object.eventsub import (
    ChannelChatMessageEvent,
    ChannelCheerEvent,
    ChannelFollowEvent,
    ChannelPointsCustomRewardRedemptionAddEvent,
    ChannelRaidEvent,
    ChannelSubscribeEvent,
    ChannelSubscriptionGiftEvent,
    ChannelSubscriptionMessageEvent,
)
from twitchAPI.twitch import Twitch
from twitchAPI.type import CustomRewardRedemptionStatus, TwitchAPIException, TwitchResourceNotFound

from ...i18n import _
from ...config import TwitchConfig
from ...core.event_bus import EventBus
from ...core.models import (
    AccountInfo,
    AccountRole,
    Category,
    ChannelEvent,
    ChatMessage,
    ConnectionState,
    EventKind,
    Platform,
    Reward,
    ScheduleSegment,
    StreamInfo,
)
from ..base import PlatformClient, PlatformError
from . import auth

log = logging.getLogger(__name__)

MAX_MESSAGE_LEN = 500  # límite de Twitch por mensaje
MAX_TIMEOUT_S = 1_209_600  # 14 días, máximo de Twitch
MAX_REASON_LEN = 500
MAX_TITLE_LEN = 140  # límite de Twitch para el título del directo
CLIP_POLL_S = 1.5  # Twitch tarda unos segundos en procesar un clip nuevo
CLIP_POLL_TRIES = 8
STREAM_POLL_S = 60  # cada cuánto se consulta si el canal está en directo
SCHEDULE_MAX = 100  # streams del calendario que se leen
SCHEDULE_MIN_MINUTES = 30  # límites de Twitch para la duración de un stream
SCHEDULE_MAX_MINUTES = 1380


@functools.cache
def _local_zone() -> str:
    """Nombre IANA de la zona del PC: Twitch lo pide para que las repeticiones sigan el cambio de hora.

    shortcut: Windows no da ese nombre; se busca una zona con las mismas horas en 24 fechas (sirve igual
    aunque sea otra ciudad con las mismas reglas). Si no hay ninguna, UTC (las repeticiones no seguirían el cambio de hora)."""
    now = datetime.now(timezone.utc)
    probes = [now + timedelta(days=30 * i) for i in range(24)]
    want = [p.astimezone().utcoffset() for p in probes]
    for name in sorted(zoneinfo.available_timezones()):
        if "/" in name and not name.startswith(("Etc/", "posix/", "right/")):
            zone = zoneinfo.ZoneInfo(name)
            if [p.astimezone(zone).utcoffset() for p in probes] == want:
                return name
    return "UTC"


class TwitchClient(PlatformClient):
    platform = Platform.TWITCH

    def __init__(self, config: TwitchConfig, bus: EventBus) -> None:
        super().__init__(bus)
        self._config = config
        self._bot_api: Twitch | None = None
        self._streamer_api: Twitch | None = None
        self._eventsub: EventSubWebsocket | None = None
        self._streamer_eventsub: EventSubWebsocket | None = None  # canjes y eventos (token del streamer)
        self._qt_loop: asyncio.AbstractEventLoop | None = None
        self._monitor_task: asyncio.Task | None = None
        self.bot: AccountInfo | None = None
        self.streamer: AccountInfo | None = None

    @property
    def is_configured(self) -> bool:
        # La app de Twitch es compartida: «configurado» = hay alguna cuenta conectada
        return any(auth.load_account(role) is not None for role in AccountRole)

    @property
    def bot_user_id(self) -> str | None:
        return self.bot.user_id if self.bot else None

    @property
    def channel_name(self) -> str:
        return self.streamer.display_name if self.streamer else ""

    @property
    def channel_url(self) -> str:
        return f"https://twitch.tv/{self.streamer.login}" if self.streamer else ""

    @property
    def stream_image_url(self) -> str:
        if not (self.streamer and self.stream_info.is_live):
            return ""
        # La imagen pública del directo; el número evita que Discord enseñe una guardada de antes
        return (f"https://static-cdn.jtvnw.net/previews-ttv/live_user_{self.streamer.login.lower()}-1280x720.jpg"
                f"?t={int(time.time())}")

    # -------------------------------------------------------------- conexión
    async def connect(self) -> None:
        if self._state in (ConnectionState.CONNECTED, ConnectionState.CONNECTING):
            return
        self._set_state(ConnectionState.CONNECTING)
        try:
            self._bot_api, self.bot = await auth.open_session(AccountRole.BOT)
            self._streamer_api, self.streamer = await auth.open_session(AccountRole.STREAMER)

            # NO pasar callback_loop: twitchAPI llamaría a create_task() sobre el bucle de Qt
            # desde su propio hilo, y eso no es seguro (AssertionError en qasync, mensajes
            # perdidos). Los callbacks corren en el hilo de EventSub y _on_chat_message
            # salta al hilo de Qt con call_soon_threadsafe.
            self._qt_loop = asyncio.get_running_loop()
            self._eventsub = EventSubWebsocket(self._bot_api)
            # start() bloquea hasta conectar: se ejecuta fuera del hilo de la interfaz
            await self._qt_loop.run_in_executor(None, self._eventsub.start)
            await self._eventsub.listen_channel_chat_message(
                broadcaster_user_id=self.streamer.user_id,
                user_id=self.bot.user_id,
                callback=self._on_chat_message,
            )
            await self._listen_channel_events()
        except asyncio.CancelledError:
            await self._cleanup()
            self._set_state(ConnectionState.DISCONNECTED)
            raise
        except PlatformError as exc:
            await self._cleanup()
            self._set_state(ConnectionState.ERROR, str(exc))
            raise
        except TwitchAPIException as exc:
            # Sin traceback ni texto: twitchAPI puede incluir URLs con el client_secret
            name = type(exc).__name__
            log.error("Twitch devolvió un error al conectar (%s)", name)
            await self._cleanup()
            self._set_state(ConnectionState.ERROR, name)
            raise PlatformError(_("Twitch returned an error while connecting ({0})").format(name)) from None
        except Exception as exc:
            log.exception("Error conectando a Twitch")
            await self._cleanup()
            self._set_state(ConnectionState.ERROR, str(exc))
            raise PlatformError(_("Could not connect to Twitch: {0}").format(exc)) from exc

        self._set_state(
            ConnectionState.CONNECTED,
            f"canal #{self.streamer.login} como {self.bot.display_name}",
        )
        self._monitor_task = asyncio.ensure_future(self._monitor_stream())

    async def disconnect(self) -> None:
        await self._cleanup()
        self._set_state(ConnectionState.DISCONNECTED)

    # ------------------------------------------------------ estado del directo
    async def _monitor_stream(self) -> None:
        while True:
            try:
                await self._poll_stream()
            except asyncio.CancelledError:
                raise
            except TwitchAPIException as exc:
                log.warning("No se pudo consultar el estado del directo (%s)", type(exc).__name__)
            except Exception:
                log.exception("Error consultando el estado del directo")
            await asyncio.sleep(STREAM_POLL_S)

    async def refresh_stream(self) -> None:
        try:
            await self._poll_stream()
        except TwitchAPIException as exc:
            raise PlatformError(_("Twitch did not answer ({0})").format(type(exc).__name__)) from None

    async def _poll_stream(self) -> None:
        api, streamer = self._streamer_api, self.streamer
        if api is None or streamer is None:
            return
        stream = await first(api.get_streams(user_id=[streamer.user_id]))
        if stream is not None:
            info = StreamInfo(Platform.TWITCH, True, stream.title, stream.game_name, stream.started_at,
                              stream.viewer_count)
        else:
            channels = await api.get_channel_information(streamer.user_id)
            ch = channels[0] if channels else None
            info = StreamInfo(Platform.TWITCH, False, ch.title if ch else "", ch.game_name if ch else "")
        if self._streamer_api is api:  # si se desconectó durante la consulta, no se pisa el estado
            self._set_stream(info)

    async def _cleanup(self) -> None:
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except (asyncio.CancelledError, Exception):
                pass
            self._monitor_task = None
        self._set_stream(StreamInfo(Platform.TWITCH))
        for name in ("_eventsub", "_streamer_eventsub"):
            es = getattr(self, name)
            if es is not None:
                try:
                    await es.stop()
                except Exception:
                    log.debug("EventSub ya estaba detenido", exc_info=True)
                setattr(self, name, None)
        for api in (self._bot_api, self._streamer_api):
            if api is not None:
                try:
                    await api.close()
                except Exception:
                    log.debug("Error cerrando cliente Twitch", exc_info=True)
        self._bot_api = self._streamer_api = None

    # ----------------------------------------------------------------- chat
    async def send_message(self, text: str, reply_to_id: str | None = None) -> None:
        text = text.strip()
        if not text:
            return
        if not self.is_connected or self._bot_api is None:
            raise PlatformError(_("Twitch is not connected"))
        if len(text) > MAX_MESSAGE_LEN:
            raise PlatformError(_("The message is longer than {0} characters").format(MAX_MESSAGE_LEN))
        try:
            resp = await self._bot_api.send_chat_message(
                self.streamer.user_id, self.bot.user_id, text, reply_parent_message_id=reply_to_id
            )
        except TwitchAPIException as exc:
            # Sin el texto de la excepción: twitchAPI puede incluir URLs con el client_secret
            raise PlatformError(_("Twitch refused the message ({0})").format(type(exc).__name__)) from None
        if not resp.is_sent:
            reason = resp.drop_reason.message if resp.drop_reason else _("unknown reason")
            raise PlatformError(_("Twitch dropped the message: {0}").format(reason))

    # ------------------------------------------------------------ moderación
    def _mod_context(self) -> tuple[Twitch, str, str]:
        """(cliente del bot, id del canal, id del moderador = el bot)."""
        if not self.is_connected or self._bot_api is None or self.bot is None or self.streamer is None:
            raise PlatformError(_("Twitch is not connected"))
        return self._bot_api, self.streamer.user_id, self.bot.user_id

    async def _moderate(self, what: str, call) -> None:
        try:
            await call
        except TwitchAPIException as exc:
            name = type(exc).__name__
            log.warning("Twitch rechazó %s (%s)", what, name)
            bot = self.bot.login if self.bot else _("the bot")
            raise PlatformError(
                _("Twitch did not let me {0} ({1}). Check that {2} is a moderator of the channel (type /mod {3} in your chat).").format(what, name, bot, bot)
            ) from None

    async def delete_message(self, message_id: str) -> None:
        api, channel, mod = self._mod_context()
        await self._moderate(_("delete the message"), api.delete_chat_message(channel, mod, message_id))

    async def timeout_user(self, user_id: str, seconds: int, reason: str = "") -> None:
        api, channel, mod = self._mod_context()
        seconds = max(1, min(int(seconds), MAX_TIMEOUT_S))
        await self._moderate(
            _("mute the user"), api.ban_user(channel, mod, user_id, reason[:MAX_REASON_LEN], seconds)
        )

    async def ban_user(self, user_id: str, reason: str = "") -> None:
        api, channel, mod = self._mod_context()
        await self._moderate("banear", api.ban_user(channel, mod, user_id, reason[:MAX_REASON_LEN]))

    async def unban_user(self, user_id: str) -> None:
        api, channel, mod = self._mod_context()
        await self._moderate("desbanear", api.unban_user(channel, mod, user_id))

    async def lookup_user(self, login: str) -> tuple[str, str] | None:
        api, _unused1, _unused2 = self._mod_context()
        try:
            user = await first(api.get_users(logins=[login]))
        except TwitchAPIException as exc:
            log.warning("Twitch: no se pudo buscar al usuario (%s)", type(exc).__name__)
            raise PlatformError(_("Twitch could not look up that user")) from None
        return (user.id, user.display_name) if user else None

    # ------------------------------------------- título y categoría
    async def search_categories(self, query: str, limit: int = 10) -> list[Category]:
        api, _unused = self._streamer_context()
        query = query.strip()
        if not query:
            return []
        found: list[Category] = []
        try:
            # Primero el nombre exacto (la búsqueda de Twitch no siempre lo pone el primero)
            async for g in api.get_games(names=[query]):
                found.append(Category(Platform.TWITCH, g.id, g.name))
            async for c in api.search_categories(query, first=min(max(limit, 1), 100)):
                if all(c.id != f.id for f in found):
                    found.append(Category(Platform.TWITCH, c.id, c.name))
                if len(found) >= limit:
                    break
        except TwitchAPIException as exc:
            log.warning("Twitch: no se pudo buscar la categoría (%s)", type(exc).__name__)
            raise PlatformError(_("Twitch could not search the category")) from None
        return found[:limit]

    async def update_stream(self, title: str | None = None, category: Category | None = None) -> None:
        api, channel = self._streamer_context()
        if title is not None:
            title = title.strip()
            if not title:
                raise PlatformError(_("The title cannot be empty"))
            if len(title) > MAX_TITLE_LEN:
                raise PlatformError(_("The Twitch title allows at most {0} characters").format(MAX_TITLE_LEN))
        if title is None and category is None:
            return
        try:
            await api.modify_channel_information(
                channel, game_id=category.id if category else None, title=title)
        except (TwitchAPIException, ValueError) as exc:
            name = type(exc).__name__
            log.warning("Twitch rechazó el cambio de título/categoría (%s)", name)
            raise PlatformError(
                _("Twitch did not let the title or category change ({0}). If it keeps happening, connect the Twitch streamer account again.").format(name)
            ) from None
        try:
            await self._poll_stream()  # refresca lo que muestran la app y las variables
        except Exception:
            log.debug("Twitch: no se pudo refrescar el directo tras el cambio", exc_info=True)

    # ------------------------------------------- calendario de streams
    async def schedule_list(self, start: datetime | None = None) -> list[ScheduleSegment]:
        """Streams del horario desde ``start`` (por defecto, ahora)."""
        api, channel = self._streamer_context()
        out: list[ScheduleSegment] = []
        try:
            async for s in await api.get_channel_stream_schedule(
                    channel, start_time=start.astimezone(timezone.utc) if start else None, first=25):
                out.append(ScheduleSegment(s.id, s.start_time, s.end_time, s.title or "",
                                           s.category.name if s.category else "", bool(s.is_recurring),
                                           s.canceled_until is not None))
                if len(out) >= SCHEDULE_MAX:
                    break
        except TwitchResourceNotFound:
            return []  # el canal aún no tiene horario
        except TwitchAPIException as exc:
            log.warning("Twitch: no se pudo leer el calendario (%s)", type(exc).__name__)
            raise PlatformError(_("Twitch could not give the schedule")) from None
        return out

    async def schedule_create(self, start: datetime, minutes: int, title: str,
                              category: Category | None, recurring: bool) -> None:
        title = self._schedule_title(title)
        self._check_minutes(minutes)
        await self._schedule_call(lambda api, ch: api.create_channel_stream_schedule_segment(
            ch, start.astimezone(timezone.utc), _local_zone(), recurring, str(minutes),
            category.id if category else None, title or None))

    async def schedule_update(self, segment_id: str, *, start: datetime | None = None, minutes: int | None = None,
                              title: str | None = None, category: Category | None = None,
                              canceled: bool | None = None) -> None:
        title = self._schedule_title(title) if title is not None else None
        if minutes is not None:
            self._check_minutes(minutes)
        await self._schedule_call(lambda api, ch: api.update_channel_stream_schedule_segment(
            ch, segment_id, start.astimezone(timezone.utc) if start else None,
            str(minutes) if minutes is not None else None, category.id if category else None, title or None,
            canceled, _local_zone() if start else None))

    async def schedule_delete(self, segment_id: str) -> None:
        await self._schedule_call(lambda api, ch: api.delete_channel_stream_schedule_segment(ch, segment_id))

    @staticmethod
    def _schedule_title(title: str) -> str:
        title = title.strip()
        if len(title) > MAX_TITLE_LEN:
            raise PlatformError(_("The Twitch title allows at most {0} characters").format(MAX_TITLE_LEN))
        return title

    @staticmethod
    def _check_minutes(minutes: int) -> None:
        if not SCHEDULE_MIN_MINUTES <= minutes <= SCHEDULE_MAX_MINUTES:
            raise PlatformError(_("A stream lasts between {0} minutes and {1} hours").format(
                SCHEDULE_MIN_MINUTES, SCHEDULE_MAX_MINUTES // 60))

    async def _schedule_call(self, make):
        api, channel = self._streamer_context()
        try:
            return await make(api, channel)
        except TwitchAPIException as exc:
            name = type(exc).__name__
            log.warning("Twitch rechazó el cambio del calendario (%s)", name)
            raise PlatformError(
                _("Twitch did not let the schedule change ({0}). If it keeps happening, connect the Twitch streamer account again.").format(name)
            ) from None

    async def create_clip(self) -> str:
        """Crea un clip del directo con la cuenta del streamer y espera a que Twitch lo tenga listo."""
        api, channel = self._streamer_context()
        try:
            created = await api.create_clip(channel)
        except TwitchAPIException as exc:
            name = type(exc).__name__
            log.warning("Twitch rechazó crear el clip (%s)", name)
            raise PlatformError(
                _("Twitch did not let the clip be made ({0}). If it keeps happening, connect the streamer account again.").format(name)
            ) from None
        for _attempt in range(CLIP_POLL_TRIES):
            await asyncio.sleep(CLIP_POLL_S)
            try:
                if [c async for c in api.get_clips(clip_id=[created.id])]:
                    return f"https://clips.twitch.tv/{created.id}"
            except TwitchAPIException:
                log.debug("Twitch: aún no se puede consultar el clip", exc_info=True)
        raise PlatformError(_("Twitch did not finish saving the clip"))

    async def profile_image_url(self) -> str | None:
        api, streamer_id = self._streamer_context()
        # Se consume el generador entero (un solo usuario): cortarlo antes con first() lo cerraba a medias.
        # La foto es pública: no pide permisos.
        users = [u async for u in api.get_users(user_ids=[streamer_id])]
        return (getattr(users[0], "profile_image_url", None) or None) if users else None

    async def profile_images(self, user_ids: list[str]) -> dict[str, str]:
        api = self._streamer_api or self._bot_api
        if api is None or not user_ids:
            return {}
        try:  # fotos públicas: no piden permisos. El generador se consume entero (ver profile_image_url)
            users = [u async for u in api.get_users(user_ids=user_ids[:100])]
        except TwitchAPIException as exc:
            raise PlatformError(_("Twitch did not answer ({0})").format(type(exc).__name__)) from None
        return {u.id: u.profile_image_url for u in users if getattr(u, "profile_image_url", None)}

    # ----------------------------------------------- premios (fase 7)
    def _streamer_context(self) -> tuple[Twitch, str]:
        if not self.is_connected or self._streamer_api is None or self.streamer is None:
            raise PlatformError(_("Twitch is not connected"))
        return self._streamer_api, self.streamer.user_id

    async def _rewards_call(self, what: str, call):
        try:
            return await call
        except TwitchAPIException as exc:
            name = type(exc).__name__
            log.warning("Twitch rechazó %s (%s)", what, name)
            raise PlatformError(
                _("Twitch did not let me {0} ({1}). Channel points need an affiliate or partner account, and the streamer account must be connected again with the new permissions.").format(what, name)
            ) from None

    async def list_rewards(self) -> list[Reward]:
        api, channel = self._streamer_context()
        rewards = await self._rewards_call(_("read the rewards"), api.get_custom_reward(channel))
        return [Reward(Platform.TWITCH, r.id, r.title, r.cost) for r in rewards]

    async def create_reward(self, title: str, cost: int, prompt: str = "", input_required: bool = False) -> Reward:
        api, channel = self._streamer_context()
        r = await self._rewards_call(_("create the reward"),
                                     api.create_custom_reward(channel, title[:45], max(1, int(cost)), prompt or None,
                                                              is_user_input_required=input_required))
        return Reward(Platform.TWITCH, r.id, r.title, r.cost, managed=True)

    async def delete_reward(self, reward_id: str) -> None:
        api, channel = self._streamer_context()
        await self._rewards_call(_("delete the reward"), api.delete_custom_reward(channel, reward_id))

    async def complete_redemption(self, reward_id: str, redemption_id: str, refund: bool) -> None:
        api, channel = self._streamer_context()
        status = CustomRewardRedemptionStatus.CANCELED if refund else CustomRewardRedemptionStatus.FULFILLED
        await self._rewards_call(_("update the redeem"),
                                 api.update_redemption_status(channel, reward_id, redemption_id, status))

    # ------------------------------------------- eventos del canal (fase 7)
    async def _listen_channel_events(self) -> None:
        """Segundo EventSub con el token del STREAMER: canjes, follows, subs, bits y raids.

        Cada suscripción va por separado: si una falla (p. ej. puntos de canal sin ser
        afiliado) las demás siguen funcionando.
        """
        api, sid = self._streamer_api, self.streamer.user_id
        self._streamer_eventsub = EventSubWebsocket(api)
        await self._qt_loop.run_in_executor(None, self._streamer_eventsub.start)
        es = self._streamer_eventsub
        subs = [
            (_("channel point rewards"), es.listen_channel_points_custom_reward_redemption_add(sid, self._on_redemption)),
            ("follows", es.listen_channel_follow_v2(sid, sid, self._on_follow)),
            ("subs", es.listen_channel_subscribe(sid, self._on_subscribe)),
            ("renovaciones", es.listen_channel_subscription_message(sid, self._on_resub)),
            (_("gifted subs"), es.listen_channel_subscription_gift(sid, self._on_gift)),
            ("bits", es.listen_channel_cheer(sid, self._on_cheer)),
            ("raids", es.listen_channel_raid(self._on_raid, to_broadcaster_user_id=sid)),
        ]
        failed = []
        for what, coro in subs:
            try:
                await coro
            except Exception as exc:  # solo el nombre: el texto de twitchAPI puede llevar secretos
                failed.append(f"{what} ({type(exc).__name__})")
        if failed:
            log.warning("Twitch: no se pudo escuchar %s. Si faltan permisos, reconecta la cuenta del streamer.",
                        ", ".join(failed))

    def _emit_event(self, ev: ChannelEvent) -> None:
        """Se llama en el hilo de EventSub: salta al hilo de Qt."""
        loop = self._qt_loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._bus.channel_event.emit, ev)

    async def _on_redemption(self, event: ChannelPointsCustomRewardRedemptionAddEvent) -> None:
        e = event.event
        self._emit_event(ChannelEvent(
            Platform.TWITCH, EventKind.REWARD, e.user_id, e.user_name, e.reward.cost, e.reward.id,
            e.reward.title, e.id, e.user_input or "", pending=str(e.status).lower() == "unfulfilled",
        ))

    async def _on_follow(self, event: ChannelFollowEvent) -> None:
        e = event.event
        self._emit_event(ChannelEvent(Platform.TWITCH, EventKind.FOLLOW, e.user_id, e.user_name))

    async def _on_subscribe(self, event: ChannelSubscribeEvent) -> None:
        e = event.event
        if e.is_gift:
            return  # quien recibe una sub regalada: ya cuenta en el evento del regalo
        self._emit_event(ChannelEvent(Platform.TWITCH, EventKind.SUB, e.user_id, e.user_name, 1))

    async def _on_resub(self, event: ChannelSubscriptionMessageEvent) -> None:
        e = event.event
        self._emit_event(ChannelEvent(Platform.TWITCH, EventKind.RESUB, e.user_id, e.user_name,
                                      int(e.cumulative_months or 0)))

    async def _on_gift(self, event: ChannelSubscriptionGiftEvent) -> None:
        e = event.event
        name = _("Anonymous") if e.is_anonymous else (e.user_name or "")
        self._emit_event(ChannelEvent(Platform.TWITCH, EventKind.GIFT, e.user_id or "", name, int(e.total or 0)))

    async def _on_cheer(self, event: ChannelCheerEvent) -> None:
        e = event.event
        name = _("Anonymous") if e.is_anonymous else (e.user_name or "")
        self._emit_event(ChannelEvent(Platform.TWITCH, EventKind.BITS, e.user_id or "", name, int(e.bits or 0)))

    async def _on_raid(self, event: ChannelRaidEvent) -> None:
        e = event.event
        self._emit_event(ChannelEvent(Platform.TWITCH, EventKind.RAID, e.from_broadcaster_user_id,
                                      e.from_broadcaster_user_name, int(e.viewers or 0)))

    async def _on_chat_message(self, event: ChannelChatMessageEvent) -> None:
        """Se ejecuta en el hilo de EventSub, NO en el de Qt."""
        e = event.event
        msg = ChatMessage(
            platform=Platform.TWITCH,
            message_id=e.message_id,
            channel_id=e.broadcaster_user_id,
            user_id=e.chatter_user_id,
            user_login=e.chatter_user_login,
            user_name=e.chatter_user_name,
            text=e.message.text,
            color=e.color or "",
            badges=tuple(b.set_id for b in (e.badges or [])),
            reply_to_id=e.reply.parent_message_id if e.reply else None,
            emotes=tuple(f.text for f in (e.message.fragments or []) if f.type in ("emote", "cheermote")),
        )
        loop = self._qt_loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._bus.chat_message.emit, msg)
