<script lang="ts">
  // Один стиль піктограм: контур 1,6 px у полі 24×24.
  const PATHS: Record<string, string> = {
    setup: "M5 19 14.5 9.5M16 3.5v4M14 5.5h4M19 11v3M17.5 12.5h3M9 4v2.5M7.8 5.2h2.5",
    overview: "M4 5h7v6H4zM13 5h7v9h-7zM4 13h7v6H4zM13 16h7v3h-7z",
    inbox: "M4 13.5 6.5 5h11L20 13.5M4 13.5V19h16v-5.5M4 13.5h5a3 3 0 0 0 6 0h5",
    jobs: "M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z",
    backups: "M4 6h16v4H4zM6 10v9h12v-9M10 14h4",
    updates: "M12 16V8M8.5 11.5 12 8l3.5 3.5M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z",
    agents: "M4 5h16v14H4zM8 10l3 2.5L8 15M13 15h3",
    data: "M5 7c0-1.7 3.1-3 7-3s7 1.3 7 3-3.1 3-7 3-7-1.3-7-3zM5 7v5c0 1.7 3.1 3 7 3s7-1.3 7-3V7M5 12v5c0 1.7 3.1 3 7 3s7-1.3 7-3v-5",
    network: "M3.5 9.5a12 12 0 0 1 17 0M6.5 12.7a7.8 7.8 0 0 1 11 0M9.5 15.8a3.6 3.6 0 0 1 5 0M12 19h.01",
    journal: "M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01",
    settings: "M4 7h10M18 7h2M4 17h2M10 17h10M14 5v4M6 15v4",
    search: "M16.5 16.5 21 21M18 11a7 7 0 1 1-14 0 7 7 0 0 1 14 0z",
    more: "M5 12h.01M12 12h.01M19 12h.01",
    bell: "M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15zM10 20a2 2 0 0 0 4 0",
    belloff: "M6 16V11a6 6 0 0 1 9-5.2M18 11v5l1.5 2H8M10 20a2 2 0 0 0 4 0M4 4l16 16",
    chevron: "M9 6l6 6-6 6",
    pause: "M9 6v12M15 6v12",
    play: "M8 5.5v13l10-6.5z",
  };
  let { name, size = 18 }: { name: string; size?: number } = $props();
</script>

<svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
     stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
  <path d={PATHS[name] ?? ""} />
</svg>

<style>
  svg { flex: none; display: block; }
</style>
