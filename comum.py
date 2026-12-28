"""Validações e consultas usadas pelo robô, pelo ensaio e pelo painel."""
import os
import re
import threading
from pathlib import Path

import httpx


def telefone(txt: str) -> str | None:
    """Aceita 11 98888-7777 ou +55 11 98888-7777 e devolve só dígitos, com o 55."""
    t = re.sub(r"\D", "", txt)
    if len(t) in (10, 11):
        t = "55" + t
    return t if t.startswith("55") and len(t) in (12, 13) else None


def fmt_telefone(t: str) -> str:
    return f"({t[2:4]}) {t[4:-4]}-{t[-4:]}" if re.fullmatch(r"55\d{10,11}", t) else t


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


def cpf_valido(txt: str) -> str | None:
    n = re.sub(r"\D", "", txt)
    if len(n) != 11 or len(set(n)) == 1:
        return None
    for tam in (9, 10):
        if int(n[tam]) != sum(int(a) * (tam + 1 - i) for i, a in enumerate(n[:tam])) * 10 % 11 % 10:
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
                "simples": bool(d.get("opcao_pelo_simples") or d.get("opcao_pelo_mei")),
                "mei": bool(d.get("opcao_pelo_mei"))}
    except (httpx.HTTPError, ValueError):
        return None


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


def gravar_privado(arq: Path, texto: str) -> None:
    """Só o dono lê, e nunca fica pela metade: escreve ao lado e troca de uma vez."""
    novo = arq.with_name(arq.name + ".novo")
    novo.touch(mode=0o600, exist_ok=True)
    novo.chmod(0o600)
    novo.write_text(texto, encoding="utf-8")
    novo.replace(arq)


TRAVA_ENV = threading.Lock()


def gravar_env(arq: Path, **valores: str | None) -> None:
    """Muda só estas linhas do .env (None apaga). O robô e o painel escrevem nele, um de cada vez."""
    with TRAVA_ENV:
        linhas = arq.read_text(encoding="utf-8").splitlines() if arq.exists() else []
        linhas = [x for x in linhas if x.split("=", 1)[0].strip() not in valores]
        for k, v in valores.items():
            if v is not None:
                v = v.replace("\r", " ").replace("\n", " ").replace("\\", "\\\\").replace("'", "\\'")
                linhas.append(f"{k}='{v}'")
        gravar_privado(arq, "\n".join([*linhas, ""]))
