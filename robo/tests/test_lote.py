from __future__ import annotations

import sys
from pathlib import Path

import pytest

RAIZ_ROBO = Path(__file__).resolve().parents[1]
if str(RAIZ_ROBO) not in sys.path:
    sys.path.insert(0, str(RAIZ_ROBO))

from modules.lote import (
    ProcessadorLotes,
    ValidadorCNPJ,
    formatar_cnpj,
    ler_arquivo_lote,
    normalizar_data,
    normalizar_valor,
    processar_registros_lote,
    validar_cnpj,
)


class TestCnpj:
    @pytest.mark.parametrize(
        "doc",
        [
            "11.222.333/0001-81",
            "11222333000181",
            "22333444000181",
            "88.999.000/0001-98",
            " 44.555.666/0001-81 ",
        ],
    )
    def test_aceita_cnpjs_validos(self, doc: str) -> None:
        assert validar_cnpj(doc) is True
        assert ValidadorCNPJ.eh_valido(doc) is True

    @pytest.mark.parametrize(
        "doc",
        [
            "",
            None,
            "11.222.333/0001-00",
            "12.345.678/0001",
            "123456789012345",
            "00.000.000/0000-00",
            "11111111111111",
            "abc",
        ],
    )
    def test_rejeita_cnpjs_invalidos(self, doc: str | None) -> None:
        assert validar_cnpj(doc) is False

    def test_aplica_mascara_oficial(self) -> None:
        assert formatar_cnpj("11222333000181") == "11.222.333/0001-81"


class TestHigienizacaoCampos:
    @pytest.mark.parametrize(
        "bruto,esperado",
        [
            ("1.250,00", 1250.00),
            ("R$ 12.500,00", 12500.00),
            ("  830.40 ", 830.40),
            ("450,9", 450.90),
            ("10000.00", 10000.00),
            ("R$ 10.000,01", 10000.01),
            ("-50,00", -50.00),
            ("0,00", 0.00),
        ],
    )
    def test_valores_monetarios_validos(self, bruto: str, esperado: float) -> None:
        assert normalizar_valor(bruto) == esperado

    @pytest.mark.parametrize("bruto", ["", "   ", None, "abc", "R$ ", "NaN", "inf"])
    def test_valores_monetarios_invalidos(self, bruto: str | None) -> None:
        assert normalizar_valor(bruto) is None

    @pytest.mark.parametrize(
        "bruto,esperado",
        [
            ("05/12/2026", "05/12/2026"),
            ("2026-12-06", "06/12/2026"),
            (" 2026-01-09 ", "09/01/2026"),
        ],
    )
    def test_datas_suportadas(self, bruto: str, esperado: str) -> None:
        assert normalizar_data(bruto) == esperado

    @pytest.mark.parametrize("bruto", ["", None, "31/02/2026", "2026/12/06", "data-invalida"])
    def test_datas_invalidas(self, bruto: str | None) -> None:
        assert normalizar_data(bruto) is None


class TestMotorLotes:
    def test_interrupcao_por_valor_negativo_marca_restante_nao_processado(self) -> None:
        entrada = [
            {"id_pagamento": "PG-1", "cnpj_fornecedor": "11.222.333/0001-81", "valor": "500,00", "vencimento": "05/12/2026"},
            {"id_pagamento": "PG-2", "cnpj_fornecedor": "22.333.444/0001-81", "valor": "-10,00", "vencimento": "06/12/2026"},
            {"id_pagamento": "PG-3", "cnpj_fornecedor": "33.444.555/0001-81", "valor": "200,00", "vencimento": "07/12/2026"},
        ]
        saida = processar_registros_lote("lote_x", entrada, {}, 10000.0, 5000.0)
        assert [r["status"] for r in saida] == ["APROVADO", "ERRO_CRITICO", "NAO_PROCESSADO"]
        assert saida[1]["cnpj"] == ""
        assert saida[2]["valor"] == ""

    def test_valor_vazio_e_zero_acionam_erro_critico(self) -> None:
        entrada = [
            {"id_pagamento": "PG-1", "cnpj_fornecedor": "11.222.333/0001-81", "valor": "", "vencimento": "05/12/2026"},
            {"id_pagamento": "PG-2", "cnpj_fornecedor": "11.222.333/0001-81", "valor": "0,00", "vencimento": "06/12/2026"},
        ]
        saida = ProcessadorLotes({}, 10000.0, 5000.0).processar("lote_vazio", entrada)
        assert [r["status"] for r in saida] == ["ERRO_CRITICO", "NAO_PROCESSADO"]

    def test_rejeitado_cadastro_mantem_cnpj_original_sem_espacos(self) -> None:
        entrada = [
            {"id_pagamento": "PG-1", "cnpj_fornecedor": " 11.222.333/0001-00 ", "valor": "300,00", "vencimento": "09/12/2026"},
        ]
        saida = processar_registros_lote("lote_c", entrada, {}, 10000.0, 5000.0)
        assert saida[0]["status"] == "REJEITADO_CADASTRO"
        assert saida[0]["cnpj"] == "11.222.333/0001-00"

    def test_sensibilidade_ao_limite_de_alcada(self) -> None:
        entrada = [
            {"id_pagamento": "PG-1", "cnpj_fornecedor": "11222333000181", "valor": "5000.00", "vencimento": "2026-12-10"},
            {"id_pagamento": "PG-2", "cnpj_fornecedor": "11222333000181", "valor": "5000.01", "vencimento": "2026-12-10"},
        ]
        assert [r["status"] for r in processar_registros_lote("lote_a", entrada, {}, 10000.0, 5000.0)] == [
            "APROVADO",
            "APROVADO",
        ]
        assert [r["status"] for r in processar_registros_lote("lote_a", entrada, {}, 5000.0, 5000.0)] == [
            "APROVADO",
            "AUDITORIA",
        ]

    def test_teto_especifico_marketing(self) -> None:
        categorias = {"55666777000181": "Marketing"}
        entrada = [
            {"id_pagamento": "PG-1", "cnpj_fornecedor": "55666777000181", "valor": "5000.00", "vencimento": "10/12/2026"},
            {"id_pagamento": "PG-2", "cnpj_fornecedor": "55.666.777/0001-81", "valor": "5000.01", "vencimento": "10/12/2026"},
            {"id_pagamento": "PG-3", "cnpj_fornecedor": "11.222.333/0001-81", "valor": "7500.00", "vencimento": "10/12/2026"},
        ]
        saida = processar_registros_lote("lote_m", entrada, categorias, 10000.0, 5000.0)
        assert [r["status"] for r in saida] == ["APROVADO", "AUDITORIA", "APROVADO"]

    def test_leitura_resiliente_de_arquivo_ausente(self, tmp_path: Path) -> None:
        assert ler_arquivo_lote(tmp_path / "inexistente.csv") is None
