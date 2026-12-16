from __future__ import annotations

import sys
from pathlib import Path

import pytest

RAIZ_ROBO = Path(__file__).resolve().parents[1]
if str(RAIZ_ROBO) not in sys.path:
    sys.path.insert(0, str(RAIZ_ROBO))

from config.logger import mascarar_email
from config.settings import LeitorAmbiente, Settings, parse_bool, parse_float, parse_int


class TestConversoresAmbiente:
    @pytest.mark.parametrize("entrada", ["false", "False", "0", "nao", "não", "no", "off", "n"])
    def test_booleanos_falsos(self, entrada: str) -> None:
        assert parse_bool(entrada, True) is False

    @pytest.mark.parametrize("entrada", ["true", "TRUE", "1", "sim", "yes", "on", "s"])
    def test_booleanos_verdadeiros(self, entrada: str) -> None:
        assert parse_bool(entrada, False) is True

    def test_booleano_vazio_usa_padrao_e_invalido_falha(self) -> None:
        assert parse_bool(None, False) is False
        assert parse_bool("   ", True) is True
        with pytest.raises(ValueError):
            parse_bool("talvez", False)

    def test_inteiros_e_decimais_br_en(self) -> None:
        assert parse_int("5", 1) == 5
        assert parse_int("", 3) == 3
        assert parse_float("10000.00", 1.0) == 10000.00
        assert parse_float("10000,50", 1.0) == 10000.50
        assert parse_float("10.000,50", 1.0) == 10000.50
        assert parse_float("10,000.50", 1.0) == 10000.50

        with pytest.raises(ValueError):
            parse_int("abc", 1)
        with pytest.raises(ValueError):
            parse_float("invalido", 1.0)

    def test_leitor_ambiente_isolado(self) -> None:
        leitor = LeitorAmbiente({"BOT_NAME": "  RoboTeste  ", "MAX_RETRIES": "6", "MODO_PRODUCAO": "false"})
        assert leitor.texto("BOT_NAME", "padrao") == "RoboTeste"
        assert leitor.inteiro("MAX_RETRIES", 2) == 6
        assert leitor.booleano("MODO_PRODUCAO", True) is False


class TestPrivacidadeConfig:
    def test_mascaramento_lgpd_email(self) -> None:
        resultado = mascarar_email("faturamento@alfatec.com.br")
        assert "faturamento" not in resultado
        assert "alfatec" not in resultado
        assert resultado == "fa***@a***.com.br"
        assert mascarar_email("invalido") == "***"
        assert mascarar_email("") == "***"

    def test_segredos_ocultados_na_exibicao(self) -> None:
        cfg = Settings.from_env()
        exibidos = {chave: valor for chave, valor, _tipo in cfg.linhas_exibicao()}
        assert exibidos["PORTAL_SENHA"] == "****"
        assert exibidos["ERP_TOKEN"] == "****"
        assert exibidos["SMTP_SENHA"] == "****"
