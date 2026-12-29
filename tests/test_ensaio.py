import json

import httpx

import ensaio

CFG = {"ZAPI_INSTANCIA": "INST", "ZAPI_TOKEN": "TOK", "ZAPI_SECRET_KEY": "SEC"}


def test_telefone():
    assert ensaio.telefone("(11) 98888-7777") == "5511988887777"
    assert ensaio.telefone("+55 11 98888-7777") == "5511988887777"
    assert ensaio.telefone("98888-7777") is None


def test_env_e_simulado():
    env = ensaio.montar_env("a", "b", "c")
    assert "MODO_SIMULADO=sim" in env and "PERMITIR_PRODUCAO=nao" in env and "ZAPI_SECRET_KEY=c\n" in env


def test_cadastra_e_depois_atualiza_webhook(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("A=1\n")
    monkeypatch.setattr(ensaio, "ENV", env)
    vistos = []

    def z(r):
        vistos.append(r)
        return httpx.Response(201 if r.method == "POST" else 200, json={"id": "W1"})
    http = httpx.Client(transport=httpx.MockTransport(z))
    assert ensaio.cadastrar_webhook(CFG, "https://x/y", http) is None
    assert env.read_text() == "A=1\nZAPI_WEBHOOK_ID='W1'\n"
    assert ensaio.cadastrar_webhook({**CFG, "ZAPI_WEBHOOK_ID": "W1"}, "https://x/z", http) is None
    assert [(r.method, str(r.url)) for r in vistos] == [
        ("POST", "https://api.omni.z-api.io/v1/channels/INST/webhooks"),
        ("PATCH", "https://api.omni.z-api.io/v1/channels/INST/webhooks/W1")]
    assert vistos[0].headers["authorization"] == "Bearer SEC"
    assert json.loads(vistos[0].content) == {
        "url": "https://x/y", "events": ["MESSAGE_RECEIVED"], "payloadFormat": "Z_API"}


def test_webhook_recusado_explica():
    t = httpx.MockTransport(lambda r: httpx.Response(403, text="null not allowed"))
    assert "null not allowed" in ensaio.cadastrar_webhook(CFG, "https://x", httpx.Client(transport=t))


def test_espera_o_endereco_do_tunel(monkeypatch):
    respostas = ["a Z-API respondeu 400: the host must resolve only to public addresses", None]
    monkeypatch.setattr(ensaio, "cadastrar_webhook", lambda cfg, url: respostas.pop(0))
    assert ensaio.cadastrar_com_espera(CFG, "https://x", pausa=0) is None
    respostas[:] = ["a Z-API respondeu 401: chave", None]
    assert "401" in ensaio.cadastrar_com_espera(CFG, "https://x", pausa=0)
    assert len(respostas) == 1


def test_inclui_outro_celular_sem_perder_o_primeiro(tmp_path, monkeypatch):
    monkeypatch.setattr(ensaio, "CLIENTES", tmp_path / "clientes.json")
    ensaio.gravar_clientes([ensaio.cliente_teste("5511988887777")])
    monkeypatch.setattr("builtins.input", lambda _: "(11) 97777-6666")
    ensaio.incluir_celular()
    ensaio.incluir_celular()
    from app import cadastro
    monkeypatch.setattr(cadastro, "EMPRESAS_POR_TELEFONE", {})
    cadastro.carregar_arquivo(str(ensaio.CLIENTES))
    assert len(json.loads(ensaio.CLIENTES.read_text())) == 2
    assert cadastro.empresas_do_telefone("5511988887777") and cadastro.empresas_do_telefone("5511977776666")
