"""Guarda as senhas dos certificados cifradas. No Windows, com a proteção do próprio usuário (DPAPI):
o arquivo copiado para outro computador, ou aberto por outro usuário, não serve para nada."""
import base64
import sys


def _dpapi(dado: bytes, cifrar: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("tam", wintypes.DWORD), ("dado", ctypes.POINTER(ctypes.c_char))]

    entrada = Blob(len(dado), ctypes.cast(ctypes.create_string_buffer(dado, len(dado)), ctypes.POINTER(ctypes.c_char)))
    saida = Blob()
    funcao = getattr(ctypes.windll.crypt32, "CryptProtectData" if cifrar else "CryptUnprotectData")
    if not funcao(ctypes.byref(entrada), None, None, None, None, 1, ctypes.byref(saida)):  # 1 = nunca abre janela
        raise OSError("O Windows não conseguiu abrir a senha guardada. Cadastre o certificado de novo.")
    try:
        return ctypes.string_at(saida.dado, saida.tam)
    finally:
        ctypes.windll.kernel32.LocalFree(saida.dado)


def cifrar(texto: str) -> str:
    if sys.platform != "win32":
        return texto  # fora do Windows (servidor, testes) vale a permissão 600 do arquivo
    return "DPAPI:" + base64.b64encode(_dpapi(texto.encode(), True)).decode()


def decifrar(texto: str) -> str:
    return _dpapi(base64.b64decode(texto[6:]), False).decode() if texto.startswith("DPAPI:") else texto
