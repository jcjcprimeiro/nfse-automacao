"""O PDF da nota: uma página, no modelo do governo, só com o que está no XML."""
import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from app import danfse
from app.dps import NS
from app.modelos import Retencoes
from tests.nota_autorizada import CHAVE, nfse
from tests.test_dps import ENDERECO, exterior, fisio  # noqa: F401

ESQUEMA = etree.XMLSchema(etree.parse(Path(__file__).parent / "xsd" / "NFSe_v1.02.xsd"))  # oficial, gov.br/nfse
IBS = ("<IBSCBS><cLocalidadeIncid>3513009</cLocalidadeIncid><xLocalidadeIncid>Cotia</xLocalidadeIncid><valores><vBC>4700.00</vBC>"
       "<uf><pIBSUF>0.10</pIBSUF><pAliqEfetUF>0.10</pAliqEfetUF></uf><mun><pIBSMun>0.00</pIBSMun><pAliqEfetMun>0.00</pAliqEfetMun></mun>"
       "<fed><pCBS>0.90</pCBS><pAliqEfetCBS>0.90</pAliqEfetCBS></fed></valores><totCIBS><vTotNF>4800.00</vTotNF>"
       "<gIBS><vIBSTot>4.70</vIBSTot><gIBSUFTot><vIBSUF>4.70</vIBSUF></gIBSUFTot><gIBSMunTot><vIBSMun>0.00</vIBSMun></gIBSMunTot></gIBS>"
       "<gCBS><vCBS>42.30</vCBS></gCBS></totCIBS></IBSCBS>")


@pytest.fixture
def escrito(monkeypatch):
    """Gera o PDF e devolve cada texto escrito nele, com a altura em centímetros a partir do alto da folha."""
    textos = []
    escreve = danfse.Folha.escreve

    def anota(self, x, y, txt, *resto, **opcoes):
        textos.append((y, txt))
        return escreve(self, x, y, txt, *resto, **opcoes)

    def gerar(xml):
        esquema = [e.message for e in ESQUEMA.error_log] if not ESQUEMA.validate(etree.fromstring(xml.encode())) else []
        assert all("Signature" in e for e in esquema), esquema  # no exemplo só falta a assinatura do governo
        textos.clear()
        monkeypatch.setattr(danfse.Folha, "escreve", anota)
        pdf = danfse.gerar(xml)
        assert pdf.startswith(b"%PDF") and pdf.count(b"/Type /Page\n") == 1
        assert max(y for y, _ in textos) < 29.5  # nada fora da folha
        if pasta := os.getenv("PDFS"):
            (Path(pasta) / f"{os.environ['PYTEST_CURRENT_TEST'].split('::')[1].split()[0]}.pdf").write_bytes(pdf)
        return [t for _, t in textos]
    return gerar


def test_nota_simples(escrito, fisio):  # noqa: F811
    t = escrito(nfse(fisio, "1"))
    for esperado in ("DANFSe v2.1", CHAVE, "42", "Município: Cotia / SP", "Tipo de Ambiente: Produção", "NFS-e Gerada", "Alfa Consultoria",
                     "12.345.678/0001-90", "29/12/2026 07:41:05", "29/12/2026 07:39:05", "01/12/2026", "3513009 / 06.700-000",
                     "Clínica Vida Plena Ltda", "45.987.321/0001-08", "04.08.02", "1.2301.92.00", "Cotia / SP / BR", "R$ 4.800,00",
                     "Sessões de fisioterapia", "Não Retido", "Alíquota no Simples Nacional: 6,00%", "SIMPLES NACIONAL",
                     "O DESTINATÁRIO É O PRÓPRIO TOMADOR/ADQUIRENTE DA OPERAÇÃO", "INTERMEDIÁRIO DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e"):
        assert esperado in t, esperado
    assert "NFS-e SEM VALIDADE JURÍDICA" not in t


def test_nota_de_teste_diz_que_nao_vale(escrito, fisio):  # noqa: F811
    assert "NFS-e SEM VALIDADE JURÍDICA" in escrito(nfse(fisio, "2"))


