from datetime import datetime

import pytest
from openpyxl import Workbook, load_workbook

from atem.logbook_sync import conferir, mesclar, salvar_conferido
from atem.unasus import Entrada, Medico

CAB = ["CID", "CID (texto)", "Procedimento", "Procedimento (nome)", None,
       "Dificuldade", "Dificuldade (texto)", "Data", None]
COD, ROTULO = "0407030034", "0407030034 - COLECISTECTOMIA FICTICIA"
CONSULTA = "0301010072 - CONSULTA FICTICIA"


def aba(wb, titulo, email, nome, linhas):
    """Aba sintética no leiaute real: cabeçalho, mentorias e atividades a partir da linha 28."""
    ws = wb.create_sheet(titulo)
    for i, (rot, val) in enumerate([("Especialista", nome), ("Telefone", "0000"), ("Email", email),
                                    ("Especialidade", "Oncologia"), ("Mentor", "Mentor Teste"),
                                    ("Local de atuação", "Cidade Teste")], 1):
        ws.cell(i, 1, rot)
        ws.cell(i, 2, val)
    ws.cell(14, 1, "Mentorias")
    for j, v in enumerate(["Mês", "Propostas", "Participação"], 1):
        ws.cell(15, j, v)
    for j, v in enumerate(["Janeiro", 4, 3], 1):
        ws.cell(16, j, v)
    ws.cell(26, 1, "Atividades")
    for j, v in enumerate(CAB, 1):
        ws.cell(27, j, v)
    for i, linha in enumerate(linhas, 28):
        for j, v in enumerate(linha, 1):
            ws.cell(i, j, v)
        if len(linha) >= 8:
            ws.cell(i, 8).number_format = "dd/mm/yyyy hh:mm"
    return ws


def logbook(quando, cid="K80"):
    return ["K80" if cid is None else cid, None, ROTULO, None, None, None, None, quando]


def manual(dia, cid="K80"):
    return [cid, "Texto CID", float(COD), "COLECISTECTOMIA", None, 2, "Média", dia, "Abril"]


def e(quando, cod=COD, rotulo=ROTULO, cid="K80"):
    return Entrada(quando, cod, rotulo, cid)


def medico(entradas, id=1, nome="Fulano Ficticio", email="fulano@example.org", total=None):
    return Medico(id, nome, email, "Mentor Teste", len(entradas) if total is None else total, list(entradas))


def valores(ws):
    return [tuple(r) for r in ws.iter_rows(values_only=True)]


def livro(*abas):
    wb = Workbook()
    wb.remove(wb.active)
    for a in abas:
        aba(wb, *a)
    return wb


T1, T2, T3 = datetime(2026, 4, 9, 9, 20), datetime(2026, 4, 10, 14, 5), datetime(2026, 5, 2, 8, 0)


def por_aba(rel):
    return {i["aba"]: i for i in rel["abas"]}


def test_casa_por_email_e_acrescenta_no_fim():
    wb = livro(("Onco 1", "FULANO@Example.org ", "Outro Nome", [logbook(T1)]))
    rel = mesclar(wb, [medico([e(T2), e(T1)])])
    item = por_aba(rel)["Onco 1"]
    assert (item["status"], item["existentes"], item["conciliadas"], item["acrescentadas"]) == (
        "atualizada", 1, 1, 1)
    ws = wb["Onco 1"]
    assert (ws["A29"].value, ws["C29"].value, ws["H29"].value) == ("K80", ROTULO, T2)
    assert ws["H29"].number_format == "dd/mm/yyyy hh:mm"
    assert ws["F29"].value is None and ws["G29"].value is None and ws["I29"].value is None


def test_casa_pelo_nome_quando_email_difere():
    wb = livro(("Anest 1", "outro@example.org", "Fulano Fictício", [logbook(T1)]))
    rel = mesclar(wb, [medico([e(T1), e(T3)], email="novo@example.org", nome="FULANO FICTICIO")])
    assert por_aba(rel)["Anest 1"]["acrescentadas"] == 1


