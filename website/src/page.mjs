// Sayfa şablonları. Metinler content/*.json dosyalarından gelir.

const SCREEN_WIDTHS = [800, 1600, 2400];
const PREVIEW_PREFIX = 'preview/';
const BYTES_IN_MIB = 1024 * 1024;

const megabytes = (lang, bytes) =>
  new Intl.NumberFormat(lang, { maximumFractionDigits: 0 }).format(bytes / BYTES_IN_MIB);
const longDate = (lang, date) =>
  new Intl.DateTimeFormat(lang, { dateStyle: 'long', timeZone: 'UTC' }).format(new Date(date));
const escape = (value) =>
  String(value).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const list = (items, render) => items.map(render).join('');

const ICONS = {
  previous: '<path d="M15 5l-7 7 7 7"/>',
  next: '<path d="M9 5l7 7-7 7"/>',
  pause: '<path d="M9 5v14M15 5v14"/>',
  play: '<path d="M8 5l11 7-11 7z"/>',
  download: '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
  menu: '<path d="M4 8h16M4 16h16"/>',
  arrow: '<path d="M4 12h15M13 6l6 6-6 6"/>',
};
const icon = (name, className = '') =>
  `<svg class="icon ${className}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;

function screen({ site, text, base }, name, { sizes, theme = '', eager = false, alt, folder = text.lang }) {
  const file = (width) => `${base}screens/${folder}/${name}${theme}-${width}.webp`;
  const [width, height] = site.screenSize;
  const loading = eager ? 'fetchpriority="high"' : 'loading="lazy"';
  return `<img src="${file(1600)}" srcset="${list(SCREEN_WIDTHS, (w) => `${file(w)} ${w}w, `).slice(0, -2)}" sizes="${sizes}" width="${width}" height="${height}" alt="${escape(alt ?? text.screens[name].name)}" decoding="async" draggable="false" ${loading}>`;
}

function head({ site, assets, text, base }, { title, description, index = true }) {
  const image = `${site.url}og-${text.lang}.png`;
  const alternates = [text, text.other];
  return `<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escape(title)}</title>
<meta name="description" content="${escape(description)}">
<meta name="theme-color" content="#1f52e0">
<script>document.documentElement.classList.add('js')</script>
<link rel="icon" href="${base}icon.svg" type="image/svg+xml">
<link rel="icon" href="${base}favicon.ico" sizes="32x32">
<link rel="apple-touch-icon" href="${base}apple-touch-icon.png">
<link rel="preload" href="${base}fonts/jakarta-bold.woff" as="font" type="font/woff" crossorigin>
<link rel="stylesheet" href="${base}${assets.css}">
${index ? `<link rel="canonical" href="${site.url}${text.path}">
${list(alternates, (item) => `<link rel="alternate" hreflang="${item.lang}" href="${site.url}${item.path}">`)}
<link rel="alternate" hreflang="x-default" href="${site.url}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="PDF-REME">
<meta property="og:locale" content="${text.locale}">
<meta property="og:title" content="${escape(title)}">
<meta property="og:description" content="${escape(description)}">
<meta property="og:url" content="${site.url}${text.path}">
<meta property="og:image" content="${image}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">` : '<meta name="robots" content="noindex">'}`;
}

function structuredData({ site, release, text }) {
  const data = {
    '@context': 'https://schema.org',
    '@type': 'SoftwareApplication',
    name: 'PDF-REME',
    description: text.meta.description,
    url: `${site.url}${text.path}`,
    applicationCategory: 'BusinessApplication',
    operatingSystem: 'Windows 10, Windows 11',
    softwareVersion: release.version,
    downloadUrl: release.setup.url,
    license: 'https://www.apache.org/licenses/LICENSE-2.0',
    offers: { '@type': 'Offer', price: '0', priceCurrency: 'USD' },
  };
  return `<script type="application/ld+json">${JSON.stringify(data).replace(/</g, '\\u003c')}</script>`;
}

function navigation({ site, text, base }) {
  const { nav, other } = text;
  const links = `<a href="#features">${nav.features}</a><a href="#history">${nav.history}</a><a href="#roadmap">${nav.roadmap}</a><a href="https://github.com/${site.repository}">GitHub</a>`;  return `<a class="skip" href="#content">${nav.skip}</a>
