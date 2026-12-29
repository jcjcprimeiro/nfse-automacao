"""Monta o XML da DPS (Declaração de Prestação de Serviço) no leiaute nacional 1.02 (NT 009).

Cobre o prestador com CNPJ, no Brasil, com operação tributável. Obra, evento, exportação, imunidade e benefício
municipal ficam de fora: conferir() avisa antes. O esquema oficial está em tests/xsd e os testes validam contra ele.
"""
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from lxml import etree

from . import tabelas
from .modelos import Pedido

NS = "http://www.sped.fazenda.gov.br/nfse"
VERSAO = "1.02"
BRT = timezone(timedelta(hours=-3))
# O esquema só aceita letras até ÿ. O que o teclado ou o Word trocam sozinhos volta ao sinal comum.
TROCAS = str.maketrans({"–": "-", "—": "-", "‑": "-", "“": '"', "”": '"', "‘": "'", "’": "'", "…": "...", "•": "-",
                        "\u00a0": " ", "\u00ad": None})


def so_digitos(s: str) -> str:
    return re.sub(r"\D", "", s)


def texto(s: str, limite: int, linhas: bool = False) -> str:
    s = unicodedata.normalize("NFC", s).translate(TROCAS)
    s = "".join(ch for ch in s if ch in "\n\t" or " " <= ch <= "~" or "¡" <= ch <= "ÿ")
    s = re.sub(r"[ \t]*\n\s*", "\n", re.sub(r"[ \t]+", " ", s)) if linhas else re.sub(r"\s+", " ", s)
    return s.strip()[:limite].strip()


def id_dps(p: Pedido) -> str:
    cnpj = so_digitos(p.prestador.cnpj)
    # DPS + cLocEmi(7) + tipo inscrição(1: 1=CPF, 2=CNPJ) + inscrição(14) + série(5) + nDPS(15)
    return f"DPS{p.prestador.municipio_ibge}2{cnpj.zfill(14)}{p.serie_dps.zfill(5)}{str(p.numero_dps).zfill(15)}"


def conferir(p: Pedido) -> str | None:
    """O que a NFS-e Nacional recusaria, dito antes de enviar. None = pode ir."""
    s = tabelas.servico(p.servico.codigo_trib_nacional)
    if not s:
        return "Falta escolher o serviço desta nota."
    if s.get("extra"):
        return (f"O serviço {s['codigo']} pede também os dados {'da obra' if s['extra'] == 'obra' else 'do evento'}, que este "
                "painel ainda não preenche. Emita no Emissor Nacional e clique em Emiti no portal.")
    return conferir_campos(p)


def conferir_campos(p: Pedido) -> str | None:
    if p.competencia > datetime.now(BRT).date():
        return "A data do serviço está no futuro. O governo só aceita até o dia de hoje."
    if p.prestador.regime == "simples_nacional" and not p.prestador.aliquota_simples:
        return "Falta a alíquota efetiva do Simples desta empresa."
    r, empresa = p.retencoes, len(so_digitos(p.tomador_documento)) == 14
    if p.prestador.regime == "mei" and (r.iss or r.inss or r.irrf or r.contribuicoes):
        return "MEI não tem imposto retido na nota. Tire as retenções."
    if r.iss and not empresa:
        return "O ISS só pode ser retido quando quem recebe a nota é uma empresa."
    if r.iss and not Decimal("1.8") <= (r.aliquota_iss or 0) <= 5:
        return "Com ISS retido, preencha a alíquota do ISS, de 1,80% a 5,00%."
    if (r.inss or 0) + (r.irrf or 0) + (r.contribuicoes or 0) >= p.valor:
        return "As retenções passam do valor do serviço."
    iss_do_tomador = (tabelas.servico(p.servico.codigo_trib_nacional) or {}).get("iss_do_tomador")
    if not p.tomador_endereco and (r.iss or iss_do_tomador):
        return ("Com ISS retido, preencha o endereço de quem recebe." if r.iss else
                "Neste serviço o ISS é da cidade de quem recebe: preencha o endereço dele.")
    return None


def _sub(pai, tag, valor=None, **attrs):
    el = etree.SubElement(pai, f"{{{NS}}}{tag}", **attrs)
    if valor is not None:
        el.text = str(valor)
    return el


def _se(pai, tag, valor) -> None:
    if valor:
        _sub(pai, tag, valor)


def _dec(v: Decimal) -> str:
    return f"{Decimal(v):.2f}"


def _se_dec(pai, tag, v: Decimal | None) -> None:
    if v:
        _sub(pai, tag, _dec(v))


def montar_dps(p: Pedido, tp_amb: str, agora: datetime | None = None) -> etree._Element:
    if p.numero_dps is None:
        raise ValueError("Pedido sem número de DPS")
    agora = (agora or datetime.now(BRT)).astimezone(BRT)
    raiz = etree.Element(f"{{{NS}}}DPS", nsmap={None: NS}, versao=VERSAO)
    inf = _sub(raiz, "infDPS", Id=id_dps(p))
    _sub(inf, "tpAmb", tp_amb)
    _sub(inf, "dhEmi", agora.replace(microsecond=0).isoformat())
    _sub(inf, "verAplic", "nfse-automacao-0.2")
    _sub(inf, "serie", p.serie_dps)
    _sub(inf, "nDPS", p.numero_dps)
    _sub(inf, "dCompet", p.competencia.isoformat())
    _sub(inf, "tpEmit", "1")  # 1 = prestador
    _sub(inf, "finNFSe", "0")  # 0 = NFS-e regular
    _sub(inf, "cLocEmi", p.prestador.municipio_ibge)

    me_epp = p.prestador.regime == "simples_nacional"
    simples = me_epp or p.prestador.regime == "mei"
    _prestador(inf, p, me_epp, simples)
    _tomador(inf, p)
    _sub(inf, "indDest", "0")  # 0 = quem recebe a nota é quem usa o serviço
    _servico(inf, p)
    _valores(inf, p, me_epp, simples)
    if not simples:  # para o Simples o grupo IBS/CBS só passa a ser exigido em 2027
        _ibs_cbs(inf)
    return raiz


