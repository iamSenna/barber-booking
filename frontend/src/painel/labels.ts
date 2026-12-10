import type { Professional } from "../booking/api";

/** Mesma numeração da API (`date.weekday()`): segunda é 0, domingo é 6. */
export const WEEKDAYS = [
  "Segunda",
  "Terça",
  "Quarta",
  "Quinta",
  "Sexta",
  "Sábado",
  "Domingo",
] as const;

/** "HH:MM:SS" da API vira "HH:MM". */
export function hhmm(time: string): string {
  return time.slice(0, 5);
}

/** O profissional da conta logada (`Professional.user`), se houver. */
export function ownProfessionalId(professionals: Professional[], userId: number): number | undefined {
  return professionals.find((p) => p.user === userId)?.id;
}
