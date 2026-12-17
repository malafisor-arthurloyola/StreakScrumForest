"""Exportacao para a retro (scripts/exportar_retro.py): so le o banco e gera os CSVs."""
import csv
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def _sha(p):
    return hashlib.sha1(Path(p).read_bytes()).hexdigest()


def _ler(p):
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


class TestExportarRetro(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.banco = Path(cls.tmp.name) / "demo.db"
        cls.saida = Path(cls.tmp.name) / "out"
        subprocess.run([sys.executable, str(RAIZ / "scripts" / "criar_banco_demo.py"), str(cls.banco)],
                       check=True, capture_output=True)
        cls.antes = _sha(cls.banco)
        cls.res = subprocess.run(
            [sys.executable, str(RAIZ / "scripts" / "exportar_retro.py"), str(cls.banco), str(cls.saida),
             "--hoje", "2026-12-04"],
            capture_output=True, text=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_roda_sem_erro(self):
        self.assertEqual(self.res.returncode, 0, self.res.stderr)

    def test_banco_original_intacto(self):
        self.assertEqual(_sha(self.banco), self.antes)

    def test_gera_os_cinco_csvs(self):
        for nome in ("presenca_por_dia", "planta_por_sprint", "sementes_por_pessoa",
                     "sementes_extrato", "time_por_sprint", "destaques_por_pessoa"):
            self.assertTrue((self.saida / f"{nome}.csv").is_file(), nome)

    def test_planta_nunca_encolhe_entre_sprints(self):
        por_pessoa = {}
        for r in _ler(self.saida / "planta_por_sprint.csv"):
            por_pessoa.setdefault(r["pessoa"], []).append(int(r["estagio"]))
        self.assertTrue(por_pessoa)
        for nome, est in por_pessoa.items():
            self.assertEqual(est, sorted(est), nome)

    def test_sprint_depois_do_corte_fica_de_fora(self):
        sprints = {r["sprint"] for r in _ler(self.saida / "time_por_sprint.csv")}
        self.assertEqual(sprints, {"1", "2", "3", "4"})  # a sprint 5 comeca em 07/12
        datas = {r["data"] for r in _ler(self.saida / "presenca_por_dia.csv")}
        self.assertTrue(all(d <= "2026-12-04" for d in datas))

    def test_soma_por_sprint_bate_com_o_total(self):
        for r in _ler(self.saida / "sementes_por_pessoa.csv"):
            ganhas = sum(int(v) for k, v in r.items() if k.startswith("ganhas_sprint_"))
            gastas = sum(int(v) for k, v in r.items() if k.startswith("gastas_sprint_"))
            self.assertEqual(ganhas, int(r["ganhas_total"]), r["pessoa"])
            self.assertEqual(gastas, int(r["gastas_total"]), r["pessoa"])
            self.assertEqual(int(r["saldo"]), max(ganhas - gastas, 0))

    def test_extrato_soma_igual_ao_resumo(self):
        tot = {}
        for r in _ler(self.saida / "sementes_extrato.csv"):
            if r["movimento"] == "ganho":
                tot[r["pessoa"]] = tot.get(r["pessoa"], 0) + int(r["valor"])
        for r in _ler(self.saida / "sementes_por_pessoa.csv"):
            self.assertEqual(tot.get(r["pessoa"], 0), int(r["ganhas_total"]), r["pessoa"])

    def test_um_destaque_para_cada_pessoa_sem_ranking(self):
        linhas = _ler(self.saida / "destaques_por_pessoa.csv")
        pessoas = [r["pessoa"] for r in _ler(self.saida / "sementes_por_pessoa.csv")]
        self.assertEqual(sorted(r["pessoa"] for r in linhas), sorted(pessoas))
        self.assertEqual([r["pessoa"] for r in linhas], sorted((r["pessoa"] for r in linhas), key=str.lower))
        for r in linhas:
            self.assertTrue(r["destaque"].strip(), r["pessoa"])
            texto = (r["destaque"] + r["outros_destaques"]).lower()
            for proibido in ("mais que", "lugar", "ranking", "melhor que", "pior", "o maior", "a maior"):
                self.assertNotIn(proibido, texto)


if __name__ == "__main__":
    unittest.main()
