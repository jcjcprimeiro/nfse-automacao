"""PDF das notas, guardado ao lado do banco de pedidos para reenviar quando o cliente pedir."""
import os
from pathlib import Path

LIMITE = 5 * 1024 * 1024


def _pasta() -> Path:
    return Path(os.getenv("DADOS_ARQUIVO") or "dados/pedidos.db").parent / "notas"


def guardar_pdf(id: int, conteudo: bytes) -> None:
    if not conteudo.startswith(b"%PDF"):
        raise ValueError("Esse arquivo não é um PDF.")
    if len(conteudo) > LIMITE:
        raise ValueError("O PDF tem mais de 5 MB.")
    _pasta().mkdir(parents=True, exist_ok=True, mode=0o700)
    (_pasta() / f"{id}.pdf").write_bytes(conteudo)


def ler_pdf(id: int) -> bytes | None:
    arq = _pasta() / f"{id}.pdf"
    return arq.read_bytes() if arq.is_file() else None