<header class="nav">
  <a class="brand" href="#top" aria-label="${nav.home}"><img src="${base}icon.svg" width="36" height="36" alt=""><span>PDF-REME</span></a>
  <nav aria-label="${nav.label}">
    <div class="links-wide">${links}</div>    <a class="language" href="${base}${other.path || './'}" hreflang="${other.lang}" lang="${other.lang}" aria-label="${other.label}">${other.short}</a>
    <a class="button small" href="#download">${nav.download}</a>
    <details class="menu"><summary aria-label="${nav.menu}">${icon('menu')}</summary><div>${links}</div></details>
  </nav>
</header>`;
}

function hero(context) {
  const { site, release, preview, text } = context;
  const { hero: copy, screens } = text;
  const slides = list(site.heroScreens, (name, index) => `
      <li class="slide" id="slide-${index}" data-index="${index}" aria-label="${escape(screens[name].name)}">
        ${screen(context, name.replace(PREVIEW_PREFIX, ''), {
          folder: name.startsWith(PREVIEW_PREFIX) ? PREVIEW_PREFIX + text.lang : text.lang,
          sizes: '(max-width: 700px) 94vw, 82vw', eager: index === 0, alt: screens[name].name,
        })}
      </li>`);
  const captions = list(site.heroScreens, (name) => `<p><strong>${screens[name].name}</strong><span>${screens[name].text}</span></p>`);
  return `<section class="hero" id="top">
  <div class="stage">
    <div class="planes" aria-hidden="true"></div>
    <div class="hero-copy">
      <h1>${list(copy.title, (line) => `<span>${line}</span> `)}</h1>
      <div class="hero-side">
        <p>${copy.text}</p>
        <div class="actions">
          <a class="button light" href="#download">${icon('download')}${copy.download}</a>
          <a class="text-link" href="#features">${copy.features}</a>
        </div>
        <p class="editions"><span>${copy.stable} ${escape(release.version)}</span><a href="#preview"><strong>${copy.preview}</strong> ${escape(preview.version)}, ${copy.previewState.toLocaleLowerCase(text.lang)}</a></p>
      </div>
    </div>
    <div class="carousel" role="region" aria-roledescription="carousel" aria-label="${copy.carousel}" tabindex="0">
      <ul class="slides">${slides}
      </ul>
    </div>
    <div class="deck">
      <div class="captions" aria-live="off">${captions}</div>
      <div class="controls">
        <button type="button" data-action="toggle" data-pause="${copy.pause}" data-play="${copy.play}" aria-label="${copy.pause}">${icon('pause', 'when-playing')}${icon('play', 'when-paused')}</button>
        <button type="button" data-action="previous" aria-label="${copy.previous}">${icon('previous')}</button>
        <button type="button" data-action="next" aria-label="${copy.next}">${icon('next')}</button>
      </div>
    </div>
  </div>
</section>`;
}

function compression(context) {
  const { compress } = context.text;
  return `<section class="feature compress" id="features">
  <div class="copy">
    <h2>${compress.title}</h2>
    <p class="lead">${compress.text}</p>
    <ul class="points">${list(compress.points, (point) => `<li>${point}</li>`)}</ul>
  </div>
  <figure class="bleed">${screen(context, 'compress', { sizes: '(max-width: 900px) 140vw, 66vw' })}</figure>
</section>`;
}

function scan({ text, base }) {
  const { scan: copy, lang } = text;
  const page = (name, alt) =>
    `<img src="${base}screens/${lang}/scan-${name}.webp" width="1100" height="1556" alt="${copy[alt]}" loading="lazy" decoding="async" draggable="false">`;
  return `<section class="feature scan">
  <div class="copy">
    <h2>${copy.title}</h2>
    <p class="lead">${copy.text}</p>
    <p class="note">${copy.note}</p>
  </div>
  <div class="compare">
    ${page('after', 'afterAlt')}
    <div class="compare-before">${page('before', 'beforeAlt')}</div>
    <span class="tag before">${copy.before}</span><span class="tag after">${copy.after}</span>
    <input type="range" min="0" max="100" value="50" step="1" aria-label="${copy.slider}">
    <span class="handle" aria-hidden="true">${icon('previous')}${icon('next')}</span>
  </div>
