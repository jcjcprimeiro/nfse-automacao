"""O que a equipe faz no painel: configurar, cadastrar clientes e certificados, emitir."""
import base64

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient

from app import arquivos, cadastro, configuracao, fila
from app.certificados import CofreCertificados
from app.main import app
from app.modelos import Status
from app.whatsapp import conversa, webhook
from app.whatsapp.canais import CanalMemoria
from tests.test_certificados import _pfx

CNPJ, TEL = "11222333000181", "5511988887777"
EMPRESA = {"telefone": "(11) 98888-7777", "cnpj": "11.222.333/0001-81", "razao_social": "Padaria Teste Ltda",
           "municipio_ibge": "3550308", "regime": "simples_nacional", "aliquota_simples": "6,00",
           "servicos": [{"codigo": "04.08.02", "nbs": "1.2301.92.00"}]}
NOTA = {"telefone": TEL, "cnpj": CNPJ, "tomador_documento": "529.982.247-25", "tomador_nome": "Maria da Silva",
        "servico": "040802", "descricao": "Sessões de fisioterapia", "valor": "1500.00", "competencia": "2026-12-28"}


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
    assert c["cidade"] == "São Paulo/SP" and c["servicos"] == [{"codigo": "040802", "nome": "Fisioterapia", "nbs": "123019200"}]
    r = cli.post("/clientes", json=EMPRESA | {"cnpj": "00.000.000/0001-91", "telefone": "11 8888-7777"})
    assert r.status_code == 422 and "Padaria Teste" in r.json()["detail"]  # mesmo celular, sem o nono dígito
    novo = EMPRESA | {"telefone": "11 96666-5555", "antes": {"telefone": TEL, "cnpj": CNPJ}}
    assert cli.post("/clientes", json=novo).status_code == 200
    assert not cadastro.empresas_do_telefone(TEL) and cadastro.empresas_do_telefone("5511966665555")
    assert cli.post("/clientes/remover", json={"telefone": "5511966665555", "cnpj": CNPJ}).status_code == 200
    assert cli.get("/clientes").json() == []


@pytest.mark.parametrize("erro", [{"cnpj": "11.222.333/0001-82"}, {"telefone": "123"}, {"municipio_ibge": ""},
                                  {"regime": "outro"}, {"aliquota_simples": "seis"}, {"razao_social": " "},
                                  {"aliquota_simples": ""}, {"servicos": []}, {"servicos": [{"codigo": "123456"}]},
                                  {"servicos": [{"codigo": "040802", "nbs": "12"}]}])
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


def test_equipe_vale_na_hora(cli):
    assert cli.get("/status").json()["equipe"] == ["Equipe"]
    r = cli.post("/configuracao/equipe", json={"nomes": ["Ana", " José "], "aviso": "11 97777-6666"})
    assert r.json()["equipe"] and cli.get("/status").json()["equipe"] == ["Ana", "José"]
    assert cli.post("/clientes", json=EMPRESA | {"telefone": "11 97777-6666"}).status_code == 422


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
                                          ({"valor": "0"}, 422), ({"descricao": " "}, 422), ({"cnpj": "1"}, 404),
                                          ({"servico": ""}, 422), ({"servico": "999999"}, 422), ({"nbs": "1"}, 422),
                                          ({"municipio_prestacao": "1234567"}, 422), ({"desconto_condicionado": "1500"}, 422),
                                          ({"tomador_endereco": {"cep": "1", "municipio_ibge": "3550308", "logradouro": "Rua A",
                                                                 "numero": "1", "bairro": "Sé"}}, 422),
                                          ({"retencoes": {"iss": True, "aliquota_iss": "2"}}, 422),
                                          ({"retencoes": {"inss": "1500"}}, 422)])
def test_nota_do_painel_recusa_dado_errado(cli, erro, codigo):
    cli.post("/clientes", json=EMPRESA)
    assert cli.post("/notas", json=NOTA | erro).status_code == codigo
    assert not fila.PEDIDOS


def antigo(cli, tel="5511944443333", cnpj="00000000000191"):
    """Cliente cadastrado antes desta versão: sem serviço e sem alíquota."""
    lista = cadastro.listar_clientes()
    cadastro._gravar([*lista, {"telefone": tel, "cnpj": cnpj, "razao_social": "Clínica Antiga", "municipio_ibge": "3513009"}])
    return {"telefone": tel, "cnpj": cnpj}


