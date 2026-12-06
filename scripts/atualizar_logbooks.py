"""Atualiza a planilha de acompanhamento com os logbooks do UNA-SUS.

Uso:
  python scripts/atualizar_logbooks.py [--base CAMINHO] [--enviar]

1. Sem --base, baixa do REDCap a planilha de atendimentos mais recente para data/atualizacoes/.
2. Abre o Microsoft Edge em pmme.unasus.gov.br; você faz o login (a senha nunca passa pelo script).
3. Lê o logbook de cada médico e acrescenta as atividades novas na aba do especialista.
4. Confere o resultado com o parser do painel e grava data/atualizacoes/acompanhamento_AAAA-MM-DD_HHMM.xlsx.
5. Com --enviar, pergunta antes de criar um registro novo no REDCap com a planilha nova.
"""
import argparse
import os
import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from openpyxl import load_workbook  # noqa: E402

from atem.logbook_sync import conferir, mesclar, salvar_conferido  # noqa: E402
from atem.redcap_envio import RedcapEnvio  # noqa: E402
from atem.unasus import BASE_URL, Medico, coletar  # noqa: E402

SAIDA = RAIZ / "data" / "atualizacoes"
ESPERA_LOGIN_MIN = 15


def configuracao():
    """Mesma precedência do app.py: .streamlit/secrets.toml primeiro, depois variáveis de ambiente."""
    caminho = RAIZ / ".streamlit" / "secrets.toml"
    config = tomllib.loads(caminho.read_text(encoding="utf-8")) if caminho.exists() else {}

    def get(chave, padrao=None):
        return str(config[chave]) if chave in config else os.environ.get(chave, padrao)
    return get


def _get_json(context, caminho):
    r = context.request.get(BASE_URL + caminho)
    if not r.ok:
        raise RuntimeError(f"O UNA-SUS respondeu HTTP {r.status} em {caminho.split('?', 1)[0]}.")
    try:
        return r.json()
    except Exception:
        raise RuntimeError("O UNA-SUS não respondeu JSON (a sessão pode ter expirado).") from None


def _esperar_login(page, get_json):
    fim = time.monotonic() + ESPERA_LOGIN_MIN * 60
    while time.monotonic() < fim:
        try:
            if get_json("profissional/vinculos").get("error") == 0:
                return
        except Exception:
            pass
        page.wait_for_timeout(3000)
    raise RuntimeError(f"Login no UNA-SUS não confirmado em {ESPERA_LOGIN_MIN} minutos.")


def coletar_navegador() -> list[Medico]:
    from playwright.sync_api import sync_playwright

    medicos: dict = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=False)
        try:
            context = browser.new_context()
            while True:
                page = context.new_page()
                page.goto("https://pmme.unasus.gov.br/")
                print("Faça o login no UNA-SUS na janela do Edge. Aguardando...")

                def get_json(caminho):
                    return _get_json(context, caminho)
                _esperar_login(page, get_json)
                print("Login confirmado. Lendo os logbooks...")
                lidos = coletar(get_json)
                for m in lidos:
                    medicos.setdefault(m.id, m)
                print(f"{len(lidos)} médico(s) lido(s) nesta coordenação.")
                if input("Fazer outro login (outra coordenação)? [s/N] ").strip().lower() != "s":
                    break
                context.clear_cookies()
                page.close()
        finally:
            browser.close()
    return list(medicos.values())


def _n(v):
    return "-" if v is None else str(v)


def imprimir(relatorio: dict, tabela: list[dict]) -> None:
    print("\naba | UNA-SUS total | planilha total | consultas U/P | procedimentos U/P | CIDs ok? | status")
    for item, t in zip(relatorio["abas"], tabela):
        cids = "-" if t["cids_ok"] is None else ("sim" if t["cids_ok"] else "não")
        status = item["status"]
        if item["acrescentadas"]:
            status += f" (+{item['acrescentadas']}"
            status += f", {item['nao_listadas']} fora da SIGTAP)" if item["nao_listadas"] else ")"
        if item["motivo"]:
            status += f": {item['motivo']}"
        print(f"{t['aba']} | {_n(t['unasus_total'])} | {t['planilha_total']} | "
              f"{_n(t['consultas_u'])}/{t['consultas_p']} | {_n(t['procedimentos_u'])}/{t['procedimentos_p']} | "
              f"{cids} | {status}")
    for m in relatorio["medicos_sem_aba"]:
        print(f"Médico do UNA-SUS sem aba: id {m['id']} ({m['iniciais']}), {m['motivo']}.")
    print(f"Total de atividades acrescentadas: {relatorio['acrescentadas']}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Atualiza a planilha de acompanhamento com os logbooks do UNA-SUS.")
    ap.add_argument("--base", help="Planilha base (.xlsx). Sem ela, baixa a mais recente do REDCap.")
    ap.add_argument("--enviar", action="store_true",
                    help="Depois de conferir, pergunta e envia a planilha nova ao REDCap como registro novo.")
    a = ap.parse_args()
    get = configuracao()

    redcap = None
    if not a.base or a.enviar:
        redcap = RedcapEnvio(get("REDCAP_URL", "") or "", get("REDCAP_TOKEN", "") or "",
                             form=get("REDCAP_UPLOAD_FORM", "upload_docs") or "upload_docs",
                             attendance_field=get("REDCAP_ATTENDANCE_FIELD", "atendimento_especialistas")
                             or "atendimento_especialistas")
    if a.base:
        base = Path(a.base)
        if not base.exists():
            raise RuntimeError(f"Planilha base não encontrada: {base}")
    else:
        print("Baixando do REDCap a planilha de atendimentos mais recente...")
        base = redcap.baixar_ultima(SAIDA)
        print(f"Planilha base: {base}")
    if base.suffix.lower() == ".ods":
        raise RuntimeError(f"A planilha base está em .ods ({base}). Abra no Excel ou no LibreOffice, "
                           "salve como .xlsx e rode de novo com --base apontando para o .xlsx.")

    medicos = coletar_navegador()
    wb = load_workbook(base)
    relatorio = mesclar(wb, medicos)
    if relatorio["acrescentadas"] == 0:
        tabela = conferir(base, base, relatorio, medicos)
        imprimir(relatorio, tabela)
        print("Nenhuma atividade nova. Nenhum arquivo foi gravado nem enviado.")
        return
    destino = SAIDA / f"acompanhamento_{datetime.now():%Y-%m-%d_%H%M}.xlsx"
    destino.parent.mkdir(parents=True, exist_ok=True)
    tabela = salvar_conferido(wb, base, destino, relatorio, medicos)
    imprimir(relatorio, tabela)
    print(f"Conferência aprovada. Planilha nova: {destino}")
    if not a.enviar:
        return
    n = redcap.proximo_id()
    if input(f"Enviar para o REDCap como registro novo {n}? [s/N] ").strip().lower() != "s":
        print("Nada foi enviado.")
        return
    redcap.enviar(destino, n)
    print(f"Planilha enviada ao REDCap no registro {n}.")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError) as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        sys.exit(1)
