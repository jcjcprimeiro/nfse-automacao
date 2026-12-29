from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from app import tabelas
from app.dps import BRT, NS, conferir, id_dps, montar_dps, para_bytes, texto
from app.modelos import Endereco, Retencoes, Servico

ESQUEMA = etree.XMLSchema(etree.parse(Path(__file__).parent / "xsd" / "DPS_v1.02.xsd"))  # oficial, gov.br/nfse
ENDERECO = Endereco(cep="06700-000", municipio_ibge="3513009", logradouro="Rua das Flores – Bloco “A”", numero="10",
                    complemento="Sala 2", bairro="Centro")


def valido(p):
    """Volta do texto, como a Sefin lê, e confere no esquema oficial (o erro de lá seria E1235)."""
    xml = etree.fromstring(para_bytes(montar_dps(p, tp_amb="2")))
    ESQUEMA.assertValid(xml)
    return lambda nome: xml.findtext(f".//{{{NS}}}{nome}")


@pytest.fixture
def fisio(pedido):
    """Empresa do Simples com um só serviço, como a do primeiro teste na Excelência."""
    pedido.prestador.regime, pedido.prestador.aliquota_simples = "simples_nacional", Decimal("6")
    pedido.prestador.municipio_ibge = "3513009"
    pedido.servico = Servico(codigo_trib_nacional="040802", nbs="123019200", descricao="Sessões de fisioterapia")
    return pedido


def test_id_dps_tem_45_caracteres(pedido):
    i = id_dps(pedido)
    assert len(i) == 45 and i.startswith("DPS5208707212345678000190")


def test_nota_simples_passa_no_esquema(fisio):
    t = valido(fisio)
    assert (t("tpAmb"), t("vServ"), t("cTribNac"), t("cNBS")) == ("2", "4800.00", "040802", "123019200")
    assert (t("cLocEmi"), t("cLocPrestacao"), t("tpRetISSQN"), t("pAliq")) == ("3513009", "3513009", "1", None)
    assert conferir(fisio) is None


def test_nota_completa_passa_no_esquema(fisio):
    fisio.tomador_endereco, fisio.tomador_email, fisio.tomador_telefone = ENDERECO, "contato@exemplo.com.br", "1144445555"
    fisio.tomador_im, fisio.municipio_prestacao = "12345", "3550308"
    fisio.desconto_incondicionado, fisio.desconto_condicionado = Decimal("10"), Decimal("5.5")
    fisio.retencoes = Retencoes(iss=True, aliquota_iss=Decimal("2.01"), inss=Decimal("11"), irrf=Decimal("7.2"),
                                contribuicoes=Decimal("22.32"))
    fisio.info_complementar, fisio.documento_tecnico = "Contrato 12\n\nParcela 1 de 3 • obrigado", "ART 99"
    fisio.servico.descricao = "Sessões de fisioterapia \n\n 10 sessões"
    fisio.documento_referencia, fisio.pedido_compra = "Contrato 12", "OC-7"
    t = valido(fisio)
    assert (t("cLocPrestacao"), t("cMun"), t("CEP"), t("xLgr")) == ("3550308", "3513009", "06700000", 'Rua das Flores - Bloco "A"')
    assert (t("tpRetISSQN"), t("pAliq"), t("vRetCP"), t("vRetIRRF"), t("vRetCSLL")) == ("2", "2.01", "11.00", "7.20", "22.32")
    assert (t("vDescIncond"), t("vDescCond"), t("xPed"), t("idDocTec")) == ("10.00", "5.50", "OC-7", "ART 99")
    assert t("xInfComp") == "Contrato 12 Parcela 1 de 3 - obrigado"
    assert t("xDescServ") == "Sessões de fisioterapia\n10 sessões"
    assert conferir(fisio) is None


def test_nota_assinada_passa_no_esquema(fisio):
    from app.assinatura import assinar_dps

    from .test_assinatura import _cert_teste
    ESQUEMA.assertValid(etree.fromstring(para_bytes(assinar_dps(montar_dps(fisio, "2"), *_cert_teste()))))


def test_texto_colado_do_word_nao_quebra_a_nota():
    assert texto("  Consulta – “avulsa”… 👍 \n R$ 10 ", 100) == 'Consulta - "avulsa"... R$ 10'
    assert texto("a" * 300, 150) == "a" * 150


def test_servico_de_amanha_nao_vai_para_o_governo(fisio):
    fisio.competencia = datetime.now(BRT).date()
    assert conferir(fisio) is None
    fisio.competencia += timedelta(days=1)
    assert "futuro" in conferir(fisio)


def test_regra_do_simples(fisio):
    """ME/EPP: regApTribSN e pTotTribSN; indTotTrib é recusado (erro E0712) e o IBS/CBS é opcional em 2026."""
    t = valido(fisio)
    assert (t("opSimpNac"), t("regApTribSN"), t("pTotTribSN"), t("indTotTrib"), t("CST")) == ("3", "1", "6.00", None, None)
    fisio.prestador.regime = "mei"
    t = valido(fisio)
    assert (t("opSimpNac"), t("pTotTribSN"), t("indTotTrib")) == ("2", None, "0")
    fisio.prestador.regime = "presumido"
    t = valido(fisio)
    assert (t("opSimpNac"), t("CST"), t("cClassTrib")) == ("1", "000", "000001")


@pytest.mark.parametrize("muda, falta", [
    (lambda p: setattr(p.prestador, "aliquota_simples", None), "alíquota efetiva do Simples"),
    (lambda p: setattr(p.servico, "codigo_trib_nacional", ""), "escolher o serviço"),
    (lambda p: setattr(p.servico, "codigo_trib_nacional", "070202"), "dados da obra"),
    (lambda p: setattr(p.servico, "codigo_trib_nacional", "170501"), "cidade de quem recebe"),
    (lambda p: setattr(p, "retencoes", Retencoes(iss=True, aliquota_iss=Decimal("2"))), "endereço de quem recebe"),
    (lambda p: setattr(p, "retencoes", Retencoes(iss=True, aliquota_iss=Decimal("6"))), "1,80% a 5,00%"),
])
def test_avisa_antes_de_enviar(fisio, muda, falta):
    muda(fisio)
    assert falta in conferir(fisio)


def test_iss_retido_so_por_empresa(fisio):
    fisio.tomador_documento, fisio.retencoes = "52998224725", Retencoes(iss=True, aliquota_iss=Decimal("2"))
    assert "é uma empresa" in conferir(fisio)


def test_tabelas_oficiais():
    f = tabelas.servico("040802")
    assert f["nome"] == "Fisioterapia" and f["nbs"][0] == ["123019200", "Serviços de fisioterapia"]
    assert tabelas.cidade("3513009") == "Cotia/SP" and tabelas.ibge("São Paulo", "SP") == "3550308"
    assert tabelas.sugerir(["Atividades de fisioterapia"]) == ["040802"]
    assert all(len(s["codigo"]) == 6 and all(len(n[0]) == 9 for n in s["nbs"]) for s in tabelas.servicos())
    assert all(tabelas.servico(c) for _, codigos in tabelas.PARECIDOS for c in codigos)
