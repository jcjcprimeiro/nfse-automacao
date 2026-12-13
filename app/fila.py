from itertools import count

from .modelos import Pedido, Status

PEDIDOS: dict[int, Pedido] = {}  # trocar por banco de dados
_ids = count(1)
_dps = count(1)


def novo(p: Pedido) -> Pedido:
    p.id, p.status = next(_ids), Status.aguardando
    PEDIDOS[p.id] = p
    return p


def proximo_numero_dps() -> int:
    return next(_dps)
