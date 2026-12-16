from __future__ import annotations

import logging
import sys
from pathlib import Path

import openpyxl

RAIZ_ROBO = Path(__file__).resolve().parents[1]
if str(RAIZ_ROBO) not in sys.path:
    sys.path.insert(0, str(RAIZ_ROBO))

from modules.faturas import (
    GeradorRelatorioExcel,
    carregar_fornecedores,
    detectar_anomalias,
    extrair_campos_texto_fatura,
    normalizar_documento_fatura,
    parse_valor_fatura,
)


class TestExtracaoFaturas:
    def test_conversao_valores_br_e_en(self) -> None:
        casos = [
            ("1.500,00", 1500.00),
            ("1,200.00", 1200.00),
            ("2380.75", 2380.75),
            ("850,50", 850.50),
            ("invalido", None),
        ]
        for bruto, esperado in casos:
            assert parse_valor_fatura(bruto) == esperado

    def test_normalizacao_cnpj_e_nif(self) -> None:
        assert normalizar_documento_fatura("22333444000181") == "22.333.444/0001-81"
        assert normalizar_documento_fatura("512345678") == "512345678"
        assert normalizar_documento_fatura("12345") is None

    def test_extracao_leiautes_br_e_internacional(self) -> None:
        fatura_br = (
            "Numero: NF-2026-0101\n"
            "Emissao: 03/11/2026        Vencimento: 03/12/2026\n"
            "CNPJ: 11.222.333/0001-81\n"
            "Contato: faturamento@alfatec.com.br\n"
            "VALOR TOTAL: R$ 1.500,00\n"
        )
        assert extrair_campos_texto_fatura(fatura_br) == {
            "numero": "NF-2026-0101",
            "documento": "11.222.333/0001-81",
            "emissao": "03/11/2026",
            "vencimento": "03/12/2026",
            "valor_original": 1500.00,
            "email_contato": "faturamento@alfatec.com.br",
        }

        fatura_en = (
            "Invoice number: NF-2026-0109\n"
            "Tax ID: 512345678\n"
            "Date: 2026-11-11   Due date: 2026-12-11\n"
            "Billing contact: billing@cloudnorth.io\n"
            "Total: USD 1,200.00\n"
        )
        assert extrair_campos_texto_fatura(fatura_en) == {
            "numero": "NF-2026-0109",
            "documento": "512345678",
            "emissao": "11/11/2026",
            "vencimento": "11/12/2026",
            "valor_original": 1200.00,
            "email_contato": "billing@cloudnorth.io",
        }

    def test_ignora_subtotal_ao_capturar_valor_total(self) -> None:
        texto = (
            "INVOICE\n"
            "Invoice number: NF-2026-0999\n"
            "Tax ID: 512345678\n"
            "Date: 2026-11-11   Due date: 2026-12-11\n"
            "Billing contact: billing@cloudnorth.io\n"
            "Subtotal: USD 1,000.00\n"
            "Taxes: USD 200.00\n"
            "Total: USD 1,200.00\n"
        )
        assert extrair_campos_texto_fatura(texto)["valor_original"] == 1200.00


class TestPlanilhasEAnomalias:
    def test_fornecedores_com_arquivo_ausente_e_linha_incompleta(self, tmp_path: Path) -> None:
        logger = logging.getLogger("test_faturas")
        assert carregar_fornecedores(tmp_path / "inexistente.xlsx", logger) == {}

        planilha = tmp_path / "fornecedores_curto.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["documento", "razao_social", "categoria", "email", "moeda"])
        ws.append(["11.222.333/0001-81", "Empresa Curta"])
        wb.save(planilha)

        mapa = carregar_fornecedores(planilha, logger)
        assert mapa["11222333000181"]["razao_social"] == "Empresa Curta"
        assert mapa["11222333000181"]["moeda"] == "BRL"

    def test_anomalias_duplicidade_vencimento_e_alcada(self) -> None:
        amostra = [
            {"arquivo": "a.pdf", "numero": "NF-2026-0001", "emissao": "10/11/2026", "vencimento": "05/11/2026", "valor_brl": 15000.00},
            {"arquivo": "b.pdf", "numero": "NF-2026-0001", "emissao": "01/11/2026", "vencimento": "30/11/2026", "valor_brl": 500.00},
        ]
        encontradas = {(item["arquivo"], item["tipo"]) for item in detectar_anomalias(amostra, limite_alcada=10000.00)}
        assert encontradas == {
            ("a.pdf", "NUMERO_DUPLICADO"),
            ("b.pdf", "NUMERO_DUPLICADO"),
            ("a.pdf", "VENCIMENTO_ANTES_EMISSAO"),
            ("a.pdf", "VALOR_ACIMA_ALCADA"),
        }

    def test_geracao_relatorio_excel_quatro_abas(self, tmp_path: Path) -> None:
        destino = tmp_path / "relatorio_faturas.xlsx"
        GeradorRelatorioExcel.salvar(
            destino=destino,
            faturas=[],
            pendencias=[{"arquivo": "x.pdf", "motivo": "ARQUIVO_ILEGIVEL"}],
            resumo_fornecedor=[],
            anomalias=[],
        )
        wb = openpyxl.load_workbook(destino, read_only=True)
        try:
            assert wb.sheetnames == ["faturas", "pendencias", "resumo_fornecedor", "anomalias"]
        finally:
            wb.close()
