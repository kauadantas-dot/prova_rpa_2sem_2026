from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any


class GerenciadorEstado:
    """Repositorio thread-safe com gravacao atomica em JSON para retomada de execucao."""

    _SECOES: tuple[str, ...] = ("erp", "portal")

    def __init__(self, caminho: Path, logger: logging.Logger | None = None) -> None:
        self.caminho = caminho
        self.logger = logger
        self._trava = threading.RLock()
        self._cache: dict[str, dict[str, Any]] = self._ler_do_disco()

    @classmethod
    def _estado_inicial(cls) -> dict[str, dict[str, Any]]:
        return {secao: {} for secao in cls._SECOES}

    @staticmethod
    def _agora_iso() -> str:
        return datetime.now().replace(microsecond=0).isoformat()

    def _ler_do_disco(self) -> dict[str, dict[str, Any]]:
        if not self.caminho.is_file():
            return self._estado_inicial()
        try:
            conteudo = json.loads(self.caminho.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as err:
            if self.logger:
                self.logger.warning("Estado corrompido ou inacessivel (%s); recriando vazio.", err)
            return self._estado_inicial()

        if not isinstance(conteudo, dict):
            return self._estado_inicial()

        return {
            secao: dict(conteudo[secao]) if isinstance(conteudo.get(secao), dict) else {}
            for secao in self._SECOES
        }

    def _persistir_atomicamente(self) -> None:
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho_temp: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.caminho.parent,
                prefix=f".{self.caminho.stem}_",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                caminho_temp = Path(tmp.name)
                json.dump(self._cache, tmp, ensure_ascii=False, indent=2)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(caminho_temp, self.caminho)
            caminho_temp = None
        finally:
            if caminho_temp is not None and caminho_temp.exists():
                try:
                    caminho_temp.unlink()
                except OSError:
                    pass

    def _consultar(self, secao: str, chave: str) -> dict[str, Any] | None:
        with self._trava:
            item = self._cache[secao].get(chave)
            return dict(item) if item is not None else None

    def _gravar(self, secao: str, chave: str, payload: dict[str, Any]) -> None:
        with self._trava:
            self._cache[secao][chave] = payload
            self._persistir_atomicamente()

    def limpar(self) -> None:
        """Remove o arquivo persistido e zera o estado em memoria."""
        with self._trava:
            self._cache = self._estado_inicial()
            if self.caminho.exists():
                self.caminho.unlink()
            if self.logger:
                self.logger.info("Arquivo de estado removido: %s", self.caminho)

    def obter_erp(self, numero: str) -> dict[str, Any] | None:
        return self._consultar("erp", numero)

    def registrar_erp(self, numero: str, id_erp: str, status: str) -> None:
        with self._trava:
            existente = self._cache["erp"].get(numero, {})
            identificador = id_erp or str(existente.get("id_erp", ""))
            self._gravar(
                "erp",
                numero,
                {
                    "id_erp": identificador,
                    "status": status,
                    "atualizado_em": self._agora_iso(),
                },
            )

    def obter_portal(self, numero: str) -> dict[str, Any] | None:
        return self._consultar("portal", numero)

    def listar_portal(self) -> dict[str, dict[str, Any]]:
        """Devolve copia defensiva das aprovacoes registradas no portal."""
        with self._trava:
            return {chave: dict(valor) for chave, valor in self._cache["portal"].items()}

    def registrar_portal(self, numero: str, centro_custo: str, status: str, protocolo: str) -> None:
        self._gravar(
            "portal",
            numero,
            {
                "centro_custo": centro_custo,
                "status": status,
                "protocolo": protocolo,
                "atualizado_em": self._agora_iso(),
            },
        )
