"""Exporta os dados do Jardim em CSV para a retrospectiva do grupo (SO LEITURA).

Uso (a partir da pasta do projeto, com o venv ativo):

    python scripts/exportar_retro.py CAMINHO_DO_BANCO [PASTA_DE_SAIDA] [--virgula]

Exemplos:

    No PythonAnywhere (console Bash):
        python scripts/exportar_retro.py /home/malafisorr/dados/strikes.db ~/retro-export

    No Windows, com uma copia baixada em /admin/baixar-banco:
        python scripts\\exportar_retro.py C:\\Users\\voce\\Downloads\\strikes-2026-12-17.db

Seguranca: o banco informado e aberto em modo somente leitura (mode=ro) e copiado para uma
pasta temporaria; todas as contas rodam na copia, que e apagada no fim. O arquivo original
nunca e escrito, migrado nem travado por mais que o tempo da copia.

Arquivos gerados (separador ";" e UTF-8 com BOM, para abrir direto no Excel em portugues;
use --virgula para separar por virgula, como no Google Planilhas):

    presenca_por_dia.csv    uma linha por pessoa e dia letivo: daily, dev, encerramento e o dia
    planta_por_sprint.csv   estagio da planta de cada pessoa no fim de cada sprint (slide da planta)
    sementes_por_pessoa.csv ganhas, gastas e saldo de cada pessoa, no total e por sprint
    sementes_extrato.csv    cada ganho e cada compra, com data, sprint e motivo
    time_por_sprint.csv     numeros do time inteiro por sprint (presencas, dias cheios, plantas)
    destaques_por_pessoa.csv um destaque proprio para cada pessoa (sem ranking: ordem alfabetica,
                            e o texto fala so da pessoa, nunca de quem ficou atras)

Os numeros saem das mesmas funcoes do site (app.py e game.py), entao batem com o Painel.
"""
import argparse
import csv
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent

STATUS_ROTULO = {"presente": "presente", "faltou": "faltou", "justificada": "avisou"}
DIAS_SEMANA = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]


def copiar_somente_leitura(origem, destino):
    """Copia o banco aberto em modo somente leitura (a API de backup do SQLite le de forma
    consistente mesmo com o site no ar, sem escrever no original)."""
    uri = Path(origem).resolve().as_uri() + "?mode=ro"
    src = sqlite3.connect(uri, uri=True)
    dst = sqlite3.connect(str(destino))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def escrever(pasta, nome, cabecalho, linhas, sep):
    caminho = pasta / nome
    with open(caminho, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=sep)
        w.writerow(cabecalho)
        w.writerows(linhas)
    return caminho, len(linhas)


