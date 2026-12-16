from __future__ import annotations

import sys
from pathlib import Path

RAIZ_ROBO = Path(__file__).resolve().parents[1]
if str(RAIZ_ROBO) not in sys.path:
    sys.path.insert(0, str(RAIZ_ROBO))

from modules.email_resumo import montar_corpo_resumo
from modules.estado import GerenciadorEstado
from modules.portal import obter_centro_custo


class TestPortalEEstado:
    def test_mapeamento_centro_custo_normalizado(self) -> None:
        esperados = {
            "Tecnologia": "CC-100",
            "Logística": "CC-300",
            "LOGISTICA": "CC-300",
            "Escritório": "CC-400",
            "  marketing ": "CC-500",
            "Desconhecida": None,
        }
        for categoria, codigo in esperados.items():
            assert obter_centro_custo(categoria) == codigo

    def test_persistencia_idempotente_e_limpeza_estado(self, tmp_path: Path) -> None:
        caminho = tmp_path / "estado.json"
        estado = GerenciadorEstado(caminho)

        estado.registrar_erp("NF-2026-0101", "ERP-ABC123", "LANCADO")
        estado.registrar_erp("NF-2026-0101", "", "JA_LANCADO")
        registro_erp = estado.obter_erp("NF-2026-0101")
        assert registro_erp is not None
        assert registro_erp["id_erp"] == "ERP-ABC123"
        assert registro_erp["status"] == "JA_LANCADO"

        estado.registrar_portal("FT-5001", "CC-100", "APROVADA", "PRT-11111111")
        recarregado = GerenciadorEstado(caminho)
        assert recarregado.listar_portal()["FT-5001"]["protocolo"] == "PRT-11111111"

        recarregado.limpar()
        assert not caminho.exists()
        assert recarregado.obter_erp("NF-2026-0101") is None
        assert recarregado.listar_portal() == {}

    def test_montar_corpo_resumo_com_diretorio_vazio(self, tmp_path: Path) -> None:
        corpo = montar_corpo_resumo(tmp_path)
        assert "Resumo da Execucao" in corpo
        assert "Produtos coletados: 0" in corpo
        assert "relatorio_faturas.xlsx" in corpo