def test_nota_cheia_cabe_em_uma_pagina(escrito, fisio):  # noqa: F811
    fisio.tomador_endereco, fisio.tomador_email, fisio.tomador_telefone = ENDERECO, "contato@exemplo.com.br", "11944445555"
    fisio.retencoes = Retencoes(iss=True, aliquota_iss=Decimal("2.01"), inss=Decimal("11"), contribuicoes=Decimal("22.32"))
    fisio.desconto_incondicionado, fisio.documento_referencia = Decimal("10"), "Contrato 12"
    fisio.servico.descricao = "\n".join(f"Sessão {i} de fisioterapia com avaliação completa do paciente" for i in range(1, 34))
    fisio.info_complementar = "Observação do cliente. " * 86

    def com_intermediario(dps):
        toma = dps.find(f".//{{{NS}}}toma")
        outro = etree.fromstring(etree.tostring(toma))
        outro.tag = f"{{{NS}}}interm"
        dps.find(f".//{{{NS}}}indDest").addnext(outro)
    t = escrito(nfse(fisio, "1", mudar=com_intermediario, iss="<vBC>4790.00</vBC><pAliqAplic>2.01</pAliqAplic>"
                                                           "<vISSQN>96.28</vISSQN><vTotalRet>129.60</vTotalRet>"))
    assert "INTERMEDIÁRIO DA OPERAÇÃO" in t and "Retido pelo Tomador" in t and "PIS/COFINS/CSLL Retidos" in t
    assert 'Rua das Flores - Bloco "A", 10, Sala 2, Centro' in t and "(11) 94444-5555" in t and "R$ 129,60" in t
    assert any(x.endswith(" ...") for x in t)  # a descrição foi cortada, com aviso
    assert any("... | Doc. Ref.: Contrato 12" in x for x in t)  # a observação é cortada; o resto sai inteiro
    assert t[-1] == "Alíquota no Simples Nacional: 6,00%"


def test_fora_do_simples_mostra_ibs_e_cbs(escrito, pedido):
    pedido.prestador.regime, pedido.prestador.municipio_ibge, pedido.servico.nbs = "presumido", "3513009", "123019200"
    pedido.desconto_incondicionado, pedido.competencia = Decimal("10"), date(2026, 12, 29)
    t = escrito(nfse(pedido, "1", iss="<vBC>4790.00</vBC><pAliqAplic>2.00</pAliqAplic><vISSQN>95.80</vISSQN>", ibs=IBS))
    for esperado in ("000 / 000001", "100301 / 3513009 / Cotia / SP", "R$ 105,80", "0,10% / 0,00%", "R$ 42,30", "R$ 47,00", "Não Optante"):
        assert esperado in t, esperado
    assert "SIMPLES NACIONAL" not in t
    assert t[-1].startswith("Totais Aproximados dos Tributos cfe. Lei nº 12.741/2012: Federais: -")


def test_nota_para_o_exterior(escrito, fisio):  # noqa: F811
    exterior(fisio).tomador_documento = "12345678901"  # onze números, mas não é CPF
    t = escrito(nfse(fisio, "1"))
    for esperado in ("12345678901", "+12125550100", "Acme Health Inc", "New York / New York / US", "NY 10001", "Exportação de Serviço",
                     "5th Avenue, 350, Manhattan", "Cotia / SP / BR", "US", "Não Retido"):
        assert esperado in t, esperado
    assert "Estados Unidos / US" in escrito(nfse(exterior(fisio, onde="US"), "1"))


def test_recusa_o_que_nao_e_nota_autorizada(pedido):
    from app.dps import montar_dps, para_bytes
    with pytest.raises(ValueError):
        danfse.gerar(para_bytes(montar_dps(pedido, "2")))


def test_qr_code_tem_o_endereco_da_consulta(monkeypatch, fisio):  # noqa: F811
    lidos = []
    original = danfse.QrCodeWidget
    monkeypatch.setattr(danfse, "QrCodeWidget", lambda v, **k: lidos.append(v) or original(v, **k))
    danfse.gerar(nfse(fisio).encode())
    assert lidos == [f"https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave={CHAVE}"]


@pytest.mark.skipif(sys.platform != "win32", reason="as fontes que o modelo pede já vêm no Windows")
def test_usa_as_fontes_do_modelo(fisio):  # noqa: F811
    assert danfse.fontes() == ("Arial", "Arial-Bold", "MS-Sans")
    pdf = danfse.gerar(nfse(fisio))
    assert b"MicrosoftSansSerif" in pdf and b"Arial-BoldMT" in pdf


def test_nota_cancelada_leva_a_marca(escrito, fisio, monkeypatch):  # noqa: F811
    marcas = []
    monkeypatch.setattr(danfse.Folha, "marca_dagua", lambda self, txt: marcas.append(txt))
    escrito(nfse(fisio, "1"))
    assert marcas == []
    danfse.gerar(nfse(fisio, "1"), cancelada=True)
    assert marcas == ["CANCELADA"]


def test_cep_sem_o_zero_da_frente(fisio):  # noqa: F811
    """O governo devolveu assim o CEP de quem emitiu, na primeira nota de verdade."""
    xml = nfse(fisio, "1").replace("<CEP>06700000</CEP></enderNac>", "<CEP>6700000</CEP></enderNac>")
    assert danfse.Nota(xml).pessoa("prest")["ibge_cep"] == "3513009 / 06.700-000"