</section>`;
}

function pageTools(context) {
  const { pages } = context.text;
  return `<section class="feature pages">
  <div class="copy">
    <h2>${pages.title}</h2>
    <p class="lead">${pages.text}</p>
  </div>
  <div class="tabs">
    <div role="tablist" aria-label="${pages.title}">${list(pages.tabs, (tab, i) => `
      <button type="button" role="tab" id="tab-${tab.screen}" aria-controls="panel-${tab.screen}" aria-selected="${i === 0}"${i ? ' tabindex="-1"' : ''}>${tab.name}</button>`)}
    </div>${list(pages.tabs, (tab, i) => `
    <div role="tabpanel" id="panel-${tab.screen}" aria-labelledby="tab-${tab.screen}"${i ? ' data-idle' : ''}>
      <p>${tab.text}</p>
      <figure>${screen(context, tab.screen, { sizes: '(max-width: 900px) 94vw, 1040px' })}</figure>
    </div>`)}
  </div>
</section>`;
}

function bates(context) {
  const { bates: copy } = context.text;
  return `<section class="feature bates">
  <div class="copy">
    <h2>${copy.title}</h2>
    <p class="lead">${copy.text}</p>
  </div>
  <dl class="ranges">${list(copy.ranges, (range) => `
    <div><dt>${range.file}</dt><dd><span>${range.from}</span><span>– ${range.to}</span></dd></div>`)}
  </dl>
  <figure>${screen(context, 'bates', { sizes: '(max-width: 900px) 140vw, 1240px' })}</figure>
</section>`;
}

function convertAndLock(context) {
  const { convert, security } = context.text;
  return `<section class="feature convert">
  <div class="copy">
    <h2>${convert.title}</h2>
    <p class="lead">${convert.text}</p>
  </div>
  <table>
    <thead><tr><th scope="col">${convert.from}</th><th scope="col">${convert.to}</th></tr></thead>
    <tbody>${list(convert.rows, ([from, to]) => `<tr><td>${from}</td><td>${icon('arrow')}${to}</td></tr>`)}</tbody>
  </table>
</section>
<section class="feature lock">
  <figure>${screen(context, 'security', { sizes: '(max-width: 900px) 140vw, 900px' })}</figure>
  <div class="copy">
    <h2>${security.title}</h2>
    <p class="lead">${security.text}</p>
  </div>
</section>`;
}

function library(context) {
  const { library: copy } = context.text;
  return `<section class="library">
  <div class="copy">
    <h2>${copy.title}</h2>
    <div><p class="lead">${copy.text}</p><p class="note">${copy.theme}</p></div>
  </div>
  <figure>${screen(context, 'dashboard', { theme: '-dark', sizes: '(max-width: 1400px) 92vw, 1280px' })}</figure>
</section>`;
}

function privacy({ site, text }) {
  const { privacy: copy } = text;
  return `<section class="privacy">
  <h2>${copy.title}</h2>
  <div class="privacy-body">
    <p class="lead">${copy.text}</p>
    <dl>${list(copy.items, (item) => `<div><dt>${item.name}</dt><dd>${item.text}</dd></div>`)}</dl>
    <a class="text-link" href="https://github.com/${site.repository}">${copy.source}</a>
  </div>
