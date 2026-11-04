"""Rotas novas do site: conferir/marcar (taxa de erro), selo, Hero x populacao, filtros e aliases da aba Jogadores."""
import json
import shutil
from pathlib import Path

import pytest

import decisoes
import resultados
import servidor
import tracker

TESTS = Path(__file__).parent / "tests"


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    raiz = tmp_path_factory.mktemp("srv")
    (raiz / "entrada").mkdir()
    shutil.copy(TESTS / "ID_1311804268404871168.png", raiz / "entrada" / "a.png")
    shutil.copy(TESTS / "31-19 55-9 bomb.png", raiz / "entrada" / "b.png")
    c = tracker.abrir(raiz / "t.db")
    assert tracker.processar_pasta(raiz / "entrada", c, raiz, processos=1) == {"ok": 2}
    decisoes.reconstruir(c)
    resultados.reconstruir(c)
    c.close()
    return raiz


@pytest.fixture
def con(base, tmp_path, monkeypatch):
    raiz = tmp_path / "r"
    shutil.copytree(base, raiz)
    c = tracker.abrir(raiz / "t.db")
    monkeypatch.setattr(servidor, "RAIZ", raiz)
    monkeypatch.setenv("BOMBPOT_COPIA", str(raiz))
    servidor.Handler.saude_cache = None
    yield c
    c.close()


def test_teto_de_erro_clopper_pearson():
    assert servidor.teto_erro(0, 0) is None
    assert servidor.teto_erro(0, 100) == pytest.approx(0.0295, abs=1e-4)  # "regra de tres": 3/n
    assert servidor.teto_erro(0, 300) == pytest.approx(0.0099, abs=1e-4)
    assert servidor.teto_erro(1, 300) == pytest.approx(0.0157, abs=1e-4)
    assert servidor.teto_erro(0, 9) == pytest.approx(0.2831, abs=1e-4)   # as 9 maos do QA


def test_conferir_sorteia_marca_e_mede(con, tmp_path):
    tmp_path = tmp_path / "r"
    r = servidor.conferir(con, {})
    assert r["modo"] == "sorteio" and r["saude"]["conferidas"] == 0
    primeira = r["mao"]["hand_id"]
    assert r["mao"]["png"].startswith("ID_") and r["mao"]["linhas"]
    r = servidor.marcar(con, {"hand_id": primeira, "ok": True})
    assert r["saude"]["conferidas"] == 1 and r["saude"]["erros"] == 0 and r["saude"]["teto"] == 0.95
    segunda = r["mao"]["hand_id"]
    assert segunda != primeira  # so sorteia mao nao conferida
    with pytest.raises(ValueError):
        servidor.marcar(con, {"hand_id": segunda, "ok": False})  # erro sem dizer o campo
    antes = con.execute("SELECT count(DISTINCT hand_id) FROM decisoes").fetchone()[0]
    r = servidor.marcar(con, {"hand_id": segunda, "ok": False, "campo": "carta", "obs": "Kd era Kh"})
    assert r["mao"] is None and (r["saude"]["conferidas"], r["saude"]["erros"]) == (2, 1)
    assert con.execute("SELECT count(DISTINCT hand_id) FROM decisoes").fetchone()[0] == antes - 1  # saiu do estudo
    assert segunda not in {h for (h,) in con.execute("SELECT hand_id FROM resultados")}
    copia = json.loads((tmp_path / "conferencias_bombpot.json").read_text(encoding="utf-8"))
    assert {c["hand_id"] for c in copia["conferencias"]} == {primeira, segunda}
    gravada = json.loads(copia["conferencias"][0]["assinatura"])
    assert gravada == tracker.assinatura(con, copia["conferencias"][0]["hand_id"])  # o que a leitura dizia


