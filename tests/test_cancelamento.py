"""Cancelar uma nota: o que vai para o governo, o que volta e o que a equipe e o cliente veem."""
import base64
import gzip
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from lxml import etree

from app import cancelamento, config, fila, sefin
from app.assinatura import assinar
from app.dps import NS, para_bytes
from app.modelos import Status
from app.whatsapp import webhook
from tests.nota_autorizada import CHAVE as SO_NUMEROS
from tests.nota_autorizada import nfse
from tests.test_assinatura import _cert_teste, conferir
from tests.test_escritorio import CNPJ, EMPRESA, NOTA, TEL, a1, cli, enviadas  # noqa: F401

XSD = Path(__file__).parent / "xsd"
PEDIDO = etree.XMLSchema(etree.parse(XSD / "pedRegEvento_v1.02.xsd"))  # oficiais, gov.br/nfse
EVENTO = etree.XMLSchema(etree.parse(XSD / "evento_v1.02.xsd"))
CHAVE = SO_NUMEROS[:45] + "ABCD1"  # com letras, como as de verdade
AGORA = datetime(2026, 12, 29, 13, 41, tzinfo=timezone.utc)
PORQUE = "Valor digitado errado, vai sair outra nota."


def evento(pedido_xml: bytes) -> str:
    """O pedido dentro do envelope que o governo devolve."""
    dentro = pedido_xml.decode().split("?>", 1)[1].strip()
    return (f'<?xml version="1.0" encoding="utf-8"?><evento xmlns="{NS}" versao="1.02"><infEvento Id="EVT{CHAVE}101101001">'
            "<verAplic>SefinNac</verAplic><ambGer>2</ambGer><nSeqEvento>001</nSeqEvento><dhProc>2026-12-29T10:41:05-03:00</dhProc>"
            f"<nDFSe>77</nDFSe>{dentro}</infEvento></evento>")


def pacote(xml: str) -> str:
    return base64.b64encode(gzip.compress(xml.encode())).decode()


class Governo:
    """Sefin de mentira. respostas: None = aceita; código = recusa; número = erro HTTP; "caiu" = aceita e a resposta se perde."""
    def __init__(self):
        self.respostas, self.pedidos, self.evento, self.urls = [None], [], None, []
        self.consulta = lambda xml: {"eventos": [{"tipoEvento": "101101", "arquivoXml": pacote(xml)}]}

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.urls.append(f"{r.method} {r.url}")
        hora = {"date": "Tue, 29 Dec 2026 13:41:00 GMT"}
        if r.method == "GET":
            return httpx.Response(200, json=self.consulta(self.evento), headers=hora) if self.evento else httpx.Response(404, headers=hora)
        corpo = json.loads(r.content)
        assert list(corpo) == ["pedidoRegistroEventoXmlGZipB64"]
        xml = gzip.decompress(base64.b64decode(corpo["pedidoRegistroEventoXmlGZipB64"]))
        PEDIDO.assertValid(etree.fromstring(xml))
        self.pedidos.append(xml.decode())
        resposta = self.respostas.pop(0)
        if isinstance(resposta, int):
            return httpx.Response(resposta, json={"erro": []})
        if resposta and resposta != "caiu":
            return httpx.Response(400, json={"erro": [{"codigo": resposta, "descricao": "recusado"}]})
        self.evento = evento(xml)
        EVENTO.validate(etree.fromstring(self.evento.encode()))
        assert all("Signature" in e.message for e in EVENTO.error_log)  # só falta a assinatura do governo
        if resposta == "caiu":
            raise httpx.ReadTimeout("caiu")
        return httpx.Response(201, json={"tipoAmbiente": 1, "eventoXmlGZipB64": pacote(self.evento)})


@pytest.fixture
def governo(monkeypatch):
    g = Governo()

    class Cliente(sefin.ClienteSefin):
        def __init__(self, url, chave, cert):
            self.http = httpx.Client(base_url=url, transport=httpx.MockTransport(g))
    monkeypatch.setattr(cancelamento, "ClienteSefin", Cliente)
    return g