</section>`;
}

function performance({ site, text }) {
  const { performance: copy, lang } = text;
  const number = new Intl.NumberFormat(lang, { maximumFractionDigits: 2 });
  const bar = (row, key) =>
    `<div class="bar ${key}" style="--share:${(row[key] / row.old).toFixed(3)}"><span class="release">${copy[key]}</span><i></i><b>${number.format(row[key])} ${row.unit}</b></div>`;
  return `<section class="performance">
  <div class="copy">
    <h2>${copy.title}</h2>
    <p class="lead">${copy.text}</p>
  </div>
  <div class="bars">${list(copy.rows, (row) => `<div class="row"><h3>${row.name}</h3>${bar(row, 'old')}${bar(row, 'new')}</div>`)}</div>
  <p class="note">${copy.note} <a href="https://github.com/${site.repository}/blob/main/docs/benchmarks/v1.5.4.md">${copy.link}</a></p>
</section>`;
}

function history({ site, history: releases, text }) {
  const { history: copy, lang } = text;
  const largest = Math.max(...releases.map((release) => release.setupSize));
  const latest = releases.findLastIndex((release) => !release.preview);
  const note = (release, i) => {
    const label = release.preview ? copy.preview : i === latest && copy.latest;
    return label ? `, ${label.toLocaleLowerCase(lang)}` : '';
  };
  const id = ({ version }) => `v${version.replaceAll('.', '-')}`;
  return `<section class="history" id="history">
  <div class="copy">
    <h2>${copy.title}</h2>
    <p class="lead">${copy.text}</p>
  </div>
  <div class="releases">
    <div class="chart">
      <p class="note" id="history-chart">${copy.chart}</p>
      <div role="tablist" aria-labelledby="history-chart">${list(releases, (release, i) => `
        <button type="button" role="tab" id="tab-${id(release)}" aria-controls="panel-${id(release)}" aria-selected="${i === latest}"${i === latest ? '' : ' tabindex="-1"'} style="--share:${(release.setupSize / largest).toFixed(3)}"><i><b>${megabytes(lang, release.setupSize)}</b></i><span>${release.version.replace(/-(.+)/, '<br><small>$1</small>')}</span></button>`)}
      </div>
    </div>
    <div class="panels">${list(releases, (release, i) => {
      const { title, items } = copy.versions[release.version];
      return `
      <div role="tabpanel" id="panel-${id(release)}" aria-labelledby="tab-${id(release)}"${i === latest ? '' : ' data-idle'}>
        <h3>${release.version} ${title}</h3>
        <p class="facts"><time datetime="${release.date}">${longDate(lang, release.date)}</time>${note(release, i)}<br>${copy.size}: ${megabytes(lang, release.setupSize)} MB</p>
        <ul>${list(items, (item) => `<li>${item}</li>`)}</ul>
        <a class="text-link" href="https://github.com/${site.repository}/releases/tag/v${release.version}">${release.version} ${copy.notes}</a>
      </div>`;
    })}
    </div>
  </div>
</section>`;
}

function preview(context) {
  const { site, preview: release, text } = context;
  const { preview: copy, download: labels, lang } = text;
  const size = (key) => `<span class="size">${megabytes(lang, release[key].size)} MB</span>`;
  return `<section class="feature preview" id="preview">
  <div class="copy">
    <h2>${copy.title}</h2>
    <div><p class="lead">${copy.text}</p><p class="note">${copy.version} ${escape(release.version)}, <time datetime="${release.date}">${longDate(lang, release.date)}</time>. ${copy.status}</p></div>
  </div>
  <div class="try">
    <a class="button" href="${escape(release.setup.url)}">${icon('download')}${copy.setup}${size('setup')}</a>
    <a class="button quiet" href="${escape(release.portable.url)}">${icon('download')}${copy.portable}${size('portable')}</a>
    <p>${copy.requirements}</p>
    <p class="links"><a href="${escape(release.notes)}">${labels.notes}</a><a href="${escape(release.checksums)}">${labels.checksums}</a><a href="https://github.com/${site.repository}/issues">${copy.feedback}</a></p>
  </div>
  <figure>${screen(context, 'edit', { folder: `preview/${lang}`, sizes: '(max-width: 1400px) 92vw, 1280px', alt: copy.alt })}</figure>
  <ul class="points">${list(copy.points, (point) => `<li>${point}</li>`)}</ul>
  <p class="note">${copy.limits}</p>
