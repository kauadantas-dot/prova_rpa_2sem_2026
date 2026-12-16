from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import openpyxl

from config.logger import mascarar_email
from config.settings import Settings
from modules.comum import ValidadorCNPJ, ler_celula_segura, normalizar_data, somente_digitos

CAMPOS_OBRIGATORIOS: tuple[str, ...] = (
    "numero",
    "documento",
    "emissao",
    "vencimento",
    "valor_original",
    "email_contato",
)


@dataclass(frozen=True)
class FornecedorInfo:
    razao_social: str
    categoria: str
    email: str
    moeda: str

    def como_dict(self) -> dict[str, str]:
        return {
            "razao_social": self.razao_social,
            "categoria": self.categoria,
            "email": self.email,
            "moeda": self.moeda,
        }


class ExtratorFaturaPDF:
    """Interpreta texto extraido de faturas PDF nos tres leiautes suportados."""

    _PADRAO_NUMERO = re.compile(r"\b(NF-\d{4}-\d{4})\b", re.IGNORECASE)
    _PADRAO_DOC_ROTULO = re.compile(
        r"(?:CNPJ|Tax\s+ID|Supplier\s+ID|NIF)\s*[:.]?\s*([\d./-]{9,18})",
        re.IGNORECASE,
    )
    _PADRAO_CNPJ_LIVRE = re.compile(r"\b(\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})\b")
    _PADRAO_EMISSAO = re.compile(
        r"(?:Emiss[aã]o|Issue\s+date|(?<!Due\s)Date)\s*[:.]?\s*(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})",
        re.IGNORECASE,
    )
    _PADRAO_VENCIMENTO = re.compile(
        r"(?:Vencimento|Due\s+date|Due)\s*[:.]?\s*(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})",
        re.IGNORECASE,
    )
    _PADRAO_TOTAL = re.compile(
        r"\b(?:VALOR\s+TOTAL|Total)\s*[:.]?\s*(?:(?:R\$|BRL|USD|EUR)\s*)?(\d[\d.,]*)",
        re.IGNORECASE | re.MULTILINE,
    )
    _PADRAO_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

    @staticmethod
    def converter_valor(bruto: str | None) -> float | None:
        if not bruto:
            return None
        limpo = "".join(bruto.split())
        if not limpo:
            return None

        if "," in limpo and "." in limpo:
            formato_br = limpo.rindex(",") > limpo.rindex(".")
            limpo = limpo.replace(".", "").replace(",", ".") if formato_br else limpo.replace(",", "")
        elif "," in limpo:
            limpo = limpo.replace(",", ".")

        try:
            numero = float(limpo)
        except ValueError:
            return None
        return round(numero, 2) if math.isfinite(numero) else None

    @staticmethod
    def normalizar_documento(doc_bruto: str | None) -> str | None:
        digitos = somente_digitos(doc_bruto)
        if len(digitos) == 14:
            return ValidadorCNPJ.formatar(digitos)
        if len(digitos) == 9:
            return digitos
        return None

    @classmethod
    def extrair_texto_arquivo(cls, caminho_pdf: Path) -> str:
        from pypdf import PdfReader

        leitor = PdfReader(str(caminho_pdf))
        conteudo = "\n".join(pagina.extract_text() or "" for pagina in leitor.pages).strip()
        if not conteudo:
            raise ValueError("PDF sem camada de texto legivel.")
        return conteudo

    @classmethod
    def extrair_campos(cls, texto: str) -> dict[str, Any]:
        achado_num = cls._PADRAO_NUMERO.search(texto)
        achado_doc = cls._PADRAO_DOC_ROTULO.search(texto) or cls._PADRAO_CNPJ_LIVRE.search(texto)
        achado_emissao = cls._PADRAO_EMISSAO.search(texto)
        achado_venc = cls._PADRAO_VENCIMENTO.search(texto)
        achado_total = cls._PADRAO_TOTAL.search(texto)
        achado_email = cls._PADRAO_EMAIL.search(texto)

        return {
            "numero": achado_num.group(1).upper() if achado_num else None,
            "documento": cls.normalizar_documento(achado_doc.group(1)) if achado_doc else None,
            "emissao": normalizar_data(achado_emissao.group(1)) if achado_emissao else None,
            "vencimento": normalizar_data(achado_venc.group(1)) if achado_venc else None,
            "valor_original": cls.converter_valor(achado_total.group(1)) if achado_total else None,
            "email_contato": achado_email.group(0).strip() if achado_email else None,
        }


