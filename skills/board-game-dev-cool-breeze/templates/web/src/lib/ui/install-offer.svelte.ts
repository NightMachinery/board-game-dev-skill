// The browser's offer to install the game as an app. Chrome and Edge hand the
// page a prompt once and only early, so the listener lives here, at module
// level, and the root layout imports it before any page mounts.

export type InstallPrompt = Event & { prompt(): Promise<unknown> };

export const install = $state<{ offer: InstallPrompt | null; done: boolean }>({ offer: null, done: false });

if (typeof window !== 'undefined') {
  addEventListener('beforeinstallprompt', (event) => {
    event.preventDefault();
    install.offer = event as InstallPrompt;
  });
  addEventListener('appinstalled', () => {
    install.offer = null;
    install.done = true;
  });
}

/** True when the page already runs as an installed app. */
export function standalone(): boolean {
  return (
    matchMedia('(display-mode: standalone)').matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true
  );
}

/** Safari on a phone or tablet: it installs from the Share menu and offers no prompt. */
export function sharesToInstall(): boolean {
  const ua = navigator.userAgent;
  const apple = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  return apple && /Safari/.test(ua) && !/CriOS|FxiOS|EdgiOS/.test(ua);
}