def test_mao_da_fila_de_suspeitas_nao_entra_na_taxa(con):
    con.execute("UPDATE hands SET pior_rank = 0.13 WHERE id = '1311804268404871168'")
    con.commit()
    s = servidor.saude(con)
    assert len(s["suspeitas"]) == 1
    servidor.Handler.saude_cache = s
    r = servidor.conferir(con, {"modo": "suspeita"})
    assert r["mao"]["png"] == "ID_1311804268404871168.png"
    r = servidor.marcar(con, {"hand_id": r["mao"]["hand_id"], "ok": True, "modo": "suspeita"})
    assert r["saude"]["conferidas"] == 0 and r["saude"]["conferidas_total"] == 1 and r["saude"]["suspeitas"] == []


def test_carta_que_nao_decidiu_o_showdown_e_marcada(con):
    m = servidor.dados_da_mao(con, "1311804268404871168")
    por_pos = {j["pos"]: j for j in m["jogadores"]}
    assert por_pos["HJ"]["cartas"] and not por_pos["HJ"]["showdown"]  # Hero foldou: so o olho confere
    assert por_pos["CO"]["showdown"] and por_pos["UTG+1"]["showdown"]


def test_hero_x_populacao(con):
    leaks = servidor.leaks(con, {})
    assert leaks and all(set(l) >= {"hero", "pop", "z", "bb"} for l in leaks)
    for l in leaks:  # cada lado e a stat do painel com hero = 1 ou 0
        if "weak" in l["base"]:  # stat de cartas: os dois lados so no showdown (as do vilao so aparecem la)
            assert l["base"]["sd"] == [1] and l["bb"] is None
            continue
        stat = next(s for s in servidor.painel(con, {"hero": [0]}) if (s["secao"], s["nome"]) == (l["secao"], l["nome"]))
        assert l["pop"] == stat["v"]
        assert l["hero"] == next(s["v"] for s in servidor.painel(con, {"hero": [1]}) if s["nome"] == l["nome"] and s["secao"] == l["secao"])


def test_spots_juntam_as_acoes_do_mesmo_spot():
    def stat(nome, base, z, nh=40, bb=-5.0):
        return {"secao": "Flop", "nome": nome, "base": base, "hero": [10, nh], "pop": [5, 100], "z": z, "bb": bb,
                "lucro_hero": -1.0, "lucro_pop": 0.0}
    contra = {"rua": ["flop"], "situacao": ["enfrenta aposta"]}
    s = servidor.spots([stat("Fold contra aposta", contra, 1.0, bb=-90.0), stat("Call contra aposta", contra, -2.5, bb=-90.0),
                        stat("Lead do 1º a agir", {"rua": ["flop"]}, 3.0, nh=12, bb=-200.0),
                        stat("Check-raise", {"checou_antes": [1]}, 2.1, bb=4.0)])
    assert [g["nome"] for g in s] == ["Contra aposta", "Check-raise", "Lead do 1º a agir"]  # n < 30 nao sobe
    assert s[0]["bb"] == -90.0 and s[0]["z"] == -2.5 and [x["acao"] for x in s[0]["stats"]] == ["Fold", "Call"]
    assert [g["sig"] for g in s] == [True, True, False]


def test_derivadas_so_refazem_quando_a_impressao_muda(con, monkeypatch):
    servidor.refazer_derivadas(con)
    chamadas = []
    monkeypatch.setattr(decisoes, "reconstruir", lambda c: chamadas.append(1))
    monkeypatch.setattr(resultados, "reconstruir", lambda c: chamadas.append(2))
    resultados.FORA.clear()
    assert servidor.refazer_derivadas(con) is False and not chamadas
    assert resultados.FORA  # o rodape da aba Jogadores volta do banco
    with con:
        con.execute("INSERT INTO aliases VALUES ('x', 'y', 0)")
    assert servidor.refazer_derivadas(con) is True and chamadas == [1, 2]


def test_jogadores_filtra_por_mesa_e_data_e_mostra_o_intervalo(con):
    todos = resultados.jogadores(con)
    assert sum(j["maos"] for j in todos) == con.execute("SELECT count(*) FROM resultados").fetchone()[0]
    assert all(j["ic"] is None for j in todos if j["maos"] == 1)
    oito = resultados.jogadores(con, {"n_jogadores": [8]})
    assert sum(j["maos"] for j in oito) == con.execute("SELECT count(*) FROM resultados WHERE n = 8").fetchone()[0]
    assert resultados.jogadores(con, {"data": {"min": "2099-01-01"}}) == []
    assert resultados.jogadores(con, {"data": {"min": "x; DROP TABLE hands"}}) == todos  # data invalida e ignorada


