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
  const RED = ["warn", "crit"];
  const SHAPE = [ // той самий знак, що й перший кадр кожної анімації
    ["0", "237.9,40.4 60.3,143.0 60.3,348.1 158.1,291.6 158.1,199.5 237.9,153.4"],
    ["1", "451.7,348.1 451.7,143.0 274.1,40.4 274.1,153.4 353.9,199.5 353.9,291.6"],
    ["2", "78.4,379.4 256.0,482.0 433.6,379.4 335.8,322.9 256.0,369.0 176.2,322.9"],
    ["k", "256.0,180.3 190.4,218.1 190.4,293.9 256.0,331.7 321.6,293.9 321.6,218.1"],
  ] as const;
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
  import { onDestroy, tick, untrack } from "svelte";
  import type { MarkStatus } from "$lib/markState";
  import { prefs } from "$lib/prefs.svelte";

  // status — знак показує стан (AH-275); без нього — просто логотип.
  let { kind = "random", size = 72, steady = false, status }: { kind?: MarkKind | "random" | "random3d"; size?: number; steady?: boolean; status?: MarkStatus } = $props();
  // svelte-ignore state_referenced_locally
  const k: MarkKind = kind === "random" ? order[turn++ % order.length] : kind === "random3d" ? solid[turn3d++ % solid.length] : kind;
  const VECTOR: Partial<Record<MarkKind, string>> = { orbit, pulse, shimmer, flip, ripple, chase, swap, neon };
  let box = $state<HTMLElement>();
  let hidden = $state(document.hidden);

  // Безперервний рух коштує ~15 % ядра процесора (скло перемальовується), тому знак рухається з перервами.
  const REST = 30000;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let moving = false;
  let began = 0; // коли почалось перше коло: межі кіл рахуються звідси
  let left = 0; // скільки ще разів програти відео: його кола рахує сам програвач, а не таймер (відео стартує після завантаження)
  const isVideo = SOLID.includes(k);
  function ended(e: Event) {
    const video = e.currentTarget as HTMLVideoElement;
    video.currentTime = 0;
    if (moving && !alarm && (steady || --left > 0)) { video.play().catch(() => {}); return; }
    moving = false;
    clearTimeout(timer);
    if (alarm) settle();
    else timer = setTimeout(() => play(1), REST);
  }

  // Стан (AH-275). Кольори — змінні, тож векторний знак змінює їх плавно просто посеред руху. Коло дограє до кінця, і
  // в кадрі, де рух і нерухомий знак однакові, на його місце стає нерухомий. Відео перефарбувати не можна: спершу
  // дограє й поступається місцем, а вже тоді знак плавно набуває кольорів стану.
  let still = $state(false);
  let tinted = $state(!isVideo);
  const alarm = $derived(!!status && [status.core, ...status.parts].some((s) => s !== "ok"));
  const look = $derived(tinted && status && alarm ? status : null);
  const TONE: Record<string, string> = { warn: "var(--warn)", crit: "var(--crit)", unknown: "var(--unknown)" };
  const tone = (s: string | undefined, own: string, dark = false) => (!s || s === "ok" ? own : dark ? `color-mix(in oklab, ${TONE[s]} 86%, #000)` : TONE[s]);
  let later: ReturnType<typeof setTimeout> | undefined;
  function settle() {
    clearTimeout(timer);
    if (!alarm) return;
    if (moving) run(false);
    still = true;
    if (!tinted) later = setTimeout(() => (tinted = true), 60); // кадр зі звичайними кольорами вже на екрані — тепер плавно
  }
  $effect.pre(() => {
    const on = alarm;
    untrack(() => {
      clearTimeout(later);
      if (on) {
        if (still) { tinted = true; return; }
        if (!moving) settle();
        else { // лишилось дограти поточне коло; відео скаже саме (ended), а запас — на випадок, коли воно не завантажилось чи стоїть
          clearTimeout(timer);
          timer = setTimeout(settle, isVideo ? LOOP[k] + 2000 : LOOP[k] - ((performance.now() - began) % LOOP[k]));
        }
      } else if (still) {
        later = setTimeout(() => { // кольори вже звичайні: на місце нерухомого знака — той самий, що вміє рухатись
          still = false;
          if (isVideo) tinted = false;
          tick().then(() => { run(false); clearTimeout(timer); timer = setTimeout(() => play(1), 400); });
        }, 800);
      } else if (moving && !steady && !isVideo) { // стан вирівнявся раніше, ніж скінчилось коло
        clearTimeout(timer);
        timer = setTimeout(() => { run(false); timer = setTimeout(() => play(1), REST); }, LOOP[k] - ((performance.now() - began) % LOOP[k]));
      }
    });
  });
  onDestroy(() => clearTimeout(later));
  // «Подих» частини, що вже не проблемна, не обривається: дотягується до повного кольору.
  const beats = $derived([0, 1, 2, 3].map((i) => !!look && RED.includes(i < 3 ? look.parts[i] : look.core)));
  $effect.pre(() => {
    const on = beats;
    untrack(() => box?.querySelectorAll<SVGElement>("polygon[data-i]").forEach((p, i) => {
      if (!on[i] && p.classList.contains("beat")) p.animate([{ opacity: getComputedStyle(p).opacity }, { opacity: 1 }], { duration: 600, easing: "ease" });
    }));
  });

  function run(on: boolean) {
    moving = on;
    if (still) return;
    const svg = box?.querySelector("svg");
    const video = box?.querySelector("video");
    if (k === "orbit" && svg) { // рух — SMIL: CSS його не зупиняє; кольори — CSS, як у решти
      svg.setCurrentTime(0);
      if (on) svg.unpauseAnimations();
      else svg.pauseAnimations();
    }
    if (svg) {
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
    if (!prefs.motion || hidden || still) return;
    began = performance.now();
    left = loops;
    run(true);
    if (!steady && !isVideo) timer = setTimeout(() => { run(false); timer = setTimeout(() => play(1), REST); }, loops * LOOP[k]);
  }
  $effect(() => {
    void [prefs.motion, hidden];
    untrack(() => {
      run(false);
      if (alarm) settle();
      else play(2);
    });
    return () => clearTimeout(timer);
  });
</script>

<svelte:document onvisibilitychange={() => (hidden = document.hidden)} />
<span class="mozok-mark" bind:this={box} data-kind={k} style:width={size + "px"} style:height={size + "px"} aria-hidden="true"
      style:--mkfx={look ? 0 : 1} style:--mkk={tone(look?.core, "#5FC998")}
      style:--mk0={tone(look?.parts[0], "#6CB6F8")} style:--mk1={tone(look?.parts[1], "#4A90E2", true)} style:--mk2={tone(look?.parts[2], "#68B4F8")}
      onpointerenter={() => { if (!moving && !alarm) play(1); }}>
  {#if still}
    <!-- об'ємний знак у своєму кадрі трохи менший за плаский: поле ширше, щоб підміна не «підстрибувала» -->
    <svg viewBox={isVideo ? "-44.5 -44.5 601 601" : "-16 -16 544 544"}><g stroke-width="8" stroke-linejoin="round">
      {#each SHAPE as [e, points], i (e)}
        <polygon data-i={i} class={{ beat: beats[i] }} {points} fill={`var(--mk${e})`} stroke={`var(--mk${e})`} />
      {/each}
    </g></svg>
    {#if isVideo}<img class={["bevel", { gone: tinted && alarm }]} src="/mozok_3d_still.png" alt="" />{/if}
  {:else if isVideo && flat}
    <img src="/mozok_3d_still.png" alt="" />
  {:else if isVideo}
    <video src={`/mozok_${k}_3d.webm`} poster="/mozok_3d_still.png" muted playsinline disablepictureinpicture onended={ended}></video>
  {:else}
    {@html VECTOR[k]}
  {/if}
</span>

<style>
  .mozok-mark { flex: none; display: grid; transition: --mkfx 600ms ease, --mkk 600ms ease, --mk0 600ms ease, --mk1 600ms ease, --mk2 600ms ease; }
  /* проблемна частина повільно «дихає»; спокійні стоять */
  .beat { animation: beat 3.2s ease-in-out infinite; }
  @keyframes beat { 50% { opacity: 0.55; } }
  :global(:root[data-motion="off"]) .beat { animation: none; }
  /* об'ємний вигляд розчиняється в плаский і назад; назад — коли кольори вже повернулись */
  .bevel { transition: opacity 250ms ease 500ms; }
  .bevel.gone { opacity: 0; transition-delay: 0ms; }
  .mozok-mark :global(svg), video, img { grid-area: 1 / 1; display: block; min-width: 0; min-height: 0; width: 100%; height: 100%; }
</style>
