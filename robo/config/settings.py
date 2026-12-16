from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv


class LeitorAmbiente:
    """Conversor tipado para variaveis de ambiente com suporte a formatos BR/EN."""

    _BOOLEANOS: Mapping[str, bool] = {
        "1": True,
        "s": True,
        "sim": True,
        "on": True,
        "yes": True,
        "true": True,
        "0": False,
        "n": False,
        "nao": False,
        "não": False,
        "off": False,
        "no": False,
        "false": False,
    }

    def __init__(self, origem: Mapping[str, str] | None = None) -> None:
        self._origem = origem if origem is not None else os.environ

    @classmethod
    def converter_booleano(cls, bruto: str | None, padrao: bool) -> bool:
        if bruto is None or not bruto.strip():
            return padrao
        chave = bruto.strip().casefold()
        if chave in cls._BOOLEANOS:
            return cls._BOOLEANOS[chave]
        raise ValueError(f"Nao foi possivel interpretar {bruto!r} como booleano.")

    @staticmethod
    def converter_inteiro(bruto: str | None, padrao: int) -> int:
        if bruto is None or not bruto.strip():
            return padrao
        try:
            return int(bruto.strip())
        except ValueError as err:
            raise ValueError(f"Nao foi possivel interpretar {bruto!r} como inteiro.") from err

    @staticmethod
    def converter_decimal(bruto: str | None, padrao: float) -> float:
        if bruto is None or not bruto.strip():
            return padrao
        limpo = "".join(bruto.split())
        tem_virgula = "," in limpo
        tem_ponto = "." in limpo
        if tem_virgula and tem_ponto:
            usa_padrao_br = limpo.rindex(",") > limpo.rindex(".")
            limpo = limpo.replace(".", "").replace(",", ".") if usa_padrao_br else limpo.replace(",", "")
        elif tem_virgula:
            limpo = limpo.replace(",", ".")
        try:
            return float(limpo)
        except ValueError as err:
            raise ValueError(f"Nao foi possivel interpretar {bruto!r} como numero real.") from err

    def texto(self, chave: str, padrao: str = "") -> str:
        valor = self._origem.get(chave)
        return valor.strip() if valor is not None else padrao

    def texto_nao_vazio(self, *chaves: str, padrao: str) -> str:
        for chave in chaves:
            valor = self._origem.get(chave)
            if valor and valor.strip():
                return valor.strip()
        return padrao

    def inteiro(self, chave: str, padrao: int) -> int:
        return self.converter_inteiro(self._origem.get(chave), padrao)

    def decimal(self, chave: str, padrao: float) -> float:
        return self.converter_decimal(self._origem.get(chave), padrao)

    def booleano(self, chave: str, padrao: bool) -> bool:
        return self.converter_booleano(self._origem.get(chave), padrao)


def parse_bool(valor: str | None, padrao: bool) -> bool:
    """Converte string de ambiente para bool de forma segura."""
    return LeitorAmbiente.converter_booleano(valor, padrao)


def parse_int(valor: str | None, padrao: int) -> int:
    """Converte string de ambiente para int."""
    return LeitorAmbiente.converter_inteiro(valor, padrao)


def parse_float(valor: str | None, padrao: float) -> float:
    """Converte string numerica (BR ou EN) de ambiente para float."""
    return LeitorAmbiente.converter_decimal(valor, padrao)


