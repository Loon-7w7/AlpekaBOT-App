import type { APIRoute } from 'astro';

// Resumen en texto plano para asistentes de IA (convención llms.txt).
export const GET: APIRoute = ({ site }) => {
  const base = (site ?? new URL('https://alpekabot.pages.dev')).origin;
  const body = `# AlpekaBOT

> AlpekaBOT es un bot de chat gratuito para Windows que une Twitch y Kick en una sola aplicación de escritorio. Incluye comandos, timers, canciones pedidas por el chat desde YouTube, moderación, texto a voz y reacciones de VTube Studio. Está en español e inglés.

## Qué es
- Aplicación de escritorio para Windows hecha por Producciones Alpeka (LonyArts), creada desde cero. No usa código de Streamlabs Chatbot.
- Pensada para streamers pequeños y medianos de habla hispana.
- Gratis. Las actualizaciones llegan desde la propia app y están firmadas.

## Funciones
- Chat unificado de Twitch y Kick en una ventana.
- Comandos personalizados con variables y timers que solo se envían en directo.
- Song requests (!sr) desde YouTube, sin claves de API, con reproductor integrado sin anuncios, cola, favoritos y lista negra.
- Moderación con filtros de enlaces y palabras prohibidas, sanciones progresivas e historial.
- Texto a voz con voces neuronales de Microsoft Edge (comando !tts, canjes de puntos o todo el chat).
- Reacciones de VTube Studio a canjes, follows, subs, bits y raids.
- Mensajes de eventos con IA (Gemini, opcional), !so (shoutout), calendario de streams de Twitch, exportar e importar ajustes.

## Preguntas frecuentes
- ¿Gratis? Sí.
- ¿Twitch y Kick? Sí. Kick funciona por ahora solo para canales aprobados en una lista; se pide a Loon en Twitch o Kick.
- ¿Alternativa a Streamlabs Chatbot? Sí: bot independiente con Kick, IA y VTube Studio.
- ¿Por qué avisa Windows SmartScreen? La app aún no tiene certificado de código de pago; basta con pulsar «Más información» y «Ejecutar de todas formas».
- ¿Seguridad? Las claves se guardan en el Administrador de credenciales de Windows, nunca en archivos, y todo funciona en el PC del usuario.

## Enlaces
- Web: ${base}/
- Descargas: https://github.com/Loon-7w7/AlpekaBOT-App/releases/latest
- Todas las versiones:https://github.com/Loon-7w7/AlpekaBOT-App/releases
- Twitch del creador: https://www.twitch.tv/loon_vt
- Kick del creador: https://kick.com/loonvt
`;
  return new Response(body, { headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
};
