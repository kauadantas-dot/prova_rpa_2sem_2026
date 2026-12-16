from __future__ import annotations

import argparse
import importlib
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

BASE_PROJETO = Path(__file__).resolve().parent
if str(BASE_PROJETO) not in sys.path:
    sys.path.insert(0, str(BASE_PROJETO))

from config import Settings, carregar_configuracoes, configurar_logger, exibir_configuracoes
from modules.estado import GerenciadorEstado


@dataclass(frozen=True)
class EspecificacaoEtapa:
    comando: str
    modulo: str
    funcao: str
    usa_estado: bool = False


ETAPAS_MODULARES: dict[str, EspecificacaoEtapa] = {
    "lote": EspecificacaoEtapa("lote", "modules.lote", "executar_lote"),
    "desktop": EspecificacaoEtapa("desktop", "modules.desktop", "executar_desktop"),
    "catalogo": EspecificacaoEtapa("catalogo", "modules.catalogo", "executar_catalogo"),
    "faturas": EspecificacaoEtapa("faturas", "modules.faturas", "executar_faturas"),
    "erp": EspecificacaoEtapa("erp", "modules.erp_api", "executar_erp", usa_estado=True),
    "portal": EspecificacaoEtapa("portal", "modules.portal", "executar_portal", usa_estado=True),
    "email": EspecificacaoEtapa("email", "modules.email_resumo", "executar_email"),
}

SEQUENCIA_PIPELINE: tuple[str, ...] = ("lote", "catalogo", "faturas", "erp", "portal", "email")

COMANDOS_VALIDOS: tuple[str, ...] = (
    "config",
    "lote",
    "desktop",
    "catalogo",
    "faturas",
    "erp",
    "portal",
    "email",
    "tudo",
)

ITENS_MENU: tuple[tuple[str, str, str], ...] = (
    ("1", "config", "Exibir configuracoes carregadas"),
    ("2", "lote", "Processar lotes de pagamento"),
    ("3", "desktop", "Lancar pagamentos aprovados no ERP desktop"),
    ("4", "catalogo", "Raspar catalogo de precos"),
    ("5", "faturas", "Extrair faturas PDF e gerar relatorio Excel"),
    ("6", "erp", "Lancar faturas na API REST do ERP"),
    ("7", "portal", "Extrair pendencias e aprovar faturas no Portal"),
    ("8", "email", "Enviar e-mail de resumo com anexo"),
    ("9", "tudo", "Executar pipeline completo (lote -> catalogo -> faturas -> erp -> portal -> email)"),
    ("10", "limpar", "Limpar estado salvo (estado.json)"),
    ("0", "sair", "Sair"),
)