def test_cliente_antigo_completa_na_propria_nota(cli):
    """O que aconteceu no primeiro teste: saiu "Consultoria" para uma fisioterapia e não havia onde pôr a alíquota."""
    quem = antigo(cli)
    r = cli.post("/notas", json=NOTA | quem)
    assert r.status_code == 422 and "alíquota efetiva do Simples" in r.json()["detail"]
    assert cli.get("/clientes").json()[0]["servicos"] == []  # recusou: nada foi salvo
    p = cli.post("/notas", json=NOTA | quem | {"aliquota_simples": "6,00", "nbs": "123019200"}).json()
    assert p["servico"]["nome"] == "Fisioterapia" and p["prestador"]["aliquota_simples"] == "6.00"
    assert p["cidade_prestacao"] == "Cotia/SP"
    c, = cli.get("/clientes").json()
    assert c["aliquota_simples"] == "6.00" and c["servicos"] == [{"codigo": "040802", "nome": "Fisioterapia", "nbs": "123019200"}]


@pytest.mark.parametrize("nbs,sai", [({}, "123019200"), ({"nbs": ""}, ""), ({"nbs": "123019300"}, "123019300")])
def test_nbs_da_nota_e_a_que_a_equipe_escolheu(cli, nbs, sai):
    """A do cadastro só entra quando a nota não diz nada sobre a NBS."""
    assert cli.post("/clientes", json=EMPRESA).json()["servicos"][0]["nbs"] == "123019200"
    assert cli.post("/notas", json={k: v for k, v in NOTA.items() if k != "nbs"} | nbs).json()["servico"]["nbs"] == sai


def test_cliente_sem_servico_pede_pelo_whatsapp_e_a_equipe_completa(cli):
    quem = antigo(cli)
    empresas = cadastro.empresas_do_telefone(quem["telefone"])
    falas = ("emitir nota", "529.982.247-25", "Maria da Silva", "150", "Sessões de dezembro")
    respostas = [conversa.responder(quem["telefone"], f, empresas)[-1] for f in falas]
    assert not any("onsultoria" in r or "Qual serviço" in r for r in respostas) and "Confira o pedido" in respostas[-1]
    conversa.responder(quem["telefone"], "confirmar", empresas)
    p, = cli.get("/pedidos").json()
    cli.post("/configuracao/emissao", json={"modo": "teste"})
    r = cli.post(f"/pedidos/{p['id']}/aprovar", json={"funcionario": "Ana"})
    assert r.status_code == 409 and "escolher o serviço" in r.json()["detail"]
    novo = NOTA | quem | {"aliquota_simples": "6", "valor": "150"}
    p = cli.post(f"/pedidos/{p['id']}/editar", json=novo).json()
    assert p["origem"] == "whatsapp" and p["servico"]["codigo_trib_nacional"] == "040802" and p["telefone_whatsapp"]


def test_corrige_pedido_com_erro(cli, tmp_path):
    cli.post("/clientes", json=EMPRESA)
    cli.post("/configuracao/emissao", json={"modo": "teste"})
    id = cli.post("/notas", json=NOTA).json()["id"]
    p = cli.post(f"/pedidos/{id}/aprovar", json={"funcionario": "Ana"}).json()  # sem certificado
    assert p["status"] == "erro"
    p2 = cli.post(f"/pedidos/{id}/editar", json=NOTA | {"valor": "200", "info_complementar": "Contrato 1"}).json()
    assert p2["status"] == "aguardando_aprovacao" and p2["valor"] == "200" and not p2["motivo"] and not p2["aprovado_por"]
    assert (p2["id"], p2["numero_dps"], p2["serie_dps"], p2["criado_em"]) == (id, p["numero_dps"], p["serie_dps"], p["criado_em"])
    fila.PEDIDOS[id].status = Status.emitida
    assert cli.post(f"/pedidos/{id}/editar", json=NOTA).status_code == 409


def test_consulta_cep_e_tabelas(cli, monkeypatch):
    achado = {"logradouro": "Rua A", "bairro": "Centro", "municipio": "Cotia", "uf": "SP", "municipio_ibge": ""}
    monkeypatch.setattr(configuracao, "consultar_cep", lambda cep: achado if cep == "06700000" else None)
    assert cli.get("/cep/06700-000").json() | {} == achado | {"municipio_ibge": "3513009", "cidade": "Cotia/SP"}
    assert cli.get("/cep/123").status_code == 404
    t = cli.get("/tabelas").json()
    assert len(t["servicos"]) > 300 and ["3513009", "Cotia/SP"] in t["municipios"]


