from fastapi.testclient import TestClient

from app.main import app


def test_status_informa_modo(monkeypatch):
    monkeypatch.setenv("MODO_SIMULADO", "sim")
    r = TestClient(app).get("/status").json()
    assert r["ambiente"] == "producao_restrita" and r["simulado"] is True


def test_lista_todos_os_pedidos(pedido, monkeypatch):
    monkeypatch.setenv("MODO_SIMULADO", "sim")
    c = TestClient(app)
    corpo = pedido.model_dump(mode="json", exclude={"numero_dps"})
    pid = c.post("/pedidos", json=corpo).json()["id"]
    c.post(f"/pedidos/{pid}/devolver", json={"motivo": "valor errado"})
    lista = c.get("/pedidos").json()
    assert any(p["id"] == pid and p["status"] == "devolvida" for p in lista)


def test_cors_para_o_painel_no_github_pages():
    r = TestClient(app).options(
        "/pedidos",
        headers={"Origin": "https://jcjcprimeiro.github.io", "Access-Control-Request-Method": "POST"},
    )
    assert r.headers.get("access-control-allow-origin") == "https://jcjcprimeiro.github.io"


def test_painel_servido_pela_api():
    c = TestClient(app)
    assert c.get("/", follow_redirects=False).headers["location"] == "/painel/painel.html"
