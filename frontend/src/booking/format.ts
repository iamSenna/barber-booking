// Datas e horas sempre no fuso da barbearia (`Tenant.timezone`), nunca no do celular: um
// cliente viajando vê o horário do relógio da parede da barbearia, que é o que vale.

const LOCALE = "pt-BR";

function parts(date: Date, timeZone: string, options: Intl.DateTimeFormatOptions) {
  const out: Record<string, string> = {};
  for (const part of new Intl.DateTimeFormat(LOCALE, { timeZone, ...options }).formatToParts(date)) {
    out[part.type] = part.value;
  }
  return out;
}

/** `AAAA-MM-DD` de `date` no fuso dado (o formato que `GET /slots?day=` recebe). */
export function dayKey(date: Date, timeZone: string): string {
  const p = parts(date, timeZone, { year: "numeric", month: "2-digit", day: "2-digit" });
  return `${p.year}-${p.month}-${p.day}`;
}

export interface Day {
  key: string;
  weekday: string; // "seg", "hoje"
  dayOfMonth: string; // "14"
  month: string; // "dez"
}

/** O instante que é meio-dia de hoje no fuso dado. */
function localNoon(now: Date, timeZone: string): Date {
  const p = parts(now, timeZone, {
    hour: "numeric",
    minute: "numeric",
    second: "numeric",
    hourCycle: "h23",
  });
  const sinceMidnight = (Number(p.hour) * 3600 + Number(p.minute) * 60 + Number(p.second)) * 1000;
  return new Date(now.getTime() - sinceMidnight + 12 * 3_600_000);
}

/** Os próximos `count` dias a partir de hoje no fuso da barbearia. */
export function upcomingDays(count: number, timeZone: string, now = new Date()): Day[] {
  const days: Day[] = [];
  const today = dayKey(now, timeZone);
  // Só o dia-chave importa, então o passo é de 24 h a partir do MEIO-DIA local de hoje: na
  // troca de horário de verão um dia tem 23 ou 25 h, e partindo de perto da meia-noite o
  // passo pularia ou repetiria uma data; do meio-dia ele nunca cruza a meia-noite.
  const noon = localNoon(now, timeZone);
  for (let i = 0; i < count; i += 1) {
    const date = new Date(noon.getTime() + i * 86_400_000);
    const key = dayKey(date, timeZone);
    const p = parts(date, timeZone, { weekday: "short", day: "numeric", month: "short" });
    days.push({
      key,
      weekday: key === today ? "hoje" : (p.weekday ?? "").replace(".", ""),
      dayOfMonth: p.day ?? "",
      month: (p.month ?? "").replace(".", ""),
    });
  }
  return days;
}

export function formatTime(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat(LOCALE, { timeZone, hour: "2-digit", minute: "2-digit" }).format(
    new Date(iso),
  );
}

/** "segunda-feira, 14 de dezembro" */
export function formatLongDate(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat(LOCALE, {
    timeZone,
    weekday: "long",
    day: "numeric",
    month: "long",
  }).format(new Date(iso));
}

/** "seg, 14/12 às 09:00" */
export function formatWhen(iso: string, timeZone: string): string {
  const p = parts(new Date(iso), timeZone, {
    weekday: "short",
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
  return `${(p.weekday ?? "").replace(".", "")}, ${p.day}/${p.month} às ${p.hour}:${p.minute}`;
}

export type Period = "Manhã" | "Tarde" | "Noite";

export function periodOf(iso: string, timeZone: string): Period {
  const hour = Number(parts(new Date(iso), timeZone, { hour: "numeric", hourCycle: "h23" }).hour);
  if (hour < 12) return "Manhã";
  if (hour < 18) return "Tarde";
  return "Noite";
}

export function formatPrice(price: string): string {
  const value = Number(price);
  if (Number.isNaN(value)) return price;
  return new Intl.NumberFormat(LOCALE, { style: "currency", currency: "BRL" }).format(value);
}

export function formatDuration(minutes: number): string {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (!h) return `${m} min`;
  return m ? `${h} h ${m} min` : `${h} h`;
}
