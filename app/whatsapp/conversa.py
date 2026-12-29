"""Opção B: atendimento automático por conversa.

O cliente escreve do jeito que já escreve hoje. O robô aproveita o que entendeu da
mensagem e pergunta só o que falta, um dado por vez, e pede confirmação antes de
mandar o pedido para a fila do escritório.

A extração usa regras simples (regex). Para entender mensagens mais soltas, dá para
trocar `extrair` por uma chamada a um modelo de linguagem (ex.: Claude) que devolva
os mesmos campos; o restante do fluxo não muda.
"""
import re
import time
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from .. import cadastro, fila, tabelas
from ..modelos import Pedido, Prestador, Servico, ServicoCliente

RE_DOC = re.compile(r"\b(\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}|\d{3}\.?\d{3}\.?\d{3}-?\d{2})\b")
RE_DOC_PONTUADO = re.compile(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}|\d{3}\.\d{3}\.\d{3}-\d{2}")
RE_VALOR = re.compile(r"R\$\s*([\d.]+(?:,\d{1,2})?)|\b([\d.]+(?:,\d{1,2})?)\s*reais", re.I)

RE_EXTERIOR = re.compile(r"\bexterior\b|estrangeir|(fora|outro) d?o? ?(brasil|pa[ií]s)", re.I)

# Tomadores já conhecidos (trocar por consulta ao cadastro ou à Receita).
TOMADORES = {"08765432000155": "Supermercado Bom Preço Ltda"}


def _dig(s: str) -> str:
    return re.sub(r"\D", "", s)


def _reais(v: Decimal) -> str:
    return f"R$ {v:,.2f}".translate(str.maketrans(",.", ".,"))


def _documento(d: str) -> str:
    if len(d) == 14:
        return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"
    return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}" if len(d) == 11 else d


def _valor(s: str) -> Decimal | None:
    try:
        v = Decimal(s.replace(".", "").replace(",", ".").strip())
        return v if v > 0 else None
    except InvalidOperation:
        return None


def extrair(texto: str, servicos: list[ServicoCliente] = ()) -> dict:
    d: dict = {}
    if m := RE_DOC.search(texto):
        d["tomador_documento"] = _dig(m.group(1))
    if m := RE_VALOR.search(texto):
        d["valor"] = _valor(m.group(1) or m.group(2))
    achados = [sv for sv in servicos if tabelas.palavras(sv.nome) & tabelas.palavras(texto)]
    if len(achados) == 1:
        d["servico"] = achados[0]
    return {k: v for k, v in d.items() if v}


@dataclass
class Sessao:
    empresa: Prestador
    dados: dict = field(default_factory=dict)
    etapa: str = ""
    visto_em: float = field(default_factory=time.monotonic)


SESSOES: dict[str, Sessao] = {}  # trocar por Redis/banco: expira após inatividade
VALIDADE = 2 * 60 * 60  # segundos: pedido abandonado não pode prender as conversas seguintes


def limpar_vencidas() -> None:
    limite = time.monotonic() - VALIDADE
    for tel in [t for t, s in SESSOES.items() if s.visto_em < limite]:
        SESSOES.pop(tel, None)


def _servicos(s: "Sessao") -> list[ServicoCliente]:
    return cadastro.servicos_da(s.empresa)


def responder(tel: str, texto: str, empresas: list[Prestador]) -> list[str]:
    """Recebe a mensagem do cliente e devolve as respostas do robô."""
    t = texto.strip()
    if re.search(r"\bcancelar\b", t, re.I):
        SESSOES.pop(tel, None)
        return ["Pedido cancelado. Quando quiser, escreva emitir nota."]
    s = SESSOES.get(tel)
    if s is None:
        if re.search(r"atendente|humano", t, re.I):
            return ["Vou chamar alguém da equipe. Horário: segunda a sexta, das 8h às 18h."]
        if not re.search(r"emitir|nota|nfs?-?e?\b", t, re.I):
            return ["Para pedir uma nota fiscal, escreva: emitir nota."]
        s = SESSOES[tel] = Sessao(empresa=empresas[0], dados=extrair(t, cadastro.servicos_da(empresas[0])))
        if s.dados.get("tomador_documento") == _dig(s.empresa.cnpj):
            del s.dados["tomador_documento"]  # o cliente citou o próprio CNPJ, não o de quem recebe
        # TODO: se o telefone tiver mais de uma empresa, perguntar qual
        n = len(s.dados)
        intro = (f"Certo! Já anotei {n} informação(ões) da sua mensagem. " if n else "Certo! ") + \
                f"A nota vai sair em nome de {s.empresa.razao_social}, CNPJ {_documento(_dig(s.empresa.cnpj))}."
        return [intro, *_proxima(s)]
    s.visto_em = time.monotonic()
    if re.search(r"\b(atendente|humano)\b", t, re.I):
        SESSOES.pop(tel, None)
        return ["Certo, parei o pedido. Alguém da equipe continua com você por aqui."]
    erro = _guardar(s, t)
    if erro:
        return [erro]
    if s.etapa == "confirmado":
        SESSOES.pop(tel, None)
        p = fila.novo(Pedido(
            prestador=s.empresa, tomador_documento=s.dados["tomador_documento"],
            tomador_nome=s.dados["tomador_nome"],
            servico=_servico(s),
            valor=s.dados["valor"], competencia=date.today(), origem="whatsapp", telefone_whatsapp=tel))
        return [f"Pedido nº {p.id} enviado ao escritório. A nota chega aqui mesmo."]
    return _proxima(s)


