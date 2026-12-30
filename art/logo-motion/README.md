# Mozok: animated mark (AH-188)

Three variants for the owner to choose from; the final one is made after the choice. Every loop
starts and ends on the static mark (`../icon/mozok.svg`), on a transparent background.

Open `preview.html` to compare them (160 / 64 / 32 px, dark and light).

| Variant | File | What it does | Made by |
|---|---|---|---|
| A · Pulse | `pulse.svg` (2 KB) | The modules step out from the core one after another and settle back; the core answers each with a soft glow. 3.6 s loop. | `make_vector.py` (SVG + CSS) |
| B · Orbit | `orbit.svg` (18 KB) | The modules let go of the hexagon, round into three hexagon nodes, orbit the core by a third of a turn and dock back as the mark. 4.8 s loop. | `make_vector.py` (SVG + SMIL) |
| C · 3D | `final/mozok_spin_3d.*` | The extruded glossy mark turns once with a slight lean; the modules float apart in depth and the core lights up. 4 s at 30 fps. | `make_3d.py` (Blender 5.2, Eevee) |

## Notes for embedding

- The SVGs carry no reduced-motion rule of their own (inline, a page-wide `@media` rule would stop every
  animation of the app); `Mark.svelte` decides when the mark moves. B is SMIL, which CSS does not stop: the app pauses it with `svg.pauseAnimations()` (and `setCurrentTime(0)` for the static first
  frame) when animations are off, motion is reduced, or the window is hidden. A can be paused the same
  way through `element.getAnimations()`.
- C's frames are rendered outside the repository (`%USERPROFILE%\MozokLogoRenders\3d`, PNG 512 px,
  rebuilt with `blender -b -P make_3d.py -- <dir> --res 512 --frames 120`). The final format for the
  panel and the installer (WebP/APNG strip or video) is chosen after the owner picks a variant.

## Owner's choice (26.12.2026): B and C, in different places

- **B · Orbit → the «Огляд» panel:** `final/mozok_orbit.svg` (= `orbit.svg`), 18 KB, transparent,
  scales 32-160 px. Pause it with `svg.pauseAnimations()` + `setCurrentTime(0)` (the static mark)
  when «Анімації» are off, motion is reduced, or the window is hidden.
- **C · 3D → the installer / the first screen after installing:**
  - `final/mozok_spin_3d.webm` — VP9 with alpha, 512 px, 30 fps, 4 s loop, 0.55 MB
    (checked: plays transparent in Edge/WebView2); `<video autoplay loop muted playsinline>`;
  - `final/mozok_spin_3d.webp` — animated WebP, 320 px, the lighter fallback;
  - `final/mozok_3d_still.png` — the first frame, 512 px: the poster and the static picture for
    NSIS pages (NSIS itself shows only static images).
  Rebuilt by: `blender -b -P make_3d.py -- <frames> --res 512 --frames 120`, then
  `blender -b -P make_3d_outputs.py -- <frames> final` and `python make_3d_outputs_pil.py <frames> final`.
- A · Pulse was not chosen. (The owner saw it static: his system reports reduced motion and A obeys it,
  as designed. B, being SMIL, played anyway - the app must stop it itself, see above.)

## More variants (owner 30.12.2026): for the app to pick at random in the same places

`preview.html` (rebuilt by `make_preview.py`) shows all of them, the older ones included.

Vector, for «Огляд» — CSS animations only (no SMIL: paused like `pulse.svg`, through
`svg.getAnimations({subtree:true})`).
Their ids are prefixed (`mzs-`, `mzf-`, `mzr-`), so several can sit inline on one page.

| Variant | File | Loop | What it does |
|---|---|---|---|
| D · Shimmer | `final/mozok_shimmer.svg` (2 KB) | 3.6 s | A band of light sweeps across the mark; the core flashes as it passes. |
| E · Flip | `final/mozok_flip.svg` (4 KB) | 4.4 s | The modules turn over one after another like cards (each about its axis of symmetry), then the core. |
| F · Ripple | `final/mozok_ripple.svg` (3 KB) | 4.0 s | The core sends out two hexagonal waves; each module lights up as a wave passes. |

Made by `make_vector_more.py`.

3D, for the first screen — VP9 with alpha, 512 px, 30 fps, the same poster `final/mozok_3d_still.png`:

| Variant | File | Loop | What it does |
|---|---|---|---|
| G · 3D domino | `final/mozok_domino_3d.webm` (0.41 MB) | 4 s | The modules flip over one by one, lifting towards us; then the core. |
| H · 3D assemble | `final/mozok_assemble_3d.webm` (0.57 MB) | 4 s | The modules tumble away around the core, then fly back one by one and click into place; the core glows at each click. |

Rebuilt by `blender -b -P make_3d_more.py -- <frames> --variant domino|assemble --res 512 --frames 120`, then
`blender -b -P make_3d_outputs.py -- <frames> final mozok_<variant>_3d.webm` (frames outside the repo:
`%USERPROFILE%\MozokLogoRenders\<variant>`).

## Colour variants (owner 30.12.2026: «не лише рух, а й зміна кольорів»)

The changing colour is the theme's accent, `var(--accent, #4A90E2)`: inline in the app it follows the
theme, standalone it falls back to the brand blue. Every loop starts and ends in the brand colours.

| Variant | File | Loop | What it does |
|---|---|---|---|
| I · Chase | `final/mozok_chase.svg` (1.4 KB) | 4.0 s | The core turns the accent; its green runs round the modules one by one, then all three flash green. |
| J · Swap | `final/mozok_swap.svg` (1.6 KB) | 4.4 s | The core and the modules trade colours (modules green, core accent), hold, trade back; the core breathes. |
| K · Neon | `final/mozok_neon.svg` (3 KB) | 5.0 s | Fills fade to glass, outlines glow in the accent with a spark running round each, colour pours back. |
| L · 3D colour wave | `final/mozok_colorwave_3d.webm` | 4 s | The core lights up, its green washes over the modules one after another as they rise; ebbs back. (A video can't follow the theme: brand colours.) |

Ids: `mzc-`, `mzx-`, `mzn-`. Made by `make_vector_color.py`; the 3D one by
`make_3d_more.py --variant colorwave` + `make_3d_outputs.py <frames> final mozok_colorwave_3d.webm`.