class OrquestradorRPA:
    """Coordena despacho de etapas sob demanda, pipeline completo e menu interativo."""

    def __init__(self, settings: Settings, logger: logging.Logger, estado: GerenciadorEstado) -> None:
        self._settings = settings
        self._logger = logger
        self._estado = estado

    def _carregar_acao(self, comando: str) -> Callable[[], bool] | None:
        spec = ETAPAS_MODULARES.get(comando)
        if spec is None:
            return None
        modulo = importlib.import_module(spec.modulo)
        handler = getattr(modulo, spec.funcao)
        if spec.usa_estado:
            return lambda: bool(handler(self._settings, self._logger, self._estado))
        return lambda: bool(handler(self._settings, self._logger))

    def _executar_pipeline(self) -> bool:
        self._logger.info("Pipeline 'tudo' iniciado: %s", " -> ".join(SEQUENCIA_PIPELINE))
        sem_erros = True
        for etapa in SEQUENCIA_PIPELINE:
            self._logger.info("=== Executando etapa: %s ===", etapa)
            try:
                acao = self._carregar_acao(etapa)
                concluida = acao() if acao is not None else False
                if not concluida:
                    sem_erros = False
                    self._logger.error("Etapa '%s' retornou falha.", etapa)
            except Exception as err:
                sem_erros = False
                self._logger.exception("Excecao nao esperada na etapa '%s': %s", etapa, err)
        self._logger.info("Pipeline 'tudo' encerrado | status=%s", "OK" if sem_erros else "COM_FALHAS")
        return sem_erros

    def executar(self, comando: str, limpar_estado: bool = False) -> bool:
        if limpar_estado:
            self._estado.limpar()

        if comando == "config":
            exibir_configuracoes(self._settings)
            self._logger.info("Exibicao de configuracoes concluida.")
            return True

        if comando == "tudo":
            return self._executar_pipeline()

        acao = self._carregar_acao(comando)
        if acao is None:
            self._logger.error("Comando nao reconhecido: %s", comando)
            return False
        return acao()

    def executar_menu(self) -> int:
        atalhos = {tecla: acao for tecla, acao, _ in ITENS_MENU}
        while True:
            print("\n=== Robo de Contas a Pagar - ContaFacil BPO ===")
            for tecla, _cmd, rotulo in ITENS_MENU:
                print(f"  {tecla:>2} - {rotulo}")

            try:
                selecao = input("\nEscolha uma opcao: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nEncerrando menu interativo.")
                return 0

            comando = atalhos.get(selecao)
            if comando is None:
                print("Opcao invalida. Tente novamente.")
                continue
            if comando == "sair":
                print("Saindo...")
                return 0
            if comando == "limpar":
                self._estado.limpar()
                print("Estado salvo limpo com sucesso.")
                continue

            try:
                sucesso = self.executar(comando)
                situacao = "SUCESSO" if sucesso else "FALHA"
                print(f"Comando '{comando}' finalizado ({situacao}).")
            except Exception as err:
                self._logger.exception("Erro ao executar '%s' pelo menu: %s", comando, err)
                print(f"Falha ao executar '{comando}': {err}")


def executar_comando(
    comando: str,
    settings: Settings,
    logger: logging.Logger,
    estado: GerenciadorEstado,
    limpar_estado: bool = False,
) -> bool:
    """Despacha um comando recebido pela CLI ou pelo menu interativo."""
    return OrquestradorRPA(settings=settings, logger=logger, estado=estado).executar(
        comando=comando,
        limpar_estado=limpar_estado,
    )


def executar_menu_interativo(
    settings: Settings,
    logger: logging.Logger,
    estado: GerenciadorEstado,
) -> int:
    """Abre o menu interativo em loop continuo com todas as etapas e saida."""
    return OrquestradorRPA(settings=settings, logger=logger, estado=estado).executar_menu()


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Robo de Contas a Pagar da ContaFacil BPO",
    )
    parser.add_argument(
        "comando",
        nargs="?",
        choices=COMANDOS_VALIDOS,
        help="Etapa a executar (sem argumento abre o menu interativo).",
    )
    parser.add_argument(
        "--limpar-estado",
        action="store_true",
        help="Apaga robo/estado/estado.json antes de executar o comando.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = criar_parser().parse_args(argv)
    logger: logging.Logger | None = None

    try:
        settings = carregar_configuracoes()
        logger = configurar_logger(settings.logs_dir)
        estado = GerenciadorEstado(settings.estado_path, logger=logger)
        orquestrador = OrquestradorRPA(settings=settings, logger=logger, estado=estado)

        if args.comando is None:
            if args.limpar_estado:
                estado.limpar()
            return orquestrador.executar_menu()

        sucesso = orquestrador.executar(comando=args.comando, limpar_estado=args.limpar_estado)
        return 0 if sucesso else 1
    except KeyboardInterrupt:
        if logger is not None:
            logger.warning("Execucao cancelada pelo operador (KeyboardInterrupt).")
        else:
            print("Execucao interrompida pelo usuario.", file=sys.stderr)
        return 130
    except Exception as err:
        if logger is not None:
            logger.exception("Erro fatal durante a execucao: %s", err)
        else:
            print(f"Erro fatal: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