def _servico(s: Sessao) -> Servico:
    sv: ServicoCliente | None = s.dados["servico"]
    texto = s.dados["descricao"]
    if not sv:
        return Servico(codigo_trib_nacional="", descricao=texto)
    antigo = cadastro.SERVICOS.get(sv.codigo)
    return Servico(codigo_trib_nacional=sv.codigo, nome=sv.nome, nbs=sv.nbs, descricao=texto,
                   aliquota_iss=antigo.aliquota_iss if antigo else Decimal(0))


def _guardar(s: Sessao, t: str) -> str | None:
    d = s.dados
    if s.etapa == "tomador_documento":
        doc = _dig(t)
        if RE_EXTERIOR.search(t) and len(doc) not in (11, 14):
            d["tomador_documento"] = ""  # a equipe completa o documento e o endereço de lá antes de aprovar
            return None
        if len(doc) not in (11, 14):
            return ("Esse número não parece um CNPJ (14 dígitos) nem um CPF (11). Pode mandar de novo? "
                    "Se quem recebe está fora do Brasil, responda exterior.")
        if doc == _dig(s.empresa.cnpj):
            return f"Esse é o CNPJ da {s.empresa.razao_social}, que emite a nota. Mande o CNPJ ou CPF de quem vai receber."
        d["tomador_documento"] = doc
    elif s.etapa == "tomador_nome":
        nome = RE_DOC_PONTUADO.sub("", t).strip(" -,;/")  # o cliente às vezes manda o CPF junto do nome
        if not re.search(r"[^\W\d_]{2}", nome):
            return "Preciso do nome ou da razão social de quem vai receber a nota."
        d["tomador_nome"] = nome
    elif s.etapa == "servico":
        i = int(t) - 1 if t.isdigit() else -1
        if not 0 <= i < len(_servicos(s)):
            return f"Responda com o número do serviço, de 1 a {len(_servicos(s))}."
        d["servico"] = _servicos(s)[i]
    elif s.etapa == "valor":
        v = _valor(re.sub(r"[^\d.,]", "", t))
        if not v:
            return "Não entendi o valor. Mande só o número, por exemplo 1.500,00."
        d["valor"] = v
    elif s.etapa == "descricao":
        d["descricao"] = t
    elif s.etapa == "confirmacao":
        if re.search(r"corrig", t, re.I):
            s.dados = {}
        elif re.search(r"confirm|^sim$|^ok$", t, re.I):
            s.etapa = "confirmado"
        else:
            return "Responda Confirmar ou Corrigir."
    return None


def _proxima(s: Sessao) -> list[str]:
    d = s.dados
    msgs = []
    if "tomador_documento" not in d:
        s.etapa = "tomador_documento"
        return msgs + ["Quem vai receber a nota? Mande o CNPJ ou CPF do seu cliente (o tomador). "
                       "Se ele está fora do Brasil, responda exterior."]
    if "tomador_nome" not in d:
        if nome := TOMADORES.get(d["tomador_documento"]):
            d["tomador_nome"] = nome
            msgs.append(f"Encontrei no cadastro: {nome}.")
        else:
            s.etapa = "tomador_nome"
            return msgs + ["Qual é o nome ou a razão social de quem vai receber a nota?"]
    opcoes = _servicos(s)
    if "servico" not in d and len(opcoes) < 2:  # um só não se pergunta; nenhum, a equipe escolhe antes de aprovar
        d["servico"] = opcoes[0] if opcoes else None
    if "servico" not in d:
        s.etapa = "servico"
        lista = "\n".join(f"{i + 1}. {sv.nome}" for i, sv in enumerate(opcoes))
        return msgs + ["Qual serviço? Responda com o número:\n" + lista]
    if "valor" not in d:
        s.etapa = "valor"
        return msgs + ["Qual é o valor da nota?" if d["tomador_documento"] else "Qual é o valor da nota, em reais?"]
    if "descricao" not in d:
        s.etapa = "descricao"
        return msgs + ["O que deve aparecer na descrição da nota?"]
    s.etapa = "confirmacao"
    sv = d["servico"]
    return msgs + [f"Confira o pedido:\nQuem emite: {s.empresa.razao_social}\n"
                   f"Quem recebe: {d['tomador_nome']} ({_documento(d['tomador_documento']) or 'fora do Brasil'})\n"
                   f"{f'Serviço: {sv.nome}' + chr(10) if sv else ''}Valor: {_reais(d['valor'])}\nDescrição: {d['descricao']}\n\n"
                   "Responda Confirmar ou Corrigir."]
