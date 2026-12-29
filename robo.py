"""Robô de notas no computador do escritório: configura, liga e se mantém no ar.

    robo.py preparar     primeira instalação: cria a configuração, que é completada no painel
    robo.py vigiar       liga o robô e liga de novo se ele parar (é o que inicia com o Windows)
    robo.py abrir        mostra o painel numa janela própria (e liga o robô, se precisar)
    robo.py situacao     mostra se está tudo funcionando
    robo.py parar        desliga
    robo.py pausar       desliga para atualizar: o endereço na internet continua o mesmo
    robo.py retirar      desliga de vez neste computador, para o robô ir para outro

Clientes, certificados, WhatsApp e modo de emissão são configurados no painel (app/configuracao.py).
"""
import json
import logging
import logging.handlers
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import webbrowser
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

import httpx
from dotenv import dotenv_values

import ensaio
from comum import gravar_env, gravar_privado
from ensaio import CLIENTES, ENV, RAIZ, perguntar

WINDOWS = sys.platform == "win32"
PORTA = int(os.getenv("ROBO_PORTA", "8000"))
PORTA_CONTROLE = PORTA + 9  # só um robô por computador; também recebe o pedido de desligar
PORTA_TUNEL = PORTA + 30008  # onde o cloudflared conta o endereço dele e se está ligado
DADOS = RAIZ / "dados"
SITUACAO = DADOS / "situacao.json"
CLOUDFLARED = RAIZ / "ferramentas" / "cloudflared.exe"
SEM_JANELA = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
COPIAS_GUARDADAS = 60
MANTER = b"manter o tunel"  # recado de quem desliga só para atualizar
log = logging.getLogger("robo")


# ---------- configuração ----------

def sim(rotulo: str) -> bool:
    return perguntar(f"{rotulo} (s/n)", lambda t: {"s": "sim", "n": "nao"}.get(t[:1].lower())) == "sim"


def ler_clientes() -> list[dict]:
    return json.loads(CLIENTES.read_text(encoding="utf-8")) if CLIENTES.exists() else []


def whatsapp_conectado(cfg: dict, http: httpx.Client | None = None) -> bool | None:
    """False = o celular saiu da conexão e o QR code precisa ser lido de novo. None = não deu para saber."""
    base = cfg.get("ZAPI_URL_API") or "https://api.omni.z-api.io"
    try:
        r = (http or httpx.Client(timeout=20)).get(f"{base}/v1/channels/{cfg['ZAPI_INSTANCIA']}/zapi/status",
                                                   headers={"Authorization": f"Bearer {cfg['ZAPI_SECRET_KEY']}"})
        conectado = r.json().get("connected") if r.status_code == 200 else None
        return conectado if isinstance(conectado, bool) else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return None


def preparar() -> int:
    """Primeira instalação: cria o .env sem perguntar nada. Senha, WhatsApp, equipe e clientes
    são cadastrados no painel, que até ter senha só abre neste computador."""
    if ENV.exists():
        return 0
    extras = [f"{k}={os.environ[k]}" for k in ("ZAPI_URL_API", "ZAPI_URL_ENVIO", "CNPJ_URL_API") if os.getenv(k)]
    ensaio.gravar_clientes([])
    gravar_privado(ENV, "\n".join([
        "# Criado pelo robo.py e mudado pelo painel. Tem senhas: não envie este arquivo a ninguém.",
        "PAINEL_MODO=escritorio", "PAINEL_USUARIO=equipe", "DADOS_ARQUIVO=dados/pedidos.db",
        "EMISSAO_MODO=manual", "MODO_SIMULADO=nao", "NFSE_AMBIENTE=producao_restrita", "PERMITIR_PRODUCAO=nao",
        "CERT_A1_PASTA=dados/certificados", "WHATSAPP_CANAL=zapi", "WHATSAPP_MODO=conversa",
        f"ZAPI_WEBHOOK_TOKEN={secrets.token_urlsafe(24)}",
        "CLIENTES_ARQUIVO=clientes.json", *extras, ""]))
    return 0


# ---------- robô ligado ----------

