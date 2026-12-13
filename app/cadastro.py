"""Cadastro de clientes do escritório (trocar por banco de dados ou pelo ERP).

O telefone de WhatsApp identifica o cliente: só números cadastrados podem pedir nota.
"""
from decimal import Decimal

from .modelos import Prestador, Servico

SERVICOS = {
    "170101": Servico(codigo_trib_nacional="170101", descricao="Assessoria ou consultoria", aliquota_iss=Decimal("2")),
    "070101": Servico(codigo_trib_nacional="070101", descricao="Engenharia e congêneres", aliquota_iss=Decimal("3")),
    "010701": Servico(codigo_trib_nacional="010701", descricao="Suporte técnico em informática", aliquota_iss=Decimal("2")),
}

# Exemplo fictício. Telefone no formato internacional, só dígitos.
EMPRESAS_POR_TELEFONE: dict[str, list[Prestador]] = {
    "5562999990000": [
        Prestador(cnpj="12345678000190", razao_social="Alfa Consultoria Empresarial Ltda", municipio_ibge="5208707"),
    ],
}


def empresas_do_telefone(tel: str) -> list[Prestador]:
    return EMPRESAS_POR_TELEFONE.get(tel, [])