@pytest.fixture
def nota(cli, tmp_path, pedido):  # noqa: F811
    """Uma nota já emitida, pronta para cancelar."""
    def criar(ambiente="producao", **mudar):
        cli.post("/clientes", json=EMPRESA)
        cli.post("/certificados", json=a1(tmp_path))
        p = fila.PEDIDOS[cli.post("/notas", json=NOTA).json()["id"]]
        p.status, p.chave_acesso, p.ambiente, p.teste = Status.emitida, CHAVE, ambiente, ambiente != "producao"
        p.xml_nfse = nfse(pedido, "1")
        for k, v in mudar.items():
            setattr(p, k, v)
        fila.salvar(p)
        return p
    return criar


def pedir(cli, p, **mudar):  # noqa: F811
    return cli.post(f"/pedidos/{p.id}/cancelar", json={"funcionario": "Ana", "codigo": "1", "justificativa": PORQUE,
                                                      "confirmacao": "cancelar"} | mudar)


@pytest.mark.parametrize("algoritmo", ["sha256", "sha1"])
def test_pedido_no_formato_oficial_e_com_assinatura_certa(pedido, algoritmo):
    pedido.chave_acesso = CHAVE
    xml = para_bytes(assinar(cancelamento.montar(pedido, "2", "9", "Cliente desistiu & pediu <outra>", AGORA),
                             *_cert_teste(), algoritmo)).decode()
    PEDIDO.assertValid(etree.fromstring(xml.encode()))
    assert f'Id="PRE{CHAVE}101101"' in xml and "<dhEvento>2026-12-29T10:41:00-03:00</dhEvento>" in xml
    conferir(xml, "infPedReg", algoritmo)
    if pasta := os.getenv("ASSINADAS"):
        Path(pasta, f"cancelamento-{algoritmo}.xml").write_bytes(xml.encode())


def test_cancela_marca_o_pdf_e_avisa_o_cliente(cli, governo, nota, monkeypatch):  # noqa: F811
    from app import danfse
    marcas = []
    monkeypatch.setattr(danfse.Folha, "marca_dagua", lambda self, txt: marcas.append(txt))
    p = nota()
    r = pedir(cli, p)
    assert r.status_code == 200, r.text
    r = r.json()
    assert r["status"] == "cancelada" and r["motivo"] is None and r["tem_pdf"] and marcas == ["CANCELADA"]
    c = r["cancelamento"]
    assert (c["codigo"], c["justificativa"], c["por"]) == ("1", PORQUE, "Ana") and "<evento " in c["xml"]
    assert governo.urls[-1] == f"POST https://sefin.nfse.gov.br/v2/nfse/{CHAVE}/eventos"
    xml, = governo.pedidos
    assert "<tpAmb>1</tpAmb>" in xml and f"<CNPJAutor>{CNPJ}</CNPJAutor>" in xml and "<cMotivo>1</cMotivo>" in xml
    assert "<dhEvento>2026-12-29T10:39:00-03:00</dhEvento>" in xml  # relógio do governo, com folga
    texto, documento = enviadas()
    assert "foi cancelada" in texto[2] and "R$ 1.500,00" in texto[2] and documento == ("documento", TEL, f"NFS-e-{p.id}-CANCELADA.pdf")
    assert pedir(cli, p).status_code == 409 and len(governo.pedidos) == 1


def test_nota_de_teste_cancela_no_ambiente_de_teste_sem_avisar(cli, governo, nota):  # noqa: F811
    p = nota("producao_restrita")
    assert pedir(cli, p).json()["status"] == "cancelada"
    assert "producaorestrita" in governo.urls[0] and "<tpAmb>2</tpAmb>" in governo.pedidos[0] and enviadas() == []
    assert cli.get("/configuracao").json()["notas_testadas"] == 1  # cancelar o teste não tranca a emissão valendo


def test_nota_simulada_nao_vai_ao_governo(cli, governo, nota):  # noqa: F811
    assert pedir(cli, nota("simulado")).json()["status"] == "cancelada" and governo.urls == []


@pytest.mark.parametrize("erro", [{"justificativa": "curta"}, {"justificativa": " " * 30}, {"confirmacao": "sim"}, {"codigo": "3"}])
def test_precisa_de_motivo_e_confirmacao(cli, governo, nota, erro):  # noqa: F811
    p = nota()
    assert pedir(cli, p, **erro).status_code == 422 and p.status == Status.emitida and governo.urls == []