</section>`;
}

function roadmap({ text }) {
  const { roadmap: copy } = text;
  return `<section class="roadmap" id="roadmap">
  <div class="copy">
    <h2>${copy.title}</h2>
    <p class="lead">${copy.text}</p>
  </div>
  <ol>${list(copy.versions, (version) => `
    <li${version.done ? ' class="done"' : ''}>
      <span class="version">${version.name}</span>
      <div><h3>${version.title}</h3><p class="state">${version.state ?? (version.done ? copy.done : copy.planned)}</p></div>
      <ul>${list(version.items, (item) => `<li>${version.done ? `<strong>${item[0]}</strong> ${item[1]}` : item}</li>`)}</ul>
    </li>`)}
  </ol>
</section>`;
}

function download({ site, release, text }) {
  const { download: copy, lang } = text;
  const option = (key, style) => `<div class="option">
      <h3>${copy[key].name}</h3>
      <p>${copy[key].text}</p>
      <a class="button ${style}" href="${escape(release[key].url)}">${icon('download')}${copy[key].button}</a>
      <p class="size">${megabytes(lang, release[key].size)} MB</p>
    </div>`;
  return `<section class="download" id="download">
  <div class="copy">
    <h2>${copy.title}</h2>
    <p class="lead">${copy.version} ${escape(release.version)}, <time datetime="${release.date}">${longDate(lang, release.date)}</time><br>${copy.requirements}</p>
  </div>
  <div class="options">
    ${option('setup', 'light')}
    ${option('portable', 'outline')}
  </div>
  <div class="news">
    <h3>${copy.news.replace('{version}', escape(release.version))}</h3>
    <ul>${list(text.history.versions[release.version].items, (item) => `<li>${item}</li>`)}</ul>
  </div>
  <div class="download-more">
    <details><summary>${copy.warningTitle}</summary><p>${copy.warning}</p></details>
    <p class="links"><a href="${escape(release.notes)}">${copy.notes}</a><a href="${escape(release.checksums)}">${copy.checksums}</a><a href="https://github.com/${site.repository}/releases">${copy.all}</a></p>
  </div>
</section>`;
}

function footer({ site, text, base }) {
  const { footer: copy } = text;
  const repository = `https://github.com/${site.repository}`;
  return `<footer>
  <img src="${base}icon.svg" width="44" height="44" alt="" loading="lazy">
  <p>PDF-REME<br>${copy.text}</p>
  <nav aria-label="${copy.source}"><a href="${repository}">${copy.source}</a><a href="${repository}/issues">${copy.issues}</a><a href="${repository}/blob/main/LICENSE">${copy.license}</a><a href="${base}${text.other.path || './'}" hreflang="${text.other.lang}" lang="${text.other.lang}">${text.other.label}</a></nav>
</footer>`;
}

export function renderPage(input) {
  const context = { ...input, base: input.text.path ? '../' : './' };
  return `<!doctype html>
<html lang="${context.text.lang}">
<head>
${head(context, context.text.meta)}
${structuredData(context)}
<script src="${context.base}${context.assets.js}" type="module"></script>
</head>
<body>
${navigation(context)}
<main id="content">
${[hero, compression, scan, pageTools, bates, convertAndLock, library, privacy, performance, history, preview, roadmap, download].map((section) => section(context)).join('\n')}
</main>
${footer(context)}
</body>
</html>
`;
}

export function renderNotFound({ site, assets, contents }) {
  const base = new URL(site.url).pathname;
  const [text, other] = contents;
  const block = ({ notFound, lang, path }) =>
    `<div lang="${lang}"><h1>${notFound.title}</h1><p>${notFound.text}</p><a class="button light" href="${base}${path}">${notFound.home}</a></div>`;
  return `<!doctype html>
<html lang="${text.lang}">
<head>
${head({ site, assets, text, base }, { title: `${text.notFound.title} · PDF-REME`, description: text.notFound.text, index: false })}
</head>
<body class="not-found">
<main><img src="${base}icon.svg" width="72" height="72" alt="PDF-REME">${block(text)}${block(other)}</main>
</body>
</html>
`;
}