def test_ic_do_bb100():
    import sqlite3
    c = sqlite3.connect(":memory:")
    c.executescript(resultados.ESQUEMA)
    c.executemany("INSERT INTO resultados VALUES (?, 'x', ?, 0, ?, 0, NULL, 0, 8, NULL)",
                  [(str(i), str(i), v) for i, v in enumerate([10.0, -10.0, 10.0, -10.0])])
    j = resultados.jogadores(c)[0]
    # desvio por mao 11,55; 1,96 x 11,55 / raiz(4) x 100 = 1131,6
    assert j["net"] == 0 and j["ic"] == pytest.approx(1131.6, abs=0.1)


def test_aliases_juntam_so_com_confirmacao(con):
    nomes = [n for (n,) in con.execute("SELECT nome FROM jogadores WHERE nome IS NOT NULL AND length(nome) >= 3 LIMIT 2")]
    a, b = nomes
    antes = {j["nome"]: j["maos"] for j in resultados.jogadores(con)}
    r = servidor.juntar(con, {"a": a, "b": b, "junta": True})
    depois = {j["nome"]: j["maos"] for j in r["jogadores"]}
    assert a not in depois and depois[b] == antes[a] + antes[b]
    servidor.juntar(con, {"a": a, "b": b, "junta": False})  # o dono voltou atras
    assert {j["nome"]: j["maos"] for j in resultados.jogadores(con)} == antes
    with pytest.raises(ValueError):
        servidor.juntar(con, {"a": a, "b": a, "junta": True})


def test_sugestoes_de_nick_partido(con):
    con.execute("UPDATE jogadores SET nome = 'zzTesteA' WHERE hand_id = '1311804268404871168' AND pos = 'BB'")
    con.execute("UPDATE jogadores SET nome = 'zzTesteB' WHERE hand_id <> '1311804268404871168' AND pos = 'BB'")
    par = {"zzTesteA", "zzTesteB"}
    assert any({s["a"], s["b"]} == par for s in resultados.sugestoes_alias(con))
    con.execute("UPDATE jogadores SET nome = 'zzTesteB' WHERE hand_id = '1311804268404871168' AND pos = 'SB'")
    assert not any({s["a"], s["b"]} == par for s in resultados.sugestoes_alias(con))  # sentaram juntos: nao e
    con.execute("UPDATE jogadores SET nome = 'outro' WHERE hand_id = '1311804268404871168' AND pos = 'SB'")
    con.execute("INSERT INTO aliases VALUES ('zzTesteA', 'zzTesteB', 0)")
    assert not any({s["a"], s["b"]} == par for s in resultados.sugestoes_alias(con))  # o dono ja disse que nao


def test_conferir_nicks_mostra_o_par_com_parecer_e_avanca(con, tmp_path):
    con.execute("UPDATE jogadores SET nome = 'zzTesteA' WHERE hand_id = '1311804268404871168' AND pos = 'BB'")
    con.execute("UPDATE jogadores SET nome = 'zzTesteB' WHERE hand_id <> '1311804268404871168' AND pos = 'BB'")
    con.commit()
    (tmp_path / "r" / "pareceres_nicks.json").write_text(
        json.dumps({"zzTesteA|zzTesteB": {"veredito": "mesmo", "motivo": "o print diz zzTesteB nos dois"}}), encoding="utf-8")
    r = servidor.conferir(con, {"modo": "nicks"})
    par = r["nick"]
    assert {par["a"], par["b"]} == {"zzTesteA", "zzTesteB"} and r["restantes"] >= 1
    assert par["maos"]["a"][0]["png"].startswith("ID_") and par["maos"]["a"][0]["pos"] == "BB"
    if (par["a"], par["b"]) == ("zzTesteA", "zzTesteB"):
        assert par["parecer"]["veredito"] == "mesmo"
    r2 = servidor.juntar(con, {"a": par["a"], "b": par["b"], "junta": True, "modo": "nicks"})
    assert r2["modo"] == "nicks" and r2["restantes"] == r["restantes"] - 1  # devolve o proximo par
    assert con.execute("SELECT junta FROM aliases WHERE a = ? AND b = ?", (par["a"], par["b"])).fetchone() == (1,)


