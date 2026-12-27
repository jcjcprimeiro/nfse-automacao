"""Liga o ensaio do robô no WhatsApp: configura, abre o túnel e cadastra o endereço na Z-API.

Chamado por ensaio.sh. As notas são simuladas: nada vai para a prefeitura nem para a Receita.
"""
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import webbrowser
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parent
ENV = RAIZ / ".env"
CLIENTES = RAIZ / "clientes.json"
PORTA = 8000
RE_TUNEL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def telefone(txt: str) -> str | None:
    """Aceita 11 98888-7777 ou +55 11 98888-7777 e devolve só dígitos, com o 55."""
    t = re.sub(r"\D", "", txt)
    if len(t) in (10, 11):
        t = "55" + t
    return t if t.startswith("55") and len(t) in (12, 13) else None


def montar_env(canal: str, token: str, secreta: str) -> str:
    return "\n".join([
        "# Criado pelo ensaio.py. Tem senhas: não envie este arquivo a ninguém.",
        "NFSE_AMBIENTE=producao_restrita", "PERMITIR_PRODUCAO=nao", "MODO_SIMULADO=sim",
        "EMISSAO_MODO=automatica", "DADOS_ARQUIVO=dados/ensaio.db",
        "WHATSAPP_CANAL=zapi", "WHATSAPP_MODO=conversa",
        f"ZAPI_INSTANCIA={canal}", f"ZAPI_TOKEN={token}", f"ZAPI_SECRET_KEY={secreta}",
        f"ZAPI_WEBHOOK_TOKEN={secrets.token_urlsafe(24)}", "CLIENTES_ARQUIVO=clientes.json", ""])


def gravar_privado(arq: Path, texto: str) -> None:
    arq.touch(mode=0o600, exist_ok=True)
    arq.chmod(0o600)
    arq.write_text(texto, encoding="utf-8")


def perguntar(rotulo: str, validar) -> str:
    while True:
        v = validar(input(f"{rotulo}: ").strip())
        if v:
            return v
        print("  Não reconheci. Confira e tente de novo.")


def cliente_teste(tel: str) -> dict:
    return {"telefone": tel, "cnpj": "12345678000190", "razao_social": "Empresa de Teste Ltda",
            "municipio_ibge": "3550308", "regime": "simples_nacional"}


def gravar_clientes(lista: list[dict]) -> None:
    gravar_privado(CLIENTES, json.dumps(lista, ensure_ascii=False, indent=1))


def incluir_celular() -> None:
    """Mais um celular no papel de cliente, sem perguntar as chaves de novo."""
    tel = perguntar("Outro celular que vai fazer o papel do cliente, com DDD", telefone)
    lista = json.loads(CLIENTES.read_text(encoding="utf-8")) if CLIENTES.exists() else []
    if all(c["telefone"] != tel for c in lista):
        gravar_clientes([*lista, cliente_teste(tel)])


def configurar() -> None:
    def chave(t):
        return t if re.fullmatch(r"[A-Za-z0-9._~+/=:-]{8,}", t) else None
    print("\nCopie estes dados do painel da Z-API e cole aqui.\n")
    inst = perguntar("ID do canal", chave)
    tok = perguntar("Token do canal", chave)
    sec = perguntar("Secret Key (menu Segurança, Chaves de API)", chave)
    tel = perguntar("Celular que vai fazer o papel do cliente, com DDD (não pode ser o que leu o QR code)", telefone)
    gravar_clientes([cliente_teste(tel)])
    gravar_privado(ENV, montar_env(inst, tok, sec))


def cloudflared() -> str:
    """Usa o cloudflared instalado ou baixa o oficial para a pasta .venv."""
    if achado := shutil.which("cloudflared"):
        return achado
    destino = RAIZ / ".venv" / "bin" / "cloudflared"
    if destino.exists():
        return str(destino)
    arq = "arm64" if platform.machine() in ("arm64", "aarch64") else "amd64"
    mac = sys.platform == "darwin"
    nome = f"cloudflared-darwin-{arq}.tgz" if mac else f"cloudflared-linux-{arq}"
    print("Baixando o túnel da Cloudflare...")
    temp = destino.with_suffix(".baixando")
    with httpx.stream("GET", f"https://github.com/cloudflare/cloudflared/releases/latest/download/{nome}",
                      follow_redirects=True, timeout=120) as r:
        r.raise_for_status()
        with temp.open("wb") as f:
            for parte in r.iter_bytes():
                f.write(parte)
    if mac:
        with tarfile.open(temp) as t:
            dados = t.extractfile("cloudflared").read()
        temp.write_bytes(dados)
    temp.chmod(0o755)
    temp.rename(destino)
    return str(destino)


