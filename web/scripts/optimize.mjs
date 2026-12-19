// Convierte las ilustraciones originales a WebP ligero (móvil primero).
// Originales (fuera de la web, no se publican): ../diseño/web/originales/*.png|jpg  →  salida: public/img/opt/*.webp
import sharp from 'sharp';
import { readdirSync, mkdirSync } from 'node:fs';
import { extname, basename } from 'node:path';

const SRC = '../diseño/web/originales';
const OUT = 'public/img/opt';
// ancho máximo por archivo (por defecto 1200); fondos grandes más anchos
const MAX = { 'hero-fondo': 1672, 'fondo-noche': 1672, 'libro-marco': 1600, 'logo-version': 1100 };

mkdirSync(OUT, { recursive: true });
for (const f of readdirSync(SRC)) {
  const ext = extname(f).toLowerCase();
  if (!['.png', '.jpg', '.jpeg'].includes(ext)) continue;
  const name = basename(f, ext);
  const out = `${OUT}/${name}.webp`;
  const info = await sharp(`${SRC}/${f}`)
    .resize({ width: MAX[name] ?? 1200, withoutEnlargement: true })
    .webp({ quality: 82, alphaQuality: 90 })
    .toFile(out);
  console.log(`${name}.webp  ${info.width}x${info.height}  ${(info.size / 1024).toFixed(0)} KB`);
}
