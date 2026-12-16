from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import openpyxl
import requests
from tenacity import RetryError, Retrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from config.settings import Settings
from modules.comum import gravar_csv
from modules.estado import GerenciadorEstado

COLUNAS_LANCAMENTOS = ("numero", "status", "id_erp", "tentativas")
_SENTINELA_FIM = object()


class ErroTemporarioERP(RuntimeError):
    """Sinaliza indisponibilidade transitoria (HTTP 503) elegivel para retentativa."""


@dataclass(frozen=True)
class ResultadoLancamento:
    numero: str
    status: str
    id_erp: str
    tentativas: int

    def como_dict(self) -> dict[str, Any]:
        return {
            "numero": self.numero,
            "status": self.status,
            "id_erp": self.id_erp,
            "tentativas": self.tentativas,
        }


class ClienteErpAPI:
    """Encapsula o envio individual de faturas ao ERP com politica de retry exponencial."""

    def __init__(self, settings: Settings, estado: GerenciadorEstado, logger: logging.Logger) -> None:
        self._settings = settings
        self._estado = estado
        self._logger = logger
        self._cabecalhos = {
            "Authorization": f"Bearer {settings.erp_token}",
            "Content-Type": "application/json",
            "User-Agent": settings.user_agent,
        }

    def enviar(self, sessao: requests.Session, payload: dict[str, Any]) -> ResultadoLancamento:
        numero = str(payload["numero"])
        contador = [0]

        def _executar_post() -> ResultadoLancamento:
            contador[0] += 1
            tentativa = contador[0]
            resp = sessao.post(
                self._settings.erp_api_url,
                json=payload,
                headers=self._cabecalhos,
                timeout=self._settings.timeout_segundos,
            )

            if resp.status_code == 201:
                id_erp = str(resp.json().get("id_erp", "")).strip()
                self._estado.registrar_erp(numero=numero, id_erp=id_erp, status="LANCADO")
                self._logger.info(
                    "Fatura %s registrada no ERP (id_erp=%s, tentativas=%d).",
                    numero,
                    id_erp,
                    tentativa,
                )
                return ResultadoLancamento(numero, "LANCADO", id_erp, tentativa)

            if resp.status_code == 409:
                corpo = resp.json() if resp.content else {}
                id_erp = str(corpo.get("id_erp", "")).strip()
                self._estado.registrar_erp(numero=numero, id_erp=id_erp, status="JA_LANCADO")
                self._logger.info(
                    "Fatura %s ja registrada previamente no ERP (HTTP 409, tentativas=%d).",
                    numero,
                    tentativa,
                )
                return ResultadoLancamento(numero, "JA_LANCADO", id_erp, tentativa)

            if resp.status_code == 503:
                self._logger.warning(
                    "HTTP 503 ao enviar %s (tentativa %d/%d); aplicando backoff.",
                    numero,
                    tentativa,
                    self._settings.max_retries,
                )
                raise ErroTemporarioERP(f"Servico ERP indisponivel para {numero}")

            self._logger.error(
                "Erro nao recuperavel (HTTP %d) para %s: %s",
                resp.status_code,
                numero,
                resp.text[:200],
            )
            return ResultadoLancamento(numero, "FALHA", "", tentativa)

        politica = Retrying(
            stop=stop_after_attempt(self._settings.max_retries),
            wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
            retry=retry_if_exception_type((ErroTemporarioERP, requests.RequestException)),
            reraise=False,
        )

        try:
            return politica(_executar_post)
        except RetryError as err:
            self._logger.error(
                "Esgotadas %d tentativas para fatura %s: %s",
                contador[0],
                numero,
                err.last_attempt.exception(),
            )
            return ResultadoLancamento(numero, "FALHA", "", contador[0])
        except Exception as err:
            self._logger.error("Falha inesperada no envio de %s: %s", numero, err)
            return ResultadoLancamento(numero, "FALHA", "", contador[0])


