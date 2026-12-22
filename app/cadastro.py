"""Cadastro de clientes do escritório (trocar por banco de dados ou pelo ERP).

O telefone de WhatsApp identifica o cliente: só números cadastrados podem pedir nota.
"""
import json
import os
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


def carregar_arquivo(caminho: str) -> None:
    """Lê os clientes de um JSON (CLIENTES_ARQUIVO), para o teste sem mexer no código:
    [{"telefone": "5511988887777", "cnpj": "...", "razao_social": "...", "municipio_ibge": "3550308",
      "regime": "simples_nacional"}]   Um telefone pode ter mais de uma empresa."""
    EMPRESAS_POR_TELEFONE.clear()
    for c in json.loads(open(caminho, encoding="utf-8").read()):
        tel = _so_digitos(c.pop("telefone"))
        EMPRESAS_POR_TELEFONE.setdefault(tel, []).append(Prestador(**c))


def carregar_servicos(caminho: str) -> None:
    """Lê os serviços que o robô oferece de um JSON (SERVICOS_ARQUIVO), na ordem do menu:
    [{"codigo": "170101", "descricao": "...", "aliquota_iss": "2"}]"""
    lista = json.loads(open(caminho, encoding="utf-8").read())
    codigos = [s["codigo"] for s in lista]
    if not lista or len(set(codigos)) != len(codigos):
        raise ValueError("SERVICOS_ARQUIVO está vazio ou tem código repetido.")
    SERVICOS.clear()
    for s in lista:
        SERVICOS[s["codigo"]] = Servico(codigo_trib_nacional=s["codigo"], descricao=s["descricao"],
                                        aliquota_iss=Decimal(str(s["aliquota_iss"])))


def _so_digitos(s: str) -> str:
    return "".join(ch for ch in s if ch.isdigit())


def variantes_telefone(tel: str) -> list[str]:
    """O WhatsApp às vezes manda celular brasileiro sem o nono dígito (5511 8888-7777).
    Procura com e sem ele."""
    t = _so_digitos(tel)
    v = [t]
    if t.startswith("55") and len(t) == 12:
        v.append(t[:4] + "9" + t[4:])
    elif t.startswith("55") and len(t) == 13 and t[4] == "9":
        v.append(t[:4] + t[5:])
    return v


def empresas_do_telefone(tel: str) -> list[Prestador]:
    for t in variantes_telefone(tel):
        if t in EMPRESAS_POR_TELEFONE:
            return EMPRESAS_POR_TELEFONE[t]
    return []


if os.getenv("CLIENTES_ARQUIVO"):
    carregar_arquivo(os.environ["CLIENTES_ARQUIVO"])
if os.getenv("SERVICOS_ARQUIVO"):
    carregar_servicos(os.environ["SERVICOS_ARQUIVO"])
