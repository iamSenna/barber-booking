"""Erros de domínio da agenda. Quem chama os services (#16), a API e o agente (v0.3) tratam
estas exceções, nunca o `IntegrityError` do banco.

Todas descendem de `ReservaRecusada` e têm um `code` estável, para a API e o agente
distinguirem os casos sem comparar mensagens.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import ClassVar

from django.db import IntegrityError, transaction

# Nome da constraint de exclusão do `Booking` (migration 0003). É pelo nome que o erro do
# banco vira `HorarioIndisponivel`; renomear a constraint exige renomear aqui.
NO_OVERLAP_CONSTRAINT = "scheduling_booking_no_overlap"


class ReservaRecusada(Exception):
    """Base dos erros de negócio de reservar, cancelar e remarcar."""

    code: ClassVar[str] = "reserva_recusada"
    default_message: ClassVar[str] = "A reserva não pôde ser feita."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.default_message)


class HorarioIndisponivel(ReservaRecusada):
    """O horário já está tomado por outra reserva ativa do mesmo profissional.

    Vem da constraint de exclusão, então vale também entre duas transações simultâneas:
    a segunda espera a primeira terminar e, se ela confirmou, cai aqui.
    """

    code = "horario_indisponivel"
    default_message = "Este horário já está reservado."


class HorarioForaDaAgenda(ReservaRecusada):
    """O horário não é um dos que `horarios_livres` (#15) oferece: fora da janela do
    profissional, fora da grade, já passou, sem a antecedência mínima ou além do horizonte."""

    code = "horario_fora_da_agenda"
    default_message = "Este horário não está disponível na agenda."


class ServicoNaoAtendido(ReservaRecusada):
    """Profissional ou serviço inativo, ou serviço restrito a outros profissionais."""

    code = "servico_nao_atendido"
    default_message = "Este profissional não atende este serviço."


class ReservaNaoAtiva(ReservaRecusada):
    """Cancelar ou remarcar algo que já foi cancelado, atendido ou marcado como falta."""

    code = "reserva_nao_ativa"
    default_message = "Esta reserva já foi cancelada ou encerrada."


class TelefoneDeEquipe(ReservaRecusada):
    """O telefone é de uma conta `owner` ou `professional` desta barbearia: a equipe não vira
    cliente de si mesma, e uma reserva nunca fica presa a uma conta que não é `client`."""

    code = "telefone_de_equipe"
    default_message = "Este telefone pertence à equipe da barbearia."


class PrazoDeCancelamentoVencido(ReservaRecusada):
    """O cliente passou do prazo da barbearia (`Tenant.booking_cancel_min_hours`)."""

    code = "prazo_vencido"
    default_message = "O prazo para cancelar ou remarcar esta reserva já passou."


@contextmanager
def traduzindo_conflito() -> Iterator[None]:
    """Roda a escrita num savepoint e traduz a violação da exclusão em `HorarioIndisponivel`.

    O savepoint importa: sem ele, o `IntegrityError` deixaria a transação de fora inutilizável
    e quem tratasse a exceção de domínio não conseguiria mais gravar nada nela.
    """
    try:
        with transaction.atomic():
            yield
    except IntegrityError as error:
        if NO_OVERLAP_CONSTRAINT in str(error):
            raise HorarioIndisponivel() from error
        raise


class OperacaoDivergente(ReservaRecusada):
    code = "operacao_divergente"
    default_message = "Este identificador de operação já foi usado para outro pedido."


class ReservaAlterada(ReservaRecusada):
    code = "reserva_alterada"
    default_message = "A reserva mudou. Confira o horário atual antes de confirmar novamente."
