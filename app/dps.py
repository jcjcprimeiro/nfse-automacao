"""Monta o XML da DPS (Declaração de Prestação de Serviço) no leiaute nacional 1.02 (NT 009).

Cobre o prestador com CNPJ, no Brasil, com operação tributável ou exportação de serviço. Obra, evento, imunidade e
benefício municipal ficam de fora: conferir() avisa antes. O esquema oficial está em tests/xsd e os testes validam contra ele.
"""
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from lxml import etree

from . import tabelas
from .modelos import ComercioExterior, Pedido

NS = "http://www.sped.fazenda.gov.br/nfse"
VERSAO = "1.02"
BRT = timezone(timedelta(hours=-3))
# O esquema só aceita letras até ÿ. O que o teclado ou o Word trocam sozinhos volta ao sinal comum.
TROCAS = str.maketrans({"–": "-", "—": "-", "‑": "-", "“": '"', "”": '"', "‘": "'", "’": "'", "…": "...", "•": "-",
                        "\u00a0": " ", "\u00ad": None, "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ı": "i", "œ": "oe", "Œ": "OE"})


def so_digitos(s: str) -> str:
    return re.sub(r"\D", "", s)


def texto(s: str, limite: int, linhas: bool = False) -> str:
    s = unicodedata.normalize("NFC", s).translate(TROCAS)
    s = "".join(ch if ch <= "ÿ" else unicodedata.normalize("NFKD", ch) for ch in s)  # š, ő e outras de fora viram s, o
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


def no_exterior(p: Pedido) -> bool:
    return bool(p.tomador_endereco and p.tomador_endereco.pais)


def pode_reter_iss(p: Pedido) -> bool:
    """Só faz sentido perguntar do ISS retido quando quem recebe é empresa no Brasil e quem emite não é MEI."""
    exportacao = p.exterior and p.exterior.exportacao
    empresa = len(so_digitos(p.tomador_documento)) == 14 and not no_exterior(p)
    return empresa and p.prestador.regime != "mei" and not exportacao


def conferir_campos(p: Pedido) -> str | None:
    if p.competencia > datetime.now(BRT).date():
        return "A data do serviço está no futuro. O governo só aceita até o dia de hoje."
    if p.prestador.regime == "simples_nacional" and not p.prestador.aliquota_simples:
        return "Falta a alíquota efetiva do Simples desta empresa."
    if not p.tomador_documento and not p.tomador_sem_nif:
        return "Faltam os dados de quem recebe a nota: o número fiscal e o endereço no exterior."
    r = p.retencoes
    if p.prestador.regime == "mei" and (r.iss or r.inss or r.irrf or r.contribuicoes):
        return "MEI não tem imposto retido na nota. Tire as retenções."
    if no_exterior(p) and (r.iss or r.inss or r.irrf or r.contribuicoes):
        return "Quem está fora do Brasil não retém imposto brasileiro. Tire as retenções."
    if r.iss and p.exterior and p.exterior.exportacao:
        return "Exportação de serviço não tem ISS, então não há o que reter."
    if r.iss and not pode_reter_iss(p):
        return "O ISS só pode ser retido quando quem recebe a nota é uma empresa."
    if r.iss is None and pode_reter_iss(p):
        return "Falta responder se o ISS é retido por quem recebe."
    if r.iss and not Decimal("1.8") <= (r.aliquota_iss or 0) <= 5:
        return "Com ISS retido, preencha a alíquota do ISS, de 1,80% a 5,00%."
    if (r.inss or 0) + (r.irrf or 0) + (r.contribuicoes or 0) >= p.valor:
        return "As retenções passam do valor do serviço."
    iss_do_tomador = (tabelas.servico(p.servico.codigo_trib_nacional) or {}).get("iss_do_tomador")
    if not p.tomador_endereco and (r.iss or iss_do_tomador):
        return ("Com ISS retido, preencha o endereço de quem recebe." if r.iss else
                "Neste serviço o ISS é da cidade de quem recebe: preencha o endereço dele.")
    return _conferir_exterior(p) if no_exterior(p) or p.pais_prestacao else None