def test_medico_sem_aba_so_no_relatorio():
    wb = livro(("Onco 1", "fulano@example.org", "Fulano Ficticio", [logbook(T1)]))
    abas = wb.sheetnames
    rel = mesclar(wb, [medico([e(T1)]), medico([e(T2)], id=2, nome="Beltrana Teste", email="b@example.org")])
    assert rel["medicos_sem_aba"] == [{"id": 2, "iniciais": "BT", "motivo": "nenhuma aba corresponde"}]
    assert wb.sheetnames == abas


def test_multiconjunto_com_duplicatas_reais():
    wb = livro(("Onco 1", "fulano@example.org", "F", [logbook(T1), logbook(T1)]))
    rel = mesclar(wb, [medico([e(T1), e(T1), e(T1)])])
    assert por_aba(rel)["Onco 1"]["acrescentadas"] == 1
    assert wb["Onco 1"]["H30"].value == T1

    wb = livro(("Onco 1", "fulano@example.org", "F", [logbook(T1), logbook(T1)]))
    rel = mesclar(wb, [medico([e(T1)])])
    assert por_aba(rel)["Onco 1"]["status"] == "ignorada"
    assert "1 linha" in por_aba(rel)["Onco 1"]["motivo"]


def test_linha_manual_de_meia_noite_casa_pela_data_e_usa_coluna_do_mes():
    wb = livro(("Onco 2", "fulano@example.org", "F", [manual(datetime(2026, 4, 9)), manual(datetime(2026, 4, 10))]))
    rel = mesclar(wb, [medico([e(T1), e(T2), e(T3)])])
    item = por_aba(rel)["Onco 2"]
    assert (item["conciliadas"], item["acrescentadas"]) == (2, 1)
    ws = wb["Onco 2"]
    assert (ws["H30"].value, ws["I30"].value, ws["F30"].value, ws["G30"].value) == (T3, "Maio", None, None)


def test_linha_sem_correspondencia_deixa_aba_intacta():
    wb = livro(("Onco 1", "fulano@example.org", "F", [logbook(T1), logbook(T2, cid="C50")]))
    antes = valores(wb["Onco 1"])
    rel = mesclar(wb, [medico([e(T1), e(T3)])])
    item = por_aba(rel)["Onco 1"]
    assert (item["status"], item["conciliadas"], item["acrescentadas"]) == ("ignorada", 1, 0)
    assert valores(wb["Onco 1"]) == antes


def test_aba_de_desistencia_nunca_muda():
    wb = livro(("Desistência 1", "fulano@example.org", "F", [logbook(T1)]))
    antes = valores(wb["Desistência 1"])
    rel = mesclar(wb, [medico([e(T1), e(T2)])])
    assert por_aba(rel)["Desistência 1"]["motivo"] == "aba de desistência"
    assert rel["medicos_sem_aba"] == [] and valores(wb["Desistência 1"]) == antes


def test_conferencia_aprova_e_rodada_seguinte_nao_acrescenta(tmp_path):
    base = tmp_path / "base.xlsx"
    livro(("Onco 1", "fulano@example.org", "F", [logbook(T1)]),
          ("Onco 2", "outra@example.org", "Outra Pessoa", [manual(datetime(2026, 4, 10))])).save(base)
    medicos = [medico([e(T1), e(T3), e(T2, cod="0301010072", rotulo=CONSULTA)]),
               medico([e(T2)], id=2, nome="Outra Pessoa", email="outra@example.org")]
    wb = load_workbook(base)
    rel = mesclar(wb, medicos)
    assert rel["acrescentadas"] == 2
    saida = tmp_path / "nova.xlsx"
    tabela = salvar_conferido(wb, base, saida, rel, medicos)
    linha = {t["aba"]: t for t in tabela}["Onco 1"]
    assert (linha["unasus_total"], linha["planilha_total"], linha["consultas_u"], linha["consultas_p"],
            linha["procedimentos_u"], linha["procedimentos_p"], linha["cids_ok"]) == (3, 3, 1, 1, 2, 2, True)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["base.xlsx", "nova.xlsx"]

    wb2 = load_workbook(saida)
    rel2 = mesclar(wb2, medicos)
    assert rel2["acrescentadas"] == 0
    assert {i["status"] for i in rel2["abas"]} == {"sem novidades"}


