from decimal import Decimal

from app.dps import NS, id_dps, montar_dps


def test_id_dps_tem_45_caracteres(pedido):
    i = id_dps(pedido)
    assert len(i) == 45 and i.startswith("DPS5208707212345678000190")


def test_dps_em_teste(pedido):
    xml = montar_dps(pedido, tp_amb="2")
    assert xml.findtext(f".//{{{NS}}}tpAmb") == "2"
    assert xml.findtext(f".//{{{NS}}}vServ") == "4800.00"
    assert xml.find(f".//{{{NS}}}toma/{{{NS}}}CNPJ").text == "45987321000108"


def test_hora_de_emissao_com_folga(pedido):
    from datetime import datetime, timedelta

    from app.dps import BRT
    xml = montar_dps(pedido, tp_amb="2")
    folga = datetime.now(BRT) - datetime.fromisoformat(xml.findtext(f".//{{{NS}}}dhEmi"))
    assert timedelta(seconds=30) < folga < timedelta(minutes=3)


def test_regra_do_simples(pedido):
    """ME/EPP: regApTribSN e pTotTribSN; indTotTrib é recusado (erro E0712) e o IBS/CBS é opcional em 2026."""
    pedido.prestador.regime, pedido.prestador.aliquota_simples = "simples_nacional", Decimal("6")
    xml = montar_dps(pedido, tp_amb="2")
    t = lambda nome: xml.findtext(f".//{{{NS}}}{nome}")  # noqa: E731
    assert (t("opSimpNac"), t("regApTribSN"), t("pTotTribSN"), t("indTotTrib")) == ("3", "1", "6.00", None)
    assert xml.find(f".//{{{NS}}}IBSCBS") is None
    pedido.prestador.regime = "mei"
    xml = montar_dps(pedido, tp_amb="2")
    assert t("opSimpNac") == "2" and t("pTotTribSN") is None
    pedido.prestador.regime = "presumido"
    xml = montar_dps(pedido, tp_amb="2")
    assert t("opSimpNac") == "1" and xml.find(f".//{{{NS}}}IBSCBS") is not None
