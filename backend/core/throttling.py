"""Throttle por janela fixa, compartilhado por login e reservas."""

import logging

from redis.exceptions import RedisError
from rest_framework.request import Request
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

logger = logging.getLogger(__name__)


class ThrottlePorJanela(SimpleRateThrottle):
    """Conta por janela fixa com `INCR` no Redis (`cache.add` + `cache.incr`), que é atômico:
    pedidos simultâneos na borda do limite não passam dele, como passariam com o ler-e-gravar
    da lista de carimbos do `SimpleRateThrottle`. A chave leva o número da janela, então o
    `Retry-After` é o que falta para a janela virar, sem ler TTL.

    Com o Redis fora do ar o limite deixa passar e registra um aviso (decisão de 05/12): o
    pedido continua, porque recusar com 500 ou 503 pararia toda a barbearia por causa do cache.

    Quem herda define `scope` e `get_cache_key`, e pode sobrescrever `isento` para tirar
    alguns pedidos da contagem.
    """

    num_requests: int  # os dois vêm do `parse_rate` no `__init__` (os stubs não os declaram)
    duration: int
    espera: float = 0.0

    def isento(self, request: Request, view: APIView) -> bool:
        return False

    def allow_request(self, request: Request, view: APIView) -> bool:
        if self.isento(request, view) or self.rate is None:
            return True
        chave = self.get_cache_key(request, view)
        if chave is None:
            return True
        janela, decorrido = divmod(self.timer(), self.duration)
        self.espera = self.duration - decorrido
        try:
            contagem = self._contar(f"{chave}:{int(janela)}")
        except RedisError:
            logger.warning("limite %s sem Redis: pedido liberado sem contar", self.scope)
            return True
        return contagem <= self.num_requests

    def _contar(self, chave: str) -> int:
        """`INCR` da janela atual, criando a chave com validade quando ainda não existe."""
        validade = int(self.duration) + 1
        self.cache.add(chave, 0, timeout=validade)
        try:
            contagem = int(self.cache.incr(chave))
        except ValueError:  # a chave expirou entre o `add` e o `incr` (janela virando)
            self.cache.add(chave, 0, timeout=validade)
            contagem = int(self.cache.incr(chave))
        if contagem == 1:
            # Se a chave expirou entre o `exists` e o `INCR` do `incr`, o Redis a recriou sem
            # validade; `touch` garante que nenhuma chave fique para sempre.
            self.cache.touch(chave, validade)
        return contagem

    def wait(self) -> float:
        return self.espera
