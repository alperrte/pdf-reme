// Son kararlı sürümün dosyalarını GitHub'dan okur.

const TIMEOUT_MS = 15_000;

export async function fetchRelease(repository, token) {
  const response = await fetch(`https://api.github.com/repos/${repository}/releases/latest`, {
    headers: {
      accept: 'application/vnd.github+json',
      ...(token && { authorization: `Bearer ${token}` }),
    },
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  if (!response.ok) throw new Error(`GitHub ${response.status}`);

  return toRelease(await response.json(), repository);
}

export function toRelease(data, repository) {
  const base = `https://github.com/${repository}/releases/`;
  const find = (pattern) => {
    const asset = data.assets.find(({ name }) => pattern.test(name));
    if (!asset?.browser_download_url.startsWith(`${base}download/`)) {
      throw new Error(`${data.tag_name} sürümünde ${pattern} dosyası yok`);
    }
    return { url: asset.browser_download_url, size: asset.size };
  };

  return {
    version: data.tag_name.replace(/^v/, ''),
    date: data.published_at.slice(0, 10),
    setup: find(/-Setup\.exe$/),
    portable: find(/-Portable\.zip$/),
    checksums: find(/^SHA256SUMS\.txt$/).url,
    notes: `${base}tag/${data.tag_name}`,
  };
}
