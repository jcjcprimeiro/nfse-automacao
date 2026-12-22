"""Carrega o arquivo .env (se existir) antes de qualquer módulo ler as configurações."""
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # sem python-dotenv, use variáveis de ambiente normais
    pass
