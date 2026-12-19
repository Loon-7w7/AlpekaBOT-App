import { defineConfig } from 'astro/config';

// Dominio final: SITE_URL=https://tudominio.com npm run build (afecta a canonical, sitemap y OG).
export default defineConfig({ output: 'static', site: process.env.SITE_URL || 'https://alpekabot.pages.dev' });
