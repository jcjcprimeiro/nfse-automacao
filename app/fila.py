"""Fila de pedidos, gravada em SQLite para não se perder quando o sistema reinicia.

DADOS_ARQUIVO define o arquivo do banco. Vazio = só na memória (testes automáticos).
PEDIDOS é a cópia em memória; toda mudança em um pedido precisa passar por salvar().
"""
import os
import sqlite3
import threading
from pathlib import Path

from .modelos import Pedido, Status

PEDIDOS: dict[int, Pedido] = {}
TRAVA = threading.RLock()
_db: sqlite3.Connection | None = None


def abrir(caminho: str) -> None:
    """Abre (ou cria) o banco e carrega os pedidos já gravados."""
    global _db
    with TRAVA:
        if _db is not None:
            _db.close()
        if caminho != ":memory:":
            arq = Path(caminho)
            arq.parent.mkdir(parents=True, exist_ok=True)
            arq.touch(mode=0o600, exist_ok=True)  # tem dados de clientes: só o dono lê
        _db = sqlite3.connect(caminho, check_same_thread=False)
        _db.execute("CREATE TABLE IF NOT EXISTS pedidos (id INTEGER PRIMARY KEY AUTOINCREMENT, dados TEXT NOT NULL)")
        _db.execute("CREATE TABLE IF NOT EXISTS dps (numero INTEGER PRIMARY KEY AUTOINCREMENT)")
        _db.commit()
        PEDIDOS.clear()
        for id, dados in _db.execute("SELECT id, dados FROM pedidos ORDER BY id"):
            PEDIDOS[id] = Pedido.model_validate_json(dados)
        for p in PEDIDOS.values():
            if p.status == Status.emitindo:  # o sistema caiu no meio da emissão
                p.status = Status.erro
                p.motivo = "O sistema parou durante a emissão. Confira no portal da NFS-e se a nota saiu."
                salvar(p)


def salvar(p: Pedido) -> None:
    with TRAVA:
        _db.execute("UPDATE pedidos SET dados = ? WHERE id = ?", (p.model_dump_json(), p.id))
        _db.commit()


def novo(p: Pedido) -> Pedido:
    with TRAVA:
        p.status = Status.aguardando
        p.id = _db.execute("INSERT INTO pedidos (dados) VALUES (?)", (p.model_dump_json(),)).lastrowid
        PEDIDOS[p.id] = p
        salvar(p)
        return p


def proximo_numero_dps() -> int:
    """Número da DPS: nunca repete, nem depois de reiniciar."""
    with TRAVA:
        n = _db.execute("INSERT INTO dps DEFAULT VALUES").lastrowid
        _db.commit()
        return n


abrir(os.getenv("DADOS_ARQUIVO") or ":memory:")
