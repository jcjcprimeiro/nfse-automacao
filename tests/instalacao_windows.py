"""Instala o robô num Windows limpo, do jeito que o escritório vai instalar, e confere se ele funciona.

    python tests/instalacao_windows.py <versao> painel    instala e configura tudo pelo painel (minutos)
    python tests/instalacao_windows.py <versao> tunel     e ainda recebe pedidos pela internet (até 1 hora)

Só em máquina de teste: instala e derruba programas. Usa o instalador publicado no GitHub, o túnel real
da Cloudflare e uma Z-API de mentira (tests/zapi_falsa.py). Precisa de httpx e cryptography.
"""
import base64
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_certificados import _pfx  # noqa: E402

VERSAO, PARTE = sys.argv[1:3]
FALSA = "http://127.0.0.1:8790"
PASTA = Path(os.environ["LOCALAPPDATA"]) / "RoboNotas"
PYTHON = PASTA / "python" / "python.exe"
DESKTOP = Path(os.environ["USERPROFILE"]) / "Desktop"
MESA = DESKTOP / "Robo de notas"
INICIAR = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/Robo de notas.lnk"
AMBIENTE = {**os.environ, "ROBO_VERSAO": VERSAO, "ZAPI_URL_API": FALSA, "ZAPI_URL_ENVIO": FALSA,
            "CNPJ_URL_API": FALSA}
# O terminal do GitHub é o PowerShell 7; sem isto, o PowerShell do Windows herdaria os módulos dele.
AMBIENTE = {k: v for k, v in AMBIENTE.items() if k.upper() != "PSMODULEPATH"}
COMANDO = f"irm https://raw.githubusercontent.com/jcjcprimeiro/nfse-automacao/{VERSAO}/windows/instalar.ps1 | iex"
CLIENTE = "5511988887777"
CNPJ = "11222333000181"
SENHA, SENHA_A1 = "Senha do painel #1", "Senha do A1 #2"


def passo(texto: str) -> None:
    print(f"\n=== {texto}", flush=True)


def instalar() -> None:
    """Sem ninguém para responder: qualquer pergunta trava, e o teste falha."""
    r = subprocess.run(["powershell", "-NoProfile", "-Command", COMANDO], env=AMBIENTE, stdin=subprocess.DEVNULL,
                       timeout=1200, check=False)
    assert r.returncode == 0, "a instalação falhou"
    assert ate(lambda: ligado() is not None, 90), "o painel não abriu"


def ligado() -> dict | None:
    try:
        r = httpx.get("http://127.0.0.1:8000/status", auth=("equipe", SENHA), timeout=10)
        return r.json() if r.status_code == 200 else None
    except httpx.HTTPError:
        return None


def ate(cond, segundos: float) -> bool:
    fim = time.monotonic() + segundos
    while time.monotonic() < fim:
        if cond():
            return True
        time.sleep(1)
    return False


def estado() -> dict:
    return httpx.get(f"{FALSA}/_estado", timeout=10).json()


def robo(comando: str) -> subprocess.CompletedProcess:
    r = subprocess.run([str(PYTHON), "robo.py", comando], cwd=PASTA, capture_output=True, encoding="utf-8",
                       env={**os.environ, "PYTHONUTF8": "1"})
    print(r.stdout, r.stderr, flush=True)
    return r


def dizer(texto: str, de: str = CLIENTE) -> bool:
    """Faz o papel da Z-API: entrega a mensagem do cliente no endereço público que o robô cadastrou."""
    corpo = {"phone": de, "fromMe": False, "isGroup": False, "messageId": os.urandom(8).hex(),
             "type": "ReceivedCallback", "text": {"message": texto}}
    try:
        return httpx.post(estado()["webhook"], json=corpo, timeout=30).status_code == 200
    except httpx.HTTPError as e:
        print("  ainda não:", type(e).__name__, e, flush=True)
        return False


def conversa(texto: str) -> list[dict]:
    antes = len(estado()["mensagens"])
    assert ate(lambda: dizer(texto), 180), "o endereço público não recebeu a mensagem"
    assert ate(lambda: len(estado()["mensagens"]) > antes, 30), "o robô não respondeu"
    time.sleep(1)
    novas = estado()["mensagens"][antes:]
    print(f"  cliente: {texto}\n  robô: {[m.get('message') for m in novas]}", flush=True)
    return novas


def processos(nome: str) -> list[int]:
    """Só os programas da pasta do robô."""
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Get-CimInstance Win32_Process -Filter \"Name='{nome}'\" | "
                        f"Where-Object {{ $_.ExecutablePath -like '{PASTA}*' }} | "
                        "ForEach-Object { \"$($_.ProcessId) $($_.CommandLine)\" }"],
                       capture_output=True, text=True)
    return [int(x.split()[0]) for x in r.stdout.splitlines()
            if x.strip() and (nome != "pythonw.exe" or x.rstrip().endswith("rodar"))]


