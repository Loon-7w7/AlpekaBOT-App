const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

/* ---- Menú móvil ---- */
const burger = $('.burger');
const menu = $('#menu');
burger?.addEventListener('click', () => {
  const open = menu.classList.toggle('is-open');
  burger.setAttribute('aria-expanded', String(open));
  burger.setAttribute('aria-label', open ? 'Cerrar el menú' : 'Abrir el menú');
});
menu?.addEventListener('click', (e) => {
  if (e.target.closest('a')) {
    menu.classList.remove('is-open');
    burger.setAttribute('aria-expanded', 'false');
  }
});

/* ---- Enlace activo según la sección visible ---- */
const links = $$('.nav a');
const io = new IntersectionObserver(
  (entries) => {
    for (const en of entries) {
      if (!en.isIntersecting) continue;
      links.forEach((a) => a.classList.toggle('is-active', a.getAttribute('href') === `#${en.target.id}`));
    }
  },
  { rootMargin: '-45% 0px -50% 0px' },
);
$$('[data-section]').forEach((s) => io.observe(s));

/* ---- Selector de módulos y de novedades (mismo patrón) ---- */
function selector({ pick, panel, art, dots, prev, next }) {
  const picks = $$(`[${pick}]`);
  if (!picks.length) return;
  let cur = 0;
  const go = (i) => {
    cur = (i + picks.length) % picks.length;
    picks.forEach((b, k) => {
      b.classList.toggle('is-on', k === cur);
      b.setAttribute('aria-selected', String(k === cur));
    });
    $$(`[${panel}]`).forEach((p) => p.classList.toggle('is-on', +p.getAttribute(panel) === cur));
    $$(`[${art}]`).forEach((p) => p.classList.toggle('is-on', +p.getAttribute(art) === cur));
    if (dots) $$('i', $(`[${dots}]`)).forEach((d, k) => d.classList.toggle('is-on', k === cur));
  };
  picks.forEach((b) => b.addEventListener('click', () => go(+b.getAttribute(pick))));
  if (prev) $(`[${prev}]`)?.addEventListener('click', () => go(cur - 1));
  if (next) $(`[${next}]`)?.addEventListener('click', () => go(cur + 1));
}
selector({ pick: 'data-pick', panel: 'data-mod', art: 'data-mod-art' });
selector({ pick: 'data-npick', panel: 'data-news', art: 'data-news-art', dots: 'data-ndots', prev: 'data-nprev', next: 'data-nnext' });

/* ---- Carruseles con deslizar nativo (scroll-snap) ---- */
$$('[data-carousel]').forEach((root) => {
  const track = $('.track', root);
  const slides = $$('.slide', track);
  const dots = $$('[data-dots] i', root);
  const count = $('[data-count]', root);
  const index = () => Math.round(track.scrollLeft / track.clientWidth);
  const show = () => {
    const i = Math.min(index(), slides.length - 1);
    dots.forEach((d, k) => d.classList.toggle('is-on', k === i));
    if (count) count.textContent = `${i + 1}/${slides.length}`;
  };
  const go = (i) => track.scrollTo({ left: ((i + slides.length) % slides.length) * track.clientWidth, behavior: 'smooth' });
  $('[data-prev]', root)?.addEventListener('click', () => go(index() - 1));
  $('[data-next]', root)?.addEventListener('click', () => go(index() + 1));
  track.addEventListener('scroll', () => requestAnimationFrame(show), { passive: true });
  track.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowLeft') go(index() - 1);
    if (e.key === 'ArrowRight') go(index() + 1);
  });
});
