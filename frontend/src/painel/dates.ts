// Dias do painel como `AAAA-MM-DD` do calendário da barbearia; a aritmética de dias é em
// UTC (sem fuso do navegador) e só a fronteira do dia usa o fuso do tenant.

function ymd(key: string): [number, number, number] {
  const [y, m, d] = key.split("-").map(Number);
  return [y ?? 1970, m ?? 1, d ?? 1];
}

export function addDays(key: string, days: number): string {
  const [y, m, d] = ymd(key);
  return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10);
}

/** Segunda-feira da semana de `key`. */
export function weekStart(key: string): string {
  const [y, m, d] = ymd(key);
  const dow = new Date(Date.UTC(y, m - 1, d)).getUTCDay(); // 0 = domingo
  return addDays(key, -((dow + 6) % 7));
}

function offsetMs(instant: number, timeZone: string): number {
  const p: Record<string, number> = {};
  const fmt = new Intl.DateTimeFormat("en-US", {
    timeZone,
    hourCycle: "h23",
    year: "numeric",
    month: "numeric",
    day: "numeric",
    hour: "numeric",
    minute: "numeric",
    second: "numeric",
  });
  for (const part of fmt.formatToParts(new Date(instant))) {
    if (part.type !== "literal") p[part.type] = Number(part.value);
  }
  const asUtc = Date.UTC(p.year ?? 1970, (p.month ?? 1) - 1, p.day ?? 1, p.hour, p.minute, p.second);
  return asUtc - Math.floor(instant / 1000) * 1000;
}

/** O instante (ISO 8601 em UTC) em que o dia `key` começa no fuso da barbearia. */
export function startOfDay(key: string, timeZone: string): string {
  const [y, m, d] = ymd(key);
  const wall = Date.UTC(y, m - 1, d);
  let instant = wall;
  // Duas passadas: a primeira acha o deslocamento, a segunda corrige se ele mudou no dia.
  for (let i = 0; i < 2; i += 1) instant = wall - offsetMs(instant, timeZone);
  return new Date(instant).toISOString();
}

/** "seg, 14/12" para um dia-chave. */
export function labelOf(key: string): string {
  const [y, m, d] = ymd(key);
  const date = new Date(Date.UTC(y, m - 1, d, 12));
  const parts = new Intl.DateTimeFormat("pt-BR", {
    timeZone: "UTC",
    weekday: "short",
    day: "2-digit",
    month: "2-digit",
  }).formatToParts(date);
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
  return `${get("weekday").replace(".", "")}, ${get("day")}/${get("month")}`;
}