def main():
    ap = argparse.ArgumentParser(description="Exporta os dados do Jardim em CSV (somente leitura).")
    ap.add_argument("banco", help="caminho do strikes.db (ou de uma copia dele)")
    ap.add_argument("saida", nargs="?", default=None,
                    help="pasta de saida (padrao: retro-export-AAAA-MM-DD na pasta atual)")
    ap.add_argument("--virgula", action="store_true", help="separar por virgula em vez de ponto e virgula")
    ap.add_argument("--hoje", default=None, help="data de corte AAAA-MM-DD (padrao: hoje)")
    args = ap.parse_args()

    origem = Path(args.banco).expanduser()
    if not origem.is_file():
        sys.exit(f"Banco nao encontrado: {origem}")
    hoje = args.hoje or date.today().isoformat()
    sep = "," if args.virgula else ";"
    saida = Path(args.saida).expanduser() if args.saida else Path.cwd() / f"retro-export-{hoje}"
    saida.mkdir(parents=True, exist_ok=True)

    tmp = Path(tempfile.mkdtemp(prefix="jardim-retro-"))
    try:
        copia = tmp / "copia.db"
        copiar_somente_leitura(origem, copia)

        # O app le STRIKES_DB ao ser importado: aponta para a COPIA antes do import.
        os.environ["STRIKES_DB"] = str(copia)
        sys.path.insert(0, str(RAIZ))
        import app as site  # noqa: E402
        import game  # noqa: E402

        assert Path(site.DB_PATH).resolve() == copia.resolve(), "o app nao esta usando a copia"
        site.init_db()  # migra so a copia, para bancos antigos terem todas as colunas

        db = sqlite3.connect(str(copia))
        db.row_factory = sqlite3.Row
        gerar(site, game, db, saida, sep, hoje)
        db.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def gerar(site, game, db, saida, sep, hoje):
    dias = site._dias_letivos(db)
    dias_ate_hoje = [d for d in dias if d <= hoje]
    dias_set = set(dias)
    meta = game.meta_floracao(len(dias))
    semanas = site._semanas_projeto(db)
    sprints = site._cfg_sprints(db)

    def sprint_de(d):
        return game.sprint_da_data(d, sprints)

    membros = db.execute(
        "SELECT * FROM members ORDER BY CASE WHEN COALESCE(tipo, 'equipe') = 'equipe' THEN 0 ELSE 1 END, "
        "name COLLATE NOCASE"
    ).fetchall()
    tipo = {m["id"]: ("convidado" if not site._e_equipe(m) else "equipe") for m in membros}
    glob = site._registros_globais(db)
    equipe_ativa = [m["id"] for m in membros if m["active"] and tipo[m["id"]] == "equipe"]
    cheios = game.dia_cheio(equipe_ativa, {d: v for d, v in glob.items() if d in dias_set})

    # status de cada evento, cru, do jeito que o Scrum marcou
    bruto = {}
    for r in db.execute("SELECT member_id, event_date, event_type, status FROM attendance").fetchall():
        bruto.setdefault((r["member_id"], r["event_date"]), {})[r["event_type"]] = r["status"]

    gerados = []

    # 1) presenca por dia
    linhas = []
    for d in dias_ate_hoje:
        dsem = DIAS_SEMANA[date.fromisoformat(d).weekday()]
        for m in membros:
            ev = bruto.get((m["id"], d), {})
            reg = glob.get(d, {}).get(m["id"], {})
            if reg.get("presente"):
                dia = "presente"
            elif reg.get("faltou"):
                dia = "faltou"
            elif reg.get("justificada"):
                dia = "avisou"
            else:
                dia = "sem registro"
            linhas.append([
                d, dsem, sprint_de(d), m["name"], tipo[m["id"]],
                STATUS_ROTULO.get(ev.get("daily"), ""), STATUS_ROTULO.get(ev.get("dev"), ""),
                STATUS_ROTULO.get(ev.get("encerramento"), ""), dia,
                "sim" if d in cheios else "não",
            ])
    gerados.append(escrever(saida, "presenca_por_dia.csv",
                            ["data", "dia_semana", "sprint", "pessoa", "tipo", "daily", "dev",
                             "encerramento", "resultado_do_dia", "dia_cheio_do_time"], linhas, sep))

    # 2) planta por sprint (estado no fim de cada sprint, ou hoje se a sprint ainda nao acabou)
    linhas = []
    for sp in sprints:
        corte = min(sp["fim"], hoje)
        if sp["inicio"] > hoje:
            continue
        parcial = "sim" if sp["fim"] > hoje else "não"
        for m in membros:
            reg = site._reg_membro(glob, m["id"])
            e = game.estado_ate(dias, reg, meta, corte)
            linhas.append([
                sp["n"], sp["inicio"], corte, parcial, m["name"], tipo[m["id"]],
                e["estagio"], game.STAGE_NAMES[e["estagio"]], e["dias_presentes"], meta,
                "sim" if e["floresceu"] else "não", e["floresceu_em"] or "",
            ])
    gerados.append(escrever(saida, "planta_por_sprint.csv",
                            ["sprint", "inicio", "ate", "sprint_em_andamento", "pessoa", "tipo",
                             "estagio", "estagio_nome", "presencas_acumuladas", "meta_floracao",
                             "floresceu", "floresceu_em"], linhas, sep))

    # 3) e 4) sementes: total e por sprint, mais o extrato linha a linha
    stats = {s["id"]: s for s in site.get_member_stats(db, dias)}
    n_sprints = [sp["n"] for sp in sprints]
    resumo, extrato = [], []
    for m in membros:
        ex = site._extrato_do_membro(db, m["id"], dias, semanas, glob, cheios, meta)
        por_sp = {n: [0, 0] for n in n_sprints}
        for l in reversed(ex["linhas"]):
            sp = sprint_de(l["data"]) if l["data"] else n_sprints[-1]
            if l["valor"] > 0:
                por_sp[sp][0] += l["valor"]
            else:
                por_sp[sp][1] += -l["valor"]
            extrato.append([m["name"], tipo[m["id"]], l["data"], sp,
                            "ganho" if l["valor"] > 0 else "gasto", l["rotulo"], l["detalhe"],
                            l["valor"], l["acumulado"]])
        s = stats[m["id"]]
        # o extrato e a soma do Painel tem de bater (mesma regra do site)
        assert ex["ganho"] == s["sementes_ganhas"] and ex["gasto"] == s["sementes_gastas"], m["name"]
        linha = [m["name"], tipo[m["id"]], s["sementes_ganhas"], s["sementes_gastas"], s["sementes"]]
        for n in n_sprints:
            linha += por_sp[n]
        resumo.append(linha)
    cab = ["pessoa", "tipo", "ganhas_total", "gastas_total", "saldo"]
    for n in n_sprints:
        cab += [f"ganhas_sprint_{n}", f"gastas_sprint_{n}"]
    gerados.append(escrever(saida, "sementes_por_pessoa.csv", cab, resumo, sep))
    gerados.append(escrever(saida, "sementes_extrato.csv",
                            ["pessoa", "tipo", "data", "sprint", "movimento", "motivo", "detalhe",
                             "valor", "saldo_acumulado"], extrato, sep))

    # 5) o time inteiro por sprint (so a equipe, como os numeros coletivos do site)
    linhas = []
    eq = [m for m in membros if tipo[m["id"]] == "equipe"]
    for sp in sprints:
        if sp["inicio"] > hoje:
            continue
        corte = min(sp["fim"], hoje)
        dsp = [d for d in dias if sp["inicio"] <= d <= corte]
        pres = falt = avis = 0
        for d in dsp:
            for m in eq:
                reg = glob.get(d, {}).get(m["id"], {})
                if reg.get("presente"):
                    pres += 1
                elif reg.get("faltou"):
                    falt += 1
                elif reg.get("justificada"):
                    avis += 1
        possiveis = len(dsp) * len(eq)
        floridas = sum(
            1 for m in eq if game.estado_ate(dias, site._reg_membro(glob, m["id"]), meta, corte)["floresceu"]
        )
        ganhas = sum(r[5 + 2 * (sp["n"] - 1)] for r in resumo if r[1] == "equipe")
        linhas.append([
            sp["n"], sp["inicio"], corte, "sim" if sp["fim"] > hoje else "não", len(dsp), len(eq),
            pres, avis, falt, f"{(100 * pres / possiveis) if possiveis else 0:.1f}".replace(".", ","),
            sum(1 for d in dsp if d in cheios), floridas, ganhas,
        ])
    gerados.append(escrever(saida, "time_por_sprint.csv",
                            ["sprint", "inicio", "ate", "sprint_em_andamento", "dias_letivos",
                             "pessoas_da_equipe", "presencas", "avisos", "faltas", "presenca_pct",
                             "dias_cheios", "plantas_floridas", "sementes_ganhas_pelo_time"], linhas, sep))

    gerados.append(escrever(saida, "destaques_por_pessoa.csv",
                            ["pessoa", "tipo", "destaque", "outros_destaques"],
                            destaques(site, game, db, membros, tipo, stats, glob, dias_ate_hoje, dias), sep))

    print(f"Pronto. Dados ate {hoje}, {len(dias_ate_hoje)} dias letivos, {len(membros)} pessoas.")
    for caminho, n in gerados:
        print(f"  {caminho}  ({n} linhas)")