def test_conferencia_pega_mentoria_alterada(tmp_path):
    base = tmp_path / "base.xlsx"
    livro(("Onco 1", "fulano@example.org", "F", [logbook(T1)])).save(base)
    medicos = [medico([e(T1), e(T2)])]
    wb = load_workbook(base)
    rel = mesclar(wb, medicos)
    wb["Onco 1"]["B16"] = 9
    with pytest.raises(RuntimeError, match="mentorias"):
        salvar_conferido(wb, base, tmp_path / "nova.xlsx", rel, medicos)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["base.xlsx"]


def test_texto_livre_com_cid_diferente_ignora_a_aba(tmp_path):
    # Linha de texto livre casa por (data, texto, CID); CID diferente deixa a aba de fora.
    base = tmp_path / "base.xlsx"
    livro(("Onco 1", "fulano@example.org", "F", [["C50", None, "Procedimento livre", None, None, None, None, T1]])).save(base)
    medicos = [medico([e(T1, cod=None, rotulo="Procedimento livre", cid="K80"), e(T2)])]
    rel = mesclar(load_workbook(base), medicos)
    assert por_aba(rel)["Onco 1"]["status"] == "ignorada"
    assert rel["acrescentadas"] == 0


def test_conferencia_pega_cid_diferente_do_unasus(tmp_path):
    # Se o CID mudar depois da conciliação, a conferência final barra.
    base = tmp_path / "base.xlsx"
    livro(("Onco 1", "fulano@example.org", "F", [logbook(T1)])).save(base)
    medicos = [medico([e(T1), e(T2)])]
    wb = load_workbook(base)
    rel = mesclar(wb, medicos)
    medicos[0].entradas[0] = medicos[0].entradas[0]._replace(cid="C50")
    with pytest.raises(RuntimeError, match="Onco 1: os CIDs diferem"):
        salvar_conferido(wb, base, tmp_path / "nova.xlsx", rel, medicos)


def test_conferencia_pega_total_diferente_do_unasus(tmp_path):
    base = tmp_path / "base.xlsx"
    livro(("Onco 1", "fulano@example.org", "F", [logbook(T1)])).save(base)
    medicos = [medico([e(T1), e(T2)], total=3)]
    wb = load_workbook(base)
    rel = mesclar(wb, medicos)
    with pytest.raises(RuntimeError, match="Onco 1: total UNA-SUS 3 x planilha 2"):
        salvar_conferido(wb, base, tmp_path / "nova.xlsx", rel, medicos)


def test_conferencia_sem_novidades_tambem_confere(tmp_path):
    base = tmp_path / "base.xlsx"
    livro(("Onco 1", "fulano@example.org", "F", [logbook(T1)])).save(base)
    medicos = [medico([e(T1)])]
    rel = mesclar(load_workbook(base), medicos)
    assert rel["acrescentadas"] == 0
    assert conferir(base, base, rel, medicos)[0]["cids_ok"] is True


def test_mesmo_horario_com_e_sem_codigo_sigtap():
    wb = livro(("Onco 1", "fulano@example.org", "F", [logbook(T1)]))
    rel = mesclar(wb, [medico([e(T1, cod=None, rotulo="Procedimento livre"), e(T1)])])
    assert (por_aba(rel)["Onco 1"]["acrescentadas"], por_aba(rel)["Onco 1"]["nao_listadas"]) == (1, 1)
    assert wb["Onco 1"]["C29"].value == "Procedimento livre"
