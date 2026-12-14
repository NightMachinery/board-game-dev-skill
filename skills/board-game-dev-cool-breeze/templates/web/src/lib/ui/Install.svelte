<script lang="ts">
  import { onMount } from 'svelte';
  import { tooltip } from './tooltip.svelte';
  import { install, sharesToInstall, standalone } from './install-offer.svelte';

  // All three texts come from the app's translations. `hint` is the one line
  // for Safari on a phone, which installs from its Share menu.
  let { label, tip, hint }: { label: string; tip: string; hint: string } = $props();

  // Nothing shows inside the installed app, or where the browser cannot install.
  let shares = $state(false);
  onMount(() => {
    shares = !standalone() && sharesToInstall();
  });

  async function ask(): Promise<void> {
    const offer = install.offer;
    if (!offer) return;
    // A prompt can be shown once; the browser sends a new one if it is dismissed.
    install.offer = null;
    await offer.prompt();
  }
</script>

{#if install.offer}
  <button type="button" class="install" data-act="install" onclick={ask} {@attach tooltip({ text: tip })}>{label}</button>
{:else if shares && !install.done}
  <p class="install-hint" data-install-hint>{hint}</p>
{/if}

<style>
  .install {
    min-block-size: 44px;
    padding-inline: 1rem;
    border: 1px solid var(--rule-strong);
    border-radius: 0.75rem;
    background: none;
    color: var(--fg);
    font-weight: 500;
  }
  .install-hint {
    text-align: center;
    font-size: 0.875rem;
    color: var(--fg-muted);
  }
</style>
