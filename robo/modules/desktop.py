from __future__ import annotations

import csv
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pyautogui
import pygetwindow as gw
import pyperclip

from config.settings import Settings


@dataclass(frozen=True)
class PagamentoDesktop:
    id_pagamento: str
    cnpj: str
    valor: str
    vencimento: str

    def sequencia_campos(self) -> tuple[str, str, str, str]:
        return (self.id_pagamento, self.cnpj, self.valor, self.vencimento)


class AutomacaoErpDesktop:
    """Operador PyAutoGUI para digitacao de pagamentos aprovados no ERP Legado."""

    OFFSET_HORIZONTAL_PROPORCIONAL = 0.55
    OFFSET_VERTICAL_PX = 92

    def __init__(self, settings: Settings, logger: logging.Logger) -> None:
        self._settings = settings
        self._logger = logger

    @staticmethod
    def _ler_aprovados(caminho_csv: Path) -> list[PagamentoDesktop]:
        itens: list[PagamentoDesktop] = []
        with caminho_csv.open("r", encoding="utf-8", newline="") as fh:
            for linha in csv.DictReader(fh):
                if str(linha.get("status", "")).strip() != "APROVADO":
                    continue
                valor_br = f"{float(linha['valor']):.2f}".replace(".", ",")
                itens.append(
                    PagamentoDesktop(
                        id_pagamento=str(linha.get("id_pagamento", "")).strip(),
                        cnpj=str(linha.get("cnpj", "")).strip(),
                        valor=valor_br,
                        vencimento=str(linha.get("vencimento", "")).strip(),
                    )
                )
        return itens

    def _ativar_janela_alvo(self) -> Any | None:
        encontradas = gw.getWindowsWithTitle(self._settings.erp_desktop_titulo)
        if not encontradas:
            return None
        janela = encontradas[0]
        try:
            if janela.isMinimized:
                janela.restore()
            janela.activate()
            time.sleep(0.5)
        except Exception as err:
            self._logger.warning("Nao foi possivel focar '%s' diretamente: %s", self._settings.erp_desktop_titulo, err)
        return janela

    def _focar_primeiro_campo(self, janela: Any) -> None:
        coord_x = int(janela.left + janela.width * self.OFFSET_HORIZONTAL_PROPORCIONAL)
        coord_y = int(janela.top + self.OFFSET_VERTICAL_PX)
        pyautogui.click(coord_x, coord_y)
        time.sleep(0.3)

    @staticmethod
    def _colar_texto(conteudo: str) -> None:
        pyperclip.copy(conteudo)
        pyautogui.hotkey("ctrl", "a")
        pyautogui.hotkey("ctrl", "v")

    def _digitar_pagamento(self, pagamento: PagamentoDesktop) -> None:
        campos = pagamento.sequencia_campos()
        ultimo_indice = len(campos) - 1
        for indice, texto in enumerate(campos):
            self._colar_texto(texto)
            if indice < ultimo_indice:
                pyautogui.press("tab")
        pyautogui.press("enter")
        time.sleep(0.35)

    def _salvar_evidencia(self, nome_arquivo: str, rotulo: str) -> None:
        destino = self._settings.evidencias_dir / nome_arquivo
        pyautogui.screenshot(str(destino))
        self._logger.info("Evidencia %s registrada em %s", rotulo, destino)

    def executar(self) -> bool:
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = self._settings.pyautogui_pause

        csv_lote = self._settings.saida_dir / "lote_resultado.csv"
        if not csv_lote.is_file():
            self._logger.error("Arquivo %s ausente. Execute a etapa 'lote' primeiro.", csv_lote)
            return False

        aprovados = self._ler_aprovados(csv_lote)
        if not aprovados:
            self._logger.warning("Nenhum registro APROVADO disponivel em %s.", csv_lote)
            return True

        janela = self._ativar_janela_alvo()
        if janela is None:
            self._logger.error(
                "Janela '%s' nao localizada. Inicie 'python sistema/erp_desktop.py' antes da etapa desktop.",
                self._settings.erp_desktop_titulo,
            )
            return False

        self._settings.evidencias_dir.mkdir(parents=True, exist_ok=True)
        self._focar_primeiro_campo(janela)
        self._salvar_evidencia("antes_primeiro_lancamento.png", "inicial")

        total = len(aprovados)
        for indice, pagamento in enumerate(aprovados, start=1):
            self._digitar_pagamento(pagamento)
            self._logger.info(
                "ERP Desktop [%d/%d] | id=%s | valor=%s | venc=%s",
                indice,
                total,
                pagamento.id_pagamento,
                pagamento.valor,
                pagamento.vencimento,
            )

        self._salvar_evidencia("depois_ultimo_lancamento.png", "final")
        print(f"Total de registros lancados no ERP Desktop: {total}")
        self._logger.info("Automacao desktop concluida (%d lancamentos).", total)
        return True


def executar_desktop(settings: Settings, logger: logging.Logger) -> bool:
    """Lanca os pagamentos APROVADO de lote_resultado.csv no ERP Legado via PyAutoGUI."""
    return AutomacaoErpDesktop(settings=settings, logger=logger).executar()
