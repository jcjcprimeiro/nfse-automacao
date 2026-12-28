"""O que a equipe faz no painel: configurar, cadastrar clientes e certificados, emitir."""
import base64
import json

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient

from app import arquivos, cadastro, configuracao, fila
from app.certificados import CofreCertificados
from app.main import app
from app.whatsapp import conversa, webhook
from app.whatsapp.canais import CanalMemoria
from tests.test_certificados import _pfx

CNPJ, TEL = "11222333000181", "5511988887777"
EMPRESA = {"telefone": "(11) 98888-7777", "cnpj": "11.222.333/0001-81", "razao_social": "Padaria Teste Ltda",
           "municipio_ibge": "3550308", "regime": "simples_nacional", "aliquota_simples": "6,00"}
NOTA = {"telefone": TEL, "cnpj": CNPJ, "tomador_documento": "529.982.247-25", "tomador_nome": "Maria da Silva",
        "servico": "170101", "descricao": "Consultoria de dezembro", "valor": "1500.00", "competencia": "2026-12-28"}


@pytest.fixture
def cli(tmp_path, monkeypatch):
    for k in ("PAINEL_SENHA", "ZAPI_INSTANCIA", "ZAPI_TOKEN", "ZAPI_SECRET_KEY", "AVISO_EQUIPE", "PAINEL_EQUIPE", "SERIE_DPS",
              "NFSE_AMBIENTE", "PERMITIR_PRODUCAO", "ZAPI_WEBHOOK_ID", "ZAPI_WEBHOOK_TOKEN", "WHATSAPP_CANAL", "WHATSAPP_MODO"):
        monkeypatch.setenv(k, "x")  # registra o valor de antes: a configuração muda o ambiente de verdade
        monkeypatch.delenv(k)
    monkeypatch.setenv("PAINEL_MODO", "escritorio")
    monkeypatch.setenv("EMISSAO_MODO", "manual")
    monkeypatch.setenv("MODO_SIMULADO", "nao")
    monkeypatch.setenv("CERT_A1_PASTA", str(tmp_path / "certificados"))
    monkeypatch.setenv("CLIENTES_ARQUIVO", str(tmp_path / "clientes.json"))
    monkeypatch.setenv("SERVICOS_ARQUIVO", str(tmp_path / "servicos.json"))
    monkeypatch.setenv("DADOS_ARQUIVO", str(tmp_path / "pedidos.db"))
    monkeypatch.setattr(configuracao, "ENV", tmp_path / ".env")
    monkeypatch.setattr(cadastro, "EMPRESAS_POR_TELEFONE", {})
    monkeypatch.setattr(cadastro, "SERVICOS", dict(cadastro.SERVICOS))
    monkeypatch.setattr(cadastro, "_lido_em", 0)
    (tmp_path / "clientes.json").write_text("[]")
    fila.abrir(":memory:")
    webhook.usar_canal(CanalMemoria())
    conversa.SESSOES.clear()
    return TestClient(app)


def a1(tmp_path, cnpj=CNPJ, senha="1234"):
    _pfx(tmp_path, "novo", cnpj, senha=senha)
    return {"arquivo_b64": base64.b64encode((tmp_path / "novo.pfx").read_bytes()).decode(), "senha": senha, "cnpj": CNPJ}


def enviadas():
    return webhook.canal().enviadas


def test_cadastra_edita_e_remove_cliente(cli):
    assert cli.post("/clientes", json=EMPRESA).status_code == 200
    c, = cli.get("/clientes").json()
    assert c["telefone"] == TEL and c["aliquota_simples"] == "6.00" and c["certificado"] is None
    r = cli.post("/clientes", json=EMPRESA | {"cnpj": "00.000.000/0001-91", "telefone": "11 8888-7777"})
    assert r.status_code == 422 and "Padaria Teste" in r.json()["detail"]  # mesmo celular, sem o nono dígito
    novo = EMPRESA | {"telefone": "11 96666-5555", "antes": {"telefone": TEL, "cnpj": CNPJ}}
    assert cli.post("/clientes", json=novo).status_code == 200
    assert not cadastro.empresas_do_telefone(TEL) and cadastro.empresas_do_telefone("5511966665555")
    assert cli.post("/clientes/remover", json={"telefone": "5511966665555", "cnpj": CNPJ}).status_code == 200
    assert cli.get("/clientes").json() == []


