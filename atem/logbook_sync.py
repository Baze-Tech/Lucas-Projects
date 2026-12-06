"""Junta as atividades dos logbooks do UNA-SUS à planilha de acompanhamento (uma aba por especialista).

Regras: nunca cria nem renomeia abas (o ``especialista_id`` vem do nome da aba), nunca altera
abas de desistência e só acrescenta linhas no fim da tabela de atividades de uma aba quando
todas as linhas existentes têm correspondência no logbook.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, time
from pathlib import Path
from typing import Any

import pandas as pd

from .models import TIPO_CONSULTA, TIPO_PROCEDIMENTO
from .parser import (
    NOMES_MESES, _COD_NOME, _achar_cabecalho, _cod_proc, _colunas, _linhas, _melhor_deslocamento,
    _tipo, norm, parse_aba, parse_data, parse_workbook, slug, texto, vazio,
)
from .unasus import Entrada, Medico, iniciais

FORMATO_DATA = "dd/mm/yyyy hh:mm"


def _eh_desistencia(titulo: str) -> bool:
    return norm(titulo).split(" ")[0].startswith("desist")


def _ordem(e: Entrada) -> tuple:
    return e.quando, e.codigo or "", e.rotulo, e.cid or ""


def _chave(r: tuple, cel) -> tuple[datetime, str | None, str | None, str] | None:
    """(data ao minuto, código SIGTAP com 10 dígitos ou None, CID, texto normalizado)."""
    data = parse_data(cel(r, "data"))
    if pd.isna(data):
        return None
    quando = data.to_pydatetime().replace(second=0, microsecond=0)
    cid = texto(cel(r, "cid"))
    codigo, txt = _cod_proc(cel(r, "procedimento")), ""
    if codigo:
        m = _COD_NOME.match(codigo)
        if m:
            codigo = m.group(1).zfill(10)
        elif re.fullmatch(r"\d{6,10}", codigo):
            codigo = codigo.zfill(10)
        else:
            codigo, txt = None, norm(codigo)
    return quando, codigo, cid.upper() if cid else None, txt


def _conciliar(chaves: list, entradas: list[Entrada]) -> tuple[int, list[Entrada]]:
    """Conciliação como multiconjunto. Devolve (linhas sem correspondência, entradas que sobraram)."""
    livres = sorted(entradas, key=_ordem)
    usada = [False] * len(livres)

    def tomar(ok) -> bool:
        for i, e in enumerate(livres):
            if not usada[i] and ok(e):
                usada[i] = True
                return True
        return False

    # 1ª passada: data e hora exatas; só depois as linhas de 00:00 casam pela data, para não
    # roubarem a entrada de que uma linha exata precisa.
    pendentes, sem_par = [], 0
    for k in chaves:
        if k is None:
            sem_par += 1
            continue
        quando, cod, cid, txt = k
        if cod:
            achou = tomar(lambda e: e.codigo == cod and e.cid == cid and e.quando == quando)
        else:
            achou = tomar(lambda e: e.codigo is None and e.cid == cid
                          and e.quando.date() == quando.date() and norm(e.rotulo) == txt)
        if not achou:
            pendentes.append(k)
    for quando, cod, cid, _ in pendentes:
        if not (cod and quando.time() == time(0) and tomar(
                lambda e: e.codigo == cod and e.cid == cid and e.quando.date() == quando.date())):
            sem_par += 1
    return sem_par, [e for e, u in zip(livres, usada) if not u]


def _ler_aba(ws) -> dict | None:
    rows = _linhas(ws)
    h = _achar_cabecalho(rows)
    if h is None:
        return None
    cols = _colunas(rows[h])
    dados = rows[h + 1:]
    desl = _melhor_deslocamento(dados, cols["data"])
    cols = {k: v + desl for k, v in cols.items()}

    def cel(r: tuple, campo: str) -> Any:
        j = cols.get(campo)
        return r[j] if j is not None and 0 <= j < len(r) else None

    # Mesma regra do parser para decidir o que é uma atividade.
    atividades = [(h + 2 + i, r) for i, r in enumerate(dados)
                  if not (pd.isna(parse_data(cel(r, "data"))) and texto(cel(r, "cid")) is None
                          and vazio(cel(r, "procedimento")))]
    ultima = max((h + 2 + i for i, r in enumerate(dados) if any(not vazio(c) for c in r)), default=h + 1)
    try:
        esp = parse_aba(ws.title, rows)[0]
    except Exception:
        esp = {}
    return {"cols": cols, "cel": cel, "atividades": atividades, "ultima": ultima,
            "email": str(esp.get("email") or "").strip().lower(), "nome": norm(esp.get("nome"))}


def _acrescentar(ws, aba: dict, novas: list[Entrada]) -> None:
    cols, cel = aba["cols"], aba["cel"]
    col_data, col_mes = cols["data"] + 1, cols["data"] + 2
    com_data = [n for n, r in aba["atividades"] if not pd.isna(parse_data(cel(r, "data")))]
    formato = ws.cell(row=com_data[-1], column=col_data).number_format if com_data else FORMATO_DATA
    if formato == "General":
        formato = FORMATO_DATA
    usa_mes = sum(not vazio(ws.cell(row=n, column=col_mes).value) for n, _ in aba["atividades"]) * 2 \
        > len(aba["atividades"])
    for i, e in enumerate(sorted(novas, key=_ordem)):
        linha = aba["ultima"] + 1 + i
        ws.cell(row=linha, column=cols["cid"] + 1, value=e.cid)
        ws.cell(row=linha, column=cols["procedimento"] + 1, value=e.rotulo)
        c = ws.cell(row=linha, column=col_data, value=e.quando)
        c.number_format = formato
        if usa_mes:
            ws.cell(row=linha, column=col_mes, value=NOMES_MESES[e.quando.month - 1])


def mesclar(wb, medicos: list[Medico]) -> dict:
    """Aplica os logbooks ao workbook (aberto sem ``data_only``) e devolve o relatório."""
    abas = {ws.title: _ler_aba(ws) for ws in wb.worksheets}
    validas = {t: a for t, a in abas.items() if a is not None}
    vinculo: dict[str, list[Medico]] = {}
    sem_aba = []
    for m in medicos:
        email = str(m.email or "").strip().lower()
        alvo = [t for t, a in validas.items() if email and a["email"] == email]
        if not alvo:
            alvo = [t for t, a in validas.items() if norm(m.nome) and a["nome"] == norm(m.nome)]
        if len(alvo) == 1:
            vinculo.setdefault(alvo[0], []).append(m)
        else:
            sem_aba.append({"id": m.id, "iniciais": iniciais(m.nome),
                            "motivo": "nenhuma aba corresponde" if not alvo else "mais de uma aba corresponde"})

    relatorio = []
    for ws in wb.worksheets:
        aba = abas[ws.title]
        item = {"aba": ws.title, "especialista_id": slug(ws.title), "medico_id": None,
                "existentes": len(aba["atividades"]) if aba else 0, "conciliadas": 0,
                "acrescentadas": 0, "nao_listadas": 0, "status": "ignorada", "motivo": None}
        relatorio.append(item)
        ms = vinculo.get(ws.title, [])
        if aba is None:
            item["motivo"] = "sem tabela de atividades"
            continue
        if _eh_desistencia(ws.title):
            item["motivo"] = "aba de desistência"
            continue
        if not ms:
            item["motivo"] = "sem médico correspondente no UNA-SUS"
            continue
        if len(ms) > 1:
            item["motivo"] = "mais de um médico do UNA-SUS corresponde a esta aba"
            continue
        item["medico_id"] = ms[0].id
        chaves = [_chave(r, aba["cel"]) for _, r in aba["atividades"]]
        sem_par, sobra = _conciliar(chaves, ms[0].entradas)
        item["conciliadas"] = len(chaves) - sem_par
        if sem_par:
            item["motivo"] = f"{sem_par} linha(s) da planilha sem correspondência no logbook"
            continue
        _acrescentar(ws, aba, sobra)
        item["acrescentadas"] = len(sobra)
        item["nao_listadas"] = sum(e.codigo is None for e in sobra)
        item["status"] = "atualizada" if sobra else "sem novidades"
    return {"abas": relatorio, "medicos_sem_aba": sem_aba,
            "acrescentadas": sum(i["acrescentadas"] for i in relatorio)}


# ------------------------------------------------------------------ conferência
def _sem_nan(v: Any) -> Any:
    return None if v is None or (not isinstance(v, str) and pd.isna(v)) else v


def _multiconjunto(df: pd.DataFrame) -> Counter:
    return Counter(tuple(_sem_nan(v) for v in row) for row in df.itertuples(index=False))


def _tipo_entrada(e: Entrada) -> str:
    nome = e.rotulo.split(" - ", 1)[1] if e.codigo and " - " in e.rotulo else e.rotulo
    return _tipo(e.codigo, nome)


def metricas(ds, relatorio: dict, medicos: list[Medico]) -> list[dict]:
    """Por aba: totais, CIDs e tipos no UNA-SUS (U) e na planilha conferida (P)."""
    por_id = {m.id: m for m in medicos}
    saida = []
    for item in relatorio["abas"]:
        atv = ds.atividades[ds.atividades["especialista_id"] == item["especialista_id"]]
        tipos_p = Counter(atv["tipo"])
        linha = {"aba": item["aba"], "status": item["status"], "planilha_total": len(atv),
                 "consultas_p": tipos_p[TIPO_CONSULTA], "procedimentos_p": tipos_p[TIPO_PROCEDIMENTO],
                 "unasus_total": None, "consultas_u": None, "procedimentos_u": None, "cids_ok": None, "tipos_ok": None}
        m = por_id.get(item["medico_id"])
        if m is not None:
            tipos_u = Counter(_tipo_entrada(e) for e in m.entradas)
            linha.update(unasus_total=m.total, consultas_u=tipos_u[TIPO_CONSULTA],
                         procedimentos_u=tipos_u[TIPO_PROCEDIMENTO],
                         cids_ok=Counter(e.cid for e in m.entradas) == Counter(_sem_nan(c) for c in atv["cid"]),
                         tipos_ok=tipos_u == tipos_p)
        saida.append(linha)
    return saida


def conferir(antes: str | Path, depois: str | Path, relatorio: dict, medicos: list[Medico]) -> list[dict]:
    """Confere o arquivo novo com o parser do painel; qualquer divergência é falha."""
    a, b = parse_workbook(antes), parse_workbook(depois)
    erros = []
    if not a.especialistas.reset_index(drop=True).equals(b.especialistas.reset_index(drop=True)):
        erros.append("os dados dos especialistas mudaram")
    if not a.mentorias.reset_index(drop=True).equals(b.mentorias.reset_index(drop=True)):
        erros.append("a tabela de mentorias mudou")
    perdidas = _multiconjunto(a.atividades) - _multiconjunto(b.atividades)
    if perdidas:
        erros.append(f"{sum(perdidas.values())} atividade(s) da planilha base sumiram ou mudaram")
    esperado = len(a.atividades) + relatorio["acrescentadas"]
    if len(b.atividades) != esperado:
        erros.append(f"total de atividades {len(b.atividades)}, esperado {esperado}")
    tabela = metricas(b, relatorio, medicos)
    for t in tabela:
        if t["status"] not in ("atualizada", "sem novidades"):
            continue
        if t["unasus_total"] != t["planilha_total"]:
            erros.append(f"{t['aba']}: total UNA-SUS {t['unasus_total']} x planilha {t['planilha_total']}")
        if not t["cids_ok"]:
            erros.append(f"{t['aba']}: os CIDs diferem do UNA-SUS")
        if not t["tipos_ok"]:
            erros.append(f"{t['aba']}: consultas {t['consultas_u']}/{t['consultas_p']}, "
                         f"procedimentos {t['procedimentos_u']}/{t['procedimentos_p']} (UNA-SUS/planilha)")
    if erros:
        raise RuntimeError("A conferência falhou:\n- " + "\n- ".join(erros))
    return tabela


def salvar_conferido(wb, antes: str | Path, destino: str | Path, relatorio: dict,
                     medicos: list[Medico]) -> list[dict]:
    """Grava num nome provisório, confere e só então dá o nome final; se falhar, apaga o provisório."""
    destino = Path(destino)
    provisorio = destino.with_name(destino.stem + ".conferindo.xlsx")
    wb.save(provisorio)
    try:
        tabela = conferir(antes, provisorio, relatorio, medicos)
    except Exception:
        provisorio.unlink(missing_ok=True)
        raise
    provisorio.replace(destino)
    return tabela
