"""Cadastro de clientes do escritório (trocar por banco de dados ou pelo ERP).

O telefone de WhatsApp identifica o cliente: só números cadastrados podem pedir nota.
"""
import json
import logging
import os
import re
import threading
from decimal import Decimal
from pathlib import Path

from comum import cnpj_valido, fmt_telefone, gravar_privado, telefone

from .modelos import Prestador, Servico

log = logging.getLogger("nfse")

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


_lido_em: float = 0


def _recarregar_se_mudou() -> None:
    """Cliente incluído em clientes.json vale na hora, sem reiniciar o robô."""
    global _lido_em
    caminho = os.getenv("CLIENTES_ARQUIVO")
    if not caminho or not os.path.exists(caminho):
        return
    mudou = os.path.getmtime(caminho)
    if mudou != _lido_em:
        try:
            carregar_arquivo(caminho)
            _lido_em = mudou
        except (ValueError, KeyError, TypeError):  # pego no meio da gravação: tenta na próxima mensagem
            log.exception("Não consegui reler %s; continuo com os clientes de antes", caminho)


def carregar_arquivo(caminho: str) -> None:
    """Lê os clientes de um JSON (CLIENTES_ARQUIVO), para o teste sem mexer no código:
    [{"telefone": "5511988887777", "cnpj": "...", "razao_social": "...", "municipio_ibge": "3550308",
      "regime": "simples_nacional"}]   Um telefone pode ter mais de uma empresa."""
    novo: dict[str, list[Prestador]] = {}
    with open(caminho, encoding="utf-8") as f:
        for c in json.load(f):
            novo.setdefault(_so_digitos(c.pop("telefone")), []).append(Prestador(**c))
    EMPRESAS_POR_TELEFONE.clear()  # só troca depois de ler tudo: arquivo com erro não apaga os clientes
    EMPRESAS_POR_TELEFONE.update(novo)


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
    with TRAVA:
        _recarregar_se_mudou()
        for t in variantes_telefone(tel):
            if t in EMPRESAS_POR_TELEFONE:
                return EMPRESAS_POR_TELEFONE[t]
    return []


TRAVA = threading.RLock()


def listar_clientes() -> list[dict]:
    with TRAVA:
        _recarregar_se_mudou()
        lista = [{"telefone": t, **p.model_dump(mode="json")} for t, ps in EMPRESAS_POR_TELEFONE.items() for p in ps]
    return sorted(lista, key=lambda c: c["razao_social"].lower())


def _gravar(lista: list[dict]) -> None:
    global _lido_em
    if caminho := os.getenv("CLIENTES_ARQUIVO"):
        gravar_privado(Path(caminho), json.dumps(lista, ensure_ascii=False, indent=1))
        carregar_arquivo(caminho)
        _lido_em = os.path.getmtime(caminho)
        return
    EMPRESAS_POR_TELEFONE.clear()
    for c in lista:
        EMPRESAS_POR_TELEFONE.setdefault(c["telefone"], []).append(
            Prestador(**{k: v for k, v in c.items() if k != "telefone"}))


def _mesmo(c: dict, tel: str, cnpj: str) -> bool:
    return c["telefone"] == tel and _so_digitos(c["cnpj"]) == _so_digitos(cnpj)


def salvar_cliente(dados: dict, antes: dict | None = None) -> dict:
    """Inclui um cliente, ou troca o cadastro `antes` ({"telefone", "cnpj"}). ValueError explica o que corrigir."""
    tel, cnpj = telefone(dados.get("telefone") or ""), cnpj_valido(dados.get("cnpj") or "")
    if not cnpj:
        raise ValueError("CNPJ inválido. Confira os 14 números.")
    if not tel:
        raise ValueError("WhatsApp inválido. Digite com DDD, por exemplo 11 98888-7777.")
    if set(variantes_telefone(tel)) & set(variantes_telefone(os.getenv("AVISO_EQUIPE", ""))):
        raise ValueError("Esse é o celular que recebe os avisos da equipe. Use o do cliente.")
    if not re.fullmatch(r"\d{7}", dados.get("municipio_ibge") or ""):
        raise ValueError("O código IBGE do município tem 7 números. São Paulo é 3550308.")
    novo = Prestador(**{**dados, "cnpj": cnpj, "razao_social": (dados.get("razao_social") or "").strip()})
    if len(novo.razao_social) < 2:
        raise ValueError("Preencha a razão social.")
    with TRAVA:
        lista = listar_clientes()
        if antes:
            lista = [c for c in lista if not _mesmo(c, antes["telefone"], antes["cnpj"])]
        for c in lista:
            if set(variantes_telefone(c["telefone"])) & set(variantes_telefone(tel)):
                raise ValueError(f"O WhatsApp {fmt_telefone(tel)} já está em {c['razao_social']}. "
                                 "Por enquanto, cada celular pede por uma empresa.")
        cliente = {"telefone": tel, **novo.model_dump(mode="json")}
        _gravar([*lista, cliente])
    return cliente


def remover_cliente(tel: str, cnpj: str) -> None:
    with TRAVA:
        _gravar([c for c in listar_clientes() if not _mesmo(c, tel, cnpj)])


def salvar_servicos(lista: list[dict]) -> None:
    novos = {}
    for s in lista:
        cod, nome = _so_digitos(s.get("codigo") or ""), (s.get("descricao") or "").strip()
        if len(cod) != 6:
            raise ValueError(f"O código de {nome or 'um serviço'} precisa ter 6 números.")
        if cod in novos:
            raise ValueError(f"O código {cod} está repetido.")
        if len(nome) < 2:
            raise ValueError(f"Dê um nome para o serviço {cod}.")
        novos[cod] = {"codigo": cod, "descricao": nome, "aliquota_iss": str(s.get("aliquota_iss") or "0")}
    if not novos:
        raise ValueError("Deixe pelo menos um serviço.")
    if caminho := os.getenv("SERVICOS_ARQUIVO"):
        gravar_privado(Path(caminho), json.dumps(list(novos.values()), ensure_ascii=False, indent=1))
    SERVICOS.clear()
    SERVICOS.update({c: Servico(codigo_trib_nacional=c, descricao=s["descricao"],
                                aliquota_iss=Decimal(s["aliquota_iss"])) for c, s in novos.items()})


if os.getenv("CLIENTES_ARQUIVO"):
    carregar_arquivo(os.environ["CLIENTES_ARQUIVO"])
    _lido_em = os.path.getmtime(os.environ["CLIENTES_ARQUIVO"])
if os.getenv("SERVICOS_ARQUIVO"):
    carregar_servicos(os.environ["SERVICOS_ARQUIVO"])