class AnalisadorAnomalias:
    """Detecta inconsistencias de duplicidade, datas e alcada nas faturas extraidas."""

    def __init__(self, limite_alcada: float) -> None:
        self._limite_alcada = limite_alcada

    def analisar(self, faturas: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
        ocorrencias: list[dict[str, str]] = []
        frequencia = Counter(f["numero"] for f in faturas)

        for fat in faturas:
            arquivo = str(fat["arquivo"])
            numero = str(fat["numero"])

            if frequencia[numero] > 1:
                ocorrencias.append(
                    {
                        "arquivo": arquivo,
                        "tipo": "NUMERO_DUPLICADO",
                        "detalhe": f"Numero {numero} encontrado em {frequencia[numero]} arquivos.",
                    }
                )

            data_emissao = datetime.strptime(str(fat["emissao"]), "%d/%m/%Y").date()
            data_venc = datetime.strptime(str(fat["vencimento"]), "%d/%m/%Y").date()
            if data_venc < data_emissao:
                ocorrencias.append(
                    {
                        "arquivo": arquivo,
                        "tipo": "VENCIMENTO_ANTES_EMISSAO",
                        "detalhe": (
                            f"Vencimento ({fat['vencimento']}) anterior a emissao ({fat['emissao']})."
                        ),
                    }
                )

            valor_reais = float(fat["valor_brl"])
            if valor_reais > self._limite_alcada:
                ocorrencias.append(
                    {
                        "arquivo": arquivo,
                        "tipo": "VALOR_ACIMA_ALCADA",
                        "detalhe": f"Valor BRL {valor_reais:.2f} acima da alcada ({self._limite_alcada:.2f}).",
                    }
                )

        ocorrencias.sort(key=lambda reg: (reg["arquivo"], reg["tipo"]))
        return ocorrencias


class ClienteCotacoes:
    """Consulta concorrente das taxas de cambio usando httpx.AsyncClient e asyncio.gather."""

    def __init__(self, base_url: str, timeout_segundos: float, user_agent: str, logger: logging.Logger) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_segundos
        self._user_agent = user_agent
        self._logger = logger

    async def _consultar_moeda(self, client: Any, moeda: str) -> tuple[str, float]:
        par = f"{moeda}-BRL"
        resp = await client.get(f"{self._base_url}/{par}")
        resp.raise_for_status()
        corpo = resp.json()
        chave = f"{moeda}BRL"
        if chave not in corpo or "bid" not in corpo[chave]:
            raise ValueError(f"Payload de cotacao invalido para {par}: {corpo!r}")
        return moeda, float(corpo[chave]["bid"])

    async def obter_taxas(self, moedas: Sequence[str]) -> dict[str, float]:
        import httpx

        taxas: dict[str, float] = {"BRL": 1.0}
        alvos = sorted({m.upper() for m in moedas if m.upper() != "BRL"})
        if not alvos:
            return taxas

        marca_inicio = time.perf_counter()
        async with httpx.AsyncClient(
            timeout=self._timeout,
            headers={"User-Agent": self._user_agent},
        ) as client:
            pares = await asyncio.gather(*(self._consultar_moeda(client, m) for m in alvos))
        decorrido = time.perf_counter() - marca_inicio

        taxas.update(pares)
        self._logger.info(
            "Cotacoes (%s) coletadas em paralelo em %.2fs: %s",
            ", ".join(alvos),
            decorrido,
            {m: taxas[m] for m in alvos},
        )
        return taxas


class GeradorRelatorioExcel:
    """Monta a planilha relatorio_faturas.xlsx com as quatro abas padronizadas."""

    _COLUNAS_FATURAS = (
        "arquivo",
        "numero",
        "documento",
        "razao_social",
        "categoria",
        "emissao",
        "vencimento",
        "moeda",
        "valor_original",
        "cotacao",
        "valor_brl",
        "email_contato",
    )

    @classmethod
    def salvar(
        cls,
        destino: Path,
        faturas: Sequence[Mapping[str, Any]],
        pendencias: Sequence[Mapping[str, str]],
        resumo_fornecedor: Sequence[Mapping[str, Any]],
        anomalias: Sequence[Mapping[str, str]],
    ) -> None:
        especificacoes: list[tuple[str, tuple[str, ...], Sequence[Mapping[str, Any]]]] = [
            ("faturas", cls._COLUNAS_FATURAS, faturas),
            ("pendencias", ("arquivo", "motivo"), pendencias),
            ("resumo_fornecedor", ("razao_social", "qtd_faturas", "total_brl"), resumo_fornecedor),
            ("anomalias", ("arquivo", "tipo", "detalhe"), anomalias),
        ]

        wb = openpyxl.Workbook()
        for indice, (titulo, colunas, registros) in enumerate(especificacoes):
            ws = wb.active if indice == 0 else wb.create_sheet(title=titulo)
            ws.title = titulo
            ws.append(list(colunas))
            for item in registros:
                ws.append([item[col] for col in colunas])
        wb.save(destino)


def parse_valor_fatura(valor_bruto: str | None) -> float | None:
    """Converte valor monetario em formato BR ou EN para float arredondado."""
    return ExtratorFaturaPDF.converter_valor(valor_bruto)


def normalizar_documento_fatura(doc_bruto: str | None) -> str | None:
    """Retorna CNPJ mascarado (14 digitos) ou NIF estrangeiro (9 digitos)."""
    return ExtratorFaturaPDF.normalizar_documento(doc_bruto)


def extrair_campos_texto_fatura(texto: str) -> dict[str, Any]:
    """Extrai os seis campos obrigatorios a partir do texto de uma fatura PDF."""
    return ExtratorFaturaPDF.extrair_campos(texto)


def detectar_anomalias(faturas: list[dict[str, Any]], limite_alcada: float) -> list[dict[str, str]]:
    """Identifica NUMERO_DUPLICADO, VENCIMENTO_ANTES_EMISSAO e VALOR_ACIMA_ALCADA."""
    return AnalisadorAnomalias(limite_alcada=limite_alcada).analisar(faturas)


def carregar_fornecedores(fornecedores_path: Path, logger: logging.Logger) -> dict[str, dict[str, str]]:
    """Carrega dados/fornecedores.xlsx indexando cada fornecedor pelos digitos do documento."""
    cadastro: dict[str, dict[str, str]] = {}
    wb = None
    try:
        wb = openpyxl.load_workbook(fornecedores_path, data_only=True, read_only=True)
        ws = wb.active
        linhas = ws.iter_rows(values_only=True)
        cabecalho = next(linhas, None)
        if cabecalho:
            posicoes = {
                str(col).strip().casefold(): idx
                for idx, col in enumerate(cabecalho)
                if col is not None
            }
            p_doc = posicoes.get("documento", 0)
            p_razao = posicoes.get("razao_social", 1)
            p_cat = posicoes.get("categoria", 2)
            p_email = posicoes.get("email", 3)
            p_moeda = posicoes.get("moeda", 4)

            for row in linhas:
                if not row:
                    continue
                bruto_doc = ler_celula_segura(row, p_doc)
                if bruto_doc is None:
                    continue
                chave = somente_digitos(str(bruto_doc))
                if not chave:
                    continue
                info = FornecedorInfo(
                    razao_social=str(ler_celula_segura(row, p_razao) or "").strip(),
                    categoria=str(ler_celula_segura(row, p_cat) or "").strip(),
                    email=str(ler_celula_segura(row, p_email) or "").strip(),
                    moeda=str(ler_celula_segura(row, p_moeda) or "BRL").strip().upper(),
                )
                cadastro[chave] = info.como_dict()
    except Exception as err:
        logger.error("Erro ao ler cadastro de fornecedores %s: %s", fornecedores_path, err)
    finally:
        if wb is not None:
            wb.close()
        logger.info("Cadastro de fornecedores lido (%d entradas).", len(cadastro))
    return cadastro


async def buscar_cotacoes_async(
    cotacao_api_url: str,
    moedas: list[str],
    timeout_segundos: float,
    user_agent: str,
    logger: logging.Logger,
) -> dict[str, float]:
    """Busca cotacoes de moedas estrangeiras concorrentemente com asyncio.gather."""
    cliente = ClienteCotacoes(
        base_url=cotacao_api_url,
        timeout_segundos=timeout_segundos,
        user_agent=user_agent,
        logger=logger,
    )
    return await cliente.obter_taxas(moedas)


class ProcessadorFaturas:
    """Coordena extracao de PDFs, consulta cambial, consolidacao por fornecedor e Excel."""

    def __init__(self, settings: Settings, logger: logging.Logger) -> None:
        self._settings = settings
        self._logger = logger

    def _consolidar_por_fornecedor(self, faturas: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        totais: dict[str, list[float]] = defaultdict(list)
        for fat in faturas:
            totais[str(fat["razao_social"])].append(float(fat["valor_brl"]))

        resumo = [
            {
                "razao_social": razao,
                "qtd_faturas": len(valores),
                "total_brl": round(sum(valores), 2),
            }
            for razao, valores in totais.items()
        ]
        resumo.sort(key=lambda item: (-item["total_brl"], item["razao_social"]))
        return resumo

    def executar(self) -> bool:
        self._settings.saida_dir.mkdir(parents=True, exist_ok=True)
        if not self._settings.faturas_dir.is_dir():
            self._logger.error("Pasta de faturas nao localizada: %s", self._settings.faturas_dir)
            return False

        fornecedores = carregar_fornecedores(self._settings.fornecedores_path, self._logger)
        moedas_alvo = {"USD", "EUR"} | {
            dados["moeda"]
            for dados in fornecedores.values()
            if dados.get("moeda") and dados["moeda"] != "BRL"
        }

        try:
            taxas = asyncio.run(
                buscar_cotacoes_async(
                    cotacao_api_url=self._settings.cotacao_api_url,
                    moedas=sorted(moedas_alvo),
                    timeout_segundos=self._settings.timeout_segundos,
                    user_agent=self._settings.user_agent,
                    logger=self._logger,
                )
            )
        except Exception as err:
            self._logger.error("Erro ao consultar servico de cotacoes: %s", err)
            return False

        extraidas: list[dict[str, Any]] = []
        pendentes: list[dict[str, str]] = []

        for arquivo_pdf in sorted(self._settings.faturas_dir.glob("*.pdf")):
            nome = arquivo_pdf.name
            try:
                texto = ExtratorFaturaPDF.extrair_texto_arquivo(arquivo_pdf)
            except Exception as err:
                self._logger.warning("Arquivo PDF ilegivel (%s): %s", nome, err)
                pendentes.append({"arquivo": nome, "motivo": "ARQUIVO_ILEGIVEL"})
                continue

            campos = ExtratorFaturaPDF.extrair_campos(texto)
            ausente = next((campo for campo in CAMPOS_OBRIGATORIOS if campos.get(campo) is None), None)
            if ausente is not None:
                motivo = f"CAMPO_AUSENTE:{ausente}"
                self._logger.warning("Fatura %s pendente: %s", nome, motivo)
                pendentes.append({"arquivo": nome, "motivo": motivo})
                continue

            fornecedor = fornecedores.get(somente_digitos(campos["documento"]))
            if fornecedor is None:
                self._logger.warning("Fatura %s pendente: FORNECEDOR_NAO_CADASTRADO", nome)
                pendentes.append({"arquivo": nome, "motivo": "FORNECEDOR_NAO_CADASTRADO"})
                continue

            moeda = fornecedor["moeda"]
            cotacao = taxas.get(moeda)
            if cotacao is None:
                self._logger.error("Moeda %s sem cotacao disponivel para %s", moeda, nome)
                pendentes.append({"arquivo": nome, "motivo": f"COTACAO_INDISPONIVEL:{moeda}"})
                continue

            valor_orig = round(float(campos["valor_original"]), 2)
            valor_reais = round(valor_orig * cotacao, 2)

            extraidas.append(
                {
                    "arquivo": nome,
                    "numero": campos["numero"],
                    "documento": campos["documento"],
                    "razao_social": fornecedor["razao_social"],
                    "categoria": fornecedor["categoria"],
                    "emissao": campos["emissao"],
                    "vencimento": campos["vencimento"],
                    "moeda": moeda,
                    "valor_original": valor_orig,
                    "cotacao": cotacao,
                    "valor_brl": valor_reais,
                    "email_contato": campos["email_contato"],
                }
            )
            self._logger.info(
                "Fatura %s [%s] | %s | %.2f %s -> BRL %.2f | email=%s",
                nome,
                campos["numero"],
                fornecedor["razao_social"],
                valor_orig,
                moeda,
                valor_reais,
                mascarar_email(campos["email_contato"]),
            )

        extraidas.sort(key=lambda reg: (reg["numero"], reg["arquivo"]))
        pendentes.sort(key=lambda reg: reg["arquivo"])
        resumo = self._consolidar_por_fornecedor(extraidas)
        anomalias = detectar_anomalias(extraidas, self._settings.limite_alcada)

        for anom in anomalias:
            self._logger.warning("Anomalia %s em %s: %s", anom["tipo"], anom["arquivo"], anom["detalhe"])

        destino = self._settings.saida_dir / "relatorio_faturas.xlsx"
        GeradorRelatorioExcel.salvar(
            destino=destino,
            faturas=extraidas,
            pendencias=pendentes,
            resumo_fornecedor=resumo,
            anomalias=anomalias,
        )
        self._logger.info(
            "Planilha %s criada (%d validas, %d pendentes, %d anomalias).",
            destino,
            len(extraidas),
            len(pendentes),
            len(anomalias),
        )
        return True


def executar_faturas(settings: Settings, logger: logging.Logger) -> bool:
    """Processa PDFs em dados/faturas/, obtem cotacoes e gera relatorio_faturas.xlsx."""
    return ProcessadorFaturas(settings=settings, logger=logger).executar()
