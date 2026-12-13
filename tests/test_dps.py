from app.dps import NS, id_dps, montar_dps


def test_id_dps_tem_45_caracteres(pedido):
    i = id_dps(pedido)
    assert len(i) == 45 and i.startswith("DPS5208707212345678000190")


def test_dps_em_teste(pedido):
    xml = montar_dps(pedido, tp_amb="2")
    assert xml.findtext(f".//{{{NS}}}tpAmb") == "2"
    assert xml.findtext(f".//{{{NS}}}vServ") == "4800.00"
    assert xml.find(f".//{{{NS}}}toma/{{{NS}}}CNPJ").text == "45987321000108"
    assert xml.find(f".//{{{NS}}}IBSCBS") is not None
