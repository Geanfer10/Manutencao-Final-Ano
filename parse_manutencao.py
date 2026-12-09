#!/usr/bin/env python3
"""
parse_manutencao.py

Busca no Monday.com o board "Manutenção de Final de Ano 2026" e gera
data/manutencao.json para o painel executivo (index.html).

Estrutura do board:
    Grupo       = Linha da fábrica (ex.: Linha Atomatados)
    Elemento    = Máquina (ex.: Mespack E)
    Subelemento = Atividade (ex.: Revisão do carro móvel)
                  colunas: Status, Data, Nº OS, Executantes (e, se existir, Departamento)

Histórico de cada atividade:
    - criação do subelemento
    - cada mudança de Status (log de atividades do board de subelementos)
    - cada atualização/comentário escrito no subelemento

Variável de ambiente necessária:
    MONDAY_API_TOKEN   Token de API pessoal do Monday.com (guardado em Secrets do GitHub)

Uso:
    python parse_manutencao.py --board-id 18440329593
"""

import argparse
import json
import os
import sys
import unicodedata
from datetime import datetime, timedelta, timezone

import requests

MONDAY_API_URL = "https://api.monday.com/v2"
BOARD_URL = "https://messigean18s-team.monday.com/boards/{}"
SAIDA = "data/manutencao.json"
FUSO_BR = timezone(timedelta(hours=-3))

# Cores fixas das linhas no painel (se a linha não estiver aqui, usa a cor do grupo no Monday)
CORES_LINHAS = {
    "linha atomatados": "#D32F2F",
    "linha vegetais": "#00C875",
    "linha de lata": "#579BFC",
    "beneficiamento de milho": "#E0A800",
    "construcao civil": "#7F5347",
}


# ---------------------------------------------------------------- utilidades
def normalizar(texto):
    """Sem acento e em minúsculas, para achar colunas pelo título com segurança."""
    if not texto:
        return ""
    texto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in texto if not unicodedata.combining(c)).lower().strip()


def coluna(column_values, *titulos):
    """Devolve o texto da primeira coluna cujo título começa com um dos títulos dados."""
    alvos = [normalizar(t) for t in titulos]
    for cv in column_values:
        titulo = normalizar((cv.get("column") or {}).get("title"))
        if any(titulo.startswith(a) for a in alvos):
            return (cv.get("text") or "").strip()
    return ""


def para_local(iso_utc):
    """'2026-11-17T12:42:26Z' -> '2026-11-17 09:42' (horário de Brasília)."""
    if not iso_utc:
        return ""
    dt = datetime.fromisoformat(iso_utc.replace("Z", "+00:00"))
    return dt.astimezone(FUSO_BR).strftime("%Y-%m-%d %H:%M")


def log_para_local(created_at):
    """created_at do activity_log vem em unidades de 100 ns desde 1970."""
    try:
        seg = int(created_at) / 10_000_000
    except (TypeError, ValueError):
        return ""
    return datetime.fromtimestamp(seg, tz=timezone.utc).astimezone(FUSO_BR).strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------- API
class Monday:
    def __init__(self, token):
        self.headers = {"Authorization": token, "Content-Type": "application/json", "API-Version": "2024-10"}

    def q(self, query, variables=None):
        r = requests.post(MONDAY_API_URL, json={"query": query, "variables": variables or {}},
                          headers=self.headers, timeout=60)
        r.raise_for_status()
        corpo = r.json()
        if corpo.get("errors"):
            raise RuntimeError(f"Erro da API do Monday: {corpo['errors']}")
        return corpo["data"]


CAMPOS_ITEM = """
  id name created_at group { id }
  creator { name }
  column_values { id text column { title } }
  updates(limit: 100) { created_at text_body creator { name } }
  subitems {
    id name created_at
    creator { name }
    board { id }
    column_values { id text column { title } }
    updates(limit: 100) { created_at text_body creator { name } }
  }
"""


