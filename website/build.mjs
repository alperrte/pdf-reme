// Siteyi website/dist klasörüne derler. Bağımlılığı yoktur.
//
//   node website/build.mjs                    son sürümü GitHub'dan alır
//   node website/build.mjs --offline          content/release.json değerini kullanır
//   node website/build.mjs --save-release     alınan sürümü release.json'a da yazar

import { createHash } from 'node:crypto';
import { cp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

import { renderNotFound, renderPage } from './src/page.mjs';
import { fetchRelease } from './src/release.mjs';

const LANGUAGES = ['tr', 'en'];
const root = new URL('./', import.meta.url);
const dist = new URL('dist/', root);
const releaseFile = new URL('content/release.json', root);

const readText = (path) => readFile(new URL(path, root), 'utf8');
const readJson = async (path) => JSON.parse(await readText(path));

async function resolveRelease(repository) {
  const fallback = await readJson('content/release.json');
  if (process.argv.includes('--offline')) return fallback;

  try {
    const release = await fetchRelease(repository, process.env.GITHUB_TOKEN);
    if (process.argv.includes('--save-release')) {
      await writeFile(releaseFile, `${JSON.stringify(release, null, 2)}\n`);
    }
    return release;
  } catch (error) {
    console.warn(`Sürüm bilgisi alınamadı, kayıtlı değer kullanılıyor: ${error.message}`);
    return fallback;
  }
}

async function writeAsset(name) {
  const content = await readText(`src/${name}`);
  const hash = createHash('sha256').update(content).digest('hex').slice(0, 10);
  await writeFile(new URL(name, dist), content);
  return `${name}?v=${hash}`;
}

function sitemap(site, contents) {
  const links = contents
    .map((text) => `<xhtml:link rel="alternate" hreflang="${text.lang}" href="${site.url}${text.path}"/>`)
    .join('');
  const urls = contents.map((text) => `<url><loc>${site.url}${text.path}</loc>${links}</url>`).join('');
  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">${urls}</urlset>\n`;
}

const site = await readJson('content/site.json');
// Başka bir adrese taşınırken yalnızca SITE_URL verilir.
site.url = process.env.SITE_URL ?? site.url;

await rm(dist, { recursive: true, force: true });
await mkdir(dist, { recursive: true });
await cp(new URL('public/', root), dist, { recursive: true });

const release = await resolveRelease(site.repository);
const assets = { css: await writeAsset('styles.css'), js: await writeAsset('main.js') };
const history = await readJson('content/history.json');
const preview = await readJson('content/preview.json');
if (!history.some(({ version }) => version === release.version)) {
  console.warn(`${release.version} sürümü content/history.json dosyasında yok; sürüm takibi güncel değil.`);
}
const contents = await Promise.all(LANGUAGES.map((lang) => readJson(`content/${lang}.json`)));

for (const text of contents) {
  const folder = new URL(text.path || './', dist);
  await mkdir(folder, { recursive: true });
  await writeFile(new URL('index.html', folder), renderPage({ site, release, preview, history, assets, text }));
}

await writeFile(new URL('404.html', dist), renderNotFound({ site, assets, contents }));
await writeFile(new URL('sitemap.xml', dist), sitemap(site, contents));
await writeFile(new URL('robots.txt', dist), `User-agent: *\nAllow: /\nSitemap: ${site.url}sitemap.xml\n`);

console.log(`Hazır: ${fileURLToPath(dist)} (sürüm ${release.version})`);
