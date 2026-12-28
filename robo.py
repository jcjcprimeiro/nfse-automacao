"""Robô de notas no computador do escritório: configura, liga e se mantém no ar.

    robo.py configurar   perguntas da instalação (chaves da Z-API, equipe, serviços, clientes)
    robo.py cliente      mostra, inclui ou remove clientes, sem desligar o robô
    robo.py vigiar       liga o robô e liga de novo se ele parar (é o que inicia com o Windows)
    robo.py situacao     mostra se está tudo funcionando
    robo.py parar        desliga
    robo.py retirar      desliga de vez neste computador, para o robô ir para outro

Modo piloto: o robô recebe os pedidos e a equipe emite as notas no Emissor Nacional.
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
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

import httpx
from dotenv import dotenv_values

import ensaio
from ensaio import CLIENTES, ENV, RAIZ, RE_TUNEL, gravar_privado, perguntar, telefone

WINDOWS = sys.platform == "win32"
PORTA = int(os.getenv("ROBO_PORTA", "8000"))
PORTA_CONTROLE = PORTA + 9  # só um robô por computador; também recebe o pedido de desligar
DADOS = RAIZ / "dados"
SERVICOS = RAIZ / "servicos.json"
SITUACAO = DADOS / "situacao.json"
CLOUDFLARED = RAIZ / "ferramentas" / "cloudflared.exe"
SEM_JANELA = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
COPIAS_GUARDADAS = 60
log = logging.getLogger("robo")


# ---------- perguntas da instalação ----------

def cnpj_valido(txt: str) -> str | None:
    n = re.sub(r"\D", "", txt)
    if len(n) != 14 or len(set(n)) == 1:
        return None
    for tam in (12, 13):
        pesos = [*range(tam - 7, 1, -1), *range(9, 1, -1)]
        resto = sum(int(a) * b for a, b in zip(n, pesos)) % 11
        if int(n[tam]) != (0 if resto < 2 else 11 - resto):
            return None
    return n


def consultar_cnpj(cnpj: str, http: httpx.Client | None = None) -> dict | None:
    """Razão social, município e Simples no cadastro público da Receita (BrasilAPI). None = não achei."""
    try:
        base = os.getenv("CNPJ_URL_API") or "https://brasilapi.com.br"  # a variável serve para os testes
        r = (http or httpx.Client(timeout=15)).get(f"{base}/api/cnpj/v1/{cnpj}")
        d = r.json() if r.status_code == 200 else {}
        if not d.get("razao_social") or not d.get("codigo_municipio_ibge"):
            return None
        return {"razao_social": d["razao_social"], "municipio_ibge": str(d["codigo_municipio_ibge"]),
                "cidade": f"{d.get('municipio', '')}/{d.get('uf', '')}",
                "simples": bool(d.get("opcao_pelo_simples") or d.get("opcao_pelo_mei"))}
    except (httpx.HTTPError, ValueError):
        return None


def sim(rotulo: str) -> bool:
    return perguntar(f"{rotulo} (s/n)", lambda t: {"s": "sim", "n": "nao"}.get(t[:1].lower())) == "sim"


def _texto(t: str) -> str | None:
    return t if len(t) >= 2 else None


def _chave(t: str) -> str | None:
    return t if re.fullmatch(r"[A-Za-z0-9._~+/=:-]{8,}", t) else None


def ler_clientes() -> list[dict]:
    return json.loads(CLIENTES.read_text(encoding="utf-8")) if CLIENTES.exists() else []


def incluir_cliente(proibidos: tuple[str, ...] = ()) -> None:
    lista = ler_clientes()
    cnpj = perguntar("CNPJ da empresa", cnpj_valido)
    achado = consultar_cnpj(cnpj)
    if achado:
        print(f"  Encontrei: {achado['razao_social']}, {achado['cidade']}, "
              f"{'Simples ou MEI' if achado['simples'] else 'fora do Simples'}")
        if not sim("  Está certo?"):
            achado = None
    if not achado:
        achado = {"razao_social": perguntar("Razão social", _texto),
                  "municipio_ibge": perguntar("Código IBGE do município, 7 números (São Paulo é 3550308)",
                                              lambda t: t if re.fullmatch(r"\d{7}", t) else None),
                  "simples": sim("É do Simples Nacional ou MEI?")}
    regime = "simples_nacional" if achado["simples"] else \
        {"p": "presumido", "r": "real"}[perguntar("Lucro presumido ou real? (p/r)",
                                                 lambda t: t[:1].lower() if t[:1].lower() in ("p", "r") else None)]
    while True:
        tel = perguntar("Celular que vai pedir as notas, com DDD", telefone)
        if tel in proibidos:
            print("  Esse é o número da equipe. Use o celular do cliente.")
        elif any(c["telefone"] == tel and c["cnpj"] != cnpj for c in lista):
            print("  Esse celular já pede notas por outra empresa. Por enquanto é uma empresa por celular.")
        else:
            break
    lista = [c for c in lista if c["telefone"] != tel]
    ensaio.gravar_clientes([*lista, {"telefone": tel, "cnpj": cnpj, "razao_social": achado["razao_social"],
                                     "municipio_ibge": achado["municipio_ibge"], "regime": regime}])
    print(f"  Incluído. Agora são {len(lista) + 1} celular(es) cadastrado(s).")


def perguntar_servicos() -> list[dict]:
    print("\nServiços que os clientes mais faturam. O cliente escolhe um deles na conversa.")
    print("O código é o de tributação nacional, com 6 números (ex.: 170101). O contador confirma.\n")
    lista: list[dict] = []
    while True:
        cod = input("Código do serviço (Enter para terminar): ").strip()
        if not cod and lista:
            return lista
        cod = re.sub(r"\D", "", cod)
        if len(cod) != 6 or any(s["codigo"] == cod for s in lista):
            print("  Preciso de um código com 6 números, sem repetir.")
            continue
        # A alíquota não é usada com emissão manual: quem calcula é o Emissor Nacional.
        lista.append({"codigo": cod, "descricao": perguntar("Nome do serviço, como o cliente entende", _texto),
                      "aliquota_iss": "0"})


def conferir_chaves(cfg: dict, http: httpx.Client | None = None) -> str | None:
    """Pergunta à Z-API pelo canal. Devolve o motivo se as chaves não servirem."""
    base = cfg.get("ZAPI_URL_API") or "https://api.omni.z-api.io"
    try:
        r = (http or httpx.Client(timeout=20)).get(f"{base}/v1/channels/{cfg['ZAPI_INSTANCIA']}/webhooks",
                                                   headers={"Authorization": f"Bearer {cfg['ZAPI_SECRET_KEY']}"})
    except httpx.HTTPError as e:
        return f"não consegui falar com a Z-API ({type(e).__name__}). Confira a internet"
    if r.status_code < 300:
        return None
    if r.status_code in (401, 403):
        return "a Z-API não aceitou a Secret Key. Ela começa com sk_ (a que começa com pk_ não serve)"
    if r.status_code == 404:
        return "a Z-API não achou esse ID do canal"
    return f"a Z-API respondeu {r.status_code}: {r.text[:200]}"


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


def montar_env(canal: str, token: str, secreta: str, senha: str, equipe: str, aviso: str) -> str:
    extras = [f"{k}={os.environ[k]}" for k in ("ZAPI_URL_API", "ZAPI_URL_ENVIO") if os.getenv(k)]  # testes
    return "\n".join([
        "# Criado pelo robo.py. Tem senhas: não envie este arquivo a ninguém.",
        "NFSE_AMBIENTE=producao_restrita", "PERMITIR_PRODUCAO=nao", "MODO_SIMULADO=sim",
        "EMISSAO_MODO=manual", "DADOS_ARQUIVO=dados/pedidos.db",
        "PAINEL_USUARIO=equipe", f"PAINEL_SENHA={senha}", f"PAINEL_EQUIPE={equipe}", f"AVISO_EQUIPE={aviso}",
        "WHATSAPP_CANAL=zapi", "WHATSAPP_MODO=conversa",
        f"ZAPI_INSTANCIA={canal}", f"ZAPI_TOKEN={token}", f"ZAPI_SECRET_KEY={secreta}",
        f"ZAPI_WEBHOOK_TOKEN={secrets.token_urlsafe(24)}",
        "CLIENTES_ARQUIVO=clientes.json", "SERVICOS_ARQUIVO=servicos.json", *extras, ""])


def configurar() -> int:
    if ENV.exists():
        print("O robô já está configurado neste computador.")
        if not sim("Quer responder tudo de novo? Os pedidos já recebidos continuam salvos"):
            return 0
    print("\n1 de 4. Chaves da Z-API (app.omni.z-api.io). Cole com o botão direito do mouse.\n")
    while True:
        canal = perguntar("ID do canal", _chave)
        token = perguntar("Token do canal", _chave)
        secreta = perguntar("Secret Key", _chave)
        erro = conferir_chaves({"ZAPI_INSTANCIA": canal, "ZAPI_SECRET_KEY": secreta,
                                "ZAPI_URL_API": os.getenv("ZAPI_URL_API")})
        if not erro:
            print("  A Z-API reconheceu as chaves.")
            break
        print(f"\n  Não deu certo: {erro}.")
        if sim("  Quer continuar assim mesmo? Responda n para colar de novo"):
            break
    print("\n2 de 4. Equipe do escritório\n")
    equipe = perguntar("Quem vai emitir as notas (nomes separados por vírgula)", _texto)
    aviso = ""
    if sim("Quer que o robô avise a equipe por WhatsApp quando chegar um pedido?"):
        aviso = perguntar("Celular da equipe, com DDD (não pode ser o que leu o QR code)", telefone)
    print("\n3 de 4. Serviços")
    servicos = perguntar_servicos()
    print("\n4 de 4. Clientes que podem pedir nota pelo WhatsApp\n")
    if CLIENTES.exists() and not sim("Manter os clientes já cadastrados?"):
        ensaio.gravar_clientes([])
    while not ler_clientes() or sim("Incluir mais um cliente?"):
        incluir_cliente((aviso,) if aviso else ())
    senha = "-".join(secrets.token_hex(2) for _ in range(4))
    gravar_privado(SERVICOS, json.dumps(servicos, ensure_ascii=False, indent=1))
    gravar_privado(ENV, montar_env(canal, token, secreta, senha, equipe, aviso))
    print("\nTudo configurado. Anote o acesso ao painel e guarde em lugar seguro:")
    print(f"\n   Endereço: http://localhost:{PORTA}\n   Usuário:  equipe\n   Senha:    {senha}\n")
    return 0


# ---------- robô ligado ----------

class Tunel:
    """Caminho da internet até este computador. O endereço muda a cada vez que o túnel abre."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.url = ""
        self.ligado = False

    def abrir(self) -> None:
        self.fechar()
        programa = str(CLOUDFLARED) if WINDOWS else ensaio.cloudflared()
        self.proc = subprocess.Popen([programa, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{PORTA}"],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace", **SEM_JANELA)
        threading.Thread(target=self._ler, args=(self.proc,), daemon=True).start()

    def _ler(self, proc: subprocess.Popen) -> None:
        for linha in proc.stdout:
            if proc is not self.proc:
                return
            if (m := RE_TUNEL.search(linha)) and "api.trycloudflare" not in m.group(0):
                self.url = m.group(0)
            if "Registered tunnel connection" in linha:
                self.ligado = True
            if " ERR " in linha:
                log.warning("Túnel: %s", linha.strip()[:300])

    @property
    def vivo(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    @property
    def pronto(self) -> bool:
        return self.vivo and self.ligado and bool(self.url)

    def fechar(self) -> None:
        proc, self.proc, self.url, self.ligado = self.proc, None, "", False
        if proc and proc.poll() is None:
            proc.terminate()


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
        self.erro = "Ligando. Pode levar até 10 minutos."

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
            self.cfg = dotenv_values(ENV)  # pega o id do webhook gravado da última vez
            erro = ensaio.cadastrar_webhook(self.cfg, f"{t.url}/whatsapp/zapi?token={self.cfg['ZAPI_WEBHOOK_TOKEN']}")
            if erro:
                self.erro = "Esperando o endereço novo valer." if "must resolve" in erro else f"Problema: {erro}"
                log.warning("Cadastro na Z-API: %s", erro)
                self.proximo_cadastro = time.monotonic() + 20
                # A Cloudflare já levou de 10 segundos a quase 4 minutos para publicar um endereço novo (medido em
                # 27 e 28/12/2026). Abrir outro recomeça a espera do zero: só vale depois de muito tempo.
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
            self.falhas += 1
            # Algumas redes bloqueiam este endereço só para quem está dentro delas, e o robô funciona
            # mesmo assim. Por isso só reabre se o endereço já tinha respondido antes.
            if self.falhas >= 3 and self.provado:
                self.erro = "A internet caiu ou o endereço parou de responder. Tentando de novo."
                self.reabrir("o endereço parou de responder")

    def situacao(self) -> dict:
        texto = self.erro
        if not texto and self.sem_celular:
            texto = "O celular saiu da conexão. Entre em app.omni.z-api.io e leia o QR code de novo."
        ok = bool(self.cadastrado) and not texto
        return {"ok": ok, "texto": "Recebendo pedidos." if ok else texto,
                "conferido_em": datetime.now().strftime("%d/%m/%Y %H:%M:%S")}


def nao_dormir() -> None:
    """Pede ao Windows para não suspender enquanto o robô estiver ligado. A tela pode apagar."""
    if WINDOWS:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)


def fechar_tunel_perdido() -> None:
    """Se o robô foi encerrado à força, o cloudflared dele continua aberto. Fecha só o desta pasta."""
    if WINDOWS:
        alvo = str(CLOUDFLARED).replace("'", "''")
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Get-Process cloudflared -ErrorAction SilentlyContinue | "
                        f"Where-Object {{ $_.Path -eq '{alvo}' }} | Stop-Process -Force"],
                       timeout=60, check=False, **SEM_JANELA)