class FilaLancamentosERP:
    """Pipeline produtor-consumidor com queue.Queue e pool de threads para lancamentos ERP."""

    def __init__(self, settings: Settings, logger: logging.Logger, estado: GerenciadorEstado) -> None:
        self._settings = settings
        self._logger = logger
        self._estado = estado
        self._cliente = ClienteErpAPI(settings=settings, estado=estado, logger=logger)

    @staticmethod
    def _carregar_faturas_xlsx(caminho_xlsx: Path) -> list[dict[str, Any]]:
        wb = openpyxl.load_workbook(caminho_xlsx, data_only=True, read_only=True)
        try:
            ws = wb["faturas"]
            linhas = ws.iter_rows(values_only=True)
            cabecalho = next(linhas, None)
            if not cabecalho:
                return []
            mapa = {str(col).strip(): pos for pos, col in enumerate(cabecalho) if col is not None}
            itens: list[dict[str, Any]] = []
            for row in linhas:
                if not row or row[mapa["numero"]] is None:
                    continue
                itens.append(
                    {
                        "numero": str(row[mapa["numero"]]).strip(),
                        "documento": str(row[mapa["documento"]]).strip(),
                        "vencimento": str(row[mapa["vencimento"]]).strip(),
                        "valor_brl": round(float(row[mapa["valor_brl"]]), 2),
                    }
                )
            return itens
        finally:
            wb.close()

    def _consumir_fila(
        self,
        fila: queue.Queue[Any],
        resultados: dict[int, ResultadoLancamento],
        trava: threading.Lock,
    ) -> None:
        with requests.Session() as sessao:
            while True:
                tarefa = fila.get()
                try:
                    if tarefa is _SENTINELA_FIM:
                        return
                    indice, fatura = tarefa
                    desfecho = self._cliente.enviar(sessao, fatura)
                    with trava:
                        resultados[indice] = desfecho
                finally:
                    fila.task_done()

    def executar(self) -> bool:
        self._settings.saida_dir.mkdir(parents=True, exist_ok=True)
        relatorio = self._settings.saida_dir / "relatorio_faturas.xlsx"
        if not relatorio.is_file():
            self._logger.error("Planilha %s ausente. Execute 'faturas' previamente.", relatorio)
            return False

        faturas = self._carregar_faturas_xlsx(relatorio)
        if not faturas:
            self._logger.warning("Aba 'faturas' vazia em %s.", relatorio)

        fila: queue.Queue[Any] = queue.Queue()
        resultados: dict[int, ResultadoLancamento] = {}
        trava_resultados = threading.Lock()
        duplicatas_mesmo_lote: list[tuple[int, str]] = []
        vistos: set[str] = set()
        qtd_enfileiradas = 0
        qtd_ja_salvas = 0

        for idx, fatura in enumerate(faturas):
            numero = fatura["numero"]
            registro_previo = self._estado.obter_erp(numero)
            if registro_previo is not None:
                qtd_ja_salvas += 1
                id_previo = str(registro_previo.get("id_erp", ""))
                self._logger.info("Fatura %s ja persistida em estado.json (id_erp=%s); ignorando POST.", numero, id_previo)
                resultados[idx] = ResultadoLancamento(numero, "JA_LANCADO", id_previo, 0)
            elif numero in vistos:
                self._logger.warning("Numero duplicado %s na mesma execucao; diferindo para pos-conclusao.", numero)
                duplicatas_mesmo_lote.append((idx, numero))
            else:
                vistos.add(numero)
                fila.put((idx, fatura))
                qtd_enfileiradas += 1

        qtd_workers = max(2, self._settings.erp_workers)
        self._logger.info(
            "Iniciando %d workers ERP | enfileiradas=%d | ja_lancadas=%d | duplicatas=%d",
            qtd_workers,
            qtd_enfileiradas,
            qtd_ja_salvas,
            len(duplicatas_mesmo_lote),
        )

        pool = [
            threading.Thread(
                target=self._consumir_fila,
                args=(fila, resultados, trava_resultados),
                name=f"Worker-{indice}",
                daemon=False,
            )
            for indice in range(1, qtd_workers + 1)
        ]
        for thread in pool:
            thread.start()

        for _ in pool:
            fila.put(_SENTINELA_FIM)

        fila.join()
        for thread in pool:
            thread.join()

        for idx_dup, num_dup in duplicatas_mesmo_lote:
            gravado = self._estado.obter_erp(num_dup)
            if gravado is not None:
                resultados[idx_dup] = ResultadoLancamento(num_dup, "JA_LANCADO", str(gravado.get("id_erp", "")), 0)
            else:
                resultados[idx_dup] = ResultadoLancamento(num_dup, "FALHA", "", 0)

        linhas_finais = [resultados[pos].como_dict() for pos in sorted(resultados)]
        destino_csv = self._settings.saida_dir / "lancamentos_erp.csv"
        gravar_csv(destino_csv, COLUNAS_LANCAMENTOS, linhas_finais)

        total_falhas = sum(1 for reg in linhas_finais if reg["status"] == "FALHA")
        self._logger.info(
            "Lancamentos ERP salvos em %s (%d linhas, %d falhas).",
            destino_csv,
            len(linhas_finais),
            total_falhas,
        )
        return total_falhas == 0


def executar_erp(settings: Settings, logger: logging.Logger, estado: GerenciadorEstado) -> bool:
    """Envia faturas do relatorio Excel para a API REST do ERP com concorrencia e idempotencia."""
    return FilaLancamentosERP(settings=settings, logger=logger, estado=estado).executar()