@dataclass(frozen=True)
class Settings:
    """Parametros consolidados e imutaveis do robo ContaFacil BPO."""

    bot_name: str
    seu_ra: str
    max_retries: int
    timeout_segundos: float
    modo_producao: bool
    erp_workers: int
    limite_alcada: float
    limite_marketing: float
    base_url: str
    portal_url: str
    catalogo_url: str
    cotacao_api_url: str
    erp_api_url: str
    portal_usuario: str
    portal_senha: str
    erp_token: str
    smtp_host: str
    smtp_port: int
    smtp_use_tls: bool
    smtp_usuario: str
    smtp_senha: str
    email_remetente: str
    email_destinatario: str
    selenium_headless: bool
    erp_desktop_titulo: str
    pyautogui_pause: float
    raiz_dir: Path
    robo_dir: Path
    dados_dir: Path
    lotes_dir: Path
    faturas_dir: Path
    fornecedores_path: Path
    saida_dir: Path
    logs_dir: Path
    evidencias_dir: Path
    estado_dir: Path
    estado_path: Path

    _SEGREDOS = frozenset({"portal_senha", "erp_token", "smtp_senha"})

    @property
    def user_agent(self) -> str:
        identificador = self.seu_ra or "0000000"
        return f"{self.bot_name}/1.0 (RA {identificador})"

    def linhas_exibicao(self) -> list[tuple[str, str, type]]:
        """Retorna tuplas (chave, valor_formatado, tipo) ocultando campos sensiveis."""
        linhas: list[tuple[str, str, type]] = []
        for attr in fields(self):
            bruto = getattr(self, attr.name)
            if attr.name in self._SEGREDOS:
                representacao = "****"
            elif isinstance(bruto, str):
                representacao = repr(bruto)
            else:
                representacao = str(bruto)
            linhas.append((attr.name.upper(), representacao, type(bruto)))
        return linhas

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> Settings:
        """Carrega .env e constroi a instancia tipada de configuracoes."""
        diretorio_robo = Path(__file__).resolve().parents[1]
        diretorio_raiz = diretorio_robo.parent

        _aplicar_dotenv(diretorio_robo, diretorio_raiz, env_path)

        env = LeitorAmbiente()
        url_base = env.texto("BASE_URL", "http://localhost:8000").rstrip("/")
        dir_dados = diretorio_raiz / "dados"
        dir_saida = diretorio_robo / "saida"
        dir_estado = diretorio_robo / "estado"

        return cls(
            bot_name=env.texto_nao_vazio("BOT_NAME", padrao="ContaFacilBot"),
            seu_ra=env.texto_nao_vazio("SEU_RA", "RA", padrao="0000000"),
            max_retries=env.inteiro("MAX_RETRIES", 4),
            timeout_segundos=env.decimal("TIMEOUT_SEGUNDOS", 10.0),
            modo_producao=env.booleano("MODO_PRODUCAO", False),
            erp_workers=max(2, env.inteiro("ERP_WORKERS", 3)),
            limite_alcada=env.decimal("LIMITE_ALCADA", 10000.00),
            limite_marketing=env.decimal("LIMITE_MARKETING", 5000.00),
            base_url=url_base,
            portal_url=env.texto("PORTAL_URL", f"{url_base}/portal/login.html"),
            catalogo_url=env.texto("CATALOGO_URL", f"{url_base}/catalogo/"),
            cotacao_api_url=env.texto("COTACAO_API_URL", f"{url_base}/api/cotacao").rstrip("/"),
            erp_api_url=env.texto("ERP_API_URL", f"{url_base}/api/erp/lancamentos"),
            portal_usuario=env.texto("PORTAL_USUARIO", ""),
            portal_senha=env.texto("PORTAL_SENHA", ""),
            erp_token=env.texto("ERP_TOKEN", ""),
            smtp_host=env.texto("SMTP_HOST", "localhost"),
            smtp_port=env.inteiro("SMTP_PORT", 1025),
            smtp_use_tls=env.booleano("SMTP_USE_TLS", False),
            smtp_usuario=env.texto("SMTP_USUARIO", ""),
            smtp_senha=env.texto("SMTP_SENHA", ""),
            email_remetente=env.texto("EMAIL_REMETENTE", "robo@contafacil.local"),
            email_destinatario=env.texto("EMAIL_DESTINATARIO", "gestor@contafacil.local"),
            selenium_headless=env.booleano("SELENIUM_HEADLESS", True),
            erp_desktop_titulo=env.texto("ERP_DESKTOP_TITULO", "ERP Legado - Contas a Pagar"),
            pyautogui_pause=env.decimal("PYAUTOGUI_PAUSE", 0.25),
            raiz_dir=diretorio_raiz,
            robo_dir=diretorio_robo,
            dados_dir=dir_dados,
            lotes_dir=dir_dados / "lotes",
            faturas_dir=dir_dados / "faturas",
            fornecedores_path=dir_dados / "fornecedores.xlsx",
            saida_dir=dir_saida,
            logs_dir=dir_saida / "logs",
            evidencias_dir=dir_saida / "evidencias",
            estado_dir=dir_estado,
            estado_path=dir_estado / "estado.json",
        )


def _aplicar_dotenv(robo_dir: Path, raiz_dir: Path, env_path: Path | None) -> None:
    if env_path is not None:
        load_dotenv(dotenv_path=env_path, override=False)
        return
    caminhos = (robo_dir / ".env", raiz_dir / ".env")
    escolhido = next((caminho for caminho in caminhos if caminho.is_file()), None)
    if escolhido is not None:
        load_dotenv(dotenv_path=escolhido, override=False)


def carregar_configuracoes(env_path: Path | None = None) -> Settings:
    """Ponto de entrada padrao para carga tipada das configuracoes."""
    return Settings.from_env(env_path=env_path)


def exibir_configuracoes(settings: Settings) -> None:
    """Imprime os parametros ativos no terminal com tipos e segredos ocultos."""
    print("=== Configuracoes Carregadas (ContaFacil BPO) ===")
    for chave, valor_fmt, tipo in settings.linhas_exibicao():
        print(f"  {chave:<22} = {valor_fmt} | type={tipo}")