def cadastrar_webhook(cfg: dict, url: str, http: httpx.Client | None = None) -> str | None:
    """Manda a Z-API Omni avisar este endereço a cada mensagem recebida. Devolve o motivo se não der certo.
    O endereço do túnel muda a cada vez: guarda o id do webhook no .env para atualizar em vez de criar outro."""
    http = http or httpx.Client(timeout=20)
    base = f"{cfg.get('ZAPI_URL_API') or 'https://api.omni.z-api.io'}/v1/channels/{cfg['ZAPI_INSTANCIA']}/webhooks"
    cab = {"Authorization": f"Bearer {cfg['ZAPI_SECRET_KEY']}"}
    corpo = {"url": url, "events": ["MESSAGE_RECEIVED"], "payloadFormat": "Z_API"}
    try:
        if antigo := cfg.get("ZAPI_WEBHOOK_ID"):
            r = http.patch(f"{base}/{antigo}", json={**corpo, "status": "ENABLED"}, headers=cab)
            if r.status_code < 300:
                return None
            if r.status_code != 404:
                return f"a Z-API respondeu {r.status_code}: {r.text[:200]}"
        r = http.post(base, json=corpo, headers=cab)
        if r.status_code >= 300:
            return f"a Z-API respondeu {r.status_code}: {r.text[:200]}"
        if novo := r.json().get("id"):
            linhas = [x for x in ENV.read_text(encoding="utf-8").splitlines() if not x.startswith("ZAPI_WEBHOOK_ID=")]
            gravar_privado(ENV, "\n".join([*linhas, f"ZAPI_WEBHOOK_ID={novo}", ""]))
        return None
    except (httpx.HTTPError, ValueError) as e:
        return f"não consegui falar com a Z-API ({type(e).__name__})"


def cadastrar_com_espera(cfg: dict, url: str, tentativas: int = 8, pausa: float = 15) -> str | None:
    """O endereço do túnel é novo e a Z-API recusa enquanto o DNS dele não se espalha: tenta por uns 2 minutos."""
    for i in range(tentativas):
        erro = cadastrar_webhook(cfg, url)
        if not erro or "must resolve" not in erro or i == tentativas - 1:
            return erro
        if i == 0:
            print("Esperando o endereço novo ficar visível para a Z-API (pode levar 2 minutos)...")
        time.sleep(pausa)


def esperar(cond, segundos: float) -> bool:
    fim = time.monotonic() + segundos
    while time.monotonic() < fim:
        if cond():
            return True
        time.sleep(0.5)
    return False


def no_ar() -> bool:
    try:
        return httpx.get(f"http://127.0.0.1:{PORTA}/status", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def main() -> int:
    if no_ar():
        print("O sistema já está rodando em outra janela do Terminal. Feche-a com Control+C e tente de novo.")
        return 1
    if "--refazer" in sys.argv or not ENV.exists():
        configurar()
    elif "--outro-celular" in sys.argv:
        incluir_celular()
    from dotenv import dotenv_values
    cfg = dotenv_values(ENV)
    if not all(cfg.get(k) for k in ("ZAPI_INSTANCIA", "ZAPI_TOKEN", "ZAPI_SECRET_KEY", "ZAPI_WEBHOOK_TOKEN")):
        print("O arquivo .env desta pasta não é o do ensaio com a Z-API Omni. Rode: bash ensaio.sh --refazer")
        return 1
    procs = []
    try:
        programa = cloudflared()
        # Só as configurações do .env valem, mesmo que o Terminal tenha outras definidas.
        ambiente = {**os.environ, **{k: v or "" for k, v in cfg.items()}}
        procs.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORTA),
                                       "--no-access-log"], cwd=RAIZ, env=ambiente))
        if not esperar(no_ar, 20):
            print("O sistema não ligou. Copie as mensagens acima e me mande.")
            return 1
        tunel = subprocess.Popen([programa, "tunnel", "--no-autoupdate", "--url", f"http://localhost:{PORTA}"],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        procs.append(tunel)
        estado = {"url": "", "ligado": False}

        def ler():
            for linha in tunel.stdout:
                if m := RE_TUNEL.search(linha):
                    if "api.trycloudflare" not in m.group(0):
                        estado["url"] = m.group(0)
                if "Registered tunnel connection" in linha:
                    estado["ligado"] = True
        threading.Thread(target=ler, daemon=True).start()
        if not esperar(lambda: estado["url"] and estado["ligado"], 45):
            print("O túnel não abriu. Confira a internet e rode de novo.")
            return 1
        endereco = f"{estado['url']}/whatsapp/zapi?token={cfg['ZAPI_WEBHOOK_TOKEN']}"
        time.sleep(10)  # evita que a Z-API guarde a resposta "não existe" do endereço recém-criado
        if erro := cadastrar_com_espera(cfg, endereco):
            print(f"\nATENÇÃO: não cadastrei o endereço sozinho: {erro}")
            print(f'Cole você mesmo no painel da Z-API, em Webhooks, evento de mensagem recebida, formato Z-API:\n{endereco}')
            print("Depois de colar e salvar, continue.")
        else:
            print("\nEndereço cadastrado na Z-API.")
        print("\nTUDO LIGADO. Do celular que faz o papel do cliente, mande: emitir nota")
        print(f"O painel abre em http://localhost:{PORTA}. Para desligar, aperte Control+C nesta janela.\n")
        webbrowser.open(f"http://localhost:{PORTA}/painel/painel.html#notas")
        while all(p.poll() is None for p in procs):
            time.sleep(1)
        print("O sistema ou o túnel parou. Rode de novo.")
        return 1
    except KeyboardInterrupt:
        print("\nDesligado.")
        return 0
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()


if __name__ == "__main__":
    sys.exit(main())