def test_replayer_do_gabarito(con):
    """ID_1311804268404871168 conferida no print: CO aposta 21,5, UTG+1 aumenta para 75, CO vai all-in 96,7 e o UTG+1
    paga 21,7 (o complemento). Dividem o pote com 8-6; o board corre turn e river sem ação."""
    r = servidor.mao(con, {"hand_id": "1311804268404871168"})
    q = r["quadros"]
    assert [f["texto"] for f in q if f["ator"] is None] == ["FLOP", "TURN", "RIVER", "SHOWDOWN"]
    assert q[0]["pote"] == 64 and q[0]["board"] == ["2s", "9s", "7d"] and q[-2]["board"] == ["2s", "9s", "7d", "Kd", "2c"]
    assert q[-1]["pote"] == pytest.approx(257.4)
    call = next(f for f in q if f["ator"] == "UTG+1" and f["texto"].startswith("CALL"))
    assert call["texto"] == "CALL 96.7" and call["odds"] == pytest.approx(8.4, abs=0.1)  # paga 21,7 num pote de 257,4
    co = next(s for s in q[-1]["assentos"] if s["pos"] == "CO")
    assert co["stack"] == pytest.approx(106 - 8 - 96.7) and co["cartas"] == "8h 6c"
    flop = {s["pos"]: s for s in q[0]["assentos"]}
    assert flop["HJ"]["cartas"] == "Kc 10h" and flop["CO"]["cartas"] is None  # só o Hero antes do showdown
    assert q[-1]["resultado"]["CO"] == 23.0


def test_quadros_normalizam_os_quirks_do_wpt():
    jog = {p: {"stack": 100, "cartas": None, "nome": p, "seat": i, "hero": int(i == 0), "net": 0}
           for i, p in enumerate(("SB", "BTN"))}
    q = servidor.quadros(2, 16.0, "2s 3d 4h", [("flop", "SB", "Call", 0.0, 0), ("flop", "BTN", "Raise", 92.0, 1),
                                            ("flop", "SB", "Raise", 40.0, 1)], jog)
    textos = [f["texto"] for f in q]
    assert textos[1:4] == ["CHECK", "BET 92 (all-in)", "CALL 40 (all-in)"]  # Call 0 = check; Raise sem bet = Bet;
    assert q[3]["pote"] == 16 + 92 + 40                                     # "Raise" all-in por menos = call do total


def test_ver_maos_pagina_de_10_em_10_e_todas(con):
    todas = servidor.maos(con, {"filtros": {}, "limite": 0})
    n = con.execute("SELECT count(*) FROM decisoes").fetchone()[0]
    assert todas["total"] == n == len(todas["maos"])
    p1 = servidor.maos(con, {"filtros": {}, "limite": 10})
    p2 = servidor.maos(con, {"filtros": {}, "limite": 10, "offset": 10})
    assert [m["ordem"] for m in p1["maos"] + p2["maos"]] == [m["ordem"] for m in todas["maos"][:20]]
    assert all(m["linha"] and m["png"] for m in p1["maos"])
    so_fold = servidor.maos(con, {"filtros": {"acao": ["Fold"]}, "limite": 0})
    assert {m["acao"] for m in so_fold["maos"]} == {"Fold"} and so_fold["total"] < n


