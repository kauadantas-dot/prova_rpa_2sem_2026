from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


class FabricaLogger:
    """Constroi e gerencia o logger rotativo da aplicacao."""

    MAX_BYTES = 1024 * 1024
    BACKUP_COUNT = 3
    FORMATO_LINHA = "%(asctime)s | %(levelname)-8s | %(threadName)s | %(message)s"
    FORMATO_DATA = "%Y-%m-%d %H:%M:%S"

    @classmethod
    def _formatter(cls) -> logging.Formatter:
        return logging.Formatter(fmt=cls.FORMATO_LINHA, datefmt=cls.FORMATO_DATA)

    @classmethod
    def _handler_arquivo(cls, destino: Path) -> logging.Handler:
        handler = RotatingFileHandler(
            filename=destino,
            maxBytes=cls.MAX_BYTES,
            backupCount=cls.BACKUP_COUNT,
            encoding="utf-8",
        )
        handler.setLevel(logging.INFO)
        handler.setFormatter(cls._formatter())
        return handler

    @classmethod
    def _handler_terminal(cls) -> logging.Handler:
        handler = logging.StreamHandler(stream=sys.stdout)
        handler.setLevel(logging.INFO)
        handler.setFormatter(cls._formatter())
        return handler

    @classmethod
    def criar(cls, logs_dir: Path, nome: str = "robo_contafacil") -> logging.Logger:
        logs_dir.mkdir(parents=True, exist_ok=True)
        instancia = logging.getLogger(nome)
        instancia.setLevel(logging.INFO)
        instancia.propagate = False

        if not instancia.handlers:
            instancia.addHandler(cls._handler_arquivo(logs_dir / "robo.log"))
            instancia.addHandler(cls._handler_terminal())
        return instancia


def mascarar_email(email: str) -> str:
    """Ofusca usuario e host de e-mail para proteger dados pessoais em log (LGPD)."""
    bruto = (email or "").strip()
    local, separador, dominio = bruto.partition("@")
    if not separador or not local or not dominio:
        return "***"

    visivel_local = local[:2] if len(local) > 2 else local[:1]
    raiz_dominio, ponto, extensao = dominio.partition(".")
    if ponto and raiz_dominio:
        dominio_ofuscado = f"{raiz_dominio[0]}***.{extensao}"
    else:
        dominio_ofuscado = "***"
    return f"{visivel_local}***@{dominio_ofuscado}"


def configurar_logger(logs_dir: Path, nome: str = "robo_contafacil") -> logging.Logger:
    """Retorna o logger central configurado com rotacao de arquivo e saida em console."""
    return FabricaLogger.criar(logs_dir=logs_dir, nome=nome)
