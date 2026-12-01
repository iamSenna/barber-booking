// A API só aceita E.164 (`+5511999999999`). O cliente digita como está acostumado:
// com espaço, parênteses, hífen e, quase sempre, sem o +55. Só dígitos → Brasil.
const BRAZIL = "55";

export function normalizePhone(raw: string): string {
  const trimmed = raw.trim();
  const plus = trimmed.startsWith("+");
  const digits = trimmed.replace(/\D/g, "");
  if (!digits) return "";
  if (plus) return `+${digits}`;
  if (digits.startsWith(BRAZIL) && digits.length >= 12) return `+${digits}`;
  return `+${BRAZIL}${digits}`;
}