class SefinFalsa:
    """Aceita a nota na segunda vez: na primeira, a internet cai depois do envio."""
    enviados: list = []
    ja_saiu: str | None = None
    hora = None
    xml = "<NFSe/>"

    def __init__(self, url, chave, cert):
        self.url = url

    def chave_da_dps(self, id):
        return SefinFalsa.ja_saiu

    def consultar(self, chave):
        return {"chave": chave, "xml": SefinFalsa.xml, "bruto": {}}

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
    r = cli.post(f"/pedidos/{id}/editar", json=NOTA | {"valor": "1"})
    assert r.status_code == 409 and "pode já ter saído" in r.json()["detail"]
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


@pytest.fixture
def valendo(cli, tmp_path, monkeypatch, pedido):
    """Aprova uma nota de verdade e devolve o pedido; o governo é de mentira."""
    from app import sefin
    from tests.nota_autorizada import nfse
    monkeypatch.setattr(sefin, "ClienteSefin", SefinFalsa)
    monkeypatch.setattr(SefinFalsa, "ja_saiu", "9" * 50)
    monkeypatch.setattr(SefinFalsa, "xml", nfse(pedido, "1"))

    def aprovar(**cliente):
        cli.post("/clientes", json=EMPRESA | cliente)
        cli.post("/certificados", json=a1(tmp_path))
        for k, v in {"EMISSAO_MODO": "automatica", "NFSE_AMBIENTE": "producao", "PERMITIR_PRODUCAO": "sim"}.items():
            monkeypatch.setenv(k, v)
        id = cli.post("/notas", json=NOTA).json()["id"]
        return cli.post(f"/pedidos/{id}/aprovar", json={"funcionario": "Ana"}).json()
    return aprovar


def test_nota_aprovada_vai_em_pdf_para_o_cliente(cli, valendo):
    p = valendo()
    assert p["status"] == "emitida" and not p["teste"] and p["tem_pdf"]
    texto, documento = enviadas()
    assert "equipe já envia" not in texto[2] and documento == ("documento", TEL, f"NFS-e-{p['id']}.pdf")  # só o PDF
    assert cli.get(f"/pedidos/{p['id']}/pdf").content.startswith(b"%PDF")
    assert cli.post(f"/pedidos/{p['id']}/pdf", json={}).status_code == 200  # manda de novo o que está guardado
    assert enviadas()[2] == documento


def test_cliente_que_usa_sistema_recebe_tambem_o_xml(cli, valendo):
    valendo(enviar_xml=True)
    assert [d[2].rsplit(".")[-1] for d in enviadas()[1:]] == ["pdf", "xml"]


def test_sem_pdf_a_nota_continua_valendo_e_a_equipe_manda_o_do_portal(cli, valendo, monkeypatch):
    monkeypatch.setattr(SefinFalsa, "xml", "<NFSe/>")
    p = valendo()
    assert p["status"] == "emitida" and not p["tem_pdf"] and not p["aviso_falhou"]
    (_, _, texto), = enviadas()
    assert "9" * 50 in texto and "equipe já envia o PDF" in texto
    assert cli.post(f"/pedidos/{p['id']}/pdf", json={}).status_code == 422


def test_chave_de_acesso_pode_ter_letras(cli):
    cli.post("/clientes", json=EMPRESA)
    id = cli.post("/notas", json=NOTA).json()["id"]
    registrar = lambda chave: cli.post(f"/pedidos/{id}/registrar", json={"funcionario": "Ana", "chave": chave})  # noqa: E731
    assert registrar("3" * 49).status_code == registrar("A" * 50).status_code == 422
    assert registrar("3" * 45 + " abcd1").json()["chave_acesso"] == "3" * 45 + "ABCD1"


FORA = {"tomador_documento": "12-3456789", "tomador_nome": "Acme Health Inc", "tomador_telefone": "+1 212 555 0100", "nbs": "123019200",
        "tomador_endereco": {"pais": "US", "cep": "NY 10001", "cidade": "New York", "estado": "New York", "logradouro": "5th Avenue",
                             "numero": "350", "bairro": "Manhattan"},
        "exterior": {"exportacao": True, "pais_resultado": "US", "valor_moeda": "900.50"}}