def _conferir_exterior(p: Pedido) -> str | None:
    """Regras do Anexo I do leiaute e da planilha de cenários de exportação que vem com ele."""
    x, s, e = p.exterior, tabelas.servico(p.servico.codigo_trib_nacional) or {}, p.tomador_endereco
    if not p.servico.nbs:
        return "Nota com o exterior precisa da NBS. Escolha o tipo do serviço na lista."
    if e and e.pais and not all(texto(v, 60) for v in (p.tomador_nome, e.cidade, e.estado, e.logradouro, e.numero, e.bairro)):
        return "O governo só aceita letras do nosso alfabeto. Escreva o nome e o endereço de quem recebe com elas."
    if not x:
        return "Falta a parte de comércio exterior desta nota."
    if s.get("iss_no_local") and x.exportacao != bool(p.pais_prestacao):
        return ("Neste serviço vale o lugar onde ele foi prestado. Como foi fora do Brasil, o governo só aceita como exportação."
                if p.pais_prestacao else
                "Neste serviço o ISS é da cidade onde ele foi prestado. Como foi no Brasil, o governo não aceita como exportação.")
    if s.get("iss_do_tomador") and no_exterior(p) and p.pais_prestacao and not x.exportacao:
        return "Neste serviço, com o cliente e a prestação fora do Brasil, o governo só aceita como exportação."
    if x.exportacao and not p.pais_prestacao and not x.pais_resultado:
        return "Diga em que país ficou o resultado do serviço."
    if x.bens == "2" and len(x.duimp) != 15:
        return "O número da DUIMP tem 15 letras e números."
    if x.bens == "3" and len(x.due) != 14:
        return "O número da DU-E tem 14 letras e números."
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
    e, doc = p.tomador_endereco, p.tomador_documento
    if not no_exterior(p):
        doc = so_digitos(doc)
        _sub(toma, "CNPJ" if len(doc) == 14 else "CPF", doc)
    elif doc:
        _sub(toma, "NIF", doc)
    else:
        _sub(toma, "cNaoNIF", p.tomador_sem_nif)
    _se(toma, "IM", p.tomador_im)
    _sub(toma, "xNome", texto(p.tomador_nome, 150))
    if e:
        end = _sub(toma, "end")
        if e.pais:
            ext = _sub(end, "endExt")
            _sub(ext, "cPais", e.pais)
            _sub(ext, "cEndPost", texto(e.cep, 11))
            _sub(ext, "xCidade", texto(e.cidade, 60))
            _sub(ext, "xEstProvReg", texto(e.estado, 60))
        else:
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
    onde = _sub(serv, "locPrest")
    if p.pais_prestacao:
        _sub(onde, "cPaisPrestacao", p.pais_prestacao)
    else:
        _sub(onde, "cLocPrestacao", p.municipio_prestacao or p.prestador.municipio_ibge)
    cserv = _sub(serv, "cServ")
    _sub(cserv, "cTribNac", p.servico.codigo_trib_nacional)
    _se(cserv, "cNBS", p.servico.nbs)
    _sub(cserv, "xDescServ", texto(p.servico.descricao, 2000, linhas=True))
    if p.exterior:
        _comercio_exterior(serv, p.exterior)
    extras = {"idDocTec": texto(p.documento_tecnico, 40), "docRef": texto(p.documento_referencia, 255),
              "xPed": texto(p.pedido_compra, 60), "xInfComp": texto(p.info_complementar, 2000)}  # o esquema recusa quebra de linha aqui
    if any(extras.values()):
        info = _sub(serv, "infoCompl")
        for tag, valor in extras.items():
            _se(info, tag, valor)


def _comercio_exterior(serv, x: ComercioExterior) -> None:
    com = _sub(serv, "comExt")
    _sub(com, "mdPrestacao", x.modo)
    _sub(com, "vincPrest", x.vinculo)
    _sub(com, "tpMoeda", x.moeda)
    _se(com, "nFatura", x.fatura)
    _sub(com, "vFatura", _dec(x.valor_moeda))
    _sub(com, "mecAFComexP", x.apoio_prestador)
    _sub(com, "mecAFComexT", x.apoio_tomador)
    _sub(com, "movTempBens", x.bens)
    _se(com, "nDUIMP", x.bens == "2" and x.duimp)
    _se(com, "nDUE", x.bens == "3" and x.due)
    _sub(com, "mdic", "1" if x.mdic else "0")
    _se(com, "nContCambio", x.contrato_cambio)


def _valores(inf, p: Pedido, me_epp: bool, simples: bool) -> None:
    val, r, x = _sub(inf, "valores"), p.retencoes, p.exterior
    _sub(_sub(val, "vServPrest"), "vServ", _dec(p.valor))
    if p.desconto_incondicionado or p.desconto_condicionado:
        desc = _sub(val, "vDescCondIncond")
        _se_dec(desc, "vDescIncond", p.desconto_incondicionado)
        _se_dec(desc, "vDescCond", p.desconto_condicionado)
    trib = _sub(val, "trib")
    tmun = _sub(trib, "tribMun")
    exportacao = bool(x and x.exportacao)
    _sub(tmun, "tribISSQN", "3" if exportacao else "1")  # 1 = operação tributável; 3 = exportação de serviço
    if exportacao and not p.pais_prestacao:  # prestado lá fora, o país já está no local da prestação (E0591)
        _sub(tmun, "cPaisResult", x.pais_resultado)
    _sub(tmun, "tpRetISSQN", "2" if r.iss else "1")  # 1 = não retido; 2 = retido por quem recebe
    if r.iss:  # no Simples a alíquota do ISS só pode ir na nota quando ele é retido
        _sub(tmun, "pAliq", _dec(r.aliquota_iss or 0))
    elif not simples and not exportacao:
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
