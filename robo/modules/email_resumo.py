from __future__ import annotations

import csv
import logging
import smtplib
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Sequence

import openpyxl

from config.logger import mascarar_email
from config.settings import Settings

MIME_XLSX_SUBTYPE = "vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass(frozen=True)
class MetricasExecucao:
    total_lote: int
    status_lote: Counter[str]
    total_catalogo: int
    faturas_validas: int
    faturas_pendentes: int
    faturas_com_anomalias: int
    total_anomalias: int
    total_erp: int
    status_erp: Counter[str]
    total_portal: int
    status_portal: Counter[str]


class ColetorMetricas:
    """Extrai indicadores consolidados dos artefatos produzidos em robo/saida/."""

    def __init__(self, saida_dir: Path) -> None:
        self._saida_dir = saida_dir

    @staticmethod
    def _agrupar_csv(caminho: Path, coluna: str) -> tuple[int, Counter[str]]:
        if not caminho.is_file():
            return 0, Counter()
        contagem: Counter[str] = Counter()
        quantidade = 0
        with caminho.open("r", encoding="utf-8", newline="") as fh:
            for registro in csv.DictReader(fh):
                quantidade += 1
                contagem[str(registro.get(coluna, "")).strip()] += 1
        return quantidade, contagem

    @staticmethod
    def _contar_csv(caminho: Path) -> int:
        if not caminho.is_file():
            return 0
        with caminho.open("r", encoding="utf-8", newline="") as fh:
            return sum(1 for _ in csv.DictReader(fh))

    @staticmethod
    def _resumir_xlsx(caminho: Path) -> tuple[int, int, int, int]:
        if not caminho.is_file():
            return 0, 0, 0, 0
        wb = openpyxl.load_workbook(caminho, data_only=True, read_only=True)
        try:
            qtd_faturas = (
                sum(1 for row in wb["faturas"].iter_rows(min_row=2, values_only=True) if any(row))
                if "faturas" in wb.sheetnames
                else 0
            )
            qtd_pendencias = (
                sum(1 for row in wb["pendencias"].iter_rows(min_row=2, values_only=True) if any(row))
                if "pendencias" in wb.sheetnames
                else 0
            )
            qtd_anomalias = 0
            arquivos_distintos: set[str] = set()
            if "anomalias" in wb.sheetnames:
                for row in wb["anomalias"].iter_rows(min_row=2, values_only=True):
                    if row and any(row):
                        qtd_anomalias += 1
                        if row[0] is not None:
                            arquivos_distintos.add(str(row[0]).strip())
            return qtd_faturas, qtd_pendencias, len(arquivos_distintos), qtd_anomalias
        finally:
            wb.close()

    def coletar(self) -> MetricasExecucao:
        tot_lote, st_lote = self._agrupar_csv(self._saida_dir / "lote_resultado.csv", "status")
        tot_cat = self._contar_csv(self._saida_dir / "catalogo.csv")
        fat_ok, fat_pend, fat_anom_dist, fat_anom_tot = self._resumir_xlsx(
            self._saida_dir / "relatorio_faturas.xlsx"
        )
        tot_erp, st_erp = self._agrupar_csv(self._saida_dir / "lancamentos_erp.csv", "status")
        tot_portal, st_portal = self._agrupar_csv(self._saida_dir / "portal_aprovacoes.csv", "status")

        return MetricasExecucao(
            total_lote=tot_lote,
            status_lote=st_lote,
            total_catalogo=tot_cat,
            faturas_validas=fat_ok,
            faturas_pendentes=fat_pend,
            faturas_com_anomalias=fat_anom_dist,
            total_anomalias=fat_anom_tot,
            total_erp=tot_erp,
            status_erp=st_erp,
            total_portal=tot_portal,
            status_portal=st_portal,
        )


