import json

import pytest

from atem.redcap_envio import RedcapEnvio


class Reply:
    def __init__(self, value=None, content=b"", status=200):
        self.value, self.content, self.status_code = value, content, status
        self.headers = {}

    def json(self):
        return self.value


def envio(records, proximo=b"3"):
    chamadas = []

    def post(url, data, **kwargs):
        chamadas.append((data.copy(), kwargs.get("files")))
        if data["content"] == "metadata":
            return Reply([{"field_name": "record_id", "field_type": "text", "form_name": "upload_docs"},
                          {"field_name": "atendimento_especialistas", "field_type": "file",
                           "form_name": "upload_docs"}])
        if data["content"] == "record" and "data" not in data:
            return Reply(records)
        if data["content"] == "generateNextRecordName":
            return Reply(content=proximo)
        if data["content"] == "record":
            return Reply({"count": 1})
        if data["action"] == "export":
            r = Reply(content=b"PK-planilha-ficticia")
            r.headers = {"Content-Disposition": 'attachment; filename="atendimentos.xlsx"'}
            return r
        return Reply()

    return RedcapEnvio("https://redcap.example.org/api/", "test-only", post=post), chamadas


REGISTROS = [{"record_id": "1", "atendimento_especialistas": "a.xlsx"},
             {"record_id": "2", "atendimento_especialistas": "b.xlsx"}]


def test_envio_cria_registro_novo_e_anexa(tmp_path):
    arquivo = tmp_path / "nova.xlsx"
    arquivo.write_bytes(b"PK-teste")
    src, chamadas = envio(REGISTROS)
    n = src.proximo_id()
    assert n == "3"
    src.enviar(arquivo, n)
    conteudos = [d["content"] for d, _ in chamadas]
    assert conteudos == ["metadata", "record", "generateNextRecordName",
                         "metadata", "record", "record", "file"]
    importacao = chamadas[5][0]
    assert (importacao["format"], importacao["type"], importacao["overwriteBehavior"]) == (
        "json", "flat", "normal")
    assert json.loads(importacao["data"]) == [{"record_id": "3"}]
    dados, arquivos = chamadas[6]
    assert (dados["action"], dados["record"], dados["field"]) == ("import", "3", "atendimento_especialistas")
    assert arquivos["file"][0] == "nova.xlsx"


def test_nunca_sobrescreve_registro_existente(tmp_path):
    src, chamadas = envio(REGISTROS, proximo=b"2")
    with pytest.raises(RuntimeError, match="já existe"):
        src.proximo_id()
    with pytest.raises(RuntimeError, match="já existe"):
        src.enviar(tmp_path / "nada.xlsx", "1")
    assert all(d["content"] != "file" and "data" not in d for d, _ in chamadas)


@pytest.mark.parametrize("extra", [{"redcap_event_name": "mes_1_arm_1"},
                                   {"redcap_repeat_instrument": "", "redcap_repeat_instance": ""}])
def test_para_quando_projeto_usa_eventos_ou_repeticoes(extra):
    src, chamadas = envio([{**r, **extra} for r in REGISTROS])
    with pytest.raises(RuntimeError, match="envie o arquivo manualmente"):
        src.proximo_id()
    assert [d["content"] for d, _ in chamadas] == ["metadata", "record"]


def test_baixa_a_planilha_do_maior_id(tmp_path):
    src, chamadas = envio(list(reversed(REGISTROS)))
    caminho = src.baixar_ultima(tmp_path / "atualizacoes")
    assert caminho.name == "atendimentos.xlsx" and caminho.read_bytes() == b"PK-planilha-ficticia"
    assert caminho.parent.parent == tmp_path / "atualizacoes"
    assert chamadas[-1][0]["record"] == "2"