# (chave, frase com {n}). A frase fala so da pessoa: nada de "mais que", "primeiro lugar" ou posicao.
FRASES = {
    "sequencia": "{n} dias seguidos de presença",
    "flor": "a planta floresceu em {n}",
    "dia_completo": "{n} dias com daily, dev e Day Closing",
    "falas": "{n} falas registradas nas atas",
    "relator": "escreveu {n} falas de colegas como Scrum",
    "fala_pronta": "{n} vezes com a fala pronta antes da vez",
    "fechamento_pronto": "{n} Day Closings prontos",
    "cuidar": "cuidou da planta {n} vezes",
    "colecao": "{n} itens na coleção da loja",
}


def destaques(site, game, db, membros, tipo, stats, glob, dias_ate_hoje, dias):
    """Um destaque para cada pessoa. Para cada numero, o valor da pessoa e comparado com o maior
    valor do grupo so para escolher em que ela mais se destaca; essa comparacao nunca sai no
    arquivo. Quando da, cada pessoa recebe um destaque de um tipo diferente dos colegas."""
    com_fala, relatadas = site._contagem_atas(db, dias)
    jogos = {}
    for r in db.execute("SELECT member_id, jogo, COUNT(*) AS n FROM minijogos GROUP BY member_id, jogo"):
        jogos[(r["member_id"], r["jogo"])] = r["n"]
    colecao = {r["member_id"]: r["n"] for r in db.execute(
        "SELECT member_id, COUNT(*) AS n FROM compras WHERE desfeita_em IS NULL GROUP BY member_id")}

    valores = {}   # {pessoa: {chave: (pontuacao_bruta, texto_do_numero)}}
    ultimo = len(dias)
    for m in membros:
        mid, s, v = m["id"], stats[m["id"]], {}
        if s["melhor_streak"] >= 2:
            v["sequencia"] = (s["melhor_streak"], s["melhor_streak"])
        if s["floresceu_em"]:
            # quanto antes floresceu, maior a pontuacao (dias letivos que sobravam)
            v["flor"] = (ultimo - dias.index(s["floresceu_em"]), f"{s['floresceu_em'][8:10]}/{s['floresceu_em'][5:7]}")
        completos = sum(
            1 for d in dias_ate_hoje
            if set(game.eventos_do_dia(d)) <= glob.get(d, {}).get(mid, {}).get("eventos", set())
        )
        for chave, n in (("dia_completo", completos), ("falas", com_fala.get(mid, 0)),
                         ("relator", relatadas.get(mid, 0)), ("fala_pronta", jogos.get((mid, "fala_pronta"), 0)),
                         ("fechamento_pronto", jogos.get((mid, "fechamento_pronto"), 0)),
                         ("cuidar", jogos.get((mid, "cuidar"), 0)), ("colecao", colecao.get(mid, 0))):
            if n > 0:
                v[chave] = (n, n)
        valores[mid] = v

    maior = {}
    for v in valores.values():
        for chave, (p, _) in v.items():
            maior[chave] = max(maior.get(chave, 0), p)

    def opcoes(mid):
        v = valores[mid]
        return sorted(v, key=lambda c: (-v[c][0] / maior[c], list(FRASES).index(c)))

    usados, escolha = set(), {}
    # quem tem menos opcoes escolhe antes, para todo mundo ter um destaque proprio quando possivel
    for m in sorted(membros, key=lambda m: (len(valores[m["id"]]), m["name"].lower())):
        ops = opcoes(m["id"])
        if not ops:
            continue
        top = valores[m["id"]][ops[0]][0] / maior[ops[0]]
        livre = next((c for c in ops if c not in usados and valores[m["id"]][c][0] / maior[c] >= 0.8 * top), ops[0])
        escolha[m["id"]] = livre
        usados.add(livre)

    linhas = []
    for m in sorted(membros, key=lambda m: m["name"].lower()):
        mid = m["id"]
        if mid not in escolha:
            linhas.append([m["name"], tipo[mid], "chegou ao jardim", ""])
            continue
        frase = lambda c: FRASES[c].format(n=valores[mid][c][1])
        outros = [frase(c) for c in opcoes(mid) if c != escolha[mid]][:2]
        linhas.append([m["name"], tipo[mid], frase(escolha[mid]), "; ".join(outros)])
    return linhas


if __name__ == "__main__":
    main()