class SemChaves(logging.Formatter):
    """O log pode ser mandado para quem dá suporte: troca as chaves por ***."""

    def __init__(self, cfg: dict) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self.chaves = [v for k, v in cfg.items() if v and re.search(r"TOKEN|SECRET|SENHA|INSTANCIA", k)]

    def format(self, record: logging.LogRecord) -> str:
        texto = super().format(record)
        for chave in self.chaves:
            texto = texto.replace(chave, "***")
        return texto


def preparar_log(cfg: dict) -> None:
    DADOS.mkdir(exist_ok=True)
    saida = logging.handlers.RotatingFileHandler(DADOS / "robo.log", maxBytes=1_000_000, backupCount=3,
                                                 encoding="utf-8")
    saida.setFormatter(SemChaves(cfg))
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
        print("Falta configurar: robo.py configurar")
        return 0
    trava = travar()
    if not trava:
        print("O robô já está ligado.")
        return 0
    os.chdir(RAIZ)
    cfg = dotenv_values(ENV)
    preparar_log(cfg)
    os.environ.update({k: v or "" for k, v in cfg.items()})
    import uvicorn

    from app import main as sistema
    parar_agora = threading.Event()

    def ouvir() -> None:
        trava.accept()
        parar_agora.set()
    threading.Thread(target=ouvir, daemon=True).start()
    servidor = uvicorn.Server(uvicorn.Config(sistema.app, host="127.0.0.1", port=PORTA, log_config=None,
                                             access_log=False))
    fio = threading.Thread(target=servidor.run, daemon=True)
    fio.start()
    fechar_tunel_perdido()
    nao_dormir()
    robo = Robo(cfg)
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
        return 0
    finally:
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