def buscar_board(api, board_id):
    dados = api.q(f"""
      query($b: [ID!]) {{
        boards(ids: $b) {{
          name
          groups {{ id title color }}
          items_page(limit: 100) {{ cursor items {{ {CAMPOS_ITEM} }} }}
        }}
      }}""", {"b": [str(board_id)]})
    board = dados["boards"][0]
    itens = board["items_page"]["items"]
    cursor = board["items_page"]["cursor"]
    while cursor:
        pag = api.q(f"""
          query($c: String!) {{
            next_items_page(limit: 100, cursor: $c) {{ cursor items {{ {CAMPOS_ITEM} }} }}
          }}""", {"c": cursor})["next_items_page"]
        itens += pag["items"]
        cursor = pag["cursor"]
    return board, itens


def buscar_mudancas_status(api, sub_board_id):
    """Mudanças da coluna Status nos subelementos -> {subitem_id: [eventos]}."""
    colunas = api.q("query($b:[ID!]){ boards(ids:$b){ columns { id title type } } }",
                    {"b": [str(sub_board_id)]})["boards"][0]["columns"]
    status_ids = [c["id"] for c in colunas if c["type"] == "status" and normalizar(c["title"]).startswith("status")]
    if not status_ids:
        return {}

    logs, pagina = [], 1
    while True:
        lote = api.q("""
          query($b:[ID!], $c:[String], $p:Int) {
            boards(ids:$b) { activity_logs(limit: 500, page: $p, column_ids: $c) { event data created_at user_id } }
          }""", {"b": [str(sub_board_id)], "c": status_ids, "p": pagina})["boards"][0]["activity_logs"]
        logs += lote
        if len(lote) < 500 or pagina >= 20:
            break
        pagina += 1

    ids_usuarios = sorted({l["user_id"] for l in logs if l.get("user_id")})
    nomes = {}
    if ids_usuarios:
        for u in api.q("query($i:[ID!]){ users(ids:$i){ id name } }", {"i": ids_usuarios})["users"]:
            nomes[str(u["id"])] = u["name"]

    por_item = {}
    for l in logs:
        if l.get("event") != "update_column_value":
            continue
        try:
            d = json.loads(l["data"])
        except (TypeError, ValueError):
            continue
        novo = (((d.get("value") or {}).get("label") or {}).get("text")) or ""
        antigo = (((d.get("previous_value") or {}).get("label") or {}).get("text")) or ""
        if not novo or novo == antigo:
            continue
        if not antigo and novo == "Programada":  # status inicial de quando a atividade foi criada
            continue
        por_item.setdefault(str(d.get("pulse_id")), []).append({
            "quando": log_para_local(l["created_at"]),
            "quem": nomes.get(str(l.get("user_id")), "—"),
            "tipo": "status",
            "texto": f"{antigo or 'Sem status'} → {novo}",
        })
    return por_item


# ---------------------------------------------------------------- montagem
def periodo(column_values):
    """Período (timeline 'AAAA-MM-DD - AAAA-MM-DD') tem prioridade; senão usa a coluna Data."""
    per = coluna(column_values, "periodo")
    ini = fim = ""
    if per:
        partes = [p.strip() for p in per.split(" - ")]
        ini = partes[0][:10]
        fim = (partes[1] if len(partes) > 1 else partes[0])[:10]
    else:
        ini = fim = coluna(column_values, "data")[:10]
    return {"data": ini, "data_fim": fim, "dias": coluna(column_values, "dias previstos")}


def separar_lista(texto):
    """Coluna suspensa (dropdown): cada opção marcada é um executante/equipe, separadas por vírgula."""
    return [p.strip() for p in (texto or "").split(",") if p.strip()]


def separar_nomes(texto):
    """Coluna de texto livre: 'andre/joão carlos, hudson' -> ['Andre', 'João Carlos', 'Hudson']"""
    for sep in ["/", ";", "\n"]:
        texto = texto.replace(sep, ",")
    return [p.strip().title() for p in texto.split(",") if p.strip()]