@pytest.mark.parametrize("erro", [{"cnpj": "11.222.333/0001-82"}, {"telefone": "123"}, {"municipio_ibge": ""},
                                  {"regime": "outro"}, {"aliquota_simples": "seis"}, {"razao_social": " "}])
def test_recusa_cadastro_errado(cli, erro):
    assert cli.post("/clientes", json=EMPRESA | erro).status_code == 422
    assert cli.get("/clientes").json() == []


def test_celular_cadastrado_no_painel_ja_pede_nota(cli):
    cli.post("/clientes", json=EMPRESA)
    empresas = cadastro.empresas_do_telefone(TEL)
    assert "em nome de Padaria Teste Ltda, CNPJ 11.222.333/0001-81" in conversa.responder(TEL, "emitir nota fiscal", empresas)[0]
    assert "que emite a nota" in conversa.responder(TEL, "11222333000181", empresas)[0]  # tomador é outra empresa
    assert "razão social" in conversa.responder(TEL, "529.982.247-25", empresas)[0]


def test_guarda_certificado_e_nunca_devolve_a_senha(cli, tmp_path):
    cli.post("/clientes", json=EMPRESA)
    errado = cli.post("/certificados", json=a1(tmp_path) | {"senha": "outra"})
    assert errado.status_code == 422 and "enha" in errado.json()["detail"]
    outro = cli.post("/certificados", json=a1(tmp_path, cnpj="00000000000191"))
    assert outro.status_code == 422 and "00000000000191" in outro.json()["detail"]
    r = cli.post("/certificados", json=a1(tmp_path, senha="Segredo#1"))
    assert r.status_code == 200 and r.json()["cnpj"] == CNPJ
    assert CofreCertificados.do_ambiente().carregar(CNPJ)
    assert cli.get("/clientes").json()[0]["certificado"]["situacao"] == "ok"
    assert "Segredo#1" not in cli.get("/clientes").text + cli.get("/configuracao").text + r.text


def test_configura_whatsapp_e_senha(cli, tmp_path, monkeypatch):
    chaves = {"canal": "CANAL123", "token": "TOKEN1234", "secreta": "sk_12345678"}
    assert cli.post("/configuracao/whatsapp", json=chaves).status_code == 409  # senha primeiro
    assert cli.post("/configuracao/senha", json={"nova": "curta"}).status_code == 422
    assert cli.post("/configuracao/senha", json={"nova": "Aspas' e #1"}).status_code == 200
    assert cli.get("/configuracao").status_code == 401
    cli.auth = ("equipe", "Aspas' e #1")
    monkeypatch.setattr(configuracao, "conferir_chaves", lambda cfg: "a Z-API não aceitou a Secret Key")
    assert cli.post("/configuracao/whatsapp", json=chaves).status_code == 422
    monkeypatch.setattr(configuracao, "conferir_chaves", lambda cfg: None)
    r = cli.post("/configuracao/whatsapp", json=chaves)
    assert r.json()["whatsapp"] == {"configurado": True, "canal_final": "L123"} and "sk_" not in r.text
    env = dotenv_values(tmp_path / ".env")
    assert env["PAINEL_SENHA"] == "Aspas' e #1" and env["ZAPI_SECRET_KEY"] == "sk_12345678" and env["ZAPI_WEBHOOK_TOKEN"]


def test_configura_so_no_proprio_computador(cli, monkeypatch):
    monkeypatch.setenv("PAINEL_SENHA", "senha-boa")
    cli.auth = ("equipe", "senha-boa")
    fora = {"cf-connecting-ip": "1.2.3.4"}
    for rota in ("/configuracao/senha", "/configuracao/whatsapp", "/configuracao/emissao", "/certificados"):
        assert cli.post(rota, json={}, headers=fora).status_code == 403
    assert cli.get("/pedidos", headers=fora).status_code == 200
    assert cli.post("/clientes", json=EMPRESA, headers={"origin": "https://outro.site"}).status_code == 403


def test_equipe_e_servicos_valem_na_hora(cli, tmp_path):
    assert cli.get("/status").json()["equipe"] == ["Equipe"]
    r = cli.post("/configuracao/equipe", json={"nomes": ["Ana", " José "], "aviso": "11 97777-6666"})
    assert r.json()["equipe"] and cli.get("/status").json()["equipe"] == ["Ana", "José"]
    assert cli.post("/clientes", json=EMPRESA | {"telefone": "11 97777-6666"}).status_code == 422
    r = cli.post("/configuracao/servicos", json={"servicos": [{"codigo": "01.07.01", "descricao": "Suporte técnico"}]})
    assert r.status_code == 200 and list(cadastro.SERVICOS) == ["010701"]
    assert json.loads((tmp_path / "servicos.json").read_text(encoding="utf-8"))[0]["descricao"] == "Suporte técnico"
    assert cli.post("/configuracao/servicos", json={"servicos": []}).status_code == 422


