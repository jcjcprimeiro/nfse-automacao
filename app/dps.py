"""Monta o XML da DPS (Declaração de Prestação de Serviço) no leiaute nacional.

Leiaute simplificado: cobre o caso comum (prestador CNPJ, tomador CPF/CNPJ,
ISS no município do prestador). Antes de ir para produção, valide contra o XSD
oficial vigente (DPS 1.01 em produção; 1.02 da NT 009 na homologação).
"""
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from lxml import etree

from .modelos import Pedido

NS = "http://www.sped.fazenda.gov.br/nfse"
VERSAO = "1.01"
BRT = timezone(timedelta(hours=-3))


def so_digitos(s: str) -> str:
    return re.sub(r"\D", "", s)


def id_dps(p: Pedido) -> str:
    cnpj = so_digitos(p.prestador.cnpj)
    # DPS + cLocEmi(7) + tipo inscrição(1: 1=CPF, 2=CNPJ) + inscrição(14) + série(5) + nDPS(15)
    return f"DPS{p.prestador.municipio_ibge}2{cnpj.zfill(14)}{p.serie_dps.zfill(5)}{str(p.numero_dps).zfill(15)}"


def _sub(pai, tag, texto=None, **attrs):
    el = etree.SubElement(pai, f"{{{NS}}}{tag}", **attrs)
    if texto is not None:
        el.text = str(texto)
    return el


def _dec(v: Decimal) -> str:
    return f"{Decimal(v):.2f}"


def montar_dps(p: Pedido, tp_amb: str, agora: datetime | None = None) -> etree._Element:
    if p.numero_dps is None:
        raise ValueError("Pedido sem número de DPS")
    # Um minuto de folga: a Sefin recusa DPS com hora no futuro, e o relógio do computador pode estar adiantado.
    agora = agora or datetime.now(BRT) - timedelta(minutes=1)
    raiz = etree.Element(f"{{{NS}}}DPS", nsmap={None: NS}, versao=VERSAO)
    inf = _sub(raiz, "infDPS", Id=id_dps(p))
    _sub(inf, "tpAmb", tp_amb)
    _sub(inf, "dhEmi", agora.replace(microsecond=0).isoformat())
    _sub(inf, "verAplic", "nfse-automacao-0.1")
    _sub(inf, "serie", p.serie_dps)
    _sub(inf, "nDPS", p.numero_dps)
    _sub(inf, "dCompet", p.competencia.isoformat())
    _sub(inf, "tpEmit", "1")  # 1 = prestador
    _sub(inf, "cLocEmi", p.prestador.municipio_ibge)

    prest = _sub(inf, "prest")
    _sub(prest, "CNPJ", so_digitos(p.prestador.cnpj))
    if p.prestador.inscricao_municipal:
        _sub(prest, "IM", p.prestador.inscricao_municipal)
    reg = _sub(prest, "regTrib")
    me_epp = p.prestador.regime == "simples_nacional"
    simples = me_epp or p.prestador.regime == "mei"
    _sub(reg, "opSimpNac", "3" if me_epp else "2" if simples else "1")
    if me_epp:
        _sub(reg, "regApTribSN", "1")  # tributos federais e ISS apurados pelo Simples
    _sub(reg, "regEspTrib", "0")

    toma = _sub(inf, "toma")
    doc = so_digitos(p.tomador_documento)
    _sub(toma, "CNPJ" if len(doc) == 14 else "CPF", doc)
    _sub(toma, "xNome", p.tomador_nome)
    if p.tomador_email:
        _sub(toma, "email", p.tomador_email)

    serv = _sub(inf, "serv")
    loc = _sub(serv, "locPrest")
    _sub(loc, "cLocPrestacao", p.prestador.municipio_ibge)
    cserv = _sub(serv, "cServ")
    _sub(cserv, "cTribNac", p.servico.codigo_trib_nacional)
    _sub(cserv, "xDescServ", p.servico.descricao)

    val = _sub(inf, "valores")
    vsp = _sub(val, "vServPrest")
    _sub(vsp, "vServ", _dec(p.valor))
    trib = _sub(val, "trib")
    tmun = _sub(trib, "tribMun")
    _sub(tmun, "tribISSQN", "1")  # 1 = operação tributável
    _sub(tmun, "tpRetISSQN", "1")  # 1 = não retido
    if not simples and p.servico.aliquota_iss:
        _sub(tmun, "pAliq", _dec(p.servico.aliquota_iss))
    tot = _sub(trib, "totTrib")
    if me_epp:  # a Sefin recusa ME/EPP com indTotTrib (E0712): vai a alíquota efetiva do Simples
        _sub(tot, "pTotTribSN", _dec(p.prestador.aliquota_simples or 0))
    else:
        _sub(tot, "indTotTrib", "0")
    if simples:
        return raiz  # em 2026 o grupo IBS/CBS é opcional para o Simples. TODO: obrigatório em 2027 (NT 009)

    # Reforma Tributária (IBS/CBS). Em 2026 o destaque é informativo; a Sefin calcula
    # os valores a partir do CST e da classificação tributária. Confira os códigos na
    # NT 004 / NT 009 e na tabela cClassTrib antes de usar.
    ibscbs = _sub(inf, "IBSCBS")
    _sub(ibscbs, "finNFSe", "0")  # 0 = NFS-e regular
    _sub(ibscbs, "indFinal", "0")
    _sub(ibscbs, "cIndOp", "100301")  # TODO: código de indicador da operação conforme o serviço
    _sub(ibscbs, "indDest", "0")
    v = _sub(ibscbs, "valores")
    t = _sub(v, "trib")
    g = _sub(t, "gIBSCBS")
    _sub(g, "CST", "000")
    _sub(g, "cClassTrib", "000001")
    return raiz


def para_bytes(el: etree._Element) -> bytes:
    return etree.tostring(el, xml_declaration=True, encoding="UTF-8")