def _prestador(inf, p: Pedido, me_epp: bool, simples: bool) -> None:
    prest = _sub(inf, "prest")  # sem nome nem endereço: a Sefin recusa, porque já tem no CNPJ
    _sub(prest, "CNPJ", so_digitos(p.prestador.cnpj))
    _se(prest, "IM", p.prestador.inscricao_municipal)
    reg = _sub(prest, "regTrib")
    _sub(reg, "opSimpNac", "3" if me_epp else "2" if simples else "1")
    if me_epp:
        _sub(reg, "regApTribSN", "1")  # tributos federais e ISS apurados pelo Simples
    _sub(reg, "regEspTrib", "0")


def _tomador(inf, p: Pedido) -> None:
    toma = _sub(inf, "toma")
    doc = so_digitos(p.tomador_documento)
    _sub(toma, "CNPJ" if len(doc) == 14 else "CPF", doc)
    _se(toma, "IM", p.tomador_im)
    _sub(toma, "xNome", texto(p.tomador_nome, 150))
    if e := p.tomador_endereco:
        end = _sub(toma, "end")
        nac = _sub(end, "endNac")
        _sub(nac, "cMun", e.municipio_ibge)
        _sub(nac, "CEP", so_digitos(e.cep))
        _sub(end, "xLgr", texto(e.logradouro, 255))
        _sub(end, "nro", texto(e.numero, 60))
        _se(end, "xCpl", texto(e.complemento, 156))
        _sub(end, "xBairro", texto(e.bairro, 60))
    _se(toma, "fone", p.tomador_telefone)
    _se(toma, "email", p.tomador_email)


def _servico(inf, p: Pedido) -> None:
    serv = _sub(inf, "serv")
    _sub(_sub(serv, "locPrest"), "cLocPrestacao", p.municipio_prestacao or p.prestador.municipio_ibge)
    cserv = _sub(serv, "cServ")
    _sub(cserv, "cTribNac", p.servico.codigo_trib_nacional)
    _se(cserv, "cNBS", p.servico.nbs)
    _sub(cserv, "xDescServ", texto(p.servico.descricao, 2000, linhas=True))
    extras = {"idDocTec": texto(p.documento_tecnico, 40), "docRef": texto(p.documento_referencia, 255),
              "xPed": texto(p.pedido_compra, 60), "xInfComp": texto(p.info_complementar, 2000)}  # o esquema recusa quebra de linha aqui
    if any(extras.values()):
        info = _sub(serv, "infoCompl")
        for tag, valor in extras.items():
            _se(info, tag, valor)


def _valores(inf, p: Pedido, me_epp: bool, simples: bool) -> None:
    val, r = _sub(inf, "valores"), p.retencoes
    _sub(_sub(val, "vServPrest"), "vServ", _dec(p.valor))
    if p.desconto_incondicionado or p.desconto_condicionado:
        desc = _sub(val, "vDescCondIncond")
        _se_dec(desc, "vDescIncond", p.desconto_incondicionado)
        _se_dec(desc, "vDescCond", p.desconto_condicionado)
    trib = _sub(val, "trib")
    tmun = _sub(trib, "tribMun")
    _sub(tmun, "tribISSQN", "1")  # 1 = operação tributável
    _sub(tmun, "tpRetISSQN", "2" if r.iss else "1")  # 1 = não retido; 2 = retido por quem recebe
    if r.iss:  # no Simples a alíquota do ISS só pode ir na nota quando ele é retido
        _sub(tmun, "pAliq", _dec(r.aliquota_iss or 0))
    elif not simples:
        _se_dec(tmun, "pAliq", p.servico.aliquota_iss)
    if r.inss or r.irrf or r.contribuicoes:
        fed = _sub(trib, "tribFed")
        if r.contribuicoes:
            pc = _sub(fed, "piscofins")
            _sub(pc, "CST", "00")
            _sub(pc, "tpRetPisCofins", "3")  # PIS, COFINS e CSLL retidos, somados em vRetCSLL
        _se_dec(fed, "vRetCP", r.inss)
        _se_dec(fed, "vRetIRRF", r.irrf)
        _se_dec(fed, "vRetCSLL", r.contribuicoes)
    tot = _sub(trib, "totTrib")
    if me_epp:  # a Sefin recusa ME/EPP com indTotTrib (E0712): vai a alíquota efetiva do Simples
        _sub(tot, "pTotTribSN", _dec(p.prestador.aliquota_simples or 0))
    else:
        _sub(tot, "indTotTrib", "0")


def _ibs_cbs(inf) -> None:
    """Reforma Tributária. Em 2026 o destaque é informativo; a Sefin calcula a partir da classificação tributária.
    TODO: escolher cIndOp e cClassTrib pelo serviço (Anexo VIII) antes de emitir para empresa fora do Simples."""
    ibscbs = _sub(inf, "IBSCBS")
    _sub(ibscbs, "indFinal", "0")
    _sub(ibscbs, "cIndOp", "100301")
    trib = _sub(_sub(ibscbs, "valores"), "trib")
    _sub(trib, "CST", "000")
    _sub(trib, "cClassTrib", "000001")


def para_bytes(el: etree._Element) -> bytes:
    return etree.tostring(el, xml_declaration=True, encoding="UTF-8")
