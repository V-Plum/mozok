<script lang="ts" module>
  // Рухомі знаки (AH-188, AH-246). «random» бере їх по колу у випадковому порядку: після кожного
  // оновлення сторінки — інший, і два місця поспіль не показують однакового. «random3d» — те саме серед об'ємних.
  const LOOP = { // мс; цикл починається й закінчується звичайним знаком
    orbit: 4800, pulse: 3600, shimmer: 3600, flip: 4400, ripple: 4000, chase: 4000, swap: 4400, neon: 5000,
    spin: 4000, domino: 4000, assemble: 4000, colorwave: 4000,
  };
  export type MarkKind = keyof typeof LOOP;
  const SOLID: MarkKind[] = ["spin", "domino", "assemble", "colorwave"]; // відео з прозорим тлом
  const LAST = "cc.mark";
  function shuffled(list: MarkKind[]): MarkKind[] {
    const out = [...list];
    for (let i = out.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [out[i], out[j]] = [out[j], out[i]];
    }
    return out;
  }
  // Safari прозорості VP9 не показує (знак став би на чорному квадраті): там об'ємні знаки — нерухомою картинкою, а у випадковому колі їх немає.
  const flat = typeof navigator !== "undefined" && /^((?!chrome|chromium|android|edg).)*safari/i.test(navigator.userAgent);
  const order = shuffled((Object.keys(LOOP) as MarkKind[]).filter((x) => !flat || !SOLID.includes(x)));
  const solid = shuffled(SOLID);
  try {
    for (const [key, list] of [[LAST, order], [LAST + "3d", solid]] as const) {
      if (list[0] === localStorage.getItem(key)) list.push(list.shift()!);
      localStorage.setItem(key, list[0]);
    }
  } catch {}
  let turn = 0, turn3d = 0;
</script>

<script lang="ts">
  import orbit from "$lib/assets/mozok_orbit.svg?raw";
  import pulse from "$lib/assets/mozok_pulse.svg?raw";
  import shimmer from "$lib/assets/mozok_shimmer.svg?raw";
  import flip from "$lib/assets/mozok_flip.svg?raw";
  import ripple from "$lib/assets/mozok_ripple.svg?raw";
  import chase from "$lib/assets/mozok_chase.svg?raw";
  import swap from "$lib/assets/mozok_swap.svg?raw";
  import neon from "$lib/assets/mozok_neon.svg?raw";
  import { prefs } from "$lib/prefs.svelte";

  let { kind = "random", size = 72, steady = false }: { kind?: MarkKind | "random" | "random3d"; size?: number; steady?: boolean } = $props();
  // svelte-ignore state_referenced_locally
  const k: MarkKind = kind === "random" ? order[turn++ % order.length] : kind === "random3d" ? solid[turn3d++ % solid.length] : kind;
  const VECTOR: Partial<Record<MarkKind, string>> = { orbit, pulse, shimmer, flip, ripple, chase, swap, neon };
  let box = $state<HTMLElement>();
  let hidden = $state(document.hidden);

  // Безперервний рух коштує ~15 % ядра процесора (скло перемальовується), тому знак рухається з перервами.
  const REST = 30000;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let moving = false;
  let left = 0; // скільки ще разів програти відео: його кола рахує сам програвач, а не таймер (відео стартує після завантаження)
  const isVideo = SOLID.includes(k);
  function ended(e: Event) {
    const video = e.currentTarget as HTMLVideoElement;
    video.currentTime = 0;
    if (moving && (steady || --left > 0)) { video.play().catch(() => {}); return; }
    moving = false;
    clearTimeout(timer);
    timer = setTimeout(() => play(1), REST);
  }

  function run(on: boolean) {
    moving = on;
    const svg = box?.querySelector("svg");
    const video = box?.querySelector("video");
    if (k === "orbit" && svg) {
      svg.setCurrentTime(0);
      if (on) svg.unpauseAnimations();
      else svg.pauseAnimations(); // SMIL: CSS його не зупиняє
    } else if (svg) { // решта векторних — лише CSS
      for (const a of svg.getAnimations({ subtree: true })) {
        a.currentTime = 0;
        if (on) a.play();
        else a.pause();
      }
    } else if (video) {
      video.currentTime = 0;
      if (on) video.play().catch(() => {});
      else video.pause();
    }
  }
  function play(loops: number) {
    clearTimeout(timer);
    if (!prefs.motion || hidden) return;
    left = loops;
    run(true);
    if (!steady && !isVideo) timer = setTimeout(() => { run(false); timer = setTimeout(() => play(1), REST); }, loops * LOOP[k]);
  }
  $effect(() => {
    run(false);
    play(2);
    return () => clearTimeout(timer);
  });
</script>

<svelte:document onvisibilitychange={() => (hidden = document.hidden)} />
<span class="mozok-mark" bind:this={box} data-kind={k} style:width={size + "px"} style:height={size + "px"} aria-hidden="true"
      onpointerenter={() => { if (!moving) play(1); }}>
  {#if isVideo && flat}
    <img src="/mozok_3d_still.png" alt="" />
  {:else if isVideo}
    <video src={`/mozok_${k}_3d.webm`} poster="/mozok_3d_still.png" muted playsinline disablepictureinpicture onended={ended}></video>
  {:else}
    {@html VECTOR[k]}
  {/if}
</span>

<style>
  .mozok-mark { flex: none; display: block; }
  .mozok-mark :global(svg), video, img { display: block; width: 100%; height: 100%; }
</style>
