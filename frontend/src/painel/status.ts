import type { Booking } from "../booking/api";

export const STATUS_LABEL: Record<Booking["status"], string> = {
  confirmed: "Confirmado",
  pending_payment: "Aguardando sinal",
  cancelled: "Cancelado",
  done: "Atendido",
  no_show: "Não compareceu",
};
