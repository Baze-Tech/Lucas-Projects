"""Baixa a planilha de acompanhamento mais recente do REDCap e envia a nova como registro novo.

Usa o mesmo formulário de uploads do painel (``upload_docs``). Nunca sobrescreve um registro
existente: cada envio cria o próximo ID numérico.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .datasource import RedcapFilesSource


class RedcapEnvio(RedcapFilesSource):
    def __init__(self, url: str, token: str, form: str = "upload_docs",
                 attendance_field: str = "atendimento_especialistas",
                 post: Callable[..., Any] | None = None):
        super().__init__(url, token, form=form, attendance_field=attendance_field, post=post)

    def _projeto(self) -> tuple[str, list[dict]]:
        """Confere o formulário e devolve (campo do ID, registros). Eventos ou repetições: para."""
        metadata = self._json("metadata")
        if not metadata or not metadata[0].get("field_name"):
            raise RuntimeError("O projeto REDCap não possui um identificador de registro válido.")
        record_field = metadata[0]["field_name"]
        campo = next((m for m in metadata if m.get("field_name") == self.attendance_field), None)
        if not campo or campo.get("field_type") != "file" or campo.get("form_name") != self.form:
            raise RuntimeError(f"O campo de upload {self.attendance_field} não foi encontrado "
                               f"no formulário {self.form}.")
        records = self._json("record", type="flat", rawOrLabel="raw", **{"forms[0]": self.form})
        if any("redcap_event_name" in r for r in records):
            raise RuntimeError("O projeto REDCap usa eventos (longitudinal). O envio automático não "
                               "sabe em qual evento gravar; envie o arquivo manualmente.")
        if any("redcap_repeat_instrument" in r or "redcap_repeat_instance" in r for r in records):
            raise RuntimeError("O projeto REDCap usa instrumentos repetidos. O envio automático não "
                               "sabe em qual instância gravar; envie o arquivo manualmente.")
        if any(not str(r.get(record_field, "")).isdigit() for r in records):
            raise RuntimeError("Os IDs do formulário de uploads devem ser numéricos e crescentes.")
        return record_field, records

    def baixar_ultima(self, pasta: str | Path) -> Path:
        """Baixa o anexo de atendimentos do registro de maior ID para uma subpasta nova de ``pasta``."""
        record_field, records = self._projeto()
        com_arquivo = sorted((r for r in records if r.get(self.attendance_field)),
                             key=lambda r: int(r[record_field]))
        if not com_arquivo:
            raise RuntimeError(f"Nenhuma planilha disponível em {self.attendance_field}.")
        ultima = com_arquivo[-1]
        pasta = Path(pasta)
        pasta.mkdir(parents=True, exist_ok=True)
        subpasta = pasta / f"base_registro_{ultima[record_field]}_{datetime.now():%Y-%m-%d_%H%M%S}"
        return self._download(ultima, record_field, self.attendance_field, subpasta)

    def proximo_id(self) -> str:
        record_field, records = self._projeto()
        n = self._request("generateNextRecordName").content.decode().strip()
        if not n.isdigit():
            raise RuntimeError("O REDCap não informou um próximo ID numérico.")
        if n in {str(r[record_field]) for r in records}:
            raise RuntimeError(f"O próximo ID informado pelo REDCap ({n}) já existe; nada foi enviado.")
        return n

    def enviar(self, caminho: str | Path, n: str) -> None:
        """Cria o registro ``n`` (que não pode existir) e anexa a planilha nele."""
        record_field, records = self._projeto()
        if n in {str(r[record_field]) for r in records}:
            raise RuntimeError(f"O registro {n} já existe no REDCap; nada foi enviado.")
        resposta = self._request("record", format="json", type="flat", overwriteBehavior="normal",
                                 data=json.dumps([{record_field: n}]))
        try:
            criados = int(resposta.json().get("count"))
        except (ValueError, TypeError, AttributeError):
            criados = 0
        if criados != 1:
            raise RuntimeError(f"O REDCap não confirmou a criação do registro {n}.")
        caminho = Path(caminho)
        with caminho.open("rb") as arquivo:
            self._request("file", files={"file": (caminho.name, arquivo)}, action="import",
                          record=n, field=self.attendance_field)