def test_nota_para_cliente_no_exterior(cli):
    cli.post("/clientes", json=EMPRESA)
    p = cli.post("/notas", json=NOTA | FORA).json()
    assert (p["tomador_documento"], p["tomador_telefone"], p["cidade_prestacao"]) == ("12-3456789", "12125550100", "São Paulo/SP")
    assert p["exterior"]["pais_resultado"] == "US" and p["retencoes"]["iss"] is None
    p = cli.post(f"/pedidos/{p['id']}/editar", json=NOTA | FORA | {"pais_prestacao": "PT", "tomador_documento": "", "tomador_sem_nif": "2"}).json()
    assert (p["pais_prestacao"], p["municipio_prestacao"], p["exterior"]["pais_resultado"], p["tomador_sem_nif"]) == ("PT", None, "", "2")
    p = cli.post(f"/pedidos/{p['id']}/editar", json=NOTA).json()  # voltou a ser uma nota comum
    assert (p["pais_prestacao"], p["exterior"], p["tomador_sem_nif"], p["tomador_endereco"]) == ("", None, "", None)


@pytest.mark.parametrize("erro, motivo", [
    ({"tomador_documento": ""}, "NIF"),
    ({"tomador_endereco": FORA["tomador_endereco"] | {"estado": " "}}, "incompleto"),
    ({"tomador_endereco": FORA["tomador_endereco"] | {"pais": "BR"}}, "incompleto"),
    ({"pais_prestacao": "XX"}, "lista"),
    ({"exterior": None}, "comércio exterior"),
    ({"exterior": FORA["exterior"] | {"moeda": "999"}}, "moeda"),
    ({"exterior": FORA["exterior"] | {"pais_resultado": ""}}, "em que país"),
    ({"retencoes": {"iss": True, "aliquota_iss": "2"}}, "não retém"),
])
def test_nota_para_o_exterior_recusa_dado_errado(cli, erro, motivo):
    cli.post("/clientes", json=EMPRESA)
    r = cli.post("/notas", json=NOTA | FORA | erro)
    assert r.status_code == 422 and motivo in r.json()["detail"]


def test_cliente_pede_nota_para_o_exterior_e_a_equipe_completa(cli):
    cli.post("/clientes", json=EMPRESA)
    for t in ("emitir nota", "ele é de fora do Brasil", "Acme Health Inc", "4800", "Sessões on-line"):
        ultima = conversa.responder(TEL, t, cadastro.empresas_do_telefone(TEL))[-1]
    assert "Acme Health Inc (fora do Brasil)" in ultima
    conversa.responder(TEL, "confirmar", cadastro.empresas_do_telefone(TEL))
    p, = cli.get("/pedidos").json()
    cli.post("/configuracao/emissao", json={"modo": "teste"})
    r = cli.post(f"/pedidos/{p['id']}/aprovar", json={"funcionario": "Ana"})
    assert r.status_code == 409 and "no exterior" in r.json()["detail"]
    assert cli.post(f"/pedidos/{p['id']}/editar", json=NOTA | FORA).json()["tomador_endereco"]["pais"] == "US"


def test_so_emite_depois_de_responder_do_iss_retido(cli, tmp_path, monkeypatch):
    cli.post("/clientes", json=EMPRESA)
    empresa = {"tomador_documento": "11.444.777/0001-61", "tomador_nome": "Clínica Vida Plena"}
    assert "ISS é retido" in cli.post("/notas", json=NOTA | empresa).json()["detail"]
    for t in ("emitir nota", "11.444.777/0001-61", "Clínica Vida Plena", "1500", "Sessões", "confirmar"):
        conversa.responder(TEL, t, cadastro.empresas_do_telefone(TEL))
    p, = cli.get("/pedidos").json()
    cli.post("/certificados", json=a1(tmp_path))
    cli.post("/configuracao/emissao", json={"modo": "teste"})
    monkeypatch.setattr("app.emissores.EmissorNacional.emitir", lambda self, p: {"chave": "1" * 50, "xml": "<x/>"})
    r = cli.post(f"/pedidos/{p['id']}/aprovar", json={"funcionario": "Ana"})
    assert r.status_code == 409 and "ISS é retido" in r.json()["detail"]
    r = cli.post(f"/pedidos/{p['id']}/aprovar", json={"funcionario": "Ana", "iss_nao_retido": True}).json()
    assert r["status"] == "emitida" and r["retencoes"]["iss"] is False
