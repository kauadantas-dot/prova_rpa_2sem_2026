from __future__ import annotations

import csv
import math
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


class ValidadorCNPJ:
    """Validacao matematica (2 digitos verificadores) e mascara oficial de CNPJ."""

    @staticmethod
    def extrair_digitos(texto: str | None) -> str:
        return "".join(ch for ch in (texto or "") if ch.isdigit())

    @staticmethod
    def _calcular_dv(bloco: str) -> str:
        comprimento = len(bloco)
        soma = sum(
            int(ch) * (2 + (comprimento - 1 - pos) % 8)
            for pos, ch in enumerate(bloco)
        )
        resto = soma % 11
        return "0" if resto < 2 else str(11 - resto)

    @classmethod
    def eh_valido(cls, cnpj_bruto: str | None) -> bool:
        digitos = cls.extrair_digitos(cnpj_bruto)
        if len(digitos) != 14 or len(set(digitos)) == 1:
            return False
        dv1 = cls._calcular_dv(digitos[:12])
        dv2 = cls._calcular_dv(digitos[:12] + dv1)
        return digitos.endswith(dv1 + dv2)

    @classmethod
    def formatar(cls, cnpj_bruto: str) -> str:
        digitos = cls.extrair_digitos(cnpj_bruto)
        if len(digitos) != 14:
            return (cnpj_bruto or "").strip()
        return f"{digitos[0:2]}.{digitos[2:5]}.{digitos[5:8]}/{digitos[8:12]}-{digitos[12:14]}"


def somente_digitos(texto: str | None) -> str:
    """Extrai apenas os algarismos de uma string."""
    return ValidadorCNPJ.extrair_digitos(texto)


def normalizar_chave_texto(texto: str | None) -> str:
    """Remove acentos e retorna texto em minusculas sem espacos nas extremidades."""
    decomposicao = unicodedata.normalize("NFKD", texto or "")
    sem_acentos = "".join(c for c in decomposicao if unicodedata.category(c) != "Mn")
    return sem_acentos.strip().casefold()


def normalizar_valor(valor_bruto: str | None) -> float | None:
    """Converte strings monetarias nos padroes BR/EN para float com 2 casas."""
    if not valor_bruto:
        return None
    limpo = re.sub(r"(?i)r\$|\s+", "", valor_bruto)
    if not limpo:
        return None
    if "," in limpo:
        limpo = limpo.replace(".", "").replace(",", ".")
    try:
        quantia = float(limpo)
    except ValueError:
        return None
    return round(quantia, 2) if math.isfinite(quantia) else None


def normalizar_data(data_bruta: str | None) -> str | None:
    """Aceita dd/mm/aaaa ou aaaa-mm-dd e devolve sempre dd/mm/aaaa."""
    candidato = (data_bruta or "").strip()
    if not candidato:
        return None
    for formato in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(candidato, formato).strftime("%d/%m/%Y")
        except ValueError:
            continue
    return None


def ler_celula_segura(linha: tuple[Any, ...], indice: int) -> Any:
    """Acessa uma celula de linha Excel sem estourar IndexError em linhas curtas."""
    return linha[indice] if 0 <= indice < len(linha) else None


def gravar_csv(
    destino: Path,
    colunas: Sequence[str],
    registros: Iterable[Mapping[str, Any]],
) -> None:
    """Grava arquivo CSV UTF-8 com quebra de linha padrao Unix."""
    with destino.open("w", encoding="utf-8", newline="") as arquivo:
        writer = csv.DictWriter(arquivo, fieldnames=colunas, lineterminator="\n")
        writer.writeheader()
        writer.writerows(registros)
