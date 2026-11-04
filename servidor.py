"""O site do tracker: filtros livres sobre a tabela `decisoes`, no formato de relatorio do SnapMDA.

    python servidor.py [porta]     reconstroi `decisoes`, sobe em 127.0.0.1 e abre o navegador

So escuta em 127.0.0.1: o banco e os prints nao saem da maquina.
Hero e populacao entram juntos em tudo (pedido do usuario em 2026-10-21); o filtro `hero` continua
existindo para quando a separacao voltar.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import re
import sqlite3
import sys
import threading
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import auditar
import checa_txt
import decisoes
import forca
import resultados
import tracker

RAIZ = Path(__file__).resolve().parent
PUBLIC = RAIZ / "public"

# As faixas de tamanho, em fracao do pote, com o nome curto (B50 = "bet de meio pote", como o usuario fala).
# Cada uma inclui o limite de cima (1,00 cai em 0,86-1,00). O valor do filtro e o rotulo longo.
FAIXAS = [(0.05, "0,01–0,05", "B5"), (0.15, "0,06–0,15", "B10"), (0.33, "0,16–0,33", "B25"), (0.45, "0,34–0,45", "B40"),
          (0.66, "0,46–0,66", "B50"), (0.85, "0,67–0,85", "B75"), (1.00, "0,86–1,00", "B100"),
          (1.20, "1,01–1,20", "B110"), (1.50, "1,21–1,50", "B135"), (2.00, "1,51–2,00", "B175"),
          (None, "2,00+", "B200+")]
# Tamanho vazio (nao apostou / nao pagou) fica sem faixa: sem o primeiro WHEN ele caia no ELSE e virava "2,00+".
def _case(faixas) -> str:
    return "CASE WHEN {col} IS NULL THEN NULL " + " ".join(f"WHEN {{col}} <= {teto} THEN '{nome}'" for teto, nome, _ in faixas if teto) \
        + f" ELSE '{faixas[-1][1]}' END"


CASE_FAIXA = _case(FAIXAS)
# As faixas da aba Bet Sizes do H2N (docs/H2N_TELAS.md do MetaLens), usadas na aba MDA. Os rotulos nao se repetem
# com os de FAIXAS: e pelo rotulo que o filtro sabe qual das duas listas usar.
FAIXAS_H2N = [(0.20, "0,00–0,20", "B10"), (0.40, "0,21–0,40", "B30"), (0.60, "0,41–0,60", "B50"),
              (0.80, "0,61–0,80", "B70"), (1.05, "0,81–1,05", "B100"), (1.30, "1,06–1,30", "B120"),
              (1.70, "1,31–1,70", "B150"), (2.40, "1,71–2,40", "B210"), (3.50, "2,41–3,50", "B280"),
              (None, "3,50+", "B400+")]
CASE_H2N = _case(FAIXAS_H2N)
NOMES_H2N = {nome for _, nome, _ in FAIXAS_H2N}
# +1 pote se todos foldam, -o que ele arriscou se nao (na bet = tamanho; no raise, o call embutido entra no risco)
EV_BLEFE = "CASE WHEN resposta = 'todos foldam' THEN 1.0 ELSE -risco END"

# coluna -> tipo do filtro. 'lista' = IN (...), 'faixa' = min/max (ou lista de valores), 'faixas' = faixas
# de tamanho acima, 'tags' = contem qualquer uma das tags (texturas nao exclusivas), 'datas' = periodo.
FILTROS = {
    "hero": "lista", "pos": "lista", "pos_rel": "lista", "ordem_rua": "lista", "ip": "lista", "rua": "lista",
    "situacao": "lista", "decisao_n": "lista", "checou_antes": "lista", "agressor_anterior": "lista",
    "rua_anterior_checada": "lista", "acao_anterior": "lista", "acao": "lista", "allin": "lista",
    "forca": "lista", "draw": "lista", "weak": "lista", "naipes_flop": "lista", "flop_pareado": "lista",
    "flop_conectado": "lista", "flop_alta": "lista", "board_pareado": "lista", "board_flush": "lista",
    "marcada": "lista", "n_jogadores": "faixa", "n_vivos": "faixa", "pote": "faixa", "spr": "faixa",
    "tamanho": "faixas", "tamanho_enfrentado": "faixas",
    "resposta": "lista", "linha_flop": "lista", "linha_turn": "lista", "linha_atual": "lista", "sd": "lista", "ganhou": "lista",
    "texturas": "tags", "data": "datas", "tam_flop": "faixas", "tam_turn": "faixas", "enf_flop": "faixas", "enf_turn": "faixas",
}
DATA_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def expressao(col: str) -> str | None:
    """A coluna como chave de agrupamento (so as da lista branca; faixas viram o nome da faixa)."""
    tipo = FILTROS.get(col)
    if tipo == "lista":
        return col
    if tipo == "faixas":
        return CASE_FAIXA.format(col=col)
    if tipo == "faixa" and col == "n_jogadores":
        return col
    return None


def where(filtros: dict) -> tuple[str, list]:
    """Filtros do site -> WHERE parametrizado. Coluna fora da lista branca e ignorada."""
    partes, params = [], []
    for col, valor in filtros.items():
        tipo = FILTROS.get(col)
        if tipo == "lista" and isinstance(valor, list) and valor:
            partes.append(f"{col} IN ({','.join('?' * len(valor))})")
            params += valor
        elif tipo == "faixa" and isinstance(valor, list) and valor:  # valores soltos: mesas com 8, 7, 6 e 5
            partes.append(f"{col} IN ({','.join('?' * len(valor))})")
            params += [float(v) for v in valor]
        elif tipo in ("faixa", "faixas") and isinstance(valor, dict):  # faixas: a faixa livre da barrinha
            if valor.get("min") not in (None, ""):
                partes.append(f"{col} >= ?")
                params.append(float(valor["min"]))
            if valor.get("max") not in (None, ""):
                partes.append(f"{col} <= ?")
                params.append(float(valor["max"]))
        elif tipo == "faixas" and isinstance(valor, list) and valor:
            case = CASE_H2N if set(valor) <= NOMES_H2N else CASE_FAIXA
            partes.append(f"{case.format(col=col)} IN ({','.join('?' * len(valor))})")
            params += valor
        elif tipo == "tags" and isinstance(valor, list) and valor:
            partes.append("(" + " OR ".join(f"instr({col}, ?) > 0" for _ in valor) + ")")
            params += [f"|{v}|" for v in valor]
        elif tipo == "datas" and isinstance(valor, dict):
            for lado, op in (("min", ">="), ("max", "<=")):
                if DATA_RE.match(str(valor.get(lado) or "")):
                    partes.append(f"{col} {op} ?")
                    params.append(valor[lado])
    return (" WHERE " + " AND ".join(partes)) if partes else "", params


def _e(w: str) -> str:
    return " AND " if w else " WHERE "


def contagem(con, w: str, p: list, expr: str, extra: str = "") -> dict:
    """{valor: n} agrupando pela expressao."""
    return {chave: n for chave, n in con.execute(
        f"SELECT {expr}, count(*) FROM decisoes{w}{extra} GROUP BY 1", p) if chave is not None}


def metricas(con, w: str, p: list, expr: str) -> dict[str, dict]:
    """As colunas do relatorio para cada valor de `expr` (uma linha da grade por valor).

    n/maos: amostra · acoes: frequencia de cada acao · bets: quantas bets em cada faixa de tamanho ·
    weak: [fracas, com cartas conhecidas] · resposta: o que a mesa fez depois das bets (e o EV do blefe) ·
    wsd: [ganhou no showdown, foi ao showdown] (sem as maos marcadas)."""
    linhas: dict[str, dict] = {}

    def linha(chave) -> dict:
        return linhas.setdefault(str(chave), {"chave": str(chave), "n": 0, "maos": 0, "acoes": {}, "bets": {},
                                              "weak": [0, 0], "wsd": [0, 0], "defesa": [0, 0, 0.0],
                                              "resposta": {"todos foldam": 0, "pago": 0, "aumentado": 0,
                                                           "ev": 0.0, "tam": 0.0}})

    for chave, n, maos in con.execute(f"SELECT {expr}, count(*), count(DISTINCT hand_id) FROM decisoes{w} GROUP BY 1", p):
        if chave is not None:
            linha(chave).update(n=n, maos=maos)
    for chave, acao, n in con.execute(f"SELECT {expr}, acao, count(*) FROM decisoes{w} GROUP BY 1, 2", p):
        if chave is not None:
            linha(chave)["acoes"][acao] = n
    for chave, faixa, n in con.execute(
            f"SELECT {expr}, {CASE_FAIXA.format(col='tamanho')}, count(*) FROM decisoes{w}{_e(w)}acao = 'Bet' "
            "AND tamanho IS NOT NULL GROUP BY 1, 2", p):
        if chave is not None:
            linha(chave)["bets"][faixa] = n
    for chave, fracas, conhecidas in con.execute(f"SELECT {expr}, sum(weak), count(weak) FROM decisoes{w} GROUP BY 1", p):
        if chave is not None:
            linha(chave)["weak"] = [fracas or 0, conhecidas]
    for chave, resp, n, ev, tam in con.execute(
            f"SELECT {expr}, resposta, count(*), sum({EV_BLEFE}), sum(tamanho) FROM decisoes{w}{_e(w)}acao = 'Bet' "
            "AND resposta IS NOT NULL AND tamanho IS NOT NULL GROUP BY 1, 2", p):
        if chave is not None:
            r = linha(chave)["resposta"]
            r[resp] = n
            r["ev"] += ev
            r["tam"] += tam
    # Lado de quem enfrenta bet/raise: quantas vezes foldou e quanto "precisava" foldar (soma de t/(1+t) de cada
    # decisao, t = tamanho enfrentado). Fold acima do precisa = overfold: um blefe contra ele da lucro.
    for chave, n, folds, precisa in con.execute(
            f"SELECT {expr}, count(*), sum(CASE WHEN acao = 'Fold' THEN 1 ELSE 0 END), "
            f"sum(tamanho_enfrentado / (1 + tamanho_enfrentado)) FROM decisoes{w}{_e(w)}situacao != 'livre' "
            "AND tamanho_enfrentado IS NOT NULL GROUP BY 1", p):
        if chave is not None:
            linha(chave)["defesa"] = [n, folds, precisa]
    for chave, ganhou, foi in con.execute(
            f"SELECT {expr}, sum(CASE WHEN ganhou = 1 THEN 1 ELSE 0 END), count(*) FROM decisoes{w}{_e(w)}"
            "sd = 1 AND marcada = 0 GROUP BY 1", p):
        if chave is not None:
            linha(chave)["wsd"] = [ganhou, foi]
    return linhas


def grafico(con, w: str, p: list) -> dict[str, dict]:
    """Por faixa de tamanho da bet: quantas vezes foi usada e como a mesa respondeu (o grafico tamanho x fold)."""
    saida: dict[str, dict] = {}
    for faixa, resp, n, ev, tam in con.execute(
            f"SELECT {CASE_FAIXA.format(col='tamanho')}, resposta, count(*), sum({EV_BLEFE}), sum(tamanho) "
            f"FROM decisoes{w}{_e(w)}acao = 'Bet' AND tamanho IS NOT NULL GROUP BY 1, 2", p):
        f = saida.setdefault(faixa, {"usos": 0, "todos foldam": 0, "pago": 0, "aumentado": 0, "ev": 0.0, "tam": 0.0})
        f["usos"] += n
        if resp:
            f[resp] = n
            f["ev"] += ev
            f["tam"] += tam
    return saida


def defesa(con, w: str, p: list) -> dict[str, dict]:
    """Lado de quem ENFRENTA bet/raise, por faixa do tamanho enfrentado: fold/call/raise e quanto precisaria foldar
    (soma de t/(1+t)). E o espelho do grafico(): la a resposta da mesa a quem aposta, aqui a decisao de quem defende."""
    saida: dict[str, dict] = {}
    for faixa, acao, n, precisa in con.execute(
            f"SELECT {CASE_FAIXA.format(col='tamanho_enfrentado')}, acao, count(*), "
            f"sum(tamanho_enfrentado / (1 + tamanho_enfrentado)) FROM decisoes{w}{_e(w)}situacao != 'livre' "
            "AND tamanho_enfrentado IS NOT NULL GROUP BY 1, 2", p):
        f = saida.setdefault(faixa, {"n": 0, "Fold": 0, "Call": 0, "Raise": 0, "precisa": 0.0})
        f["n"] += n
        f["precisa"] += precisa
        if acao in f:
            f[acao] += n
    return saida


def consultar(con: sqlite3.Connection, filtros: dict) -> dict:
    w, p = where(filtros)
    geral = metricas(con, w, p, "'Geral'").get("Geral")
    expr = expressao(filtros["_agrupar"]) if isinstance(filtros.get("_agrupar"), str) else None
    grupos = list(metricas(con, w, p, expr).values()) if expr else []
    return {
        "geral": geral,
        "agrupar": filtros.get("_agrupar") if expr else None,
        "grupos": grupos,
        "grafico": grafico(con, w, p),
        "defesa": defesa(con, w, p),
        "forca": contagem(con, w, p, "forca"),
        "draw": contagem(con, w, p, "draw"),
        "mesa": mesa(con, filtros),
    }


# --- Linha da mao: o filtro do Estudo pela historia da mao, street por street (tabela `ruas`) ------------------------
# linha = {"inicio": "flop"|"turn"|"river"|"nenhuma"|None, "recorte": {"n_jogadores": [..], "data": {min, max}},
#          "ruas": {rua: {"acao": "sim"|"check", "pos": [..], "mesmo": [1|0], "tam": [faixas] | {min, max},
#                         "aumento": [1|0], "raise_x": [faixas X] | {min, max}, "fim": ["levou"|"pago"]}}}
# inicio = a 1a street com action: as anteriores todas em check. "nenhuma" = check ate o showdown.
FAIXAS_X = [(2.0, "até 2x"), (3.0, "2–3x"), (4.0, "3–4x"), (5.0, "4–5x"), (7.0, "5–7x"), (10.0, "7–10x"), (None, "10x+")]
CASE_X = "CASE WHEN {col} IS NULL THEN NULL " + " ".join(f"WHEN {{col}} <= {t} THEN '{n}'" for t, n in FAIXAS_X if t) \
    + f" ELSE '{FAIXAS_X[-1][1]}' END"
# o re-raise em vezes o 1o raise (131 re-raises: as faixas dividem a amostra em partes parecidas)
FAIXAS_X2 = [(2.0, "até 2x"), (3.0, "2–3x"), (4.0, "3–4x"), (None, "4x+")]
CASE_X2 = "CASE WHEN {col} IS NULL THEN NULL " + " ".join(f"WHEN {{col}} <= {t} THEN '{n}'" for t, n in FAIXAS_X2 if t) \
    + f" ELSE '{FAIXAS_X2[-1][1]}' END"
ORDEM_RUA = {"flop": 0, "turn": 1, "river": 2}
PERGUNTAS = {  # pergunta -> (expressao sobre r., tipo)
    "acao": ("CASE WHEN r.acao = 1 THEN 'sim' ELSE 'check' END", "lista"),
    "pos": ("r.pos1", "lista"), "mesmo": ("r.mesmo_agressor", "lista"), "mesma_bet": ("r.mesma_bet", "lista"),
    # as faixas da MDA (as do H2N): o mesmo "B50" nas duas abas
    "tam": (CASE_H2N.format(col="r.tam1"), "faixas"), "aumento": ("r.aumento", "lista"),
    "raise_x": (CASE_X.format(col="r.raise_x"), "faixas"), "raise_cr": ("r.raise_cr", "lista"),
    "reraise": ("CASE WHEN r.n_raises >= 1 THEN r.n_raises >= 2 END", "lista"),  # so entre as que levaram raise
    "reraise_x": (CASE_X2.format(col="r.reraise_x"), "faixas"),
    # como a street terminou: todos foldaram, 1 call ou 2+ calls (a ultima bet/raise). 0 call com a mao seguindo = all-in que
    # cobre quem ja estava all-in (ID_1308196785894068224): conta como 1 call, o all-in menor ja esta dentro
    "fim": ("CASE WHEN r.fim = 'levou' THEN 'levou' WHEN r.fim = 'pago' AND r.n_calls >= 2 THEN '2+' "
            "WHEN r.fim = 'pago' THEN '1' END", "lista"),
}
COL_FAIXA_LIVRE = {"tam": "r.tam1", "raise_x": "r.raise_x", "reraise_x": "r.reraise_x"}


def _cond_rua(passo: dict, sem: str | tuple | None = None) -> tuple[list[str], list]:
    """As condicoes de uma street sobre o alias r (menos a pergunta `sem`, para as contagens de cada botao)."""
    partes, params = [], []
    fora = set(sem) if isinstance(sem, tuple) else {sem}
    passo = {q: v for q, v in passo.items() if q not in fora}
    for q, (expr, tipo) in PERGUNTAS.items():
        v = passo.get(q)
        if v in (None, [], {}):
            continue
        if q == "acao":
            partes.append("r.acao = ?")
            params.append(1 if v == "sim" else 0)
        elif isinstance(v, list):
            partes.append(f"{expr} IN ({','.join('?' * len(v))})")
            params += v
        elif isinstance(v, dict) and tipo == "faixas":  # a faixa livre da barrinha
            for lado, op in (("min", ">="), ("max", "<=")):
                if v.get(lado) not in (None, ""):
                    partes.append(f"{COL_FAIXA_LIVRE[q]} {op} ?")
                    params.append(float(v[lado]))
    if any(passo.get(q) not in (None, [], {}) for q in ("pos", "mesmo", "mesma_bet", "tam", "aumento", "raise_x", "raise_cr", "reraise", "reraise_x", "fim")) \
            and passo.get("acao") != "check":
        partes.append("r.acao = 1")  # perguntar quem apostou ja diz que houve bet
    return partes, params


def maos_da_linha(linha: dict, sem: tuple | None = None) -> tuple[str, list]:
    """SELECT dos hand_id que seguem a linha (menos a pergunta `sem` = (rua, pergunta))."""
    rec = linha.get("recorte") or {}
    base, params = ["1 = 1"], []
    if isinstance(rec.get("n_jogadores"), list) and rec["n_jogadores"]:
        base.append(f"n_jogadores IN ({','.join('?' * len(rec['n_jogadores']))})")
        params += [int(x) for x in rec["n_jogadores"]]
    for lado, op in (("min", ">="), ("max", "<=")):
        if DATA_RE.match(str((rec.get("data") or {}).get(lado) or "")):
            base.append(f"data {op} ?")
            params.append(rec["data"][lado])
    conds = []
    def existe(partes: list[str]) -> str:
        return "EXISTS (SELECT 1 FROM ruas r WHERE r.hand_id = h.hand_id AND r.rua = ?" + "".join(f" AND {c}" for c in partes) + ")"

    inicio = linha.get("inicio")
    if inicio == "nenhuma":
        conds.append("NOT EXISTS (SELECT 1 FROM ruas r WHERE r.hand_id = h.hand_id AND r.acao = 1)")
        conds.append(existe([]))
        params.append("river")
    elif inicio in ORDEM_RUA:
        for rua, i in ORDEM_RUA.items():
            if i <= ORDEM_RUA[inicio]:
                conds.append(existe(["r.acao = ?"]))
                params += [rua, int(i == ORDEM_RUA[inicio])]
    for rua, passo in (linha.get("ruas") or {}).items():
        if rua not in ORDEM_RUA or not isinstance(passo, dict):
            continue
        partes, ps = _cond_rua(passo, sem[1] if sem and sem[0] == rua else None)
        if partes:
            conds.append(existe(partes))
            params += [rua] + ps
    return (f"SELECT h.hand_id FROM (SELECT DISTINCT hand_id FROM ruas WHERE {' AND '.join(base)}) h"
            + (" WHERE " + " AND ".join(conds) if conds else "")), params


def linha(con: sqlite3.Connection, corpo: dict) -> dict:
    """O Estudo: quantas maos seguem a linha e, em cada pergunta de cada street, quantas maos tem cada resposta
    (com as outras respostas valendo). No tamanho da 1a bet, tambem o que a mesa fez depois (todos foldam / pago /
    raise) e o EV do blefe."""
    lin = corpo.get("linha") or {}
    sql, p = maos_da_linha(lin)
    total = con.execute(f"SELECT count(*) FROM ({sql})", p).fetchone()[0]
    # a pergunta 1 conta so com o recorte: trocar a 1a street limpa as perguntas das streets (nunca fica com 0)
    sql_i, p_i = maos_da_linha({"recorte": lin.get("recorte")})
    inicio = {k: n for k, n in con.execute(
        f"SELECT coalesce((SELECT r.rua FROM ruas r WHERE r.hand_id = m.hand_id AND r.acao = 1 "
        "ORDER BY CASE r.rua WHEN 'flop' THEN 0 WHEN 'turn' THEN 1 ELSE 2 END LIMIT 1), "
        "CASE WHEN EXISTS (SELECT 1 FROM ruas r WHERE r.hand_id = m.hand_id AND r.rua = 'river') THEN 'nenhuma' END), "
        f"count(*) FROM ({sql_i}) m GROUP BY 1", p_i) if k}
    ruas: dict = {}
    for rua in ORDEM_RUA:
        contagens: dict = {}
        for q, (expr, _) in PERGUNTAS.items():
            # "teve action?" e "aumentaram?" contam sem as perguntas que dependem deles (marcar check limpa as outras;
            # marcar "nao aumentaram" limpa o tamanho do raise): sem isso o botao para voltar ficava com 0 e desligado
            sem = tuple(PERGUNTAS) if q == "acao" else ("aumento", "raise_x", "raise_cr", "reraise", "reraise_x") if q == "aumento" \
                else ("reraise", "reraise_x") if q == "reraise" else q
            s, ps = maos_da_linha(lin, (rua, sem))
            contagens[q] = {str(k): n for k, n in con.execute(
                f"SELECT {expr}, count(*) FROM ruas r WHERE r.rua = ? AND r.hand_id IN ({s}) GROUP BY 1", [rua] + ps)
                if k is not None}
        # o desfecho nao pode filtrar o desfecho: so a linha ate esta street, sem as perguntas 4 e 5 dela. Cada tabela
        # mostra todos os valores dela (por tamanho: todos os tamanhos; por posicao: todas as posicoes) e as outras
        # respostas valem.
        ate = {**lin, "ruas": {r: q for r, q in (lin.get("ruas") or {}).items() if ORDEM_RUA.get(r, 9) <= ORDEM_RUA[rua]}}
        desfecho = ("aumento", "raise_x", "raise_cr", "reraise", "reraise_x", "fim")
        tam, pos = PERGUNTAS["tam"][0], "r.pos1"
        resposta = _resposta(con, rua, [tam], maos_da_linha(ate, (rua, ("tam",) + desfecho)), RESP_BET)
        resposta_pos = _resposta(con, rua, [pos], maos_da_linha(ate, (rua, ("pos",) + desfecho)), RESP_BET)
        resposta_pos_tam = _resposta(con, rua, [pos, tam], maos_da_linha(ate, (rua, ("pos", "tam") + desfecho)), RESP_BET)
        # o mesmo para o 1o raise, por tamanho em vezes a 1a bet: todos foldaram para quem deu o raise, pagaram (sem
        # outro raise) ou re-raise. Vale o tamanho da bet e o do raise escolhidos; so o desfecho (pergunta 5) sai.
        resposta_raise = _resposta(con, rua, [PERGUNTAS["raise_x"][0]],
                                   maos_da_linha(ate, (rua, ("aumento", "reraise", "reraise_x", "fim"))), RESP_RAISE)
        # e para o re-raise, por tamanho em vezes o raise: todos foldaram para quem deu o re-raise, pagaram ou 4-bet
        resposta_reraise = _resposta(con, rua, [PERGUNTAS["reraise_x"][0]],
                                     maos_da_linha(ate, (rua, ("aumento", "reraise", "fim"))), RESP_RERAISE)
        ruas[rua] = {"contagens": contagens, "resposta": resposta, "resposta_pos": resposta_pos,
                     "resposta_pos_tam": resposta_pos_tam, "resposta_raise": resposta_raise, "resposta_reraise": resposta_reraise}
    return {"total": total, "inicio": inicio, "ruas": ruas,
            "faixas_x": [n for _, n in FAIXAS_X], "faixas_x2": [n for _, n in FAIXAS_X2]}


# O que a mesa fez depois da agressao: todos foldaram, 1 call, 2+ calls, mais uma agressao, o EV do blefe (+1 pote se todos
# foldam, -o risco se nao) e a soma do risco (o "precisa foldar" sai da media). RESP_BET = a 1a bet; RESP_RAISE = o 1o raise.
RESP_BET = ("r.acao = 1", "r.aumento = 0 AND r.fim = 'levou'", "r.aumento = 0 AND r.fim = 'pago'", "r.aumento = 1", "r.tam1")
RESP_RAISE = ("r.aumento = 1", "r.n_raises = 1 AND r.fim = 'levou'", "r.n_raises = 1 AND r.fim = 'pago'", "r.n_raises >= 2",
              "coalesce(r.raise_risco, 0)")
RESP_RERAISE = ("r.n_raises >= 2", "r.n_raises = 2 AND r.fim = 'levou'", "r.n_raises = 2 AND r.fim = 'pago'", "r.n_raises >= 3",
                "coalesce(r.reraise_risco, 0)")


def _resposta(con: sqlite3.Connection, rua: str, grupos: list[str], maos: tuple[str, list], tipo: tuple) -> dict:
    """{chave: contagens} agrupando por `grupos` (a chave junta os valores com "|": "BTN|0,46–0,66")."""
    onde, levou, pago, mais, risco = tipo
    s, ps = maos
    out = {}
    for *chave, n, tf, c1, c2, au, ev, tm in con.execute(
            f"SELECT {', '.join(grupos)}, count(*), sum({levou}), sum({pago} AND r.n_calls < 2), sum({pago} AND r.n_calls >= 2), "
            f"sum({mais}), sum(CASE WHEN {levou} THEN 1.0 ELSE -{risco} END), sum({risco}) "
            f"FROM ruas r WHERE r.rua = ? AND {onde} AND r.hand_id IN ({s}) "
            f"GROUP BY {', '.join(str(i + 1) for i in range(len(grupos)))}", [rua] + ps):
        if None not in chave:
            out["|".join(map(str, chave))] = {"n": n, "todos foldam": tf, "1 call": c1, "2+ calls": c2, "aumentado": au,
                                              "ev": ev, "tam": tm}
    return out


def foco_da_linha(lin: dict) -> str | None:
    """A street em estudo: a ultima com action escolhida (ou o inicio). As maos mostram a 1a bet dela."""
    foco = lin.get("inicio") if lin.get("inicio") in ORDEM_RUA else None
    for rua, passo in (lin.get("ruas") or {}).items():
        if rua in ORDEM_RUA and isinstance(passo, dict) and _cond_rua(passo)[0] and passo.get("acao") != "check":
            if foco is None or ORDEM_RUA[rua] > ORDEM_RUA[foco]:
                foco = rua
    return foco


# --- Ver mãos: a lista do filtro (uma decisão por linha, como a lista de mãos do H2N) e o replayer -------------------
MAX_TODAS = 1000  # "ver todas" para aqui: mais que isso o filtro está largo demais para ler mão a mão


def where_mda(corpo: dict) -> tuple[str, list]:
    """O WHERE de um nó da árvore da MDA (a linha clicada), com os filtros de fora e o caminho afunilado; faixa
    (opcional) = a linha de tamanho da tabela embaixo dos boxes ('B50', 'B50|AI' com o all-in separado)."""
    rua = str(corpo.get("rua")) if corpo.get("rua") in ("flop", "turn", "river") else "flop"
    externos = {k: v for k, v in (corpo.get("filtros") or {}).items() if k not in DA_ARVORE}
    prefixo = [str(x) for x in corpo.get("prefixo") or []]
    f = {**externos, **_caminho(corpo.get("caminho") or {}, rua), "rua": [rua], "acao": [str(corpo.get("acao", ""))]}
    for i, r in enumerate(("flop", "turn")[:len(prefixo)]):
        f[f"linha_{r}"] = [prefixo[i]]
    w, p = _bet_antes(corpo, rua, *where(f))
    extra = [f"linha_atual = ?", f"{SITU} = ?"]
    p += [str(corpo.get("atual", "")), "livre" if corpo.get("situ") == "livre" else "enfrenta"]
    faixa = str(corpo.get("faixa") or "")
    if faixa:
        nome, _, ai = faixa.partition("|")
        col, col_enf, case = MEDIDAS_MDA["_x" if corpo.get("medida") == "x" else ""]
        col = col if corpo.get("acao") in ("Bet", "Raise") else col_enf
        extra.append(f"{case.format(col=col)} = ?")
        p.append(nome)
        if col in ("tamanho", "raise_x") and corpo.get("separar_ai"):
            extra.append("allin = ?")
            p.append(1 if ai else 0)
    # a combinacao das Tendencias (garimpo); o raise de uma rua anterior vem como "%|faixa" ou "x|faixa"
    pedidos = [(corpo.get("g_bet"), G_BET), (corpo.get("g_raise"), G_RAISE)]
    for r in ("flop", "turn"):
        bet_r, pct_r, x_r = G_ANTES[r]
        medida, _, faixa_r = str(corpo.get(f"g_{r}_r") or "").partition("|")
        pedidos += [(corpo.get(f"g_{r}"), bet_r), (faixa_r, {"%": pct_r, "x": x_r}.get(medida))]
    for valor, expr in pedidos:
        if valor and expr:
            extra.append(f"{expr} = ?")
            p.append(str(valor))
    return w + _e(w) + " AND ".join(extra), p


def maos(con: sqlite3.Connection, corpo: dict) -> dict:
    """As mãos do filtro do Estudo (corpo.filtros) ou de um nó da MDA (corpo.mda), da mais nova para a mais velha:
    uma linha por decisão, com a linha da mão por rua (linhas_de_mao) e quem decidiu. offset/limite paginam;
    limite 0 = todas (até MAX_TODAS)."""
    if isinstance(corpo.get("linha"), dict):  # Estudo: uma linha por mao, na 1a bet da street em estudo
        sql, p = maos_da_linha(corpo["linha"])
        foco = foco_da_linha(corpo["linha"])
        w = f" WHERE hand_id IN ({sql}) AND " + ("rua = ? AND acao = 'Bet'" if foco else "rua = ? AND decisao_n = 1 AND ordem_rua = 1")
        p = p + [foco or "flop"]
    else:
        w, p = where_mda({**corpo["mda"], "filtros": corpo.get("filtros")}) if isinstance(corpo.get("mda"), dict) \
            else where(corpo.get("filtros") or {})
    total = con.execute(f"SELECT count(*) FROM decisoes{w}", p).fetchone()[0]
    limite = int(corpo.get("limite") or 0) or MAX_TODAS
    offset = max(int(corpo.get("offset") or 0), 0)
    cols = ("hand_id", "ordem", "png", "data", "rua", "pos", "nome", "hero", "acao", "tamanho", "allin", "cartas", "lucro",
            "n_jogadores")
    linhas: list[dict] = [dict(zip(cols, r)) for r in con.execute(
        "SELECT d.hand_id, d.ordem, h.png, d.data, d.rua, d.pos, j.nome, d.hero, d.acao, d.tamanho, d.allin, j.cartas, "
        f"d.lucro, d.n_jogadores FROM (SELECT * FROM decisoes{w}) d JOIN hands h ON h.id = d.hand_id "
        "JOIN jogadores j ON j.hand_id = d.hand_id AND j.pos = d.pos "
        "ORDER BY CAST(d.hand_id AS INTEGER) DESC, d.ordem LIMIT ? OFFSET ?", p + [min(limite, MAX_TODAS), offset])]
    por_mao = linhas_de_mao(con, {m["hand_id"] for m in linhas})
    for m in linhas:
        m["linha"] = por_mao.get(m["hand_id"], [])
    return {"total": total, "offset": offset, "maos": linhas, "max_todas": MAX_TODAS}


NOME_RUA_REPLAY = {"flop": "FLOP", "turn": "TURN", "river": "RIVER"}


def quadros(n: int, ante: float, board: str, acoes: list, jog: dict) -> list[dict]:
    """Cada estado da mesa, do flop ao showdown (o replayer). Valores em BB. acoes: (rua, pos, verbo, valor, allin) na
    ordem; jog: pos -> {stack (inicial), cartas, nome, seat, hero, net}. Normaliza os quirks do WPT como `decisoes`:
    "Raise" sem aposta = Bet; "Raise" all-in por menos e call all-in vêm com o total na rua; "Call 0" sem aposta = check.
    ponytail: a bet que ninguém paga continua no pote até o showdown; o resultado de cada um sai do saldo da mão."""
    cartas = board.split()
    entrada = ante / n if n else 0.0
    assentos = {p: {"pos": p, "nome": j.get("nome") or p, "seat": j.get("seat"), "hero": j.get("hero"),
                    "stack": round((j.get("stack") or 0) - entrada, 2), "aposta": 0.0, "foldou": False,
                    "cartas": j.get("cartas")} for p, j in jog.items()}
    pote, rua, saida = round(ante, 2), None, []

    def foto(texto, ator=None, odds=None, mostra=False, mostrar_board=None):
        vis = cartas[:{"flop": 3, "turn": 4, "river": 5}.get(mostrar_board or rua or "", 0)]
        saida.append({"rua": rua, "board": vis, "pote": round(pote, 2), "ator": ator, "texto": texto, "odds": odds,
                      "assentos": [{**s, "cartas": s["cartas"] if (s["hero"] or mostra) else None,
                                    "aposta": round(s["aposta"], 2), "stack": round(s["stack"], 2)}
                                   for s in assentos.values()]})

    maior = 0.0
    for r, p, verbo, valor, allin in acoes:
        if r != rua:
            rua, maior = r, 0.0
            for s in assentos.values():
                s["aposta"] = 0.0
            foto(NOME_RUA_REPLAY.get(r, r.upper()))
        s = assentos.get(p)
        if s is None:
            continue
        if verbo not in ("Check", "Bet", "Call", "Raise", "Fold"):  # Insurance, Show Card: aparece, não mexe em ficha
            foto(verbo, ator=p)
            continue
        valor = valor or 0.0
        if verbo == "Raise" and maior == 0:
            verbo = "Bet"
        por_menos = verbo == "Raise" and valor <= maior
        if por_menos:
            verbo = "Call"
        if verbo == "Call" and maior == 0 and not valor:
            verbo = "Check"
        devendo = maior - s["aposta"]
        odds = round(100 * devendo / (pote + devendo), 1) if devendo > 0 and verbo in ("Call", "Fold", "Raise") else None
        if verbo in ("Bet", "Raise"):
            poe, s["aposta"], maior = valor - s["aposta"], valor, valor
        elif verbo == "Call":
            novo = max(s["aposta"], valor) if (por_menos or allin) else s["aposta"] + valor
            poe, s["aposta"] = novo - s["aposta"], novo
        else:
            poe = 0.0
        s["stack"] -= poe
        pote += poe
        if verbo == "Fold":
            s["foldou"] = True
        quanto = "" if verbo in ("Check", "Fold") else f" {s['aposta']:g}"
        foto(f"{verbo.upper()}{quanto}{' (all-in)' if allin else ''}", ator=p, odds=odds)
    ordem = ["flop", "turn", "river"]
    if rua in ordem:  # all-in antes do river: o board corre sem ação
        for r in ordem[ordem.index(rua) + 1:len(cartas) - 2]:
            rua = r
            for s in assentos.values():
                s["aposta"] = 0.0
            foto(NOME_RUA_REPLAY[r])
    vivos = [s for s in assentos.values() if not s["foldou"]]
    for s in assentos.values():
        s["aposta"] = 0.0
    foto("SHOWDOWN" if len(vivos) > 1 else "FIM", mostra=len(vivos) > 1)
    saida[-1]["resultado"] = {p: j.get("net") for p, j in jog.items()}
    return saida


def mao(con: sqlite3.Connection, corpo: dict) -> dict:
    """Uma mão para o replayer: cabeçalho, os quadros e o print."""
    hid = str(corpo.get("hand_id", ""))
    linha = con.execute("SELECT id, png, n_jogadores, ante_bb, board, unidade, obs FROM hands WHERE id = ?", (hid,)).fetchone()
    if not linha:
        raise ValueError("mão desconhecida")
    _, png, n, ante, board, unidade, obs = linha
    acoes = con.execute("SELECT rua, pos, verbo, valor, allin FROM acoes WHERE hand_id = ? ORDER BY ordem", (hid,)).fetchall()
    jog = {pos: {"seat": seat, "stack": stack, "net": net, "cartas": cs, "hero": hero, "nome": nome}
           for pos, seat, stack, net, cs, hero, nome in con.execute(
               "SELECT pos, seat, stack, net, cartas, hero, nome FROM jogadores WHERE hand_id = ?", (hid,))}
    return {"hand_id": hid, "png": png, "data": decisoes.data_do_id(hid), "unidade": unidade, "obs": obs,
            "quadros": quadros(n, ante or 0.0, board or "", acoes, jog)}


LETRA = {"Check": "X", "Bet": "B", "Call": "C", "Raise": "R", "Fold": "F"}


def linhas_de_mao(con, ids: set[str]) -> dict[str, list]:
    """A mao em uma linha por rua, como a lista de maos do H2N: [(rua, board, pote, [(pos, 'B21.5'), ...])].

    Valores em BB; o apostrofo marca all-in (B92'), como no H2N."""
    if not ids:
        return {}
    marcas = ",".join("?" * len(ids))
    boards = dict(con.execute(f"SELECT id, board FROM hands WHERE id IN ({marcas})", list(ids)))
    saida: dict[str, list] = {}
    corte = {"flop": slice(0, 3), "turn": slice(3, 4), "river": slice(4, 5)}
    apostou, maior = False, 0.0
    for hid, rua, pos, verbo, valor, allin, pote in con.execute(
            f"SELECT hand_id, rua, pos, verbo, valor, allin, pote_antes FROM acoes "
            f"WHERE hand_id IN ({marcas}) ORDER BY hand_id, ordem", list(ids)):
        if verbo not in LETRA:
            continue
        ruas = saida.setdefault(hid, [])
        if not ruas or ruas[-1][0] != rua:
            ruas.append((rua, " ".join((boards.get(hid) or "").split()[corte[rua]]), pote, []))
            apostou, maior = False, 0.0
        if verbo == "Raise" and not apostou:  # o WPT escreve a aposta all-in como "Raise"
            verbo = "Bet"
        elif verbo == "Raise" and (valor or 0) <= maior:  # all-in menor que a bet: e um call
            verbo = "Call"
        elif verbo == "Call" and not apostou and not valor:  # "Call $0.00" sem aposta na mesa: check
            verbo, valor = "Check", None
        apostou = apostou or verbo in ("Bet", "Raise")
        if verbo in ("Bet", "Raise"):
            maior = valor or 0
        quanto = "" if valor is None else f"{valor:g}"
        ruas[-1][3].append((pos, f"{LETRA[verbo]}{quanto}{chr(39) if allin else ''}"))
    return saida


def mesa(con, filtros: dict) -> dict:
    """O que a mesa desenha: maos por numero de jogadores e acoes por posicao.

    Cada parte ignora o proprio filtro (a contagem por jogadores ignora n_jogadores; os assentos
    ignoram pos), senao escolher 8 jogadores apagaria os outros botoes e escolher o BTN apagaria
    os outros assentos."""
    w, p = where({k: v for k, v in filtros.items() if k != "n_jogadores"})
    por_n = {str(n): m for n, m in con.execute(
        f"SELECT n_jogadores, count(DISTINCT hand_id) FROM decisoes{w} GROUP BY 1", p)}
    w, p = where({k: v for k, v in filtros.items() if k != "pos"})
    por_pos: dict = {}
    for pos, acao, n in con.execute(f"SELECT pos, acao, count(*) FROM decisoes{w} GROUP BY 1, 2", p):
        por_pos.setdefault(pos, {})[acao] = n
    return {"por_n": por_n, "por_pos": por_pos}


GRANDE = ["0,67–0,85", "0,86–1,00", "1,01–1,20", "1,21–1,50", "1,51–2,00", "2,00+"]
# Painel de tendencias (o perfil do H2N): (secao, nome, base, numerador). base e numerador sao filtros do site.
PAINEL = [
    ("Flop", "Aposta quando ninguém apostou antes", {"rua": ["flop"], "situacao": ["livre"], "decisao_n": [1]}, {"acao": ["Bet"]}),
    ("Flop", "Aposta do 1º a agir (lead)", {"rua": ["flop"], "situacao": ["livre"], "ordem_rua": [1]}, {"acao": ["Bet"]}),
    ("Flop", "Aposta do último a agir (todos checaram)", {"rua": ["flop"], "situacao": ["livre"], "ip": [1]}, {"acao": ["Bet"]}),
    ("Flop", "Fold contra aposta", {"rua": ["flop"], "situacao": ["enfrenta aposta"]}, {"acao": ["Fold"]}),
    ("Flop", "Call contra aposta", {"rua": ["flop"], "situacao": ["enfrenta aposta"]}, {"acao": ["Call"]}),
    ("Flop", "Raise contra aposta", {"rua": ["flop"], "situacao": ["enfrenta aposta"]}, {"acao": ["Raise"]}),
    ("Flop", "Check-raise", {"rua": ["flop"], "situacao": ["enfrenta aposta"], "checou_antes": [1]}, {"acao": ["Raise"]}),
    ("Flop", "Fold contra raise", {"rua": ["flop"], "situacao": ["enfrenta raise"]}, {"acao": ["Fold"]}),
    ("Flop", "Bet é all-in", {"rua": ["flop"], "acao": ["Bet"]}, {"allin": [1]}),
    ("Turn", "C-bet do agressor do flop", {"rua": ["turn"], "situacao": ["livre"], "agressor_anterior": [1]}, {"acao": ["Bet"]}),
    ("Turn", "Probe depois do flop checado", {"rua": ["turn"], "situacao": ["livre"], "rua_anterior_checada": [1]}, {"acao": ["Bet"]}),
    ("Turn", "Fold contra aposta", {"rua": ["turn"], "situacao": ["enfrenta aposta"]}, {"acao": ["Fold"]}),
    ("Turn", "Raise contra aposta", {"rua": ["turn"], "situacao": ["enfrenta aposta"]}, {"acao": ["Raise"]}),
    ("Turn", "Check-raise", {"rua": ["turn"], "situacao": ["enfrenta aposta"], "checou_antes": [1]}, {"acao": ["Raise"]}),
    ("River", "Aposta quando ninguém apostou antes", {"rua": ["river"], "situacao": ["livre"], "decisao_n": [1]}, {"acao": ["Bet"]}),
    ("River", "Bet-bet-bet (B, B, bet)", {"rua": ["river"], "situacao": ["livre"], "linha_flop": ["B"], "linha_turn": ["B"]}, {"acao": ["Bet"]}),
    ("River", "Bet-check-bet (B, X, bet)", {"rua": ["river"], "situacao": ["livre"], "linha_flop": ["B"], "linha_turn": ["X"]}, {"acao": ["Bet"]}),
    ("River", "Fold contra aposta", {"rua": ["river"], "situacao": ["enfrenta aposta"]}, {"acao": ["Fold"]}),
    ("River", "Fold contra aposta grande (≥ B75)", {"rua": ["river"], "situacao": ["enfrenta aposta"], "tamanho_enfrentado": GRANDE}, {"acao": ["Fold"]}),
    ("River", "Raise contra aposta", {"rua": ["river"], "situacao": ["enfrenta aposta"]}, {"acao": ["Raise"]}),
    ("River", "Weak% das apostas (blefe no showdown)", {"rua": ["river"], "acao": ["Bet"], "weak": [0, 1]}, {"weak": [1]}),
    ("Showdown", "Foi ao showdown (WTSD)", {"rua": ["flop"], "decisao_n": [1]}, {"sd": [1]}),
    ("Showdown", "Ganhou no showdown (W$SD)", {"rua": ["flop"], "decisao_n": [1], "sd": [1], "marcada": [0]}, {"ganhou": [1]}),
]


def painel(con: sqlite3.Connection, filtros: dict) -> list[dict]:
    """Cada stat do PAINEL sobre os filtros do usuario; a base da stat vence o filtro da mesma coluna."""
    saida = []
    for secao, nome, base, num in PAINEL:
        w, p = where({**filtros, **base})
        cond, pc = where(num)
        feitos, n = con.execute(
            f"SELECT sum(CASE WHEN {cond[len(' WHERE '):]} THEN 1 ELSE 0 END), count(*) FROM decisoes{w}",
            pc + p).fetchone()
        saida.append({"secao": secao, "nome": nome, "base": base, "num": num, "v": [feitos or 0, n]})
    return saida


ANTE_BB = 8  # o bomb pot do WPT: cada jogador poe 8 BB; BB = o que ele pos / 8, SB = BB / 2, STR = 2 BB, ante da mesa = SB
ANTE_TXT = re.compile(r": posts the ante ([$¥])([\d.]+)$", re.M)
STACK_TXT = re.compile(r"^Seat (\d+): .+ \([$¥]([\d.]+) in chips\)", re.M)
_ANTE_DO_PRINT: dict[str, tuple | None] = {}  # hand_id -> (moeda, ante por jogador) lido do print, enquanto o servidor vive


def limites(con: sqlite3.Connection, _corpo: dict) -> dict:
    """As maos por limite (SB/BB/STR (ante)), por moeda, mao a mao. O banco guarda tudo em BB; a ante em dinheiro sai do
    .txt da mao (escrito na moeda do print, sem cambio). Cada mao so conta se: todas as antes iguais, ante_bb do banco =
    8 por jogador e o stack de cada assento no .txt / o stack em BB no banco = ante / 8 (a BB que a leitura usou).
    Mao lida em BB nao tem moeda no print: entra no limite do .txt dela ($0.10/$0.20, convencao do export, decisao do
    dono em 29/out), sem marca a parte."""
    pasta = RAIZ / "hh" / "maos"
    contagem: dict[tuple, dict] = {}
    problemas = []

    def contar(moeda, bb, hid):
        c = contagem.setdefault((moeda, bb), {"maos": 0, "de": None, "ate": None})
        c["maos"] += 1
        if d := decisoes.data_do_id(hid):
            c["de"] = min(c["de"] or d, d)
            c["ate"] = max(c["ate"] or d, d)

    for hid, unidade, ante_bb, n in con.execute("SELECT id, unidade, ante_bb, n_jogadores FROM hands"):
        arq = pasta / f"{hid}.txt"
        if not arq.is_file():  # mao marcada (seguro/jackpot) nao tem .txt: o limite sai do print, relido uma vez
            if hid not in _ANTE_DO_PRINT:
                png = RAIZ / "processadas" / con.execute("SELECT png FROM hands WHERE id = ?", (hid,)).fetchone()[0]
                h = tracker.build(png, usar_armario=False, gravar=False) if png.is_file() else None
                _ANTE_DO_PRINT[hid] = (h.unidade, h.ante / len(h.players)) if h and h.ante and h.players else None
            lido = _ANTE_DO_PRINT[hid]
            if not lido or lido[0] != unidade or abs((ante_bb or 0) / n - ANTE_BB) > 0.01:
                problemas.append({"hand_id": hid, "motivo": f"sem .txt e o print não deu o limite ({lido})"})
                continue
            contar(unidade, round(lido[1] / ANTE_BB, 4), hid)
            continue
        cab = arq.read_text(encoding="utf-8").split("*** HOLE CARDS ***")[0]
        antes = set(ANTE_TXT.findall(cab))
        if len(antes) != 1:
            problemas.append({"hand_id": hid, "motivo": f"antes diferentes no .txt: {sorted(antes)}"})
            continue
        simbolo, ante = antes.pop()
        moeda, bb = {"$": "USD", "¥": "CNY"}[simbolo], round(float(ante) / ANTE_BB, 4)
        if (moeda != unidade and unidade != "BB") or abs((ante_bb or 0) / n - ANTE_BB) > 0.01:
            problemas.append({"hand_id": hid, "motivo": f"{unidade} no banco, {simbolo}{ante} no .txt, ante {ante_bb} BB para {n}"})
            continue
        stack_bb = dict(con.execute("SELECT seat + 1, stack FROM jogadores WHERE hand_id = ?", (hid,)).fetchall())
        # stack em dinheiro / stack em BB = a BB da leitura. Mediana dos assentos: o export reescreve o stack de quem
        # ficou a centavos do all-in (exportps._stack_do_assento), e esse assento sai um pouco fora
        razoes = sorted(float(v) / stack_bb[int(s)] for s, v in STACK_TXT.findall(cab) if stack_bb.get(int(s)))
        if not razoes or abs(razoes[len(razoes) // 2] / bb - 1) > 0.01:
            problemas.append({"hand_id": hid, "motivo": f"o stack em {simbolo} / stack em BB não dá {simbolo}{ante} / 8"})
            continue
        contar(moeda, bb, hid)
    moedas: dict[str, list] = {}
    for (moeda, bb), c in sorted(contagem.items(), key=lambda x: (x[0][0], x[0][1] or 0)):
        moedas.setdefault(moeda, []).append({"bb": bb, **c})
    return {"moedas": moedas, "problemas": problemas, "ante_bb": ANTE_BB}


GARIMPO_MINIMO = 30  # decisoes com lucro: abaixo disso a media de lucro e so barulho
GARIMPO_TOPO = 20
GARIMPO_DETALHE = 3  # no detalhe de uma linha (bet x raise) aparecem as combinacoes a partir daqui, as < 30 apagadas
# As duas medidas do garimpo, por decisao. A bet: a dele que levou raise (BC/BF/BR), a dele (Bet) ou a que ele enfrenta
# (Call/Fold/Raise contra bet); quem entra frio contra um raise nao tem bet (NULL). O raise, em vezes a aposta: o dele
# (Raise) ou o que ele enfrenta.
G_BET = CASE_H2N.format(col="(CASE WHEN raise_x_enfrentado IS NOT NULL THEN tam_atual WHEN acao = 'Bet' THEN tamanho "
                            "ELSE tamanho_enfrentado END)")
G_RAISE = CASE_X.format(col="(CASE WHEN acao = 'Raise' THEN raise_x ELSE raise_x_enfrentado END)")
# e as ruas anteriores (decisoes do turn/river). A bet: a que ele aumentou, se deu raise ali; senao a dele, se
# apostou; senao a que ele pagou. O raise dele ali, nas duas medidas: % do pote (tam_*) e vezes a aposta (x_*).
G_ANTES = {rua: (CASE_H2N.format(col=f"(CASE WHEN x_{rua} IS NOT NULL THEN enf_raise_{rua} ELSE coalesce(tam_{rua}, enf_{rua}) END)"),
                 CASE_H2N.format(col=f"(CASE WHEN x_{rua} IS NOT NULL THEN tam_{rua} END)"),
                 CASE_X.format(col=f"x_{rua}"))
           for rua in ("flop", "turn")}


def garimpo(con: sqlite3.Connection, filtros: dict) -> dict:
    """Tendencias: cada linha da MDA (rua, o que ele ja fez, a acao) pelo lucro medio a partir da decisao (BB; sem as
    maos marcadas), e a mesma linha aberta pela bet e pelo raise (G_BET, G_RAISE). lucros = as que mais rendem (fold
    fica de fora: rende 0 por definicao); foldar = call/raise contra bet ou raise do que rende menos para o que rende
    mais: o fold rende 0, entao abaixo de 0 o fold teria sido melhor (em 29/out nenhuma linha com 30+ decisoes ficava
    abaixo: o ante enche o pote). As *_tam sao as mesmas listas com bet e/ou raise escolhidos; cada linha geral leva
    em `detalhe` as combinacoes dela. ep = erro padrao."""
    externos = {k: v for k, v in (filtros or {}).items() if k not in DA_ARVORE}
    w, p = where(externos)
    grupos: dict[tuple, list] = {}
    antes = ", ".join(e for rua in ("flop", "turn") for e in G_ANTES[rua])
    for rua, lf, lt, atual, situ, acao, ff, fp, fx, tf, tp, tx, bf, rf, n, nl, s, s2 in con.execute(
            f"SELECT rua, linha_flop, linha_turn, linha_atual, {SITU}, acao, {antes}, {G_BET}, {G_RAISE}, count(*), "
            f"count(lucro), coalesce(sum(lucro), 0), coalesce(sum(lucro * lucro), 0) FROM decisoes{w} "
            f"GROUP BY {', '.join(map(str, range(1, 15)))}", p):
        # "*" = todos; o raise de uma rua anterior entra numa medida ou na outra ("%|B30", "x|2–3x"), nunca cruzadas
        opcoes_ = [{ff or "*", "*"}, {"*", *(f"%|{fp}",) * bool(fp), *(f"x|{fx}",) * bool(fx)},
                   {tf or "*", "*"}, {"*", *(f"%|{tp}",) * bool(tp), *(f"x|{tx}",) * bool(tx)}, {bf or "*", "*"}, {rf or "*", "*"}]
        for tam in itertools.product(*opcoes_):
            g = grupos.setdefault((rua, lf, lt, atual, situ, acao, *tam), [0, 0, 0.0, 0.0])
            for i, v in enumerate((n, nl, s, s2)):
                g[i] += v
    no_total: dict[tuple, int] = {}  # (no, tamanhos) -> decisoes, para a frequencia da acao
    for (rua, lf, lt, atual, situ, acao, *tam), g in grupos.items():
        k = (rua, lf, lt, atual, situ, *tam)
        no_total[k] = no_total.get(k, 0) + g[0]
    linhas, detalhe = [], {}
    for (rua, lf, lt, atual, situ, acao, *tam), (n, nl, s, s2) in grupos.items():
        fl, flr, tu, tur, b, r = tam
        geral = set(tam) == {"*"}
        if nl < (GARIMPO_MINIMO if geral else GARIMPO_DETALHE):
            continue
        media = s / nl
        dp = max(s2 / nl - media * media, 0) ** 0.5 * (nl / (nl - 1)) ** 0.5
        prefixo = [x for x in ((lf,) if rua == "turn" else (lf, lt) if rua == "river" else ()) if x is not None]
        # o tamanho da propria agressao nao divide o no: a frequencia dela ali seria sempre 100%
        propria = (acao == "Bet" and b != "*") or (acao == "Raise" and r != "*")
        l = {"rua": rua, "prefixo": prefixo, "atual": atual, "situ": situ, "acao": acao,
             **{k: None if v == "*" else v for k, v in (("flop", fl), ("flop_r", flr), ("turn", tu), ("turn_r", tur),
                                                         ("bet", b), ("raise", r))}, "n": nl,
             "freq": None if propria else [n, no_total[(rua, lf, lt, atual, situ, *tam)]],
             "media": round(media, 2), "ep": round(dp / nl ** 0.5, 2)}
        if geral:
            l["detalhe"] = detalhe.setdefault((rua, lf, lt, atual, situ, acao), [])
        else:
            detalhe.setdefault((rua, lf, lt, atual, situ, acao), []).append(l)
        linhas.append(l)
    for d in detalhe.values():
        d.sort(key=lambda l: -l["media"])
    lucro = lambda l: l["acao"] != "Fold"
    continua = lambda l: l["situ"] == "enfrenta" and l["acao"] in ("Call", "Raise")
    gerais = [l for l in linhas if "detalhe" in l]
    tam = [l for l in linhas if "detalhe" not in l and l["n"] >= GARIMPO_MINIMO]
    return {"lucros": sorted(filter(lucro, gerais), key=lambda l: -l["media"])[:GARIMPO_TOPO],
            "foldar": sorted(filter(continua, gerais), key=lambda l: l["media"])[:GARIMPO_TOPO],
            "lucros_tam": sorted(filter(lucro, tam), key=lambda l: -l["media"])[:GARIMPO_TOPO],
            "foldar_tam": sorted(filter(continua, tam), key=lambda l: l["media"])[:GARIMPO_TOPO],
            "minimo": GARIMPO_MINIMO, "minimo_detalhe": GARIMPO_DETALHE}


# --- MDA: a arvore de acoes por rua (o perfil do H2N), com bet sizes em cada no --------------------------------
# Filtros que a propria arvore controla: nao valem como filtro de fora na aba MDA.
DA_ARVORE = {"rua", "situacao", "ip", "linha_flop", "linha_turn", "linha_atual", "tam_flop", "tam_turn", "enf_flop", "enf_turn",
             "acao", "tamanho", "tamanho_enfrentado", "decisao_n", "checou_antes", "resposta", "_agrupar"}
SITU = "CASE WHEN situacao = 'livre' THEN 'livre' ELSE 'enfrenta' END"
# as duas medidas do tamanho na MDA: (coluna da agressao dele, coluna da enfrentada, faixas). "" = fracao do pote
# (o raise: aumento / (pote + call)); "_x" = so raise, em vezes a aposta anterior (bet nao tem x e fica de fora)
MEDIDAS_MDA = {"": ("tamanho", "tamanho_enfrentado", CASE_H2N), "_x": ("raise_x", "raise_x_enfrentado", CASE_X)}


def _caminho(caminho: dict, ate: str) -> dict:
    """O afunilamento como filtros: na rua `ate`, so quem fez a linha escolhida nas ruas anteriores.

    caminho[rua] = {"linha": "B", "faixa": "0,46–0,66", "lado": "aposta"|"pagou"}: a linha dele naquela rua
    (as letras, ex. "B" = apostou e ninguem aumentou; "XC" = check-call) e, se veio de um tamanho, a faixa da bet
    dele (lado aposta) ou da bet que ele pagou (lado pagou)."""
    filtros: dict = {}
    for rua in {"flop": [], "turn": ["flop"], "river": ["flop", "turn"]}[ate]:  # so as ruas antes de `ate`
        passo = caminho.get(rua) if isinstance(caminho, dict) else None
        if not isinstance(passo, dict) or not passo.get("linha"):
            continue
        filtros[f"linha_{rua}"] = [str(passo["linha"])]
        faixas = passo.get("faixa")  # uma faixa ou varias (B10 + B30 = o conjunto das duas)
        faixas = [str(f) for f in faixas] if isinstance(faixas, list) else [str(faixas)] if faixas else []
        if faixas:
            filtros[("enf_" if passo.get("lado") == "pagou" else "tam_") + rua] = faixas
    return filtros


def _bet_antes(corpo: dict, rua: str, w: str, p: list) -> tuple[str, list]:
    """No BC/BF/BR (e XRC...): so as maos em que a bet/raise DELE antes, nesta rua, foi de uma destas faixas.
    bet_antes = {"rua": "flop", "atual": "B", "faixas": ["0,41–0,60"]}; os outros nos da rua nao mudam."""
    b = corpo.get("bet_antes")
    if not isinstance(b, dict) or b.get("rua") != rua or not b.get("atual") or not b.get("faixas"):
        return w, p
    faixas = [str(f) for f in b["faixas"] if str(f) in {nome for _, nome, _ in FAIXAS_H2N}]
    if not faixas:
        return w, p
    cond = f"(linha_atual != ? OR {CASE_H2N.format(col='tam_atual')} IN ({','.join('?' * len(faixas))}))"
    return w + _e(w) + cond, p + [str(b["atual"]), *faixas]


def mda(con: sqlite3.Connection, corpo: dict) -> dict:
    """Por rua, os nos da arvore e, em cada no, as acoes; Bet/Raise abertos por tamanho (com all-in a parte) e,
    para quem enfrenta, as acoes por tamanho enfrentado."""
    externos = {k: v for k, v in (corpo.get("filtros") or {}).items() if k not in DA_ARVORE}
    caminho = corpo.get("caminho") or {}
    saida: dict = {}
    for rua in ("flop", "turn", "river"):
        w, p = _bet_antes(corpo, rua, *where({**externos, **_caminho(caminho, rua), "rua": [rua]}))
        nos: dict[str, dict] = {}

        def no(lf, lt, atual, situ) -> dict:
            prefixo = [x for x in ((lf,) if rua == "turn" else (lf, lt) if rua == "river" else ()) if x is not None]
            chave = "|".join(prefixo) + "#" + atual + "#" + situ
            return nos.setdefault(chave, {"chave": chave, "prefixo": prefixo, "atual": atual, "situ": situ, "n": 0,
                                          "acoes": {}, "tamanhos": {}, "enfrentado": {}, "tamanhos_x": {}, "enfrentado_x": {}})

        for lf, lt, atual, situ, acao, n in con.execute(
                f"SELECT linha_flop, linha_turn, linha_atual, {SITU}, acao, count(*) FROM decisoes{w} GROUP BY 1, 2, 3, 4, 5", p):
            d = no(lf, lt, atual, situ)
            d["n"] += n
            d["acoes"][acao] = n
        for sufixo, (col, col_enf, case) in MEDIDAS_MDA.items():
            for lf, lt, atual, situ, acao, faixa, allin, n, folds, c1, c2, c3, aum, pf, pc, pr, resp, ev, tam in con.execute(
                    f"SELECT linha_flop, linha_turn, linha_atual, {SITU}, acao, {case.format(col=col)}, allin, "
                    # CASE e nao sum(x = y): com tudo NULL (ninguem levou raise) o sum devolve NULL em vez de 0
                    "count(*), " + ", ".join(f"sum(CASE WHEN {cond} THEN 1 ELSE 0 END)" for cond in (
                        "resposta = 'todos foldam'", "resposta = 'pago' AND n_calls = 1", "resposta = 'pago' AND n_calls = 2",
                        "resposta = 'pago' AND n_calls >= 3", "resposta = 'aumentado'",
                        "prox_acao = 'Fold'", "prox_acao = 'Call'", "prox_acao = 'Raise'", "resposta IS NOT NULL")) + ", "
                    # EV do blefe e bet media como na Resposta ao sizing do Estudo: so as bets que a mesa respondeu
                    f"sum(CASE WHEN resposta IS NOT NULL THEN {EV_BLEFE} ELSE 0 END), "
                    "sum(CASE WHEN resposta IS NOT NULL THEN risco ELSE 0 END) "
                    f"FROM decisoes{w}{_e(w)}acao IN ('Bet', 'Raise') AND {col} IS NOT NULL GROUP BY 1, 2, 3, 4, 5, 6, 7", p):
                chave = faixa + ("|AI" if allin else "")
                no(lf, lt, atual, situ)["tamanhos" + sufixo].setdefault(acao, {})[chave] = {
                    "n": n, "todos foldam": folds, "1 call": c1, "2 calls": c2, "3+ calls": c3, "aumentado": aum,
                    "depois": {"Fold": pf, "Call": pc, "Raise": pr}, "respondidas": resp, "ev": ev, "tam": tam}
            for lf, lt, atual, situ, faixa, acao, n, precisa, ev in con.execute(
                    f"SELECT linha_flop, linha_turn, linha_atual, {SITU}, {case.format(col=col_enf)}, acao, "
                    f"count(*), sum(risco_enfrentado / (1 + risco_enfrentado)), "
                    # o blefe do agressor contra ESTE jogador: +1 pote se ele folda, -o que o agressor arriscou se nao
                    "sum(CASE WHEN acao = 'Fold' THEN 1.0 ELSE -coalesce(risco_enfrentado, 0) END) "
                    f"FROM decisoes{w}{_e(w)}situacao != 'livre' AND {col_enf} IS NOT NULL GROUP BY 1, 2, 3, 4, 5, 6", p):
                d = no(lf, lt, atual, situ)["enfrentado" + sufixo].setdefault(faixa, {"precisa": 0.0, "ev": 0.0})
                d[acao] = n
                d["precisa"] += precisa  # soma de bet/(1+bet) mao a mao: dividido pelo n, o fold que empata um blefe
                d["ev"] += ev
        saida[rua] = sorted(nos.values(), key=lambda d: (-sum(x["n"] for x in nos.values() if x["prefixo"] == d["prefixo"]),
                                                          d["prefixo"], len(d["atual"]), d["situ"] != "livre", d["atual"]))
    return saida


def leaks(con: sqlite3.Connection, filtros: dict) -> list[dict]:
    """Hero x populacao (sem o Hero) em cada stat do painel: a frequencia de cada lado e o lucro medio (BB a partir da
    decisao, sem as maos marcadas). bb = (lucro do Hero - lucro da populacao) x decisoes do Hero: quanto o jeito dele
    jogar o spot rende a mais (ou a menos) que o do field no mesmo spot. Lucro mistura sorte de carta: ver o n e o z."""
    saida = []
    for secao, nome, base, num in PAINEL:
        # stat que depende das cartas (Weak%): do vilao so se sabe no showdown, do Hero sempre. Sem igualar, o Hero
        # "blefa" 39% contra 15% so porque as cartas dele aparecem tambem quando ninguem paga. Os dois lados: so showdown.
        de_cartas = "weak" in base or "weak" in num
        if de_cartas:  # e o lucro ai mede a carta (mao fraca no showdown perde), nao a decisao: fica sem BB
            base = {**base, "sd": [1]}
        lado = {}
        for hero in (1, 0):
            w, p = where({**filtros, **base, "hero": [hero]})
            cond, pc = where(num)
            feitos, n, nl, lucro = con.execute(
                f"SELECT sum(CASE WHEN {cond[len(' WHERE '):]} THEN 1 ELSE 0 END), count(*), count(lucro), sum(lucro) "
                f"FROM decisoes{w}", pc + p).fetchone()
            lado[hero] = (feitos or 0, n, nl, lucro or 0.0)
        (fh, nh, lh, sh), (fp, np_, lp, sp) = lado[1], lado[0]
        if not nh or not np_:
            continue
        ph, pp = fh / nh, fp / np_
        junto = (fh + fp) / (nh + np_)
        erro = (junto * (1 - junto) * (1 / nh + 1 / np_)) ** 0.5
        bb = round((sh / lh - sp / lp) * nh, 1) if lh and lp and not de_cartas else None
        saida.append({"secao": secao, "nome": nome, "base": base, "hero": [fh, nh], "pop": [fp, np_],
                      "z": round((ph - pp) / erro, 2) if erro else 0.0, "bb": bb,
                      "lucro_hero": round(sh / lh, 2) if lh else None, "lucro_pop": round(sp / lp, 2) if lp else None})
    return sorted(saida, key=lambda s: (s["bb"] is None, s["bb"] if s["bb"] is not None else 0))


AMOSTRA_MINIMA = 30


def spots(lista: list[dict]) -> list[dict]:
    """As stats do leaks() juntas por spot (mesma base): Fold/Call/Raise contra a mesma aposta viram uma linha, com o
    BB no total uma vez so (ele e do spot, nao da acao). Primeiro os spots com |z| >= 2 e >= 30 decisoes suas, do que
    mais custa para o que mais rende; depois o resto, na mesma ordem."""
    grupos: dict[str, dict] = {}
    for s in lista:
        g = grupos.setdefault(json.dumps([s["secao"], s["base"]], sort_keys=True), {
            "secao": s["secao"], "base": s["base"], "bb": s["bb"], "lucro_hero": s["lucro_hero"],
            "lucro_pop": s["lucro_pop"], "stats": []})
        g["stats"].append({k: s[k] for k in ("nome", "hero", "pop", "z")})
    for g in grupos.values():
        nomes = [s["nome"] for s in g["stats"]]
        resto = {n.split(" ", 1)[1] for n in nomes if " " in n}
        if len(nomes) > 1 and len(resto) == 1:  # "Fold contra aposta", "Call contra aposta" -> "Contra aposta"
            g["nome"] = resto.pop().capitalize()
            for s in g["stats"]:
                s["acao"] = s["nome"].split(" ", 1)[0]
        else:
            g["nome"] = " / ".join(nomes)
        g["z"] = max((s["z"] for s in g["stats"]), key=abs)
        g["sig"] = abs(g["z"]) >= 2 and g["stats"][0]["hero"][1] >= AMOSTRA_MINIMA
    return sorted(grupos.values(), key=lambda g: (not g["sig"], g["bb"] is None, g["bb"] or 0))


def impressao(con: sqlite3.Connection) -> str:
    """O que as tabelas derivadas leem (leitura, conferencias, aliases) e o codigo que as monta, num hash (~0,2 s)."""
    h = hashlib.sha256()
    for mod in (decisoes, resultados, forca):
        h.update(Path(str(mod.__file__)).read_bytes())
    for tab in ("hands", "acoes", "jogadores", "conferencias", "aliases"):
        for linha in con.execute(f"SELECT * FROM {tab} ORDER BY rowid"):
            h.update(repr(linha).encode())
    return h.hexdigest()


def refazer_derivadas(con: sqlite3.Connection) -> bool:
    """Refaz `decisoes` e `resultados` so se a impressao mudou desde a ultima vez (a primeira abertura do site levava
    ~8 s mesmo sem mao nova). Devolve se refez."""
    imp = impressao(con)
    con.execute("CREATE TABLE IF NOT EXISTS derivadas (impressao TEXT, fora TEXT)")
    salvo = con.execute("SELECT impressao, fora FROM derivadas").fetchone()
    if salvo and salvo[0] == imp:
        resultados.FORA.clear()
        resultados.FORA.update(json.loads(salvo[1]))
        return False
    decisoes.reconstruir(con)
    resultados.reconstruir(con)
    gravar_impressao(con, imp)
    return True


def gravar_impressao(con: sqlite3.Connection, imp: str | None = None) -> None:
    """Depois de refazer as derivadas por conta propria (marcar, juntar): a proxima abertura nao refaz de novo."""
    with con:
        con.execute("CREATE TABLE IF NOT EXISTS derivadas (impressao TEXT, fora TEXT)")
        con.execute("DELETE FROM derivadas")
        con.execute("INSERT INTO derivadas VALUES (?, ?)", (imp or impressao(con), json.dumps(resultados.FORA)))


# --- Conferir: o print ao lado da mao lida; so as maos sorteadas entram na taxa de erro ---------------------------
CAMPOS_ERRO = ("carta", "board", "posição ou nick", "ação ou ordem", "valor", "saldo", "outro")


def teto_erro(erros: int, n: int, confianca: float = 0.95) -> float | None:
    """Limite de cima do intervalo de Clopper-Pearson para a taxa de erro: k erros em n maos sorteadas.
    0 em 100 -> 2,95%; 0 em 300 -> 1,0%."""
    if not n:
        return None
    if erros >= n:
        return 1.0
    alvo = 1 - confianca
    lo, hi = erros / n, 1.0
    for _ in range(60):  # bissecao: P(X <= erros; n, p) = alvo
        p = (lo + hi) / 2
        cdf = sum(math.comb(n, k) * p ** k * (1 - p) ** (n - k) for k in range(erros + 1))
        lo, hi = (p, hi) if cdf > alvo else (lo, p)
    return round(hi, 4)


# as 6 recusadas de 24/out que entraram pela faixa preta (sem_faixa_preta não deixa marca no banco); o dono pediu para
# conferir as recuperadas na fila de suspeitas
FAIXA_PRETA = ["1319441151563350016", "1319441408836730880", "1319449990681444352",
               "1313280101588393984", "1315884957494267904", "1319452811691524096"]


def saude(con: sqlite3.Connection) -> dict:
    """O selo do topo: auditoria, leitor aceito e a taxa de erro medida na conferencia por sorteio."""
    aud = auditar.auditar(con)
    ruins = auditar.violacoes(aud)
    n, erros = con.execute("SELECT count(*), coalesce(sum(ok = 0), 0) FROM conferencias WHERE modo = 'sorteio'").fetchone()
    total = con.execute("SELECT count(*) FROM conferencias").fetchone()[0]
    feitas = {h for (h,) in con.execute("SELECT hand_id FROM conferencias")}
    # fila de suspeitas: primeiro as liberadas (leitura que o Replayer recusou e eu conferi; o dono pediu para olhar),
    # depois as cartas duvidosas
    liberadas = [h for (h,) in con.execute("SELECT h.id FROM hands h JOIN liberadas l ON l.sha256 = h.sha256 ORDER BY h.id")]
    liberadas += [h for (h,) in con.execute(f"SELECT id FROM hands WHERE id IN ({','.join('?' * len(FAIXA_PRETA))})",
                                            FAIXA_PRETA)]
    duvidosas = [s.split(":")[0] for s in aud["cartas_duvidosas"]]
    return {"problemas": {k: len(v) for k, v in ruins.items()}, "exemplos": {k: v[:3] for k, v in ruins.items()},
            "leitor": auditar.aceito(RAIZ), "conferidas": n, "erros": erros, "teto": teto_erro(erros, n),
            "conferidas_total": total, "maos": con.execute("SELECT count(*) FROM hands").fetchone()[0],
            "suspeitas": [h for h in dict.fromkeys(liberadas + duvidosas) if h not in feitas]}


def dados_da_mao(con: sqlite3.Connection, hid: str) -> dict | None:
    linha = con.execute("SELECT id, png, board, unidade, obs, n_jogadores, pior_rank FROM hands WHERE id = ?",
                        (hid,)).fetchone()
    if not linha:
        return None
    foldaram = {p for (p,) in con.execute("SELECT DISTINCT pos FROM acoes WHERE hand_id = ? AND verbo = 'Fold'", (hid,))}
    jog = [{"pos": pos, "seat": seat, "nome": nome, "cartas": cs, "stack": stack, "net": net, "hero": hero,
            "showdown": pos not in foldaram}
           for pos, seat, nome, cs, stack, net, hero in con.execute(
               "SELECT pos, seat, nome, cartas, stack, net, hero FROM jogadores WHERE hand_id = ? ORDER BY ordem_flop", (hid,))]
    if sum(j["showdown"] for j in jog) < 2:  # ninguem mostrou: cartas de ninguem decidiram nada
        for j in jog:
            j["showdown"] = False
    return {"hand_id": linha[0], "png": linha[1], "board": linha[2], "unidade": linha[3], "obs": linha[4],
            "n": linha[5], "pior_rank": linha[6], "limiar": auditar.LIMIAR_CARTA, "data": decisoes.data_do_id(hid),
            "jogadores": jog, "linhas": linhas_de_mao(con, {hid}).get(hid, [])}


def pareceres_nicks() -> dict:
    """O parecer do Claude sobre cada par de nicks sugerido ("a|b" -> {veredito, motivo}), escrito depois de olhar
    os prints; so orienta: quem junta e o dono. Fica fora do git (tem nicks de terceiros)."""
    arq = RAIZ / "pareceres_nicks.json"
    try:
        return json.loads(arq.read_text(encoding="utf-8")) if arq.is_file() else {}
    except ValueError:
        return {}


def proximo_nick(con: sqlite3.Connection) -> tuple[dict | None, int]:
    """O proximo par de nicks a decidir, com ate 2 maos de cada um (print e posicao) para olhar o nick no print."""
    sugestoes = resultados.sugestoes_alias(con, limite=1000)
    if not sugestoes:
        return None, 0
    par = dict(sugestoes[0])
    par["maos"] = {lado: [{"hand_id": h, "png": png, "pos": pos} for h, png, pos in con.execute(
        "SELECT j.hand_id, h.png, j.pos FROM jogadores j JOIN hands h ON h.id = j.hand_id WHERE j.nome = ? "
        "ORDER BY j.hand_id LIMIT 2", (par[lado],))] for lado in ("a", "b")}
    par["parecer"] = pareceres_nicks().get(f"{par['a']}|{par['b']}")
    return par, len(sugestoes)


def fila_txt() -> list[dict]:
    """As maos cuja transcricao para o .txt o Claude achou errada, com o que achou e o .txt de antes da correcao
    ([{hand_id, achados, txt_antes}]). Fica fora do git (tem nicks de terceiros)."""
    arq = RAIZ / "fila_txt.json"
    try:
        return json.loads(arq.read_text(encoding="utf-8")) if arq.is_file() else []
    except ValueError:
        return []


def conferir_txt(con: sqlite3.Connection, s: dict) -> dict:
    """A proxima mao da fila do .txt sem parecer: a leitura (dados_da_mao), o que estava errado, o .txt de antes e o
    de agora (hh/maos, o que o leitor aceito escreve) com o que a checagem independente (checa_txt) acha nele."""
    fila = fila_txt()
    feitos = {h for (h,) in con.execute("SELECT hand_id FROM pareceres_txt")}
    pendentes = [f for f in fila if f["hand_id"] not in feitos]
    base = {"modo": "txt", "saude": s, "campos": CAMPOS_ERRO, "restantes": len(pendentes), "total": len(fila)}
    if not pendentes:
        return {**base, "mao": None}
    f = pendentes[0]
    arq = RAIZ / "hh" / "maos" / f"{f['hand_id']}.txt"
    agora = arq.read_text(encoding="utf-8") if arq.is_file() else None
    return {**base, "mao": dados_da_mao(con, f["hand_id"]),
            "txt": {"achados": f.get("achados", []), "antes": f.get("txt_antes"), "agora": agora, "pergunta": f.get("pergunta"),
                    "problemas_agora": checa_txt.problemas(agora) if agora else ["a mao nao tem .txt em hh/maos"]}}


def parecer_txt(con: sqlite3.Connection, corpo: dict) -> dict:
    """Grava o parecer do dono sobre o .txt de uma mao da fila e devolve a proxima."""
    hid = str(corpo.get("hand_id", ""))
    if hid not in {f["hand_id"] for f in fila_txt()}:
        raise ValueError("mao fora da fila do .txt")
    ok = bool(corpo.get("ok"))
    obs = str(corpo.get("obs") or "")[:1000] or None
    if not ok and not obs:
        raise ValueError("diga o que está errado no .txt")
    with con:
        con.execute("INSERT OR REPLACE INTO pareceres_txt VALUES (?,?,?,?)", (hid, int(ok), obs, tracker.agora()))
    copiar_conferencias(con)
    return conferir_txt(con, Handler.saude_cache or saude(con))


def recusadas_pendentes(con: sqlite3.Connection) -> tuple[list[dict], int]:
    """Os prints em recusadas/ sem parecer do dono, com o motivo do leitor e o diagnostico do Claude
    (`fila_recusadas.json`, {png: texto}, fora do git)."""
    arq = RAIZ / "fila_recusadas.json"
    try:
        diag = json.loads(arq.read_text(encoding="utf-8")) if arq.is_file() else {}
    except ValueError:
        diag = {}
    feitos = {h for (h,) in con.execute("SELECT sha256 FROM pareceres_recusas")}
    todas = []
    for png, motivo in con.execute("SELECT png, motivo FROM recusas ORDER BY png"):
        p = RAIZ / "recusadas" / png
        if p.is_file():
            todas.append({"png": png, "motivo": motivo, "diagnostico": diag.get(png),
                          "sha256": hashlib.sha256(p.read_bytes()).hexdigest()})
    return [r for r in todas if r["sha256"] not in feitos], len(todas)


def conferir_recusada(con: sqlite3.Connection, s: dict) -> dict:
    pendentes, total = recusadas_pendentes(con)
    return {"modo": "recusadas", "saude": s, "campos": CAMPOS_ERRO, "restantes": len(pendentes), "total": total,
            "mao": None, "recusa": pendentes[0] if pendentes else None}


def parecer_recusa(con: sqlite3.Connection, corpo: dict) -> dict:
    """O dono olhou o print recusado: ok = a recusa esta certa; senao obs diz o que devia entrar."""
    png = str(corpo.get("png", ""))
    r = next((r for r in recusadas_pendentes(con)[0] if r["png"] == png), None)
    if not r:
        raise ValueError("print fora da fila de recusadas")
    ok = bool(corpo.get("ok"))
    obs = str(corpo.get("obs") or "")[:1000] or None
    if not ok and not obs:
        raise ValueError("diga o que devia entrar")
    with con:
        con.execute("INSERT OR REPLACE INTO pareceres_recusas VALUES (?,?,?,?,?)",
                    (r["sha256"], png, int(ok), obs, tracker.agora()))
    copiar_conferencias(con)
    return conferir_recusada(con, Handler.saude_cache or saude(con))


def conferir(con: sqlite3.Connection, corpo: dict) -> dict:
    """A proxima mao a conferir: sorteada entre as nao conferidas, ou a primeira da fila de suspeitas; no modo
    nicks, o proximo par de nicks que podem ser o mesmo jogador; no modo txt, a fila da transcricao; no modo
    recusadas, o proximo print recusado sem parecer."""
    s = Handler.saude_cache or saude(con)
    if corpo.get("modo") == "txt":
        return conferir_txt(con, s)
    if corpo.get("modo") == "recusadas":
        return conferir_recusada(con, s)
    if corpo.get("modo") == "nicks":
        par, restantes = proximo_nick(con)
        return {"modo": "nicks", "nick": par, "restantes": restantes, "mao": None, "saude": s, "campos": CAMPOS_ERRO}
    modo = "suspeita" if corpo.get("modo") == "suspeita" else "sorteio"
    if modo == "suspeita":
        hid = s["suspeitas"][0] if s["suspeitas"] else None
    else:
        r = con.execute("SELECT id FROM hands WHERE id NOT IN (SELECT hand_id FROM conferencias) "
                        "ORDER BY random() LIMIT 1").fetchone()
        hid = r[0] if r else None
    return {"modo": modo, "mao": dados_da_mao(con, hid) if hid else None, "saude": s, "campos": CAMPOS_ERRO}


def marcar(con: sqlite3.Connection, corpo: dict) -> dict:
    """Grava a conferencia (com o que a leitura dizia) e devolve a proxima. Erro tira a mao do estudo na hora."""
    hid = str(corpo.get("hand_id", ""))
    versao = con.execute("SELECT versao_leitor FROM hands WHERE id = ?", (hid,)).fetchone()
    if not versao:
        raise ValueError("mao desconhecida")
    ok = bool(corpo.get("ok"))
    campo = corpo.get("campo") if not ok else None
    if not ok and campo not in CAMPOS_ERRO:
        raise ValueError("diga qual campo está errado")
    modo = "suspeita" if corpo.get("modo") == "suspeita" else "sorteio"
    with con:
        con.execute("INSERT OR REPLACE INTO conferencias (hand_id, ok, campo, obs, assinatura, versao_leitor, quando, modo) "
                    "VALUES (?,?,?,?,?,?,?,?)", (hid, int(ok), campo, str(corpo.get("obs") or "")[:500] or None,
                                                 json.dumps(tracker.assinatura(con, hid)), versao[0], tracker.agora(), modo))
    if not ok:
        refazer_derivadas(con)
    copiar_conferencias(con)
    Handler.saude_cache = saude(con)
    return conferir(con, {"modo": modo})


def copiar_conferencias(con: sqlite3.Connection) -> Path:
    """As conferencias sao o unico dado que o refazer nao recria: um JSON delas (e dos aliases) a cada marcacao, na
    pasta BOMBPOT_COPIA (a do drive) ou, sem ela, ao lado do banco (fora do git)."""
    pasta = Path(os.environ.get("BOMBPOT_COPIA") or RAIZ)
    dados = {t: [dict(zip([c[0] for c in cur.description], r)) for r in cur]
             for t in ("conferencias", "aliases", "nicks_conferidos", "liberadas", "pareceres_txt", "pareceres_recusas")
             for cur in [con.execute(f"SELECT * FROM {t}")]}
    arq = pasta / "conferencias_bombpot.json"
    arq.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    return arq


def jogadores(con: sqlite3.Connection, corpo: dict) -> dict:
    """A lista da aba Jogadores e o que ficou fora do grafico (sem nick; saldo que nao confere com o poker)."""
    if not resultados.FORA:
        resultados.reconstruir(con)
    return {"jogadores": resultados.jogadores(con, corpo.get("filtros")), "fora": resultados.FORA,
            "sugestoes": resultados.sugestoes_alias(con)}


def juntar(con: sqlite3.Connection, corpo: dict) -> dict:
    """O dono decidiu se dois nicks sao o mesmo jogador; junta = 1 faz o primeiro virar o segundo no grafico."""
    a, b = str(corpo.get("a", "")), str(corpo.get("b", ""))
    if not a or not b or a == b:
        raise ValueError("dois nicks diferentes")
    with con:
        con.execute("INSERT OR REPLACE INTO aliases VALUES (?,?,?)", (a, b, int(bool(corpo.get("junta")))))
    resultados.reconstruir(con)  # aliases nao mudam `decisoes`
    gravar_impressao(con)
    copiar_conferencias(con)
    if corpo.get("modo") == "nicks":  # veio da aba Conferir: devolve o proximo par
        return conferir(con, {"modo": "nicks"})
    return jogadores(con, corpo)


def exportar(con: sqlite3.Connection, filtros: dict, raiz: Path = RAIZ) -> tuple[str, int]:
    """Os .txt (PokerStars, bomb pot no formato do GG) das maos do filtro (ou da linha do Estudo), para o H2N."""
    if isinstance(filtros.get("linha"), dict):
        sql, p = maos_da_linha(filtros["linha"])
        ids = [i for (i,) in con.execute(f"SELECT hand_id FROM ({sql}) ORDER BY hand_id", p)]
    else:
        w, p = where(filtros)
        ids = [i for (i,) in con.execute(f"SELECT DISTINCT hand_id FROM decisoes{w} ORDER BY hand_id", p)]
    textos = [(raiz / "hh" / "maos" / f"{i}.txt") for i in ids]
    partes = [arq.read_text(encoding="utf-8").strip() for arq in textos if arq.is_file()]
    return "\n\n\n".join(partes) + "\n", len(partes)


def opcoes(con: sqlite3.Connection) -> dict:
    lista = {c: [v for (v,) in con.execute(f"SELECT DISTINCT {c} FROM decisoes WHERE {c} IS NOT NULL ORDER BY 1")]
             for c, t in FILTROS.items() if t == "lista"}
    faixa = {c: con.execute(f"SELECT min({c}), max({c}) FROM decisoes").fetchone()
             for c, t in FILTROS.items() if t == "faixa"}
    n_maos = con.execute("SELECT count(*) FROM hands").fetchone()[0]
    tags = sorted({tag for (txt,) in con.execute("SELECT DISTINCT texturas FROM decisoes WHERE texturas IS NOT NULL")
                   for tag in txt.strip("|").split("|") if tag})
    datas = con.execute("SELECT min(data), max(data) FROM decisoes").fetchone()
    return {"lista": lista, "faixa": faixa, "faixas": [nome for _, nome, _ in FAIXAS],
            "codigos": {nome: cod for _, nome, cod in FAIXAS + FAIXAS_H2N}, "tags": tags, "datas": datas,
            "faixas_h2n": [nome for _, nome, _ in FAIXAS_H2N], "faixas_x": [n for _, n in FAIXAS_X],
            "forcas": decisoes.FORCAS, "draws": decisoes.DRAWS, "maos": n_maos}


# ponytail: uma requisicao por vez; o site e de um usuario so, e assim nenhuma consulta le `decisoes` no meio da
# reconstrucao (a conexao e a mesma para todas as threads)
TRAVA = threading.Lock()


class Handler(SimpleHTTPRequestHandler):
    con: sqlite3.Connection
    versao_vista = -1
    saude_cache: dict | None = None  # a auditoria leva ~2 s: refeita so quando o banco muda

    def atualizar(self) -> None:
        """Refaz `decisoes` e `resultados` se outra conexao gravou no banco (vigia, refazer/aceitar, nomes,
        conferencia pelo terminal). PRAGMA data_version muda a cada commit de outra conexao, nao a cada mao nova."""
        v = self.con.execute("PRAGMA data_version").fetchone()[0]
        if v != Handler.versao_vista:
            refazer_derivadas(self.con)
            Handler.saude_cache = saude(self.con)
            Handler.versao_vista = v

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(PUBLIC), **kw)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")  # o app.js muda sem trocar de nome
        super().end_headers()

    def _json(self, dados, status=200) -> None:
        corpo = json.dumps(dados, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def do_GET(self) -> None:
        if not self.path.startswith(("/api/", "/print/")):
            return super().do_GET()
        with TRAVA:
            return self._get()

    def do_POST(self) -> None:
        with TRAVA:
            self.atualizar()
            return self._post()

    def _get(self) -> None:
        if self.path == "/api/opcoes":
            self.atualizar()
            return self._json({**opcoes(self.con), "saude": Handler.saude_cache})
        if self.path.startswith("/print/"):
            nome = unquote(self.path[len("/print/"):])
            # so serve print de mao do banco ou recusado: nada de caminho montado pelo navegador
            if self.con.execute("SELECT 1 FROM hands WHERE png = ?", (nome,)).fetchone():
                arq = RAIZ / "processadas" / nome
            elif self.con.execute("SELECT 1 FROM recusas WHERE png = ?", (nome,)).fetchone():
                arq = RAIZ / "recusadas" / nome
            else:
                return self._json({"erro": "print desconhecido"}, 404)
            if not arq.is_file():
                return self._json({"erro": f"print nao esta em {arq.parent.name}/"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(arq.read_bytes())
            return None
        return self._json({"erro": "rota desconhecida"}, 404)

    def _post(self) -> None:
        if self.path == "/api/exportar":
            filtros = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            texto, n = exportar(self.con, filtros if isinstance(filtros, dict) else {})
            corpo = texto.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="bombpot_{n}_maos.txt"')
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)
            return None
        rotas = {"/api/consulta": consultar, "/api/linha": linha, "/api/painel": painel, "/api/garimpo": garimpo, "/api/mda": mda,
                 "/api/limites": limites,
                 "/api/leaks": lambda con, filtros: spots(leaks(con, filtros)),
                 "/api/maos": maos, "/api/mao": mao,
                 "/api/jogadores": jogadores, "/api/juntar": juntar, "/api/conferir": conferir, "/api/marcar": marcar, "/api/parecer_txt": parecer_txt,
                 "/api/parecer_recusa": parecer_recusa,
                 "/api/serie": lambda con, corpo: resultados.serie(con, str(corpo.get("nome", "")),
                                                                   filtros=corpo.get("filtros"))}
        if self.path not in rotas:
            return self._json({"erro": "rota desconhecida"}, 404)
        try:
            filtros = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            return self._json(rotas[self.path](self.con, filtros if isinstance(filtros, dict) else {}))
        except (ValueError, sqlite3.Error) as exc:
            return self._json({"erro": str(exc)}, 400)

    def log_message(self, format, *args) -> None:  # noqa: A002 - sem uma linha por requisicao no console
        pass


def main(argv: list[str]) -> int:
    porta = int(argv[0]) if argv else 8770
    tracker.abrir().close()  # garante o esquema (e a coluna obs) antes de servir
    # ponytail: uma conexao para todas as threads; ok para um usuario local, um pool se um dia for multiusuario
    Handler.con = sqlite3.connect(RAIZ / "bombpot.db", check_same_thread=False, timeout=30)
    url = f"http://127.0.0.1:{porta}/"
    # no Windows o SO_REUSEADDR deixa dois servidores na mesma porta e o pedido cai no velho, com o codigo antigo
    # (29/out: a aba Tendencias vazia). Porta ocupada = ja tem um aberto: avisa e abre o navegador nele.
    ThreadingHTTPServer.allow_reuse_address = os.name != "nt"
    try:
        servidor = ThreadingHTTPServer(("127.0.0.1", porta), Handler)
    except OSError:
        print(f"Ja tem um BombPot Tracker aberto em {url}. Para carregar codigo novo, feche a janela dele e abra de novo.")
        webbrowser.open(url)
        return 1
    print(f"BombPot Tracker em {url} (Ctrl+C para parar)")
    webbrowser.open(url)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
