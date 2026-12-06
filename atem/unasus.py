"""Leitura dos logbooks da plataforma UNA-SUS (pmme.unasus.gov.br) pela API JSON interna.

A camada é pura: recebe uma função ``get_json(caminho) -> dict`` que já carrega a sessão
do navegador. Assim os testes usam dados sintéticos e nenhuma credencial passa por aqui.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, NamedTuple

BASE_URL = "https://pmme.unasus.gov.br/app/pt-BR/rest/api/front/v1/"
POR_PAGINA = 100

GetJson = Callable[[str], Any]


class Entrada(NamedTuple):
    """Uma atividade do logbook. ``codigo`` None marca procedimento fora da tabela SIGTAP."""
    quando: datetime
    codigo: str | None
    rotulo: str
    cid: str | None


@dataclass
class Medico:
    id: int
    nome: str
    email: str | None
    mentor_nome: str | None
    total: int = 0
    entradas: list[Entrada] = field(default_factory=list)


def resposta(dados: Any, caminho: str) -> Any:
    """Extrai ``resposta``; qualquer ``error`` diferente de 0 ou formato inesperado é falha."""
    rota = caminho.split("?", 1)[0]
    if not isinstance(dados, dict) or "error" not in dados or "resposta" not in dados:
        raise RuntimeError(f"Resposta inesperada do UNA-SUS em {rota}.")
    if dados["error"] != 0:
        mensagem = dados.get("mensagem")
        raise RuntimeError(f"O UNA-SUS recusou {rota} (error={dados['error']}): "
                           f"{mensagem if isinstance(mensagem, str) else 'sem mensagem'}")
    return dados["resposta"]


def _quando(v: Any) -> datetime:
    """'2026-04-09 09:20:00-03' vira datetime ingênuo no horário de Brasília (o fuso é descartado)."""
    m = re.match(r"^\s*(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})", str(v or ""))
    if not m:
        raise RuntimeError("Atividade do logbook sem data de realização válida.")
    return datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M")


def entrada(item: dict) -> Entrada:
    cid = str(item.get("id_cid") or "").strip().upper() or None
    cod = str(item.get("id_procedimento") or "").strip()
    if cod:
        return Entrada(_quando(item.get("realizacao")), cod.zfill(10),
                       str(item.get("sitag") or cod).strip(), cid)
    rotulo = item.get("procedimento_nao_listado") or item.get("sitag") or ""
    return Entrada(_quando(item.get("realizacao")), None, str(rotulo).strip(), cid)


def logbook(get_json: GetJson, medico_id: Any) -> tuple[list[Entrada], int]:
    """Percorre todas as páginas; o total coletado precisa bater com o ``total`` da API."""
    itens: list[dict] = []
    pagina = 1
    while True:
        caminho = (f"logbook/busca-paginada/pai/{medico_id}?startRow=0&rowsPerPage={POR_PAGINA}"
                   f"&fetchCount={POR_PAGINA}&query=&sortBy=id&descending=false&page={pagina}"
                   f"&size={POR_PAGINA}&id={medico_id}")
        r = resposta(get_json(caminho), caminho)
        try:
            dados, atual, ultima, total = r["data"], int(r["current_page"]), int(r["last_page"]), int(r["total"])
        except (KeyError, TypeError, ValueError):
            raise RuntimeError("Página do logbook em formato inesperado.") from None
        # O UNA-SUS devolve em current_page a posição do primeiro item da página (0, 100, 200...).
        if atual != len(itens):
            raise RuntimeError(f"O logbook devolveu a posição {atual} quando esperávamos {len(itens)} "
                               f"(página {pagina}); a paginação não avançou.")
        itens += dados
        if pagina >= ultima:
            break
        if not dados:
            raise RuntimeError(f"Página {pagina} do logbook veio vazia antes da última ({ultima}).")
        pagina += 1
    ids = [i.get("id") for i in itens]
    if len(set(ids)) != len(ids):
        raise RuntimeError("O logbook repetiu atividades entre páginas.")
    if len(itens) != total:
        raise RuntimeError(f"Logbook incompleto: {len(itens)} atividades lidas de {total} informadas.")
    return [entrada(i) for i in itens], total


def coletar(get_json: GetJson) -> list[Medico]:
    """Mentores da coordenação logada, seus médicos e o logbook completo de cada médico."""
    vinculos = resposta(get_json("profissional/vinculos"), "profissional/vinculos")
    if not isinstance(vinculos, dict) or not isinstance(vinculos.get("mentores"), list):
        raise RuntimeError("O UNA-SUS não retornou a lista de mentores.")
    medicos: dict[Any, Medico] = {}
    for mentor in vinculos["mentores"]:
        if not isinstance(mentor, dict) or "id" not in mentor:
            raise RuntimeError("Mentor sem id na resposta do UNA-SUS.")
        caminho = f"profissional/medicos/{mentor['id']}"
        lista = resposta(get_json(caminho), caminho)
        if not isinstance(lista, list) or not all(isinstance(m, dict) and "id" in m for m in lista):
            raise RuntimeError("O UNA-SUS não retornou a lista de médicos do mentor.")
        for m in lista:
            if m["id"] in medicos:
                continue
            entradas, total = logbook(get_json, m["id"])
            medicos[m["id"]] = Medico(m["id"], str(m.get("nome") or ""), m.get("email"),
                                      mentor.get("nome"), total, entradas)
    return list(medicos.values())


def iniciais(nome: str) -> str:
    return "".join(p[0] for p in str(nome or "").split()).upper() or "?"
