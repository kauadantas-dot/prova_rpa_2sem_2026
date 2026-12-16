from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Mapping

from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

from config.settings import Settings
from modules.comum import gravar_csv, normalizar_chave_texto, normalizar_valor
from modules.estado import GerenciadorEstado

COLUNAS_PENDENCIAS = ("numero", "fornecedor", "cnpj", "categoria", "valor", "vencimento")
COLUNAS_APROVACOES = ("numero", "centro_custo", "status", "protocolo")

MAPA_CENTRO_CUSTO: Mapping[str, str] = {
    "tecnologia": "CC-100",
    "limpeza": "CC-200",
    "logistica": "CC-300",
    "escritorio": "CC-400",
    "marketing": "CC-500",
}


def obter_centro_custo(categoria: str | None) -> str | None:
    """Mapeia nome de categoria (ignorando acentos e maiusculas) para o codigo de centro de custo."""
    return MAPA_CENTRO_CUSTO.get(normalizar_chave_texto(categoria))


@dataclass(frozen=True)
class FaturaPendentePortal:
    numero: str
    fornecedor: str
    cnpj: str
    categoria: str
    valor: str
    valor_float: float
    vencimento: str
    url_aprovar: str

    def linha_pendencia(self) -> dict[str, str]:
        return {
            "numero": self.numero,
            "fornecedor": self.fornecedor,
            "cnpj": self.cnpj,
            "categoria": self.categoria,
            "valor": self.valor,
            "vencimento": self.vencimento,
        }


class SeletoresPortal:
    """Localizadores CSS e XPath usados na navegacao do Portal de Fornecedores."""

    CAMPO_USUARIO = (By.CSS_SELECTOR, "input#usuario")
    CAMPO_SENHA = (By.XPATH, "//input[@id='senha']")
    BOTAO_ENTRAR = (By.CSS_SELECTOR, "button#entrar")

    SPINNER_CARREGANDO = (By.CSS_SELECTOR, "#carregando")
    BLOCO_CONTEUDO = (By.CSS_SELECTOR, "#conteudo")
    TBODY_FATURAS = (By.XPATH, "//table[@id='tabela-faturas']/tbody")
    LINHAS_FATURAS = (By.XPATH, "//table[@id='tabela-faturas']/tbody/tr")
    INFO_PAGINA = (By.CSS_SELECTOR, "#info-pagina")
    BOTAO_PROXIMA = (By.CSS_SELECTOR, "button#proxima")
    LINK_APROVAR_REL = (By.XPATH, ".//a[contains(@class, 'aprovar')]")

    SELECT_CC = (By.CSS_SELECTOR, "select#centro-custo")
    IFRAME_OBS = (By.CSS_SELECTOR, "iframe#frame-observacao")
    TEXTAREA_OBS = (By.XPATH, "//textarea[@id='observacao']")
    BOTAO_APROVAR = (By.XPATH, "//button[@id='aprovar']")
    LINK_COMPROVANTE = (By.CSS_SELECTOR, "a#link-comprovante")
    PROTOCOLO = (By.XPATH, "//strong[@id='protocolo']")


class SessaoNavegador:
    """Gerenciador de contexto para inicializar Chrome/Edge e garantir encerramento limpo."""

    def __init__(self, headless: bool, logger: logging.Logger) -> None:
        self._headless = headless
        self._logger = logger
        self.driver: webdriver.Remote | None = None

    def _inicializar(self) -> webdriver.Remote:
        opcoes_chrome = ChromeOptions()
        if self._headless:
            opcoes_chrome.add_argument("--headless=new")
        for flag in ("--no-sandbox", "--disable-dev-shm-usage", "--window-size=1280,900"):
            opcoes_chrome.add_argument(flag)

        try:
            navegador = webdriver.Chrome(options=opcoes_chrome)
            self._logger.info("Navegador Chrome aberto (headless=%s).", self._headless)
            return navegador
        except WebDriverException as err:
            self._logger.warning("Chrome nao disponivel (%s); recorrendo ao Edge.", err)

        opcoes_edge = EdgeOptions()
        if self._headless:
            opcoes_edge.add_argument("--headless=new")
        opcoes_edge.add_argument("--window-size=1280,900")
        navegador = webdriver.Edge(options=opcoes_edge)
        self._logger.info("Navegador Edge aberto (headless=%s).", self._headless)
        return navegador

    def __enter__(self) -> webdriver.Remote:
        self.driver = self._inicializar()
        return self.driver

    def __exit__(self, *_exc: Any) -> None:
        if self.driver is not None:
            self.driver.quit()
            self._logger.info("Sessao WebDriver finalizada (driver.quit).")


