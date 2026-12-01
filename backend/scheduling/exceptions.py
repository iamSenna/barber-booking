"""Erros de domínio da agenda. Quem chama os services (#16), a API e o agente (v0.3) tratam
estas exceções, nunca o `IntegrityError` do banco."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from django.db import IntegrityError, transaction

# Nome da constraint de exclusão do `Booking` (migration 0003). É pelo nome que o erro do
# banco vira `HorarioIndisponivel`; renomear a constraint exige renomear aqui.
NO_OVERLAP_CONSTRAINT = "scheduling_booking_no_overlap"


class HorarioIndisponivel(Exception):
    """O horário já está tomado por outra reserva ativa do mesmo profissional.

    Vem da constraint de exclusão, então vale também entre duas transações simultâneas:
    a segunda espera a primeira terminar e, se ela confirmou, cai aqui.
    """

    def __init__(self, message: str = "Este horário já está reservado.") -> None:
        super().__init__(message)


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
