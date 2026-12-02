<div align="center">

<img src="alpekabot/assets/app.png" alt="Logo de AlpekaBOT" width="120">

# AlpekaBOT

**Bot de chat de escritorio para streamers de Twitch y Kick**
Comandos · Timers · Peticiones de canciones · Moderación · Texto a voz · VTube Studio · Overlay para OBS

[![Última versión estable](https://img.shields.io/github/v/release/Loon-7w7/AlpekaBOT-App?label=estable&color=9146ff&style=for-the-badge)](https://github.com/Loon-7w7/AlpekaBOT-App/releases/latest)
[![Pre-release](https://img.shields.io/github/v/release/Loon-7w7/AlpekaBOT-App?include_prereleases&label=beta&color=f59e0b&style=for-the-badge)](https://github.com/Loon-7w7/AlpekaBOT-App/releases)
![Windows 10/11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4?style=for-the-badge&logo=windows11&logoColor=white)
![Python 3.13](https://img.shields.io/badge/Python-3.13-3776ab?style=for-the-badge&logo=python&logoColor=white)
![Twitch](https://img.shields.io/badge/Twitch-9146ff?style=for-the-badge&logo=twitch&logoColor=white)
![Kick](https://img.shields.io/badge/Kick-53fc18?style=for-the-badge&logo=kick&logoColor=black)

</div>

---

## ✨ ¿Qué es?

AlpekaBOT es una aplicación de escritorio (PySide6) que corre en el PC del streamer y gestiona el chat de **Twitch y Kick desde un solo lugar**. Usa dos cuentas por plataforma: la **cuenta del bot** (la que habla en el chat) y la **cuenta del streamer** (la que autoriza leer eventos y moderar).

Todo lo que el bot hace en el chat y en la moderación pasa por las **APIs oficiales** de cada plataforma (Twitch Helix + EventSub, Kick Public API + webhooks).

## 🚀 Funciones

| | Función | Detalle |
|---|---|---|
| 💬 | **Chat unificado** | Twitch y Kick en una sola ventana, con tarjetas por tipo de mensaje y menú de moderación con clic derecho |
| ⌨️ | **Comandos** | Personalizados y del sistema, con permisos, cooldown y variables (`$user`, `$count`, `$random(1,100)`, `$pick(a\|b\|c)`, `$readapi(…)`…) |
| ⏱️ | **Timers** | Mensajes automáticos solo en directo y solo si hay actividad en el chat |
| 🎵 | **Song requests** | `!sr` con YouTube: cola, lista de respaldo, favoritos, lista negra, límites y reproductor integrado |
| 🛡️ | **Moderación** | Filtros de enlaces y palabras prohibidas, sanciones progresivas, `!timeout` `!ban` `!unban` `!permit` |
| 🗣️ | **Texto a voz** | Por comando, por canje de puntos o leyendo todo el chat, con cola y cooldown por usuario |
| 🎭 | **VTube Studio** | Reacciones a canjes, follows, subs, bits y raids |
| 🖥️ | **Overlay para OBS** | Tarjeta «Sonando ahora» totalmente personalizable (fuente de navegador) |
| 📺 | **Control del directo** | `!title` y `!game` desde el chat y una página para cambiar título y categoría en ambas plataformas |
| 🔄 | **Actualizaciones** | Avisa y **siempre pregunta**; el instalador va firmado (Ed25519) y se verifica antes de ejecutarse |

## 🔐 Cómo usa las APIs (para revisión)

Qué hace la app con cada servicio y qué permisos pide. Solo se solicita lo que una función concreta necesita.

### Twitch

| Cuenta | Permisos (scopes) | Para qué |
|---|---|---|
| Bot | `user:read:chat` `user:write:chat` `user:bot` | Leer el chat (EventSub WebSocket) y escribir como bot (Helix) |
| Bot | `moderator:manage:banned_users` `moderator:manage:chat_messages` | Borrar mensajes y aplicar timeouts/bans (el bot debe ser moderador del canal) |
| Streamer | `channel:bot` | Autorizar al bot en el canal |
| Streamer | `channel:read:redemptions` `channel:manage:redemptions` | Leer y gestionar canjes de puntos (TTS y VTube Studio) |
| Streamer | `moderator:read:followers` `channel:read:subscriptions` `bits:read` | Eventos para las reacciones de VTube Studio |
| Streamer | `channel:manage:broadcast` | `!title`, `!game` y la página «Directo» |

Login con **Device Code**, sin client secret dentro de la app. Los tokens se guardan en el Administrador de credenciales de Windows.

### Kick

| Cuenta | Permisos (scopes) | Para qué |
|---|---|---|
| Bot | `user:read` `chat:write` | Enviar mensajes al chat |
| Streamer | `user:read` `channel:read` `events:subscribe` | Recibir el chat y el estado del directo por webhooks |
| Streamer | `moderation:ban` `moderation:chat_message:manage` | Timeouts, bans y borrado de mensajes |
| Streamer | `channel:rewards:read` `channel:rewards:write` `kicks:read` | Premios, canjes y kicks regalados |
| Streamer | `channel:write` | `!title`, `!game` y la página «Directo» |

OAuth 2.1 con **PKCE**. Los webhooks se verifican con la **firma RSA** oficial de Kick (clave de `GET /public-key`), se rechazan eventos de más de 10 minutos y se descartan duplicados. Un pequeño intermediario en Cloudflare Workers (código abierto a la vista en [`relay/`](relay)) reenvía los eventos al PC del streamer; no almacena mensajes.

### Otros servicios

| Servicio | Uso |
|---|---|
| YouTube (reproductor IFrame + búsqueda) | Reproducir y buscar canciones pedidas con `!sr`; la clave de la Data API es opcional |
| Voces de Microsoft Edge | Texto a voz (servicio no oficial, necesita internet) |
| VTube Studio | API local (`ws://localhost`), autorizada una vez por el usuario |
| GitHub Releases | Comprobar actualizaciones firmadas |

### 🔒 Privacidad y seguridad

- **Secretos solo en el Administrador de credenciales de Windows**, nunca en archivos.
- Todo corre **en local**: configuración, comandos, timers y registros viven en `%LOCALAPPDATA%\AlpekaBOT`. No hay un servidor propio con datos de usuarios.
- Los servidores locales escuchan solo en `127.0.0.1` y exigen token.
- `$readapi` bloquea localhost, red local y redirecciones (protección SSRF).
- La moderación nunca actúa sobre el propio bot, los moderadores ni el streamer.

---

## 📦 Versiones

### ✅ Versiones estables (Releases)

Recomendadas para el uso diario. [Ver todas](https://github.com/Loon-7w7/AlpekaBOT-App/releases).

| Versión | Fecha | Novedades |
|---|---|---|
| [**1.3.3**](https://github.com/Loon-7w7/AlpekaBOT-App/releases/tag/v1.3.3) · *Latest* | 2026-11-28 | Interruptor para recibir betas en Configuración → Actualizaciones |
| [1.3.2](https://github.com/Loon-7w7/AlpekaBOT-App/releases/tag/v1.3.2) | 2026-11-25 | `!title`/`!game` solo en directo, modos del TTS combinables, portada en el reproductor |
| [1.3.1](https://github.com/Loon-7w7/AlpekaBOT-App/releases/tag/v1.3.1) | 2026-11-16 | Página «Directo», `!title`/`!game`, comandos del sistema desactivables |
| [1.3.0](https://github.com/Loon-7w7/AlpekaBOT-App/releases/tag/v1.3.0) | 2026-11-15 | Overlay OBS «Sonando ahora», anterior/aleatorio/repetir, pestañas Cola y Respaldo |
| [1.2.0](https://github.com/Loon-7w7/AlpekaBOT-App/releases/tag/v1.2.0) | 2026-11-12 | App de Twitch pública con Device Code, Kick sin ngrok propio, `!sr` sin clave de API |
| [1.1.0](https://github.com/Loon-7w7/AlpekaBOT-App/releases/tag/v1.1.0) | 2026-11-09 | Favoritos, barra para adelantar, VTube Studio con canjes multiplataforma |
| [1.0.1](https://github.com/Loon-7w7/AlpekaBOT-App/releases/tag/v1.0.1) | 2026-11-08 | Sin cambios de funciones |
| [1.0.0](https://github.com/Loon-7w7/AlpekaBOT-App/releases/tag/v1.0.0) | 2026-11-08 | Primera versión pública |

### 🧪 Versiones de prueba (Pre-releases)

Funciones nuevas en pruebas; pueden tener fallos. Solo se reciben si activas el canal beta en **Configuración → Actualizaciones**.

| Versión | Fecha | Novedades |
|---|---|---|
| [**2.0.2 beta**](https://github.com/Loon-7w7/AlpekaBOT-App/releases/tag/v2.0.2-beta) | 2026-12-01 | Pantalla de carga, sin «ventana doble», alias de comandos, `!clip` (Twitch), TTS sin emojis, menos memoria |
| [2.0.1 beta](https://github.com/Loon-7w7/AlpekaBOT-App/releases/tag/v2.0.1-beta) | 2026-11-28 | Nueva interfaz de Song requests (portadas, lista negra en pestaña), foto de perfil con selector de cuenta, conexión por plataforma, canal beta |

> `!clip` pide un permiso nuevo en Twitch (`clips:edit`): hay que reconectar la cuenta del streamer.

---

## 💾 Instalación

1. Descarga `AlpekaBOT-Setup-x.y.z.exe` desde [**Releases**](https://github.com/Loon-7w7/AlpekaBOT-App/releases/latest).
2. Ejecútalo (no necesita permisos de administrador).
3. El instalador aún no tiene certificado de código, así que Windows puede mostrar «Windows protegió tu PC»: pulsa **Más información → Ejecutar de todas formas**.

Al abrirse, la app comprueba si hay una versión nueva y **siempre pregunta** antes de instalarla.

### Qué necesitas

| Función | Necesitas |
|---|---|
| Twitch | La cuenta del bot y la tuya (login con código en twitch.tv/activate) |
| Kick | La cuenta del bot y la tuya |
| Canciones | Nada obligatorio; opcionalmente una clave gratuita de la YouTube Data API v3 |
| Texto a voz | Conexión a internet |
| VTube Studio | La app abierta en el mismo PC con su API activada |

Haz **moderador** a la cuenta del bot en tu canal para que pueda moderar en Twitch.

## 🛠️ Ejecutar desde el código

Requiere Python 3.13. Los datos se guardan en `data/`.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe main.py
$env:QT_QPA_PLATFORM="offscreen"; .\.venv\Scripts\python.exe -m pytest -q tests
```

## 🧱 Tecnología

PySide6 (Qt) · asyncio con qasync · SQLite · aiohttp · twitchAPI · keyring · PyInstaller + Inno Setup

## 📄 Licencia

© Loon. Todos los derechos reservados: consulta [LICENSE](LICENSE). Las librerías de terceros conservan sus licencias, recogidas en `THIRD_PARTY_NOTICES.txt` dentro de la carpeta de la app.
