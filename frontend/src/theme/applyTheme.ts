// Tokens do `theme` do tenant (JSON livre no banco) viram variáveis CSS no `<html>`.
// Chaves aninhadas são unidas por hífen: `{"color": {"primary": "#c8102e"}}` → `--color-primary`.
// Componentes só usam variáveis (ver tokens.css, que também traz os valores padrão), então
// um tema vazio ou com chaves desconhecidas não quebra nada: cai no padrão.

// Chave: minúsculas, dígitos e hífen simples entre partes (`on-primary`, `2xl`); hífen nas
// pontas ou dobrado é recusado porque mudaria o nome da variável (`--a--b`).
const KEY = /^[a-z0-9]+(-[a-z0-9]+)*$/;
// Nada que escape do valor de uma propriedade ou puxe recurso externo pelo tema. A barra
// invertida fica de fora para um escape CSS (`u\72l(`) não virar `url(` no navegador.
const UNSAFE_VALUE = /[;{}<>\\]|url\(|expression\(|@import|javascript:/i;
const MAX_DEPTH = 4;
const MAX_LENGTH = 200;

export type ThemeVars = Record<`--${string}`, string>;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function collect(value: unknown, path: string[], out: ThemeVars): void {
  if (path.length > MAX_DEPTH) return;
  if (isRecord(value)) {
    for (const [key, child] of Object.entries(value)) {
      if (KEY.test(key)) collect(child, [...path, key], out);
    }
    return;
  }
  if (path.length === 0) return;
  const text = typeof value === "number" ? String(value) : value;
  if (typeof text !== "string") return;
  const trimmed = text.trim();
  if (!trimmed || trimmed.length > MAX_LENGTH || UNSAFE_VALUE.test(trimmed)) return;
  out[`--${path.join("-")}`] = trimmed;
}

export function flattenTheme(theme: unknown): ThemeVars {
  const out: ThemeVars = {};
  collect(theme, [], out);
  return out;
}

export function applyTheme(theme: unknown, root: HTMLElement = document.documentElement): ThemeVars {
  const vars = flattenTheme(theme);
  for (const [name, value] of Object.entries(vars)) root.style.setProperty(name, value);
  return vars;
}
