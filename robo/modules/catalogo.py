from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import requests

from config.settings import Settings
from modules.comum import gravar_csv, normalizar_valor

COLUNAS_CATALOGO = ("sku", "nome", "fornecedor", "preco", "em_promocao")


@dataclass(frozen=True)
class ProdutoCatalogo:
    sku: str
    nome: str
    fornecedor: str
    preco: str
    em_promocao: str

    def como_dict(self) -> dict[str, str]:
        return {
            "sku": self.sku,
            "nome": self.nome,
            "fornecedor": self.fornecedor,
            "preco": self.preco,
            "em_promocao": self.em_promocao,
        }


class RaspadorCatalogo:
    """Coletor HTML paginado do catalogo com observancia de robots.txt e Crawl-delay."""

    def __init__(self, settings: Settings, logger: logging.Logger) -> None:
        self._settings = settings
        self._logger = logger
        self._user_agent = settings.user_agent

    @staticmethod
    def _texto_limpo(elemento: Any) -> str:
        return " ".join(elemento.get_text().split()) if elemento is not None else ""

    def _carregar_robots(self, sessao: requests.Session) -> RobotFileParser:
        url_robots = f"{self._settings.base_url.rstrip('/')}/robots.txt"
        parser = RobotFileParser()
        parser.set_url(url_robots)
        resposta = sessao.get(url_robots, timeout=self._settings.timeout_segundos)
        if resposta.ok:
            parser.parse(resposta.text.splitlines())
            self._logger.info("Regras de robots.txt obtidas de %s", url_robots)
        else:
            self._logger.warning(
                "robots.txt respondeu HTTP %d; seguindo com politica vazia.",
                resposta.status_code,
            )
            parser.parse([])
        return parser

    def _extrair_card(self, card: Any) -> ProdutoCatalogo:
        sku = self._texto_limpo(card.select_one(".sku")) or str(card.get("data-sku") or "").strip()
        nome = self._texto_limpo(card.select_one(".produto-nome"))
        fornecedor = self._texto_limpo(card.select_one(".fornecedor"))

        tag_promo = card.select_one(".preco--promocional")
        if tag_promo is not None:
            preco_texto = tag_promo.get_text()
            promocao = "sim"
        else:
            tag_normal = card.select_one(".preco--regular")
            preco_texto = tag_normal.get_text() if tag_normal is not None else ""
            promocao = "nao"

        valor = normalizar_valor(preco_texto)
        preco_formatado = f"{valor:.2f}" if valor is not None else ""
        return ProdutoCatalogo(
            sku=sku,
            nome=nome,
            fornecedor=fornecedor,
            preco=preco_formatado,
            em_promocao=promocao,
        )

    @staticmethod
    def _localizar_link_proxima(soup: Any) -> str | None:
        ancora = soup.select_one("nav.paginacao a.proxima")
        if ancora is None:
            ancora = next(
                (
                    link
                    for link in soup.select("nav.paginacao a[href]")
                    if "proxim" in link.get_text().strip().casefold()
                ),
                None,
            )
        href = ancora.get("href") if ancora is not None else None
        return str(href).strip() if href else None

    def _analisar_pagina(self, html: str) -> tuple[list[ProdutoCatalogo], str | None]:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        itens = [self._extrair_card(card) for card in soup.select("article.produto-card")]
        return itens, self._localizar_link_proxima(soup)

    @staticmethod
    def _gravar_csv(destino: Path, produtos: list[ProdutoCatalogo]) -> None:
        ordenados = sorted(produtos, key=lambda prod: prod.sku)
        gravar_csv(destino, COLUNAS_CATALOGO, (prod.como_dict() for prod in ordenados))

    def executar(self) -> bool:
        self._settings.saida_dir.mkdir(parents=True, exist_ok=True)
        coletados: list[ProdutoCatalogo] = []
        urls_visitadas: set[str] = set()

        with requests.Session() as sessao:
            sessao.headers["User-Agent"] = self._user_agent
            try:
                robots = self._carregar_robots(sessao)
            except requests.RequestException as err:
                self._logger.error("Falha ao buscar robots.txt: %s", err)
                return False

            atraso_bruto = robots.crawl_delay(self._user_agent)
            atraso = float(atraso_bruto) if atraso_bruto is not None else 0.0
            self._logger.info("Coleta iniciada | User-Agent=%r | Crawl-delay=%.2fs", self._user_agent, atraso)

            url_corrente: str | None = self._settings.catalogo_url
            requisicoes_feitas = 0

            while url_corrente:
                if url_corrente in urls_visitadas:
                    self._logger.warning("Loop de paginacao detectado em %s; encerrando.", url_corrente)
                    break

                if not robots.can_fetch(self._user_agent, url_corrente):
                    self._logger.warning("robots.txt proibe coleta de %s; interrompendo.", url_corrente)
                    break

                if requisicoes_feitas > 0 and atraso > 0:
                    self._logger.info("Aguardando Crawl-delay de %.2fs antes de %s", atraso, url_corrente)
                    time.sleep(atraso)

                try:
                    resp = sessao.get(url_corrente, timeout=self._settings.timeout_segundos)
                except requests.RequestException as err:
                    self._logger.error("Erro HTTP ao requisitar %s: %s", url_corrente, err)
                    return False

                requisicoes_feitas += 1
                if resp.status_code != 200:
                    self._logger.error("Resposta HTTP %d inesperada em %s", resp.status_code, url_corrente)
                    return False

                urls_visitadas.add(url_corrente)
                itens_pagina, href_seguinte = self._analisar_pagina(resp.text)
                coletados.extend(itens_pagina)
                self._logger.info("Extraidos %d itens de %s", len(itens_pagina), url_corrente)

                if not href_seguinte:
                    break

                proxima_url = urljoin(url_corrente, href_seguinte)
                if not robots.can_fetch(self._user_agent, proxima_url):
                    self._logger.warning("Proxima pagina vetada pelo robots.txt: %s", proxima_url)
                    break
                url_corrente = proxima_url

        destino_csv = self._settings.saida_dir / "catalogo.csv"
        self._gravar_csv(destino_csv, coletados)
        self._logger.info("Catalogo exportado para %s (%d registros).", destino_csv, len(coletados))
        return True


def executar_catalogo(settings: Settings, logger: logging.Logger) -> bool:
    """Executa a raspagem do catalogo de precos e grava robo/saida/catalogo.csv."""
    return RaspadorCatalogo(settings=settings, logger=logger).executar()