class AutomacaoPortal:
    """Encapsula autenticacao, coleta paginada e aprovacao de faturas no Portal."""

    def __init__(
        self,
        driver: webdriver.Remote,
        settings: Settings,
        logger: logging.Logger,
        estado: GerenciadorEstado,
    ) -> None:
        self._driver = driver
        self._settings = settings
        self._logger = logger
        self._estado = estado
        self._wait = WebDriverWait(driver, timeout=max(10.0, settings.timeout_segundos))

    def _restaurar_aba_principal(self, handle_principal: str) -> None:
        try:
            for aba in list(self._driver.window_handles):
                if aba != handle_principal:
                    self._driver.switch_to.window(aba)
                    self._driver.close()
            if handle_principal in self._driver.window_handles:
                self._driver.switch_to.window(handle_principal)
            self._driver.switch_to.default_content()
        except Exception:
            pass

    def autenticar(self) -> None:
        self._driver.get(self._settings.portal_url)
        campo_user = self._wait.until(EC.visibility_of_element_located(SeletoresPortal.CAMPO_USUARIO))
        campo_pass = self._wait.until(EC.visibility_of_element_located(SeletoresPortal.CAMPO_SENHA))
        btn_entrar = self._wait.until(EC.element_to_be_clickable(SeletoresPortal.BOTAO_ENTRAR))

        campo_user.clear()
        campo_user.send_keys(self._settings.portal_usuario)
        campo_pass.clear()
        campo_pass.send_keys(self._settings.portal_senha)
        btn_entrar.click()

        self._wait.until(EC.url_contains("faturas.html"))
        self._logger.info("Autenticacao no Portal concluida.")

    def _ler_linha_tabela(self, tr: Any) -> FaturaPendentePortal:
        texto_cel = lambda css: tr.find_element(By.CSS_SELECTOR, css).text.strip()
        valor_bruto = texto_cel("td.valor")
        valor_num = normalizar_valor(valor_bruto)
        href = tr.find_element(*SeletoresPortal.LINK_APROVAR_REL).get_attribute("href") or ""

        return FaturaPendentePortal(
            numero=texto_cel("td.numero"),
            fornecedor=texto_cel("td.fornecedor"),
            cnpj=texto_cel("td.cnpj"),
            categoria=texto_cel("td.categoria"),
            valor=f"{valor_num:.2f}" if valor_num is not None else valor_bruto,
            valor_float=valor_num if valor_num is not None else 0.0,
            vencimento=texto_cel("td.vencimento"),
            url_aprovar=href,
        )

    def coletar_pendencias(self) -> list[FaturaPendentePortal]:
        coletadas: list[FaturaPendentePortal] = []
        numero_pagina = 0

        while True:
            self._wait.until(EC.invisibility_of_element_located(SeletoresPortal.SPINNER_CARREGANDO))
            self._wait.until(EC.visibility_of_element_located(SeletoresPortal.BLOCO_CONTEUDO))
            self._wait.until(EC.presence_of_element_located(SeletoresPortal.TBODY_FATURAS))
            self._wait.until(lambda d: d.find_element(*SeletoresPortal.INFO_PAGINA).text.strip() != "")

            numero_pagina += 1
            rotulo_pag = self._driver.find_element(*SeletoresPortal.INFO_PAGINA).text.strip()
            linhas = self._driver.find_elements(*SeletoresPortal.LINHAS_FATURAS)
            coletadas.extend(self._ler_linha_tabela(tr) for tr in linhas)
            self._logger.info("Pagina %d (%s): %d registros lidos.", numero_pagina, rotulo_pag, len(linhas))

            btn_proxima = self._driver.find_element(*SeletoresPortal.BOTAO_PROXIMA)
            if not btn_proxima.is_enabled():
                break

            tbody_antigo = self._driver.find_element(*SeletoresPortal.TBODY_FATURAS)
            btn_proxima.click()
            self._wait.until(EC.staleness_of(tbody_antigo))
            self._wait.until(EC.visibility_of_element_located(SeletoresPortal.BLOCO_CONTEUDO))
            self._wait.until(
                lambda d, anterior=rotulo_pag: d.find_element(*SeletoresPortal.INFO_PAGINA).text.strip() != anterior
            )

        return coletadas

    def _aprovar_item(self, fatura: FaturaPendentePortal, centro_custo: str) -> str:
        self._driver.get(fatura.url_aprovar)

        opcao_xpath = f"//select[@id='centro-custo']/option[@value='{centro_custo}']"
        self._wait.until(
            lambda d: d.find_element(*SeletoresPortal.SELECT_CC).is_enabled()
            and bool(d.find_elements(By.XPATH, opcao_xpath))
        )
        Select(self._driver.find_element(*SeletoresPortal.SELECT_CC)).select_by_value(centro_custo)

        self._wait.until(EC.frame_to_be_available_and_switch_to_it(SeletoresPortal.IFRAME_OBS))
        try:
            caixa_obs = self._wait.until(EC.visibility_of_element_located(SeletoresPortal.TEXTAREA_OBS))
            caixa_obs.clear()
            caixa_obs.send_keys(f"Aprovado pelo robo - RA {self._settings.seu_ra}")
        finally:
            self._driver.switch_to.default_content()

        self._wait.until(EC.element_to_be_clickable(SeletoresPortal.BOTAO_APROVAR)).click()
        self._wait.until(EC.alert_is_present()).accept()

        link_comp = self._wait.until(EC.element_to_be_clickable(SeletoresPortal.LINK_COMPROVANTE))
        aba_origem = self._driver.current_window_handle
        total_abas = len(self._driver.window_handles)

        try:
            link_comp.click()
            self._wait.until(EC.number_of_windows_to_be(total_abas + 1))
            aba_comprovante = next(h for h in self._driver.window_handles if h != aba_origem)
            self._driver.switch_to.window(aba_comprovante)

            self._wait.until(
                lambda d: bool(d.find_elements(*SeletoresPortal.PROTOCOLO))
                and d.find_element(*SeletoresPortal.PROTOCOLO).text.strip() != ""
            )
            protocolo = self._driver.find_element(*SeletoresPortal.PROTOCOLO).text.strip()
        finally:
            self._restaurar_aba_principal(aba_origem)

        self._logger.info("Fatura %s aprovada (cc=%s, protocolo=%s).", fatura.numero, centro_custo, protocolo)
        return protocolo

    def executar_fluxo(self) -> bool:
        self.autenticar()
        pendencias = self.coletar_pendencias()

        arq_pendencias = self._settings.saida_dir / "portal_pendencias.csv"
        gravar_csv(arq_pendencias, COLUNAS_PENDENCIAS, (p.linha_pendencia() for p in pendencias))
        self._logger.info("Pendencias gravadas em %s (%d faturas).", arq_pendencias, len(pendencias))

        aba_base = self._driver.current_window_handle
        aprovacoes: list[dict[str, str]] = []
        vistos: set[str] = set()
        tudo_ok = True

        for fatura in pendencias:
            numero = fatura.numero
            vistos.add(numero)
            try:
                salvo = self._estado.obter_portal(numero)
                if salvo is not None and salvo.get("status") == "APROVADA":
                    self._logger.info(
                        "Fatura %s ja aprovada no estado local (protocolo=%s).",
                        numero,
                        salvo.get("protocolo", ""),
                    )
                    aprovacoes.append(
                        {
                            "numero": numero,
                            "centro_custo": str(salvo.get("centro_custo", "")),
                            "status": "APROVADA",
                            "protocolo": str(salvo.get("protocolo", "")),
                        }
                    )
                    continue

                if fatura.valor_float > self._settings.limite_alcada:
                    self._logger.warning(
                        "Fatura %s excede LIMITE_ALCADA (%.2f > %.2f) -> AGUARDANDO_HUMANO.",
                        numero,
                        fatura.valor_float,
                        self._settings.limite_alcada,
                    )
                    aprovacoes.append(
                        {"numero": numero, "centro_custo": "", "status": "AGUARDANDO_HUMANO", "protocolo": ""}
                    )
                    continue

                centro_custo = obter_centro_custo(fatura.categoria)
                if not centro_custo:
                    self._logger.error("Sem centro de custo para categoria %r (fatura %s).", fatura.categoria, numero)
                    tudo_ok = False
                    aprovacoes.append(
                        {"numero": numero, "centro_custo": "", "status": "AGUARDANDO_HUMANO", "protocolo": ""}
                    )
                    continue

                protocolo = self._aprovar_item(fatura, centro_custo)
                self._estado.registrar_portal(
                    numero=numero,
                    centro_custo=centro_custo,
                    status="APROVADA",
                    protocolo=protocolo,
                )
                aprovacoes.append(
                    {
                        "numero": numero,
                        "centro_custo": centro_custo,
                        "status": "APROVADA",
                        "protocolo": protocolo,
                    }
                )
            except Exception as err:
                tudo_ok = False
                self._logger.error("Falha ao aprovar fatura %s: %s", numero, err)
                self._restaurar_aba_principal(aba_base)

        for num_salvo, dados in sorted(self._estado.listar_portal().items()):
            if num_salvo not in vistos and dados.get("status") == "APROVADA":
                aprovacoes.append(
                    {
                        "numero": num_salvo,
                        "centro_custo": str(dados.get("centro_custo", "")),
                        "status": "APROVADA",
                        "protocolo": str(dados.get("protocolo", "")),
                    }
                )

        arq_aprovacoes = self._settings.saida_dir / "portal_aprovacoes.csv"
        gravar_csv(arq_aprovacoes, COLUNAS_APROVACOES, aprovacoes)
        self._logger.info("Aprovacoes salvas em %s (%d registros).", arq_aprovacoes, len(aprovacoes))
        return tudo_ok


def executar_portal(settings: Settings, logger: logging.Logger, estado: GerenciadorEstado) -> bool:
    """Executa login, extracao de pendencias e aprovacao de faturas elegiveis no Portal."""
    settings.saida_dir.mkdir(parents=True, exist_ok=True)
    try:
        with SessaoNavegador(headless=settings.selenium_headless, logger=logger) as driver:
            fluxo = AutomacaoPortal(driver=driver, settings=settings, logger=logger, estado=estado)
            return fluxo.executar_fluxo()
    except Exception as err:
        logger.error("Erro critico na automacao do Portal: %s", err)
        return False
