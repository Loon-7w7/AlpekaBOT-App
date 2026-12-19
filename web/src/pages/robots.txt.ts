import type { APIRoute } from 'astro';

// Se permite todo, incluidos los rastreadores de asistentes de IA, para que puedan recomendar la app.
const AI_BOTS = ['GPTBot', 'OAI-SearchBot', 'ChatGPT-User', 'ClaudeBot', 'Claude-SearchBot', 'Claude-User', 'PerplexityBot', 'Perplexity-User', 'Google-Extended', 'Applebot-Extended', 'CCBot', 'Bytespider', 'DuckAssistBot', 'MistralAI-User', 'cohere-ai'];

export const GET: APIRoute = ({ site }) => {
  const base = (site ?? new URL('https://alpekabot.pages.dev')).origin;
  const body = [
    'User-agent: *',
    'Allow: /',
    '',
    ...AI_BOTS.flatMap((b) => [`User-agent: ${b}`, 'Allow: /', '']),
    `Sitemap: ${base}/sitemap.xml`,
    '',
  ].join('\n');
  return new Response(body, { headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
};
