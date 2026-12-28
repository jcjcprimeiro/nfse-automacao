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


def _json(url: str, http: httpx.Client | None) -> dict:
    try:
        r = (http or httpx.Client(timeout=15, follow_redirects=True)).get(url)
        d = r.json() if r.status_code == 200 else {}
        return d if isinstance(d, dict) else {}
    except (httpx.HTTPError, ValueError):
        return {}


def _texto(d: dict, *campos: str) -> str:
    return re.sub(r"\s+", " ", " ".join(str(d.get(c) or "") for c in campos)).strip()


def consultar_cnpj(cnpj: str, http: httpx.Client | None = None) -> dict | None:
    """Tudo que a nota aproveita do cadastro público da Receita. None = não achei em nenhuma das duas consultas."""
    base = os.getenv("CNPJ_URL_API")  # a variável serve para os testes
    urls = [f"{base}/api/cnpj/v1/{cnpj}"] if base else [f"https://brasilapi.com.br/api/cnpj/v1/{cnpj}",
                                                        f"https://minhareceita.org/{cnpj}"]
    for url in urls:
        d = _json(url, http)
        if d.get("razao_social") and d.get("codigo_municipio_ibge"):
            break
    else:
        return None
    tel = re.sub(r"\D", "", str(d.get("ddd_telefone_1") or ""))
    outras = [str(a.get("descricao") or "") for a in d.get("cnaes_secundarios") or [] if isinstance(a, dict)]
    ibge, cidade = str(d["codigo_municipio_ibge"]), f"{d.get('municipio', '')}/{d.get('uf', '')}"
    return {"razao_social": d["razao_social"], "municipio_ibge": ibge, "cidade": cidade,
            "simples": bool(d.get("opcao_pelo_simples") or d.get("opcao_pelo_mei")), "mei": bool(d.get("opcao_pelo_mei")),
            "telefone": tel if len(tel) in (10, 11) else "", "email": _texto(d, "email").lower(),
            "endereco": {"cep": re.sub(r"\D", "", str(d.get("cep") or "")).zfill(8), "municipio_ibge": ibge, "cidade": cidade,
                         "logradouro": _texto(d, "descricao_tipo_de_logradouro", "logradouro"),
                         "numero": _texto(d, "numero") or "S/N", "complemento": _texto(d, "complemento"),
                         "bairro": _texto(d, "bairro")},
            "atividades": [x for x in (_texto(d, "cnae_fiscal_descricao"), *outras) if x and "não informada" not in x.lower()]}


def consultar_cep(cep: str, http: httpx.Client | None = None) -> dict | None:
    """Rua, bairro e cidade de um CEP. municipio_ibge pode vir vazio: aí quem chama procura pelo nome da cidade."""
    d = _json(f"https://viacep.com.br/ws/{cep}/json/", http)
    if d.get("localidade"):
        return {"logradouro": _texto(d, "logradouro"), "bairro": _texto(d, "bairro"), "municipio": d["localidade"],
                "uf": d.get("uf", ""), "municipio_ibge": str(d.get("ibge") or "")}
    d = _json(f"https://brasilapi.com.br/api/cep/v2/{cep}", http)
    if d.get("city"):
        return {"logradouro": _texto(d, "street"), "bairro": _texto(d, "neighborhood"), "municipio": d["city"],
                "uf": d.get("state", ""), "municipio_ibge": ""}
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
