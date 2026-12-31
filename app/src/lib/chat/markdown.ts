// Показ відповіді агента: безпечний розбір Markdown і підсвітка коду.
import { t } from "$lib/i18n.svelte";

// Проста власна підсвітка коду: коментарі, рядки, числа, ключові слова. Невідома мова — без підсвітки.
const HASH = new Set(["py", "python", "sh", "bash", "shell", "zsh", "yaml", "yml", "toml", "ps1", "powershell", "ruby", "rb", "ini", "dockerfile", "make", "r"]);
const SLASH = new Set(["js", "javascript", "ts", "typescript", "jsx", "tsx", "json", "jsonc", "rust", "rs", "go", "c", "cpp", "h", "java", "cs", "csharp", "kotlin", "swift", "php", "svelte", "css", "scss", "gdscript"]);
const WORDS = "and|as|async|await|break|case|catch|class|const|continue|def|default|del|do|elif|else|enum|except|export|extends|False|false|finally|fn|for|from|func|function|if|impl|import|in|interface|is|lambda|let|loop|match|mod|mut|new|nil|None|not|null|or|pass|pub|raise|return|self|static|struct|switch|then|this|throw|trait|True|true|try|type|undefined|use|var|void|while|with|yield|echo|fi|done|esac|local|param";
function hl(code: string, lang: string, esc: (s: string) => string): string {
  const l = lang.toLowerCase();
  const hash = HASH.has(l), slash = SLASH.has(l);
  if (!hash && !slash) return esc(code);
  const comment = hash ? /#[^\n]*/ : l === "css" || l === "json" ? /\/\*[\s\S]*?\*\// : /\/\/[^\n]*|\/\*[\s\S]*?\*\//;
  const text = /"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`/;
  const re = new RegExp(`(${comment.source})|(${text.source})|\\b(\\d+(?:\\.\\d+)?)\\b|\\b(${WORDS})\\b`, "g");
  let out = "", last = 0;
  for (let m = re.exec(code); m; m = re.exec(code)) {
    if (!m[0]) { re.lastIndex++; continue; }
    out += esc(code.slice(last, m.index)) + `<span class="${m[1] ? "c" : m[2] ? "s" : m[3] ? "n" : "k"}">${esc(m[0])}</span>`;
    last = m.index + m[0].length;
  }
  return out + esc(code.slice(last));
}

// Невеликий безпечний розбір Markdown: спершу все екранується, далі лише власні теги.
export function md(src: string): string {
  const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const inline = (s: string) => esc(s)
    .replace(/`([^`\n]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,;:!?]|$)/g, "$1<i>$2</i>")
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g, "$1 <span class=\"url\">($2)</span>");
  const html: string[] = [];
  let list: "ul" | "ol" | null = null, para: string[] = [];
  const flushP = () => { if (para.length) { html.push(`<p>${para.map(inline).join("<br>")}</p>`); para = []; } };
  const flushL = () => { if (list) { html.push(`</${list}>`); list = null; } };
  const lines = src.replace(/\r/g, "").split("\n");
  for (let k = 0; k < lines.length; k++) {
    const ln = lines[k];
    if (ln.trimStart().startsWith("```")) {
      flushP(); flushL();
      const body: string[] = [], lang = /^```\s*([\w+#.-]*)/.exec(ln.trimStart())?.[1] ?? "";
      for (k++; k < lines.length && !lines[k].trimStart().startsWith("```"); k++) body.push(lines[k]);
      html.push(`<div class="code">${lang ? `<span class="lang">${esc(lang)}</span>` : ""}<button class="copy" type="button">${esc(t("копіювати"))}</button><pre><code>${hl(body.join("\n"), lang, esc)}</code></pre></div>`);
      continue;
    }
    const h = /^(#{1,4})\s+(.*)$/.exec(ln), li = /^\s*([-*•]|\d+[.)])\s+(.*)$/.exec(ln);
    if (h) { flushP(); flushL(); html.push(`<h4>${inline(h[2])}</h4>`); }
    else if (li) {
      flushP();
      const kind = /\d/.test(li[1]) ? "ol" : "ul";
      if (list !== kind) { flushL(); html.push(`<${kind}>`); list = kind; }
      html.push(`<li>${inline(li[2])}</li>`);
    } else if (/^\s*\|.*\|\s*$/.test(ln)) {               // таблиця — рядками моноширинно, без розбору
      flushP(); flushL();
      const rows = [ln];
      while (k + 1 < lines.length && /^\s*\|.*\|\s*$/.test(lines[k + 1])) rows.push(lines[++k]);
      html.push(`<pre class="table"><code>${esc(rows.filter((r) => !/^\s*\|[\s:|-]+\|\s*$/.test(r)).join("\n"))}</code></pre>`);
    } else if (!ln.trim()) { flushP(); flushL(); }
    else { flushL(); para.push(ln); }
  }
  flushP(); flushL();
  return html.join("");
}
