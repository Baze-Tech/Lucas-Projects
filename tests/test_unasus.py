from datetime import datetime

import pytest

from atem.unasus import coletar, iniciais


def api(itens, por_pagina=2, total=None, ignora_pagina=False):
    """UNA-SUS sintético: um mentor, um médico e o logbook paginado."""
    chamadas = []

    def get_json(caminho):
        chamadas.append(caminho)
        if caminho == "profissional/vinculos":
            return {"error": 0, "mensagem": "", "resposta": {"mentores": [{"id": 7, "nome": "Mentor Teste"}]}}
        if caminho == "profissional/medicos/7":
            return {"error": 0, "mensagem": "", "resposta": [
                {"id": 70, "nome": "Fulano Ficticio", "email": "fulano@example.org", "cpf": "000"}]}
        pagina = 1 if ignora_pagina else int(caminho.split("&page=")[1].split("&")[0])
        ultima = -(-len(itens) // por_pagina)  # como no UNA-SUS: 0 quando o logbook está vazio
        inicio = (pagina - 1) * por_pagina
        return {"error": 0, "mensagem": "", "resposta": {
            "current_page": inicio, "data": itens[inicio: inicio + por_pagina], "last_page": ultima,
            "total": len(itens) if total is None else total, "per_page": por_pagina}}

    return get_json, chamadas


def item(i, quando="2026-04-09 09:20:00-03", cod="0209010029", cid="C541"):
    return {"id": i, "realizacao": quando, "id_procedimento": cod,
            "sitag": f"{cod} - COLONOSCOPIA (COLOSCOPIA)" if cod else None, "tipo": "SIGTAP",
            "procedimento_nao_listado": None if cod else "Procedimento livre", "id_cid": cid, "dificuldade": 2}


def test_paginacao_e_entradas():
    itens = [item(i) for i in range(1, 6)]
    itens[4] = item(5, cod=None, cid="k80")
    get_json, chamadas = api(itens)
    [m] = coletar(get_json)
    assert (m.id, m.mentor_nome, m.total, len(m.entradas)) == (70, "Mentor Teste", 5, 5)
    assert sum("busca-paginada" in c for c in chamadas) == 3
    e = m.entradas[0]
    assert e.quando == datetime(2026, 4, 9, 9, 20) and e.quando.tzinfo is None
    assert (e.codigo, e.cid) == ("0209010029", "C541")
    assert e.rotulo == "0209010029 - COLONOSCOPIA (COLOSCOPIA)"
    assert m.entradas[4][1:] == (None, "Procedimento livre", "K80")


def test_logbook_vazio():
    get_json, _ = api([])
    [m] = coletar(get_json)
    assert (m.total, m.entradas) == (0, [])


def test_total_divergente_falha():
    get_json, _ = api([item(1), item(2)], total=3)
    with pytest.raises(RuntimeError, match="incompleto"):
        coletar(get_json)


def test_paginacao_que_nao_avanca_falha():
    get_json, _ = api([item(i) for i in range(1, 5)], ignora_pagina=True)
    with pytest.raises(RuntimeError, match="não avançou"):
        coletar(get_json)


def test_atividade_repetida_entre_paginas_falha():
    get_json, _ = api([item(1), item(2), item(1)])
    with pytest.raises(RuntimeError, match="repetiu"):
        coletar(get_json)


def test_error_diferente_de_zero_falha():
    with pytest.raises(RuntimeError, match="error=1"):
        coletar(lambda caminho: {"error": 1, "mensagem": "Sessão expirada", "resposta": None})
    with pytest.raises(RuntimeError, match="inesperada"):
        coletar(lambda caminho: {"mensagem": "sem chaves"})


def test_iniciais():
    assert iniciais("Fulano de Tal") == "FDT"
