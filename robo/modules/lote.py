from __future__ import annotations

import csv
import logging
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Iterable, Mapping

import openpyxl

from config.settings import Settings
from modules.comum import (
    ValidadorCNPJ,
    gravar_csv,
    ler_celula_segura,
    normalizar_chave_texto,
    normalizar_data,
    normalizar_valor,
    somente_digitos,
)

COLUNAS_SAIDA = ("lote", "id_pagamento", "cnpj", "valor", "vencimento", "status")


class StatusLote(str, Enum):
    APROVADO = "APROVADO"
    AUDITORIA = "AUDITORIA"
    REJEITADO_CADASTRO = "REJEITADO_CADASTRO"
    ERRO_CRITICO = "ERRO_CRITICO"
    NAO_PROCESSADO = "NAO_PROCESSADO"


@dataclass(frozen=True)
class RegistroResultadoLote:
    lote: str
    id_pagamento: str
    cnpj: str
    valor: str
    vencimento: str
    status: StatusLote

    def como_dict(self) -> dict[str, str]:
        return {
            "lote": self.lote,
            "id_pagamento": self.id_pagamento,
            "cnpj": self.cnpj,
            "valor": self.valor,
            "vencimento": self.vencimento,
            "status": self.status.value,
        }


def limpar_campos(registro: Mapping[str | None, str | None]) -> dict[str, str]:
    """Higieniza nomes de colunas e valores de uma linha CSV."""
    return {
        chave.strip(): (valor or "").strip()
        for chave, valor in registro.items()
        if chave is not None
    }


def validar_cnpj(cnpj_bruto: str | None) -> bool:
    """Valida CNPJ com 14 digitos e verificacao dos dois digitos de controle."""
    return ValidadorCNPJ.eh_valido(cnpj_bruto)


def formatar_cnpj(cnpj_bruto: str) -> str:
    """Formata CNPJ valido na mascara 00.000.000/0000-00."""
    return ValidadorCNPJ.formatar(cnpj_bruto)


class ProcessadorLotes:
    """Aplica as 5 regras de negocio sobre lotes de pagamento e consolida o CSV de saida."""

    def __init__(
        self,
        categorias_fornecedores: Mapping[str, str],
        limite_alcada: float,
        limite_marketing: float,
        logger: logging.Logger | None = None,
    ) -> None:
        self._categorias = categorias_fornecedores
        self._limite_alcada = limite_alcada
        self._limite_marketing = limite_marketing
        self._logger = logger

    def _registrar_decisao(
        self,
        nome_lote: str,
        id_pagamento: str,
        status: StatusLote,
        motivo: str,
    ) -> None:
        if self._logger:
            self._logger.info("Lote %s | %s -> %s", nome_lote, id_pagamento, status.value)
            self._logger.warning("Lote %s | %s | %s (%s)", nome_lote, id_pagamento, status.value, motivo)

    def _classificar_valido(
        self,
        nome_lote: str,
        id_pagamento: str,
        cnpj_mascarado: str,
        cnpj_digitos: str,
        valor: float,
        valor_fmt: str,
        vencimento: str,
    ) -> RegistroResultadoLote:
        if valor > self._limite_alcada:
            self._registrar_decisao(
                nome_lote,
                id_pagamento,
                StatusLote.AUDITORIA,
                f"valor {valor_fmt} excede limite_alcada {self._limite_alcada:.2f}",
            )
            return RegistroResultadoLote(
                nome_lote, id_pagamento, cnpj_mascarado, valor_fmt, vencimento, StatusLote.AUDITORIA
            )

        categoria = normalizar_chave_texto(self._categorias.get(cnpj_digitos, ""))
        if categoria == "marketing" and valor > self._limite_marketing:
            self._registrar_decisao(
                nome_lote,
                id_pagamento,
                StatusLote.AUDITORIA,
                f"categoria Marketing com valor {valor_fmt} > limite_marketing {self._limite_marketing:.2f}",
            )
            return RegistroResultadoLote(
                nome_lote, id_pagamento, cnpj_mascarado, valor_fmt, vencimento, StatusLote.AUDITORIA
            )

        if self._logger:
            self._logger.info(
                "Lote %s | %s -> %s (valor=%s)",
                nome_lote,
                id_pagamento,
                StatusLote.APROVADO.value,
                valor_fmt,
            )
        return RegistroResultadoLote(
            nome_lote, id_pagamento, cnpj_mascarado, valor_fmt, vencimento, StatusLote.APROVADO
        )

    def processar(
        self,
        nome_lote: str,
        linhas: Iterable[Mapping[str | None, str | None]],
    ) -> list[dict[str, str]]:
        saida: list[RegistroResultadoLote] = []
        iterador = iter(linhas)

        for linha_bruta in iterador:
            campos = limpar_campos(linha_bruta)
            id_pag = campos.get("id_pagamento", "")
            cnpj_orig = campos.get("cnpj_fornecedor", "")
            quantia = normalizar_valor(campos.get("valor", ""))
            vencimento = normalizar_data(campos.get("vencimento", "")) or campos.get("vencimento", "")

            if quantia is None or quantia <= 0:
                saida.append(
                    RegistroResultadoLote(nome_lote, id_pag, "", "", "", StatusLote.ERRO_CRITICO)
                )
                if self._logger:
                    self._logger.error(
                        "Lote %s | %s | ERRO_CRITICO (valor=%r). Interrompendo leitura do lote.",
                        nome_lote,
                        id_pag,
                        campos.get("valor", ""),
                    )
                break

            valor_fmt = f"{quantia:.2f}"

            if not ValidadorCNPJ.eh_valido(cnpj_orig):
                saida.append(
                    RegistroResultadoLote(
                        nome_lote, id_pag, cnpj_orig, valor_fmt, vencimento, StatusLote.REJEITADO_CADASTRO
                    )
                )
                self._registrar_decisao(nome_lote, id_pag, StatusLote.REJEITADO_CADASTRO, "CNPJ invalido")
                continue

            saida.append(
                self._classificar_valido(
                    nome_lote=nome_lote,
                    id_pagamento=id_pag,
                    cnpj_mascarado=ValidadorCNPJ.formatar(cnpj_orig),
                    cnpj_digitos=ValidadorCNPJ.extrair_digitos(cnpj_orig),
                    valor=quantia,
                    valor_fmt=valor_fmt,
                    vencimento=vencimento,
                )
            )

        for linha_nao_lida in iterador:
            id_restante = limpar_campos(linha_nao_lida).get("id_pagamento", "")
            saida.append(
                RegistroResultadoLote(nome_lote, id_restante, "", "", "", StatusLote.NAO_PROCESSADO)
            )
            if self._logger:
                self._logger.info("Lote %s | %s marcado como NAO_PROCESSADO", nome_lote, id_restante)

        return [item.como_dict() for item in saida]


