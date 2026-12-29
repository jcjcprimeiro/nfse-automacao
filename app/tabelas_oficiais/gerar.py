"""Refaz servicos.json, municipios.json e paises.json quando o governo publicar tabelas novas.

    python app/tabelas_oficiais/gerar.py ANEXO_I.xlsx ANEXO_VIII.xlsx MUNICIPIOS.json ANEXO_A.xlsx

ANEXO_I: leiaute da DPS (aba MUN.INCID_INFO.SERV_ISSQN). ANEXO_VIII: correlação de serviço e NBS. ANEXO_A: países (aba
TAB.PAÍS_ISO2). Os três ficam em gov.br/nfse > Biblioteca > Documentação técnica (usados aqui: Anexo I v1.02 de
10/12/2026, Anexo VIII v1.02.00 e Anexo A v1.00 de 10/12/2025).
MUNICIPIOS: servicodados.ibge.gov.br/api/v1/localidades/municipios?view=nivelado. Precisa do pacote openpyxl.
"""
import json
import re
import sys
from pathlib import Path

import openpyxl

AQUI = Path(__file__).parent
EXTRA = {"obra": "obra", "atvEvento": "evento"}


def texto(x) -> str:
    return re.sub(r"\s+", " ", str(x or "")).strip().rstrip(".")


def servicos(anexo1: str, anexo8: str) -> list[dict]:
    nbs: dict[str, list] = {}
    item = ""
    for r in openpyxl.load_workbook(anexo8, data_only=True)["tabela geral"].iter_rows(min_row=2, values_only=True):
        item = re.sub(r"\D", "", str(r[0])) if r[0] else item
        if r[2]:
            par = [re.sub(r"\D", "", str(r[2])), texto(r[3])]
            if len(par[0]) == 9 and par not in nbs.setdefault(item, []):
                nbs[item].append(par)
    saida = []
    for r in openpyxl.load_workbook(anexo1, data_only=True).worksheets[0].iter_rows(min_row=5, values_only=True):
        codigo = str(r[0] or "").zfill(6)
        if not re.fullmatch(r"\d{6}", codigo) or codigo.startswith(("00", "99")):
            continue  # 99 = operações sem ISS, que este sistema não emite
        s = {"codigo": codigo, "nome": texto(r[1]), "nbs": nbs.get(codigo[:4], [])}
        if r[6] in EXTRA:
            s["extra"] = EXTRA[r[6]]  # a nota pede também os dados da obra ou do evento
        if str(r[4]).strip() not in ("-", "None"):
            s["iss_do_tomador"] = True  # o ISS é da cidade de quem recebe: o endereço dele é obrigatório
        if str(r[3]).strip() not in ("-", "None"):
            s["iss_no_local"] = True  # o ISS é da cidade onde o serviço foi prestado
        saida.append(s)
    return saida


def municipios(arq: str) -> list[list[str]]:
    return sorted(([str(m["municipio-id"]), f"{m['municipio-nome']}/{m['UF-sigla']}"]
                   for m in json.loads(Path(arq).read_text(encoding="utf-8"))), key=lambda m: m[1])


def paises(anexo_a: str) -> list[list[str]]:
    linhas = openpyxl.load_workbook(anexo_a, data_only=True)["TAB.PAÍS_ISO2"].iter_rows(min_row=2, max_col=2, values_only=True)
    return sorted(([c, texto(n)] for c, n in linhas if c and c not in ("BR", "ZZ")), key=lambda p: p[1])  # ZZ = sem informação


def gravar(nome: str, linhas: list) -> None:
    corpo = ",\n".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) for x in linhas)
    (AQUI / nome).write_text(f"[\n{corpo}\n]\n", encoding="utf-8")
    print(nome, len(linhas))


if __name__ == "__main__":
    gravar("servicos.json", servicos(sys.argv[1], sys.argv[2]))
    gravar("municipios.json", municipios(sys.argv[3]))
    gravar("paises.json", paises(sys.argv[4]))