def parar() -> int:
    try:
        socket.create_connection(("127.0.0.1", PORTA_CONTROLE), timeout=5).close()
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
        print("\nROBÔ DESLIGADO. Use o atalho 4, Ligar o robo.")
        print(f"Se ele não ligar, o motivo está no arquivo {DADOS / 'robo.log'}")
        return 1
    print(f"\n{'TUDO LIGADO' if d['ok'] else 'COM PROBLEMA'}: {d['texto']}")
    print(f"Painel: http://localhost:{PORTA}   Clientes cadastrados: {len(ler_clientes())}")
    return 0 if d["ok"] else 1


def cliente() -> int:
    if not ENV.exists():
        print("Falta configurar o robô antes de incluir clientes.")
        return 1
    lista = ler_clientes()
    print("Clientes que podem pedir nota:\n")
    for i, c in enumerate(lista, 1):
        print(f"  {i}. {c['razao_social']}, celular {c['telefone']}")
    if perguntar("\nIncluir ou remover? (i/r)", lambda t: t[:1].lower() if t[:1].lower() in ("i", "r") else None) == "r":
        n = perguntar("Número da lista", lambda t: t if t.isdigit() and 1 <= int(t) <= len(lista) else None)
        fora = lista.pop(int(n) - 1)
        ensaio.gravar_clientes(lista)
        print(f"  {fora['razao_social']} não pede mais nota por esse celular. Os pedidos já feitos continuam no painel.")
    else:
        aviso = dotenv_values(ENV).get("AVISO_EQUIPE")
        incluir_cliente((aviso,) if aviso else ())
    print("  Já está valendo, não precisa reiniciar.")
    return 0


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
    linhas = [x for x in ENV.read_text(encoding="utf-8").splitlines() if not x.startswith("ZAPI_WEBHOOK_ID=")]
    gravar_privado(ENV, "\n".join([*linhas, ""]))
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


COMANDOS = {"configurar": configurar, "cliente": cliente, "rodar": rodar, "vigiar": vigiar,
            "parar": parar, "retirar": retirar, "situacao": situacao, "esperar": lambda: situacao(900)}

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