class Tunel:
    """Caminho da internet até este computador. O endereço muda a cada vez que o túnel abre, e em 29/12/2026 um novo chegou
    a levar mais de 20 minutos para valer. Por isso o túnel continua aberto quando o robô cai ou é atualizado."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None  # vazio também quando o túnel é aproveitado de antes
        self.url = ""
        self.ligado = False
        self.mudo = 0

    def abrir(self) -> None:
        self.fechar()
        programa = str(CLOUDFLARED) if WINDOWS else ensaio.cloudflared()
        DADOS.mkdir(exist_ok=True)
        with open(DADOS / "tunel.log", "wb") as saida:  # em arquivo, e não aqui: o túnel precisa viver sem o robô
            self.proc = subprocess.Popen([programa, "tunnel", "--no-autoupdate", "--metrics", f"127.0.0.1:{PORTA_TUNEL}",
                                          "--url", f"http://127.0.0.1:{PORTA}"],
                                         stdin=subprocess.DEVNULL, stdout=saida, stderr=subprocess.STDOUT, **SEM_JANELA)

    def conferir(self) -> None:
        """Pergunta ao próprio cloudflared o endereço e se ele já se ligou à Cloudflare."""
        if self.pronto and self.proc:
            return
        base = f"http://127.0.0.1:{PORTA_TUNEL}"
        try:
            nome = httpx.get(f"{base}/quicktunnel", timeout=5, trust_env=False).json()["hostname"]
            # Uma vez ligado, continua: se a internet cair, ele volta sozinho com o mesmo endereço.
            self.ligado = self.ligado or httpx.get(f"{base}/ready", timeout=5, trust_env=False).status_code == 200
            self.url, self.mudo = f"https://{nome}" if nome else "", 0
        except (httpx.HTTPError, ValueError, KeyError) as e:
            self.mudo += 1
            if not self.proc and (isinstance(e, httpx.ConnectError) or self.mudo >= 3):
                self.url, self.ligado = "", False

    @property
    def vivo(self) -> bool:
        return self.proc.poll() is None if self.proc else bool(self.url)

    @property
    def pronto(self) -> bool:
        return self.vivo and self.ligado and bool(self.url)

    def fechar(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        elif self.url and not self.proc:
            fechar_tunel_perdido()
        self.proc, self.url, self.ligado, self.mudo = None, "", False, 0


def responde(url: str) -> bool:
    try:
        # Chamada a este mesmo computador não passa pelo proxy da rede, se houver um.
        return httpx.get(url, timeout=15, trust_env="//127.0.0.1" not in url).status_code in (200, 401)
    except httpx.HTTPError:
        return False


def copiar_pedidos(origem: Path, hoje: date | None = None) -> Path | None:
    """Uma cópia por dia do banco de pedidos, em dados/copias."""
    if not origem.exists():
        return None
    pasta = DADOS / "copias"
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / f"pedidos-{hoje or date.today()}.db"
    if destino.exists():
        return None
    with closing(sqlite3.connect(origem)) as a, closing(sqlite3.connect(destino)) as b:
        a.backup(b)
    for velha in sorted(pasta.glob("pedidos-*.db"))[:-COPIAS_GUARDADAS]:
        velha.unlink()
    return destino


LIGANDO = "Ligando. Pode levar até 15 minutos."
ESPERANDO = "Esperando o endereço novo valer. Costuma levar até 15 minutos. Não precisa reiniciar."


class Robo:
    """Uma volta a cada 5 segundos: mantém o túnel aberto e a Z-API com o endereço certo."""

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.tunel = Tunel()
        self.aberto_em = 0.0
        self.espera = 15.0       # aumenta a cada túnel que não abre, para não insistir demais
        self.cadastrado = ""     # endereço que a Z-API tem agora
        self.proximo_cadastro = 0.0
        self.proxima_prova = 0.0
        self.falhas = 0
        self.provado = False     # este endereço já respondeu alguma vez, visto daqui
        self.sem_celular = False
        self.erro = LIGANDO

    def reabrir(self, motivo: str) -> None:
        log.info("Abrindo o túnel: %s", motivo)
        self.aberto_em, self.falhas, self.provado = time.monotonic(), 0, False
        try:
            self.tunel.abrir()
        except (OSError, httpx.HTTPError) as e:
            self.erro = f"O programa do túnel não abriu ({type(e).__name__})."
            log.error(self.erro)

    def volta(self) -> None:
        agora = time.monotonic()
        t = self.tunel
        antes, self.cfg = self.cfg.get("ZAPI_INSTANCIA"), dotenv_values(ENV)  # as chaves podem ter mudado no painel
        if not all(self.cfg.get(k) for k in ("ZAPI_INSTANCIA", "ZAPI_TOKEN", "ZAPI_SECRET_KEY", "PAINEL_SENHA")):
            self.erro = "Falta conectar o WhatsApp. No painel, abra Configurações."
            return  # sem senha no painel, o túnel nem abre
        if self.cfg["ZAPI_INSTANCIA"] != antes:
            self.cadastrado, self.sem_celular = "", False
        t.conferir()
        if t.pronto and not self.aberto_em:
            log.info("O túnel de antes continua aberto")
            self.aberto_em = agora
        if not t.pronto:
            self.cadastrado = ""
            if not self.aberto_em:
                self.reabrir("início")
            elif agora - self.aberto_em > (self.espera if not t.vivo else max(60, self.espera)):
                self.erro = "Sem conexão com a internet ou com o túnel. Tentando de novo."
                self.espera = min(self.espera * 2, 300)
                self.reabrir("o anterior caiu ou não abriu")
            self.proximo_cadastro = time.monotonic() + 10
            return
        if self.cadastrado != t.url:
            if agora < self.proximo_cadastro:
                return
            erro = ensaio.cadastrar_webhook(self.cfg, f"{t.url}/whatsapp/zapi?token={self.cfg['ZAPI_WEBHOOK_TOKEN']}")
            if erro:
                self.erro = ESPERANDO if "must resolve" in erro else f"Problema: {erro}"
                log.warning("Cadastro na Z-API: %s", erro)
                self.proximo_cadastro = time.monotonic() + 20
                # A Cloudflare já levou de 10 segundos a mais de 14 minutos para publicar um endereço novo (medido em
                # 27, 28 e 29/12/2026). Abrir outro recomeça a espera do zero: só vale depois de muito tempo.
                if agora - self.aberto_em > 1200 and "must resolve" in erro:
                    self.reabrir("a Z-API não achou o endereço em 20 minutos")
                return
            self.cadastrado, self.erro, self.espera = t.url, "", 15.0
            self.proxima_prova = time.monotonic() + 30
            log.info("Tudo ligado em %s", t.url)
            return
        if agora >= self.proxima_prova:
            self.proxima_prova = agora + 60
            conectado = whatsapp_conectado(self.cfg)
            if conectado is not None:
                self.sem_celular = not conectado
            if responde(f"{t.url}/status"):
                self.falhas, self.provado, self.erro = 0, True, ""
                return
            # Sem internet (nem a Z-API responde), não adianta trocar: o túnel volta sozinho com o mesmo endereço.
            self.falhas = self.falhas + 1 if conectado is not None else min(self.falhas + 1, 3)
            # Algumas redes bloqueiam este endereço só para quem está dentro delas, e o robô funciona
            # mesmo assim. Por isso só avisa e reabre se o endereço já tinha respondido antes.
            if self.falhas >= 3 and self.provado:
                self.erro = "A internet caiu ou o endereço parou de responder. Tentando de novo."
                if self.falhas >= 10:
                    self.reabrir("o endereço parou de responder")

    def situacao(self) -> dict:
        texto = self.erro
        if not texto and self.sem_celular:
            texto = "O celular saiu da conexão. Entre em app.omni.z-api.io e leia o QR code de novo."
        ok = bool(self.cadastrado) and not texto
        return {"ok": ok, "ligando": texto in (LIGANDO, ESPERANDO), "texto": "Recebendo pedidos." if ok else texto,
                "conferido_em": datetime.now().strftime("%d/%m/%Y %H:%M:%S")}


def nao_dormir() -> None:
    """Pede ao Windows para não suspender enquanto o robô estiver ligado. A tela pode apagar."""
    if WINDOWS:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)


def fechar_tunel_perdido() -> None:
    """Fecha o cloudflared que outra execução do robô deixou aberto. Só o desta pasta."""
    if WINDOWS:
        alvo = str(CLOUDFLARED).replace("'", "''")
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Get-Process cloudflared -ErrorAction SilentlyContinue | "
                        f"Where-Object {{ $_.Path -eq '{alvo}' }} | Stop-Process -Force"],
                       timeout=60, check=False, **SEM_JANELA)


class SemChaves(logging.Formatter):
    """O log pode ser mandado para quem dá suporte: troca as chaves por ***."""

    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        texto = super().format(record)
        # Lido a cada linha: as chaves podem ter acabado de mudar no painel.
        for chave in [v for k, v in os.environ.items()
                      if len(v) > 3 and re.match(r"(ZAPI|PAINEL)_.*(TOKEN|SECRET|SENHA|INSTANCIA)", k)]:
            texto = texto.replace(chave, "***")
        return texto


def preparar_log() -> None:
    DADOS.mkdir(exist_ok=True)
    saida = logging.handlers.RotatingFileHandler(DADOS / "robo.log", maxBytes=1_000_000, backupCount=3,
                                                 encoding="utf-8")
    saida.setFormatter(SemChaves())
    logging.basicConfig(level=logging.INFO, handlers=[saida])
    logging.getLogger("httpx").setLevel(logging.WARNING)  # o endereço da Z-API leva o token do canal


def travar() -> socket.socket | None:
    s = socket.socket()
    if WINDOWS:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        s.bind(("127.0.0.1", PORTA_CONTROLE))
        s.listen(1)
        return s
    except OSError:
        s.close()
        return None


def rodar() -> int:
    if not ENV.exists():
        print("Falta instalar: robo.py preparar")
        return 0
    trava = travar()
    if not trava:
        print("O robô já está ligado.")
        return 0
    os.chdir(RAIZ)
    cfg = dotenv_values(ENV)
    preparar_log()
    os.environ.update({k: v or "" for k, v in cfg.items()})
    import uvicorn

    from app import main as sistema
    parar_agora = threading.Event()
    fechar_tunel = threading.Event()

    def ouvir() -> None:
        conexao, _ = trava.accept()
        conexao.settimeout(5)
        try:
            recado = conexao.recv(16)
        except OSError:
            recado = b""
        if recado != MANTER:
            fechar_tunel.set()
        parar_agora.set()
    threading.Thread(target=ouvir, daemon=True).start()
    servidor = uvicorn.Server(uvicorn.Config(sistema.app, host="127.0.0.1", port=PORTA, log_config=None,
                                             access_log=False))
    robo = Robo(cfg)
    sistema.ROBO["situacao"] = robo.situacao()  # antes de abrir o painel, que já pergunta por ela
    fio = threading.Thread(target=servidor.run, daemon=True)
    fio.start()
    nao_dormir()
    robo.tunel.conferir()
    if not robo.tunel.url:
        fechar_tunel_perdido()
    try:
        while not parar_agora.wait(5):
            if not fio.is_alive():
                log.error("O sistema parou. A porta %s está em uso por outro programa?", PORTA)
                return 1
            try:
                robo.volta()
                copiar_pedidos(RAIZ / cfg["DADOS_ARQUIVO"])
            except Exception:
                log.exception("Erro na volta do robô")
            sistema.ROBO["situacao"] = robo.situacao()
            SITUACAO.write_text(json.dumps(sistema.ROBO["situacao"], ensure_ascii=False), encoding="utf-8")
        log.info("Desligado a pedido")
        return 0
    except KeyboardInterrupt:
        fechar_tunel.set()
        return 0
    finally:
        if fechar_tunel.is_set():
            robo.tunel.fechar()
        SITUACAO.unlink(missing_ok=True)


def vigiar() -> int:
    """Liga o robô e liga de novo se ele parar por erro."""
    while True:
        inicio = time.monotonic()
        if subprocess.run([sys.executable, str(RAIZ / "robo.py"), "rodar"], cwd=RAIZ, **SEM_JANELA).returncode == 0:
            return 0
        time.sleep(5 if time.monotonic() - inicio > 60 else 30)


def ligado() -> bool:
    return responde(f"http://127.0.0.1:{PORTA}/status")


def navegador() -> list[str] | None:
    """O Edge abre o painel numa janela só dele, sem abas nem endereço, como um programa."""
    for base in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        edge = Path(os.getenv(base, "")) / "Microsoft/Edge/Application/msedge.exe"
        if edge.is_file():
            return [str(edge), f"--app=http://localhost:{PORTA}/"]
    return None


def abrir() -> int:
    """Ícone da Área de Trabalho: liga o robô, se estiver desligado, e mostra o painel."""
    if not ligado():
        subprocess.Popen([sys.executable, str(RAIZ / "robo.py"), "vigiar"], cwd=RAIZ, **SEM_JANELA)
        ensaio.esperar(ligado, 60)
    if programa := navegador():
        subprocess.Popen(programa)
    else:
        webbrowser.open(f"http://localhost:{PORTA}/")
    return 0


def parar(recado: bytes = b"") -> int:
    try:
        with socket.create_connection(("127.0.0.1", PORTA_CONTROLE), timeout=5) as s:
            s.sendall(recado)
    except OSError:
        print("O robô já estava desligado.")
        return 0
    if ensaio.esperar(lambda: not ligado(), 30):
        print("Robô desligado.")
        return 0
    print("O robô não desligou. Reinicie o computador.")
    return 1


def situacao(espera: float = 0) -> int:
    fim = time.monotonic() + espera
    while True:
        d = json.loads(SITUACAO.read_text(encoding="utf-8")) if ligado() and SITUACAO.exists() else None
        if (d and d["ok"]) or time.monotonic() >= fim:
            break
        time.sleep(3)
    if not d:
        print("\nROBÔ DESLIGADO. Abra o ícone Notas Fiscais, na Área de Trabalho.")
        print(f"Se ele não ligar, o motivo está no arquivo {DADOS / 'robo.log'}")
        return 1
    print(f"\n{'TUDO LIGADO' if d['ok'] else 'COM PROBLEMA'}: {d['texto']}")
    print(f"Painel: http://localhost:{PORTA}   Clientes cadastrados: {len(ler_clientes())}")
    return 0 if d["ok"] else 1


def apagar_webhook(cfg: dict, http: httpx.Client | None = None) -> bool:
    """A Z-API para de mandar mensagens para este computador. O QR code continua valendo."""
    if not cfg.get("ZAPI_WEBHOOK_ID"):
        return True
    base = cfg.get("ZAPI_URL_API") or "https://api.omni.z-api.io"
    try:
        r = (http or httpx.Client(timeout=20)).delete(
            f"{base}/v1/channels/{cfg['ZAPI_INSTANCIA']}/webhooks/{cfg['ZAPI_WEBHOOK_ID']}",
            headers={"Authorization": f"Bearer {cfg['ZAPI_SECRET_KEY']}"})
    except httpx.HTTPError:
        return False
    if r.status_code >= 300 and r.status_code != 404:
        return False
    gravar_env(ENV, ZAPI_WEBHOOK_ID=None)
    return True


def retirar() -> int:
    """Dois robôs no mesmo WhatsApp respondem em dobro: antes de ligar em outro computador, sai deste."""
    print("O robô vai desligar e não liga mais com o Windows neste computador.")
    print("Os pedidos e os clientes continuam guardados aqui.")
    if not sim("Continuar?"):
        return 0
    if parar():
        return 1
    if WINDOWS:
        inicio = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/Robo de notas.lnk"
        inicio.unlink(missing_ok=True)
    if not ENV.exists() or apagar_webhook(dotenv_values(ENV)):
        print("Pronto. Já pode instalar no outro computador, com as mesmas chaves da Z-API.")
        return 0
    print("Desligado, mas não consegui avisar a Z-API. Entre em app.omni.z-api.io e apague o webhook deste canal.")
    return 1


COMANDOS = {"preparar": preparar, "rodar": rodar, "vigiar": vigiar, "abrir": abrir,
            "parar": parar, "pausar": lambda: parar(MANTER), "retirar": retirar, "situacao": situacao, "esperar": lambda: situacao(1800)}

if __name__ == "__main__":
    comando = COMANDOS.get(sys.argv[1] if len(sys.argv) > 1 else "")
    if not comando:
        print(__doc__)
        sys.exit(2)
    try:
        sys.exit(comando())
    except (KeyboardInterrupt, EOFError):
        print("\nCancelado.")
        sys.exit(1)
