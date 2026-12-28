"""Instala o robô num Windows limpo, do jeito que o escritório vai instalar, e confere se ele funciona.

    python tests/instalacao_windows.py <versao>      (só em máquina de teste: instala e derruba programas)

Usa o instalador publicado no GitHub, um terminal de verdade para as perguntas, o túnel real da
Cloudflare e uma Z-API de mentira (tests/zapi_falsa.py). Precisa de httpx e pywinpty.
"""
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import winpty

VERSAO = sys.argv[1]
FALSA = "http://127.0.0.1:8790"
PASTA = Path(os.environ["LOCALAPPDATA"]) / "RoboNotas"
PYTHON = PASTA / "python" / "python.exe"
MESA = Path(os.environ["USERPROFILE"]) / "Desktop" / "Robo de notas"
INICIAR = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/Robo de notas.lnk"
AMBIENTE = {**os.environ, "ROBO_VERSAO": VERSAO, "ZAPI_URL_API": FALSA, "ZAPI_URL_ENVIO": FALSA,
            "CNPJ_URL_API": FALSA}
# O terminal do GitHub é o PowerShell 7; sem isto, o PowerShell do Windows herdaria os módulos dele.
AMBIENTE = {k: v for k, v in AMBIENTE.items() if k.upper() != "PSMODULEPATH"}
COMANDO = f"irm https://raw.githubusercontent.com/jcjcprimeiro/nfse-automacao/{VERSAO}/windows/instalar.ps1 | iex"
CLIENTE = "5511988887777"

# Pergunta que aparece na tela e o que se responde
RESPOSTAS = [
    ("ID do canal:", "CANAL123"), ("Token do canal:", "TOKEN1234"), ("Secret Key:", "pk_errada_123"),
    ("colar de novo (s/n):", "n"),
    ("ID do canal:", "CANAL123"), ("Token do canal:", "TOKEN1234"), ("Secret Key:", "sk_teste_123"),
    ("separados por vírgula):", "Ana, José"), ("chegar um pedido? (s/n):", "s"),
    ("leu o QR code):", "11 97777-6666"),
    ("Enter para terminar):", "170101"), ("o cliente entende:", "Consultoria contábil"),
    ("Enter para terminar):", ""),
    ("CNPJ da empresa:", "11.222.333/0001-81"), ("Está certo? (s/n):", "s"),
    ("com DDD:", "11 98888-7777"), ("mais um cliente? (s/n):", "n"),
]


def passo(texto: str) -> None:
    print(f"\n=== {texto}", flush=True)


def instalar(respostas: list[tuple[str, str]]) -> str:
    """Roda o comando da instalação num terminal e responde às perguntas conforme elas aparecem."""
    term = winpty.PtyProcess.spawn(["powershell", "-NoProfile", "-Command", COMANDO], env=AMBIENTE,
                                   dimensions=(50, 200))
    tela = [""]

    def ler() -> None:
        while True:
            try:
                parte = term.read(4096)
            except EOFError:
                return
            tela[0] += re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07", "", parte)
            sys.stdout.write(parte)
            sys.stdout.flush()
    threading.Thread(target=ler, daemon=True).start()
    visto = 0
    for pergunta, resposta in respostas:
        ate(lambda: pergunta in tela[0][visto:] or not term.isalive(), 600)
        assert pergunta in tela[0][visto:], f"a pergunta não apareceu: {pergunta}"
        visto = tela[0].index(pergunta, visto) + len(pergunta)
        term.write(resposta + "\r\n")
    assert ate(lambda: not term.isalive(), 1200), "a instalação não terminou"
    time.sleep(2)
    return tela[0]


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


def matar(pid: int) -> None:
    subprocess.run(["taskkill", "/F", "/PID", str(pid)], check=True)


def main() -> None:
    subprocess.Popen([sys.executable, str(Path(__file__).with_name("zapi_falsa.py")), "8790"])

    passo("Instala respondendo às perguntas, errando a chave uma vez")
    tela = instalar(RESPOSTAS)
    assert "não aceitou a Secret Key" in tela and "PADARIA DE TESTE" in tela
    assert "TUDO LIGADO" in tela, "o robô não ligou"
    senha = re.search(r"Senha:\s+([0-9a-f-]{19})", tela).group(1)
    assert len(list(MESA.glob("*.lnk"))) == 6 and INICIAR.exists()

    passo("Painel pede senha e mostra a equipe")
    url = "http://127.0.0.1:8000"
    assert httpx.get(f"{url}/status").status_code == 401
    painel = httpx.Client(base_url=url, auth=("equipe", senha))
    st = painel.get("/status").json()
    assert st["equipe"] == ["Ana", "José"] and st["manual"] and st["robo"]["ok"], st

    passo("Cliente pede uma nota pelo endereço público")
    conversa("quero emitir nota")
    for texto in ("529.982.247-25", "Maria da Silva", "1", "1.500,00", "Consultoria de dezembro"):
        conversa(texto)
    novas = conversa("Confirmar")
    assert any("Novo pedido de nota" in m["message"] and m["phone"] == "5511977776666" for m in novas), novas

    passo("Equipe registra a nota no painel e o cliente é avisado")
    pedido, = painel.get("/pedidos").json()
    assert pedido["tomador_nome"] == "Maria da Silva" and pedido["prestador"]["razao_social"] == "PADARIA DE TESTE LTDA"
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

    passo("O robô é derrubado e volta sozinho")
    cadastros = estado()["cadastros"]
    pid, = processos("pythonw.exe")
    matar(pid)
    assert ate(lambda: estado()["cadastros"] > cadastros, 1200), "não voltou"
    assert ate(lambda: robo("situacao").returncode == 0, 60)
    assert len(processos("cloudflared.exe")) == 1, "sobrou túnel aberto"

    passo("O túnel é derrubado e volta com outro endereço")
    velho = estado()["webhook"]
    matar(processos("cloudflared.exe")[0])
    assert ate(lambda: estado()["webhook"] != velho, 1200), "não voltou"
    conversa("emitir nota")

    passo("Cópia do dia")
    assert list((PASTA / "dados" / "copias").glob("pedidos-*.db"))

    passo("Instalar de novo só atualiza, sem perguntar nada")
    antes = (PASTA / ".env").read_text(encoding="utf-8")
    assert "TUDO LIGADO" in instalar([])
    assert (PASTA / ".env").read_text(encoding="utf-8") == antes
    assert painel.get("/status").json()["robo"]["ok"]

    passo("Desliga pelo atalho e liga como o Windows liga ao entrar")
    assert robo("parar").returncode == 0
    assert ate(lambda: not processos("pythonw.exe") and not processos("cloudflared.exe"), 30)
    assert robo("situacao").returncode == 1
    os.startfile(INICIAR)
    assert robo("esperar").returncode == 0
    subprocess.run([str(PASTA / "windows" / "robo.cmd"), "situacao"], stdin=subprocess.DEVNULL, check=False)
    registro = (PASTA / "dados" / "robo.log").read_text(encoding="utf-8")
    assert "sk_teste_123" not in registro and senha not in registro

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
