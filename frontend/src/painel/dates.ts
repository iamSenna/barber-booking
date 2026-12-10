// Dias do painel como `AAAA-MM-DD` do calendário da barbearia; a aritmética de dias é em
// UTC (sem fuso do navegador) e só a fronteira do dia usa o fuso do tenant.

import { dayKey } from "../booking/format";

const HOUR = 3_600_000;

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

/** O instante (ISO 8601 em UTC) em que o dia `key` começa no fuso da barbearia.
 *
 *  O começo do dia é o PRIMEIRO instante cujo dia local é `key`. Quando a troca de horário de
 *  verão cai à meia-noite (como era no Brasil), 00:00 pode não existir (o dia começa 01:00)
 *  ou acontecer duas vezes (vale a primeira). Por isso não se confia num deslocamento só:
 *  tenta-se os deslocamentos em vigor pouco antes, durante e pouco depois da data e fica o
 *  menor instante que ainda cai em `key`. */
export function startOfDay(key: string, timeZone: string): string {
  const [y, m, d] = ymd(key);
  const wall = Date.UTC(y, m - 1, d);
  const offsets = new Set([-36, -12, 0, 12, 36].map((h) => offsetMs(wall + h * HOUR, timeZone)));
  let best: number | null = null;
  for (const offset of offsets) {
    const instant = wall - offset;
    if (dayKey(new Date(instant), timeZone) !== key) continue;
    if (best === null || instant < best) best = instant;
  }
  if (best === null) {
    // 00:00 não existe nesse dia (salto à meia-noite): o dia começa no instante da troca,
    // que é a meia-noite pelo deslocamento anterior.
    best = wall - offsetMs(wall - 12 * HOUR, timeZone);
  }
  return new Date(best).toISOString();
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
