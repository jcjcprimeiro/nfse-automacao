import base64
import gzip

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app
from app.sefin import empacotar


def test_empacotar_gzip_base64():
    corpo = empacotar(b"<DPS/>")
    assert gzip.decompress(base64.b64decode(corpo["dpsXmlGZipB64"])) == b"<DPS/>"


def test_producao_bloqueada(monkeypatch):
    monkeypatch.setenv("NFSE_AMBIENTE", "producao")
    monkeypatch.delenv("PERMITIR_PRODUCAO", raising=False)
    with pytest.raises(RuntimeError):
        config.carregar()


def test_pedido_aprovado_emite_simulado(pedido, monkeypatch):
    monkeypatch.setenv("MODO_SIMULADO", "sim")
    c = TestClient(app)
    corpo = pedido.model_dump(mode="json", exclude={"numero_dps"})
    pid = c.post("/pedidos", json=corpo).json()["id"]
    assert any(p["id"] == pid for p in c.get("/fila").json())
    r = c.post(f"/pedidos/{pid}/aprovar", json={"funcionario": "Ana"}).json()
    assert r["status"] == "emitida" and len(r["chave_acesso"]) == 50