def test_nota_do_painel_registrada_a_mao_chega_ao_cliente(cli):
    cli.post("/clientes", json=EMPRESA)
    p = cli.post("/notas", json=NOTA).json()
    assert p["status"] == "aguardando_aprovacao" and p["origem"] == "painel" and p["telefone_whatsapp"] == TEL
    pdf = base64.b64encode(b"%PDF-1.4 nota").decode()
    r = cli.post(f"/pedidos/{p['id']}/registrar", json={"funcionario": "Ana", "chave": "3" * 50, "pdf_b64": pdf})
    assert r.json()["status"] == "emitida" and r.json()["tem_pdf"]
    texto, documento = enviadas()
    assert "3" * 50 in texto[2] and "Maria da Silva" in texto[2]
    assert documento[0] == "documento" and arquivos.ler_pdf(p["id"]) == b"%PDF-1.4 nota"
    assert cli.get(f"/pedidos/{p['id']}/pdf").content == b"%PDF-1.4 nota"


@pytest.mark.parametrize("erro, codigo", [({"tomador_documento": CNPJ}, 422), ({"tomador_documento": "1"}, 422),
                                          ({"valor": "0"}, 422), ({"descricao": " "}, 422), ({"cnpj": "1"}, 404)])
def test_nota_do_painel_recusa_dado_errado(cli, erro, codigo):
    cli.post("/clientes", json=EMPRESA)
    assert cli.post("/notas", json=NOTA | erro).status_code == codigo
    assert not fila.PEDIDOS


class SefinFalsa:
    """Aceita a nota na segunda vez: na primeira, a internet cai depois do envio."""
    enviados: list = []
    ja_saiu: str | None = None

    def __init__(self, url, chave, cert):
        self.url = url

    def chave_da_dps(self, id):
        return SefinFalsa.ja_saiu

    def consultar(self, chave):
        return {"chave": chave, "xml": "<NFSe/>", "bruto": {}}

    def emitir(self, xml):
        import httpx
        SefinFalsa.enviados.append((self.url, xml))
        SefinFalsa.ja_saiu = "9" * 50
        raise httpx.ReadTimeout("caiu")


def test_aprovar_acha_o_a1_emite_em_teste_e_nao_duplica(cli, tmp_path, monkeypatch):
    from app import sefin
    monkeypatch.setattr(sefin, "ClienteSefin", SefinFalsa)
    SefinFalsa.enviados, SefinFalsa.ja_saiu = [], None
    cli.post("/clientes", json=EMPRESA)
    assert cli.post("/configuracao/emissao", json={"modo": "producao", "confirmacao": "VALENDO"}).status_code == 409
    assert cli.post("/configuracao/emissao", json={"modo": "teste"}).json()["emissao"] == "teste"
    id = cli.post("/notas", json=NOTA).json()["id"]
    p = cli.post(f"/pedidos/{id}/aprovar", json={"funcionario": "Ana"}).json()
    assert p["status"] == "erro" and "ertificado" in p["motivo"]
    cli.post("/certificados", json=a1(tmp_path))
    p = cli.post(f"/pedidos/{id}/aprovar", json={"funcionario": "Ana"}).json()
    assert p["status"] == "erro" and "Tentar de novo" in p["motivo"]
    n = p["numero_dps"], p["serie_dps"]
    p = cli.post(f"/pedidos/{id}/aprovar", json={"funcionario": "Ana"}).json()
    assert p["status"] == "emitida" and p["teste"] and p["chave_acesso"] == "9" * 50
    assert (p["numero_dps"], p["serie_dps"]) == n and 10000 <= int(n[1]) <= 49999
    (url, xml), = SefinFalsa.enviados  # uma nota só
    assert "producaorestrita" in url and b"Signature" in xml and b"<tpAmb>2</tpAmb>" in xml
    assert enviadas() == []  # teste da equipe não chega ao cliente
    assert cli.post("/configuracao/emissao", json={"modo": "producao"}).status_code == 422
    r = cli.post("/configuracao/emissao", json={"modo": "producao", "confirmacao": "valendo"})
    assert r.json()["emissao"] == "producao"