def processar_registros_lote(
    nome_lote: str,
    linhas: list[dict[str | None, str | None]],
    categorias_fornecedores: dict[str, str],
    limite_alcada: float,
    limite_marketing: float,
    logger: logging.Logger | None = None,
) -> list[dict[str, str]]:
    """Executa as 5 regras de validacao de lote na ordem especificada."""
    motor = ProcessadorLotes(
        categorias_fornecedores=categorias_fornecedores,
        limite_alcada=limite_alcada,
        limite_marketing=limite_marketing,
        logger=logger,
    )
    return motor.processar(nome_lote, linhas)


def carregar_categorias_fornecedores(
    fornecedores_path: Path,
    logger: logging.Logger | None = None,
) -> dict[str, str]:
    """Le dados/fornecedores.xlsx e mapeia {documento_digitos: categoria}."""
    mapa: dict[str, str] = {}
    workbook = None
    try:
        workbook = openpyxl.load_workbook(fornecedores_path, data_only=True, read_only=True)
        planilha = workbook.active
        iter_linhas = planilha.iter_rows(values_only=True)
        cabecalho = next(iter_linhas, None)
        if cabecalho:
            colunas = {
                str(titulo).strip().casefold(): idx
                for idx, titulo in enumerate(cabecalho)
                if titulo is not None
            }
            pos_doc = colunas.get("documento", 0)
            pos_cat = colunas.get("categoria", 2)
            for row in iter_linhas:
                if not row:
                    continue
                bruto_doc = ler_celula_segura(row, pos_doc)
                if bruto_doc is None:
                    continue
                chave = somente_digitos(str(bruto_doc))
                if not chave:
                    continue
                bruto_cat = ler_celula_segura(row, pos_cat)
                mapa[chave] = str(bruto_cat).strip() if bruto_cat is not None else ""
    except Exception as err:
        if logger:
            logger.error("Falha ao abrir cadastro de fornecedores (%s): %s", fornecedores_path, err)
    finally:
        if workbook is not None:
            workbook.close()
        if logger:
            logger.info("Leitura de fornecedores finalizada (%d itens carregados).", len(mapa))
    return mapa


def ler_arquivo_lote(
    caminho: Path,
    logger: logging.Logger | None = None,
) -> list[dict[str | None, str | None]] | None:
    """Carrega um CSV de lote delimitado por ';' tratando erros de E/S e decodificacao."""
    try:
        with caminho.open("r", encoding="utf-8-sig", newline="") as arquivo:
            return list(csv.DictReader(arquivo, delimiter=";"))
    except (OSError, UnicodeDecodeError, csv.Error) as err:
        if logger:
            logger.error("Erro na leitura do lote %s: %s", caminho, err)
        return None
    finally:
        if logger:
            logger.info("Tentativa de leitura concluida para %s.", caminho.name)


def executar_lote(settings: Settings, logger: logging.Logger) -> bool:
    """Processa todos os CSVs em dados/lotes/ e grava robo/saida/lote_resultado.csv."""
    settings.saida_dir.mkdir(parents=True, exist_ok=True)
    categorias = carregar_categorias_fornecedores(settings.fornecedores_path, logger=logger)

    if not settings.lotes_dir.is_dir():
        logger.error("Pasta de lotes inexistente: %s", settings.lotes_dir)
        return False

    caminhos_csv = sorted(settings.lotes_dir.glob("*.csv"))
    if not caminhos_csv:
        logger.warning("Nenhum CSV encontrado em %s", settings.lotes_dir)
        return False

    motor = ProcessadorLotes(
        categorias_fornecedores=categorias,
        limite_alcada=settings.limite_alcada,
        limite_marketing=settings.limite_marketing,
        logger=logger,
    )

    consolidado: list[dict[str, str]] = []
    for arquivo in caminhos_csv:
        registros = ler_arquivo_lote(arquivo, logger=logger)
        if registros is not None:
            consolidado.extend(motor.processar(arquivo.stem, registros))

    destino = settings.saida_dir / "lote_resultado.csv"
    gravar_csv(destino, COLUNAS_SAIDA, consolidado)
    logger.info("Resultado de lotes gravado em %s (%d linhas).", destino, len(consolidado))
    return True