class FormatadorResumo:
    """Converte MetricasExecucao em texto estruturado para o corpo do e-mail."""

    @staticmethod
    def _secao_contagem(titulo: str, contagem: Counter[str], chaves: Sequence[str]) -> list[str]:
        bloco = [titulo]
        bloco.extend(f"   - {chave}: {contagem.get(chave, 0)}" for chave in chaves)
        bloco.append("")
        return bloco

    @classmethod
    def renderizar(cls, metricas: MetricasExecucao) -> str:
        linhas = [
            "Resumo da Execucao - Robo de Contas a Pagar (ContaFacil BPO)",
            f"Data/Hora: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}",
            "",
        ]
        linhas.extend(
            cls._secao_contagem(
                f"1. Lotes de Pagamento (total: {metricas.total_lote}):",
                metricas.status_lote,
                ("APROVADO", "AUDITORIA", "REJEITADO_CADASTRO", "ERRO_CRITICO", "NAO_PROCESSADO"),
            )
        )
        linhas.extend(
            [
                "2. Catalogo de Precos:",
                f"   - Produtos coletados: {metricas.total_catalogo}",
                "",
                "3. Faturas em PDF e Relatorio Excel:",
                f"   - Faturas validas extraidas: {metricas.faturas_validas}",
                f"   - Faturas pendentes: {metricas.faturas_pendentes}",
                f"   - Faturas distintas com anomalias: {metricas.faturas_com_anomalias}",
                f"   - Total de registros de anomalias: {metricas.total_anomalias}",
                "",
            ]
        )
        linhas.extend(
            cls._secao_contagem(
                f"4. Lancamentos na API do ERP (total: {metricas.total_erp}):",
                metricas.status_erp,
                ("LANCADO", "JA_LANCADO", "FALHA"),
            )
        )
        linhas.extend(
            cls._secao_contagem(
                f"5. Aprovacoes no Portal de Fornecedores (total: {metricas.total_portal}):",
                metricas.status_portal,
                ("APROVADA", "AGUARDANDO_HUMANO"),
            )
        )
        linhas.append("Segue em anexo o relatorio completo relatorio_faturas.xlsx.")
        return "\n".join(linhas)


class EnviadorEmailSMTP:
    """Monta e despacha o e-mail de consolidacao com o anexo Excel via SMTP."""

    def __init__(self, settings: Settings, logger: logging.Logger) -> None:
        self._settings = settings
        self._logger = logger

    def _construir_mensagem(self, anexo: Path) -> EmailMessage:
        mensagem = EmailMessage()
        mensagem["From"] = self._settings.email_remetente
        mensagem["To"] = self._settings.email_destinatario
        mensagem["Subject"] = f"[RPA ContaFacil] Resumo da execucao - {datetime.now().strftime('%d/%m/%Y %H:%M')}"
        mensagem.set_content(montar_corpo_resumo(self._settings.saida_dir))
        mensagem.add_attachment(
            anexo.read_bytes(),
            maintype="application",
            subtype=MIME_XLSX_SUBTYPE,
            filename=anexo.name,
        )
        return mensagem

    def enviar(self) -> bool:
        anexo = self._settings.saida_dir / "relatorio_faturas.xlsx"
        if not anexo.is_file():
            self._logger.error("Relatorio para anexo nao localizado: %s", anexo)
            return False

        mensagem = self._construir_mensagem(anexo)
        try:
            with smtplib.SMTP(
                host=self._settings.smtp_host,
                port=self._settings.smtp_port,
                timeout=self._settings.timeout_segundos,
            ) as servidor:
                servidor.ehlo()
                if self._settings.smtp_use_tls:
                    servidor.starttls()
                    servidor.ehlo()
                if self._settings.smtp_usuario and self._settings.smtp_senha:
                    servidor.login(self._settings.smtp_usuario, self._settings.smtp_senha)
                servidor.send_message(mensagem)
        except (OSError, smtplib.SMTPException) as err:
            self._logger.error(
                "Falha no envio SMTP (%s:%d): %s",
                self._settings.smtp_host,
                self._settings.smtp_port,
                err,
            )
            return False

        self._logger.info(
            "Resumo enviado de %s para %s via %s:%d (TLS=%s) anexando %s.",
            mascarar_email(self._settings.email_remetente),
            mascarar_email(self._settings.email_destinatario),
            self._settings.smtp_host,
            self._settings.smtp_port,
            self._settings.smtp_use_tls,
            anexo.name,
        )
        return True


def montar_corpo_resumo(saida_dir: Path) -> str:
    """Consolida metricas das etapas anteriores em um corpo de e-mail legivel."""
    metricas = ColetorMetricas(saida_dir=saida_dir).coletar()
    return FormatadorResumo.renderizar(metricas)


def executar_email(settings: Settings, logger: logging.Logger) -> bool:
    """Gera o resumo consolidado com relatorio_faturas.xlsx em anexo e envia por SMTP."""
    return EnviadorEmailSMTP(settings=settings, logger=logger).enviar()