def test_prazo_da_prefeitura_vencido_diz_o_que_fazer(cli, governo, nota):  # noqa: F811
    governo.respostas = ["E0822"]
    p = nota()
    r = pedir(cli, p)
    assert r.status_code == 502 and "continua valendo" in r.json()["detail"] and "análise fiscal" in r.json()["detail"]
    assert p.status == Status.emitida and "E0822" in p.motivo and p.cancelamento is None and enviadas() == []


def test_resposta_perdida_e_conferida_na_hora(cli, governo, nota):  # noqa: F811
    governo.respostas = ["caiu"]
    assert pedir(cli, nota()).json()["status"] == "cancelada" and len(governo.pedidos) == 1


def test_erro_do_governo_fica_em_duvida_e_a_nova_tentativa_descobre(cli, governo, nota):  # noqa: F811
    governo.respostas = [500]
    p = nota()
    assert pedir(cli, p).status_code == 502 and p.status == Status.emitida and "não confirmou" in p.motivo and "erro 500" in p.motivo
    governo.evento = evento(governo.pedidos[0].encode())  # tinha passado
    assert pedir(cli, p).json()["status"] == "cancelada" and p.motivo is None and len(governo.pedidos) == 1


def test_ja_cancelada_em_outro_lugar(cli, governo, nota):  # noqa: F811
    governo.respostas = ["E0840"]
    p = nota()
    assert "E0840" in pedir(cli, p).json()["detail"] and p.status == Status.emitida  # outro registro na nota impede
    assert pedir(cli, p, no_portal=True).json()["cancelamento"]["no_portal"] and len(governo.pedidos) == 1


def test_assinatura_e_hora_recusadas_tentam_de_novo(cli, governo, nota):  # noqa: F811
    governo.respostas = ["E0714", "E1843", None]
    assert pedir(cli, nota()).json()["status"] == "cancelada"
    assert ["rsa-sha256" in x for x in governo.pedidos] == [True, False, False]
    assert "T10:26:00-03:00</dhEvento>" in governo.pedidos[2]


def test_so_acredita_no_evento_desta_nota(pedido):
    pedido.chave_acesso = CHAVE
    xml = evento(para_bytes(cancelamento.montar(pedido, "1", "1", PORQUE, AGORA)))
    assert sefin.achar_cancelamento({"a": [1, None, {"b": pacote(xml)}]}, CHAVE) == xml == sefin.achar_cancelamento([xml], CHAVE)
    for outro in ({"a": pacote(xml.replace(CHAVE, "9" * 50))}, {"a": pacote("<evento/>")}, {"a": "H4sIlixo"}, {"a": "<x"}, {}, "", None):
        assert sefin.achar_cancelamento(outro, CHAVE) is None


def test_nota_do_portal(cli, governo, nota):  # noqa: F811
    p = nota(ambiente=None, teste=False, xml_nfse=None, chave_acesso=None)
    assert pedir(cli, p).status_code == 409
    assert pedir(cli, p, no_portal=True, avisar=False).json()["status"] == "cancelada" and governo.urls == [] == enviadas()
    p = nota(ambiente=None, teste=False, xml_nfse=None)
    assert pedir(cli, p).json()["status"] == "cancelada" and "sefin.nfse.gov.br/v2" in governo.urls[0]
    assert [m[0] for m in enviadas()] == ["texto"]  # sem PDF com a marca, vai só a mensagem


def test_sem_certificado_e_aviso_que_falha(cli, governo, nota, monkeypatch):  # noqa: F811
    p = nota()

    def falha(*a):
        raise RuntimeError("fora do ar")
    monkeypatch.setattr(webhook.canal(), "enviar_texto", falha)
    assert pedir(cli, p).json()["aviso_falhou"] and p.status == Status.cancelada
    p = nota()
    for arq in Path(os.environ["CERT_A1_PASTA"]).iterdir():
        arq.unlink()
    assert "não encontrado" in pedir(cli, p).json()["detail"] and p.status == Status.emitida