def historico(obj, mudancas):
    hist = [{
        "quando": para_local(obj.get("created_at")),
        "quem": (obj.get("creator") or {}).get("name") or "—",
        "tipo": "criou",
        "texto": "Atividade cadastrada",
    }]
    hist += mudancas.get(str(obj["id"]), [])
    for u in obj.get("updates") or []:
        texto = (u.get("text_body") or "").strip()
        if texto:
            hist.append({
                "quando": para_local(u.get("created_at")),
                "quem": (u.get("creator") or {}).get("name") or "—",
                "tipo": "update",
                "texto": texto,
            })
    hist.sort(key=lambda h: h["quando"])
    return hist


def montar(board_id, board, itens, mudancas):
    grupos = board["groups"]
    linhas = []
    for g in grupos:
        maquinas = []
        for it in [i for i in itens if i["group"]["id"] == g["id"]]:
            dep_maquina = coluna(it["column_values"], "departamento")
            impacto_maquina = coluna(it["column_values"], "impacto")
            atividades = []
            subitens = it.get("subitems") or []
            for s in subitens:
                hist = historico(s, mudancas)
                execs = coluna(s["column_values"], "executante")
                atividades.append({
                    "id": str(s["id"]),
                    "nome": s["name"],
                    "status": coluna(s["column_values"], "status") or "Programada",
                    **periodo(s["column_values"]),
                    "os": coluna(s["column_values"], "n° os", "nº os", "no os", "os"),
                    "executantes": separar_lista(execs),
                    "departamento": coluna(s["column_values"], "departamento") or "",
                    "impacto": coluna(s["column_values"], "impacto") or impacto_maquina,
                    "historico": hist,
                })
            # Elemento sem subelementos (ex.: Construção Civil): o próprio elemento é a atividade
            unico = not subitens
            if unico:
                cv = it["column_values"]
                atividades.append({
                    "id": str(it["id"]),
                    "nome": it["name"],
                    "status": coluna(cv, "status") or "Programada",
                    **periodo(cv),
                    "os": coluna(cv, "n° os", "nº os", "no os"),
                    "executantes": separar_lista(coluna(cv, "executante")) or separar_nomes(coluna(cv, "texto")),
                    "departamento": "",
                    "impacto": impacto_maquina,
                    "historico": historico(it, mudancas),
                })
            maquinas.append({
                "id": str(it["id"]),
                "nome": it["name"],
                "departamento": dep_maquina or "Sem departamento",
                "impacto": impacto_maquina,
                "unico": unico,
                "atividades": atividades,
            })
        linhas.append({
            "nome": g["title"],
            "cor": CORES_LINHAS.get(normalizar(g["title"]), g.get("color") or "#0B6B3A"),
            "maquinas": maquinas,
        })
    return {
        "atualizado": datetime.now(FUSO_BR).strftime("%d/%m/%Y %H:%M"),
        "board_url": BOARD_URL.format(board_id),
        "linhas": linhas,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--board-id", required=True)
    args = ap.parse_args()

    token = os.environ.get("MONDAY_API_TOKEN")
    if not token:
        sys.exit("ERRO: defina o secret MONDAY_API_TOKEN no repositório.")

    api = Monday(token)
    board, itens = buscar_board(api, args.board_id)

    sub_board = next((s["board"]["id"] for i in itens for s in (i.get("subitems") or []) if s.get("board")), None)
    mudancas = {}
    # mudanças de status dos subelementos e dos elementos sem subelementos
    for b in [sub_board, args.board_id]:
        if not b:
            continue
        try:
            mudancas.update(buscar_mudancas_status(api, b))
        except Exception as e:  # o histórico de status não pode derrubar a atualização do painel
            print(f"Aviso: não foi possível ler o log de status do board {b} ({e})")

    dados = montar(args.board_id, board, itens, mudancas)
    os.makedirs(os.path.dirname(SAIDA), exist_ok=True)
    with open(SAIDA, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)

    total = sum(len(m["atividades"]) for l in dados["linhas"] for m in l["maquinas"])
    print(f"OK: {len(dados['linhas'])} linhas, {sum(len(l['maquinas']) for l in dados['linhas'])} máquinas, {total} atividades")


if __name__ == "__main__":
    main()