def test_ver_maos_de_um_no_da_mda(con):
    arvore = servidor.mda(con, {"filtros": {}, "caminho": {}})["flop"]
    no = next(x for x in arvore if x["situ"] == "enfrenta" and x["acoes"].get("Fold"))
    r = servidor.maos(con, {"filtros": {}, "limite": 0, "mda": {"rua": "flop", "prefixo": no["prefixo"],
                                                                "atual": no["atual"], "situ": no["situ"], "acao": "Fold"}})
    assert r["total"] == no["acoes"]["Fold"] == len(r["maos"])
    assert {(m["rua"], m["acao"]) for m in r["maos"]} == {("flop", "Fold")}


def test_principais_seguem_a_cadeia(con):
    con.executemany("INSERT INTO aliases VALUES (?,?,1)", [("a", "b"), ("b", "c"), ("x", "y")])
    con.execute("INSERT INTO aliases VALUES ('y', 'x', 1)")  # ciclo nao trava
    p = resultados.principais(con)
    assert p["a"] == "c" and p["b"] == "c" and p["x"] in ("x", "y")


def test_linha_da_mao_conta_cada_resposta(con):
    r = servidor.linha(con, {"linha": {}})
    total = con.execute("SELECT count(DISTINCT hand_id) FROM ruas").fetchone()[0]
    assert r["total"] == total == sum(r["inicio"].values())
    flop = r["ruas"]["flop"]["contagens"]
    assert sum(flop["acao"].values()) == total and sum(flop["pos"].values()) == flop["acao"].get("sim", 0)
    # escolher uma resposta: o total e a contagem daquele botao; a lista de maos tem uma linha por mao
    pos, n = next(iter(flop["pos"].items()))
    lin = {"inicio": "flop", "ruas": {"flop": {"pos": [pos]}}}
    assert servidor.linha(con, {"linha": lin})["total"] == n == servidor.maos(con, {"linha": lin})["total"]
    assert servidor.linha(con, {"linha": {"inicio": "flop", "ruas": {"flop": {"acao": "check"}}}})["total"] == 0
    # a tabela "o que a mesa fez depois da 1a bet" nao e filtrada pelo proprio desfecho nem pelas streets seguintes
    sem = servidor.linha(con, {"linha": {"inicio": "flop"}})["ruas"]["flop"]["resposta"]
    com = servidor.linha(con, {"linha": {"inicio": "flop", "ruas": {"flop": {"fim": ["1", "2+"]}, "turn": {"acao": "sim"}}}})
    assert com["ruas"]["flop"]["resposta"] == sem
    # com o tamanho do raise marcado, "nao aumentaram" e "todos deram check" continuam clicaveis (contagem > 0)
    flop = servidor.linha(con, {"linha": {"ruas": {"flop": {"aumento": [1], "raise_x": ["2–3x", "3–4x", "até 2x", "4–5x", "5–7x", "7–10x", "10x+"]}}}})
    c = flop["ruas"]["flop"]["contagens"]
    assert c["aumento"] == servidor.linha(con, {"linha": {}})["ruas"]["flop"]["contagens"]["aumento"]
    assert c["acao"] == servidor.linha(con, {"linha": {}})["ruas"]["flop"]["contagens"]["acao"]
    # a tabela do raise: todos os tamanhos de raise quando nenhum foi escolhido, e o desfecho dela nao filtra ela mesma
    r = servidor.linha(con, {"linha": {"ruas": {"flop": {"aumento": [1], "fim": ["1"]}}}})["ruas"]["flop"]
    rr = r["resposta_raise"]
    sem_fim = servidor.linha(con, {"linha": {"ruas": {"flop": {"aumento": [1]}}}})["ruas"]["flop"]
    assert rr == sem_fim["resposta_raise"]
    assert sum(d["n"] for d in rr.values()) == sem_fim["contagens"]["aumento"].get("1", 0)
    assert all(d["todos foldam"] + d["1 call"] + d["2+ calls"] + d["aumentado"] == d["n"] for d in rr.values())
    assert all(d["todos foldam"] + d["1 call"] + d["2+ calls"] + d["aumentado"] == d["n"] for d in r["resposta"].values())
    # o re-raise: a tabela dele tem todas as maos com 2+ raises, e "sem re-raise" + "com re-raise" = as que levaram raise
    rr = servidor.linha(con, {"linha": {"ruas": {"flop": {"aumento": [1]}}}})["ruas"]["flop"]
    assert sum(v["n"] for v in rr["resposta_reraise"].values()) == rr["contagens"]["reraise"].get("1", 0)
    assert sum(rr["contagens"]["reraise"].values()) == rr["contagens"]["aumento"].get("1", 0)
    # o tamanho da 1a bet usa as faixas da MDA (H2N): "B50" e 0,41-0,60 nas duas abas
    tudo = servidor.linha(con, {"linha": {}})["ruas"]["flop"]
    assert set(tudo["contagens"]["tam"]) <= servidor.NOMES_H2N and set(tudo["resposta"]) <= servidor.NOMES_H2N
    # por posicao e posicao x tamanho: as mesmas maos da tabela por tamanho, so agrupadas de outro jeito
    t = servidor.linha(con, {"linha": {"inicio": "flop"}})["ruas"]["flop"]
    n = lambda d: sum(v["n"] for v in d.values())
    assert n(t["resposta"]) == n(t["resposta_pos"]) == n(t["resposta_pos_tam"])
    for pos, d in t["resposta_pos"].items():
        assert d["n"] == sum(v["n"] for k, v in t["resposta_pos_tam"].items() if k.split("|")[0] == pos)