def janelas_do_painel() -> bool:
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | ForEach-Object { $_.CommandLine }"],
                       capture_output=True, text=True)
    return "--app=http://localhost:8000/" in r.stdout


def pedir(painel: httpx.Client, rota: str, **dados) -> dict:
    r = painel.post(rota, json=dados)
    assert r.status_code == 200, f"{rota}: {r.status_code} {r.text}"
    return r.json()


def matar(pid: int) -> None:
    subprocess.run(["taskkill", "/F", "/PID", str(pid)], check=True)


def main() -> None:
    subprocess.Popen([sys.executable, str(Path(__file__).with_name("zapi_falsa.py")), "8790"])

    passo("Instala sem perguntar nada e abre o painel")
    instalar()
    assert (DESKTOP / "Notas Fiscais.lnk").exists() and len(list(MESA.glob("*.lnk"))) == 3 and INICIAR.exists()
    assert ate(lambda: janelas_do_painel(), 30), "a janela do painel não abriu"
    painel = httpx.Client(base_url="http://127.0.0.1:8000", auth=("equipe", SENHA), timeout=60)
    assert ate(lambda: "Configurações" in painel.get("/status").json()["robo"]["texto"], 30)

    passo("Configura tudo pelo painel")
    pedir(painel, "/configuracao/senha", nova=SENHA)
    assert httpx.get("http://127.0.0.1:8000/status").status_code == 401
    chaves = {"canal": "CANAL123", "token": "TOKEN1234"}
    r = painel.post("/configuracao/whatsapp", json=chaves | {"secreta": "pk_errada_123"})
    assert r.status_code == 422 and "Secret Key" in r.text, r.text
    pedir(painel, "/configuracao/whatsapp", **chaves, secreta="sk_teste_123")
    pedir(painel, "/configuracao/equipe", nomes=["Ana", "José"], aviso="11 97777-6666")
    st = painel.get("/status").json()
    assert st["equipe"] == ["Ana", "José"] and st["manual"], st

    passo("Cadastra o cliente com o certificado A1")
    empresa = painel.get(f"/cnpj/{CNPJ}").json()
    assert empresa["servicos_sugeridos"][0] == "040802" and empresa["endereco"]["cep"] == "01001000", empresa
    fisio, = [s for s in painel.get("/tabelas").json()["servicos"] if s["codigo"] == "040802"]
    pedir(painel, "/clientes", telefone="11 98888-7777", cnpj=CNPJ, razao_social=empresa["razao_social"],
          municipio_ibge=empresa["municipio_ibge"], aliquota_simples="6,00",
          servicos=[{"codigo": "040802", "nbs": fisio["nbs"][0][0]}])
    a1 = Path(os.environ["TEMP"])
    _pfx(a1, "a1", CNPJ, senha=SENHA_A1)
    pedir(painel, "/certificados", arquivo_b64=base64.b64encode((a1 / "a1.pfx").read_bytes()).decode(),
          senha=SENHA_A1, cnpj=CNPJ)
    assert painel.get("/clientes").json()[0]["certificado"]["situacao"] == "ok"
    guardado = (PASTA / "dados" / "certificados" / f"{CNPJ}.senha").read_text(encoding="utf-8")
    assert guardado.startswith("DPAPI:") and SENHA_A1 not in guardado, "a senha do A1 ficou aberta no disco"

    passo("Emite pelo painel e o cliente recebe no WhatsApp")
    p = pedir(painel, "/notas", telefone=CLIENTE, cnpj=CNPJ, tomador_documento="529.982.247-25",
              tomador_nome="Maria da Silva", servico="040802", descricao="Sessões de fisioterapia", valor="1500.00",
              competencia="2026-12-28")
    pdf = base64.b64encode(b"%PDF-1.4 teste").decode()
    assert p["servico"]["nome"] == "Fisioterapia", p
    p = pedir(painel, f"/pedidos/{p['id']}/registrar", funcionario="Ana", chave="3" * 50, pdf_b64=pdf)
    assert p["status"] == "emitida" and not p["aviso_falhou"], p
    texto, documento = estado()["mensagens"]
    assert "3" * 50 in texto["message"] and texto["phone"] == CLIENTE and "document" in str(documento), documento

    passo("Desliga, e o ícone da Área de Trabalho liga e abre de novo")
    assert robo("parar").returncode == 0
    assert ligado() is None
    os.startfile(DESKTOP / "Notas Fiscais.lnk")
    assert ate(lambda: ligado() is not None, 90), "o ícone não ligou o robô"

    passo("Instalar de novo só atualiza")
    antes = {n: (PASTA / n).read_text(encoding="utf-8") for n in ("clientes.json", ".env")}
    instalar()
    assert {n: (PASTA / n).read_text(encoding="utf-8") for n in antes} == antes
    assert ligado()["equipe"] == ["Ana", "José"] and len(painel.get("/pedidos").json()) == 1
    assert painel.get("/clientes").json()[0]["certificado"]["situacao"] == "ok"
    if PARTE == "painel":
        registro = (PASTA / "dados" / "robo.log").read_text(encoding="utf-8")
        assert not any(x in registro for x in (SENHA, SENHA_A1, "sk_teste_123", "TOKEN1234"))
        return passo("Tudo certo")

    passo("O robô fica pronto para receber pela internet")
    assert robo("esperar").returncode == 0

    passo("Cliente pede uma nota pelo endereço público")
    assert "em nome de CLINICA DE TESTE LTDA" in conversa("quero emitir nota")[0]["message"]
    for texto in ("529.982.247-25", "Maria da Silva", "1.500,00", "Sessões de dezembro"):
        conversa(texto)
    novas = conversa("Confirmar")
    assert any("Novo pedido de nota" in m["message"] and m["phone"] == "5511977776666" for m in novas), novas

    passo("Equipe registra a nota no painel e o cliente é avisado")
    pedido = max(painel.get("/pedidos").json(), key=lambda p: p["id"])
    assert pedido["tomador_nome"] == "Maria da Silva" and pedido["prestador"]["razao_social"] == "CLINICA DE TESTE LTDA"
    r = painel.post(f"/pedidos/{pedido['id']}/registrar", json={"funcionario": "José", "chave": "3" * 50})
    assert r.status_code == 200 and r.json()["status"] == "emitida", r.text
    assert "foi emitida" in estado()["mensagens"][-1]["message"]

    passo("Cliente novo vale sem reiniciar")
    lista = (PASTA / "clientes.json").read_text(encoding="utf-8")
    (PASTA / "clientes.json").write_text(lista.replace(CLIENTE, "5511966665555"), encoding="utf-8")
    antes = len(estado()["mensagens"])
    assert dizer("emitir nota", "5511966665555")
    assert ate(lambda: len(estado()["mensagens"]) > antes, 15), "o cliente novo não foi reconhecido"
    (PASTA / "clientes.json").write_text(lista, encoding="utf-8")

    passo("Quem não é cliente não recebe resposta")
    antes = len(estado()["mensagens"])
    assert dizer("emitir nota", "5511900000000")
    time.sleep(5)
    assert len(estado()["mensagens"]) == antes

    for nome, fazer in (("Atualizar", instalar), ("Derrubar o robô", lambda: matar(processos("pythonw.exe")[0]))):
        passo(f"{nome} não troca o endereço na internet")
        antes = estado()
        fazer()
        assert ate(lambda: estado()["cadastros"] > antes["cadastros"], 120), "não voltou"
        assert estado()["webhook"] == antes["webhook"], "trocou de endereço"
    assert ate(lambda: robo("situacao").returncode == 0, 60)
    assert len(processos("cloudflared.exe")) == 1, "sobrou túnel aberto"

    passo("O túnel é derrubado e volta com outro endereço")
    velho = estado()["webhook"]
    matar(processos("cloudflared.exe")[0])
    assert ate(lambda: estado()["webhook"] != velho, 1800), "não voltou"
    conversa("emitir nota")

    passo("Cópia do dia")
    assert list((PASTA / "dados" / "copias").glob("pedidos-*.db"))

    passo("Desliga pelo atalho e liga como o Windows liga ao entrar")
    assert robo("parar").returncode == 0
    assert ate(lambda: not processos("pythonw.exe") and not processos("cloudflared.exe"), 30)
    assert robo("situacao").returncode == 1
    os.startfile(INICIAR)
    assert robo("esperar").returncode == 0
    subprocess.run([str(PASTA / "windows" / "robo.cmd"), "situacao"], stdin=subprocess.DEVNULL, check=False)
    registro = (PASTA / "dados" / "robo.log").read_text(encoding="utf-8")
    assert "sk_teste_123" not in registro and SENHA not in registro

    passo("Sai deste computador: não liga mais com o Windows e a Z-API para de mandar mensagens")
    r = subprocess.run([str(PYTHON), "robo.py", "retirar"], cwd=PASTA, input="s\n", capture_output=True,
                       encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"})
    print(r.stdout, r.stderr, flush=True)
    assert r.returncode == 0 and "Pronto" in r.stdout
    assert not INICIAR.exists() and estado()["webhook"] is None
    assert "ZAPI_WEBHOOK_ID" not in (PASTA / ".env").read_text(encoding="utf-8")
    assert ate(lambda: not processos("pythonw.exe") and not processos("cloudflared.exe"), 30)
    passo(f"Tudo certo. Vezes em que o endereço ainda não valia: {estado()['recusas']}")


if __name__ == "__main__":
    try:
        main()
    finally:
        registro = PASTA / "dados" / "robo.log"
        if registro.exists():
            print("\n--- robo.log\n" + registro.read_text(encoding="utf-8")[-6000:], flush=True)
