// Tauri doesn't have a Node.js server to do proper SSR
// so we use adapter-static with a fallback to index.html to put the site in SPA mode
// See: https://svelte.dev/docs/kit/single-page-apps
// See: https://v2.tauri.app/start/frontend/sveltekit/ for more info
import adapter from "@sveltejs/adapter-static";
import { vitePreprocess } from "@sveltejs/vite-plugin-svelte";

/** @type {import('@sveltejs/kit').Config} */
const config = {
  preprocess: vitePreprocess(),
  kit: {
    // MOZOK_BUILD_DIR — зібрати сторінки в іншу теку (перевірки), не чіпаючи ту, яку ядро вже роздає пристроям мережі.
    // Для збірки застосунку змінну не задавати: оболонка вбудовує саме ../build.
    adapter: adapter({
      pages: process.env.MOZOK_BUILD_DIR || "build",
      assets: process.env.MOZOK_BUILD_DIR || "build",
      fallback: "index.html",
    }),
  },
};

export default config;