def test_conferir_txt_mostra_a_fila_e_grava_o_parecer(con):
    import json

    hid = con.execute("SELECT id FROM hands LIMIT 1").fetchone()[0]
    (servidor.RAIZ / "fila_txt.json").write_text(json.dumps([{"hand_id": hid, "achados": ["raises $0"], "txt_antes": "x"}]),
                                                 encoding="utf-8")
    r = servidor.conferir(con, {"modo": "txt"})
    assert r["modo"] == "txt" and r["mao"]["hand_id"] == hid and r["restantes"] == 1 and r["txt"]["achados"] == ["raises $0"]
    assert r["txt"]["agora"] and r["txt"]["problemas_agora"] == []  # o .txt que o leitor de hoje escreveu fecha
    with pytest.raises(ValueError, match="diga o que"):
        servidor.parecer_txt(con, {"hand_id": hid, "ok": False})
    depois = servidor.parecer_txt(con, {"hand_id": hid, "ok": True})
    assert depois["mao"] is None and depois["restantes"] == 0
    assert con.execute("SELECT ok FROM pareceres_txt WHERE hand_id = ?", (hid,)).fetchone() == (1,)
    assert con.execute("SELECT count(*) FROM conferencias").fetchone() == (0,)  # nao entra na taxa de erro


def test_conferir_recusadas_mostra_o_print_e_grava_o_parecer(con):
    import json

    (servidor.RAIZ / "recusadas").mkdir(exist_ok=True)
    (servidor.RAIZ / "recusadas" / "x.png").write_bytes(b"png")
    with con:
        con.execute("INSERT INTO recusas VALUES ('x.png', 'nao e bomb pot', '2026-11-03T00:00:00Z')")
        con.execute("INSERT INTO recusas VALUES ('sumiu.png', 'sem HAND ID', '2026-11-03T00:00:00Z')")  # sem arquivo: fora
    (servidor.RAIZ / "fila_recusadas.json").write_text(json.dumps({"x.png": "mesa normal"}), encoding="utf-8")
    r = servidor.conferir(con, {"modo": "recusadas"})
    assert r["modo"] == "recusadas" and r["total"] == 1 and r["recusa"]["diagnostico"] == "mesa normal"
    with pytest.raises(ValueError, match="diga o que"):
        servidor.parecer_recusa(con, {"png": "x.png", "ok": False})
    depois = servidor.parecer_recusa(con, {"png": "x.png", "ok": True})
    assert depois["recusa"] is None and depois["restantes"] == 0
    assert con.execute("SELECT png, ok FROM pareceres_recusas").fetchall() == [("x.png", 1)]
