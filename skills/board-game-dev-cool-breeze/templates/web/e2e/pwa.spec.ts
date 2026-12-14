// Install as an app: the manifest and its icons, the service worker's offline
// shell, and the install offer on Home. Playing still needs the server, so
// the offline checks ask that the shell opens and that the live routes fail
// instead of being answered from a cache.
//
// Adapt: the selectors of Home, and one more test for what your pages say
// without a connection and how they recover when it returns (a retry control
// and the `online` event; the installed app has no reload button).
import { expect, test } from '@playwright/test';

test.use({ viewport: { width: 360, height: 740 }, hasTouch: true });

/** Width and height from a PNG's IHDR chunk. */
function pngSize(body: Buffer): [number, number] {
  expect(body.subarray(1, 4).toString('latin1')).toBe('PNG');
  return [body.readUInt32BE(16), body.readUInt32BE(20)];
}

/** Resolves once the service worker controls the page. */
async function controlled(page: import('@playwright/test').Page): Promise<void> {
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready;
    if (!navigator.serviceWorker.controller) {
      await new Promise((done) => navigator.serviceWorker.addEventListener('controllerchange', done, { once: true }));
    }
  });
}

test('the manifest names the app and every icon is a PNG of the stated size', async ({ page, request }) => {
  await page.goto('/');
  const href = await page.locator('link[rel="manifest"]').getAttribute('href');
  expect(href).toBeTruthy();
  const response = await request.get(new URL(href!, page.url()).pathname);
  expect(response.status()).toBe(200);
  expect(response.headers()['content-type']).toContain('application/manifest+json');
  const manifest = await response.json();
  expect(manifest.name).toBeTruthy();
  expect(manifest.short_name.length).toBeLessThanOrEqual(12);
  expect(manifest.display).toBe('standalone');
  expect(manifest.start_url).toBe('/');
  const purposes = new Set<string>();
  for (const icon of manifest.icons as { src: string; sizes: string; type: string; purpose: string }[]) {
    const file = await request.get(icon.src);
    expect(file.status(), icon.src).toBe(200);
    expect(file.headers()['content-type'], icon.src).toBe('image/png');
    const [w, h] = pngSize(await file.body());
    expect(`${w}x${h}`, icon.src).toBe(icon.sizes);
    purposes.add(`${icon.purpose}:${icon.sizes}`);
  }
  expect([...purposes].sort()).toEqual(['any:192x192', 'any:512x512', 'maskable:512x512']);
  await expect(page.locator('meta[name="theme-color"]')).toHaveAttribute('content', /\S/);
  const touch = await page.locator('link[rel="apple-touch-icon"]').getAttribute('href');
  const touchFile = await request.get(new URL(touch!, page.url()).pathname);
  expect(pngSize(await touchFile.body())).toEqual([180, 180]);
});

test('Chromium finds nothing that blocks installing', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(() => navigator.serviceWorker.ready);
  const cdp = await page.context().newCDPSession(page);
  const { installabilityErrors } = await cdp.send('Page.getInstallabilityErrors');
  // A test browser context is always a private one; that is the only allowed reason.
  const real = installabilityErrors.map((e) => e.errorId).filter((id) => id !== 'in-incognito');
  expect(real).toEqual([]);
});

test('without a connection Home, the rules and a room address open from the shell', async ({ page, context }) => {
  await page.goto('/');
  await controlled(page);
  const title = await page.title();
  await context.setOffline(true);
  try {
    await page.reload();
    await expect(page.locator('[data-screen="home"]')).toBeVisible();
    expect(await page.title()).toBe(title);
    await page.goto('/rules');
    await expect(page.locator('main').first()).toBeVisible();
    await page.goto('/room/ABCDEF');
    await expect(page.locator('main').first()).toBeVisible();
    // The live routes are never answered from a cache.
    const failed = await page.evaluate(() =>
      Promise.all(['/health', '/api/x'].map((path) => fetch(path).then(() => 'answered', () => 'failed')))
    );
    expect(failed).toEqual(['failed', 'failed']);
  } finally {
    await context.setOffline(false);
  }
});

test('Home offers to install when the browser hands over a prompt', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('[data-act="install"]')).toHaveCount(0);
  await page.evaluate(() => {
    const offer = new Event('beforeinstallprompt', { cancelable: true }) as Event & { prompt: () => Promise<void> };
    offer.prompt = async () => {
      (window as unknown as { prompted: boolean }).prompted = true;
    };
    window.dispatchEvent(offer);
  });
  const button = page.locator('[data-act="install"]');
  await expect(button).toBeVisible();
  expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await button.tap();
  expect(await page.evaluate(() => (window as unknown as { prompted?: boolean }).prompted)).toBe(true);
  await expect(button).toHaveCount(0);
});
