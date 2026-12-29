"""A repetição do workflow dmg quando o GitHub não tem um Mac livre, com um `gh` a fingir."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / ".github" / "scripts" / "repetir-dmg.sh"

pytestmark = pytest.mark.skipif(not (shutil.which("jq") and shutil.which("bash")), reason="sem jq ou bash")

# Cada tentativa: (conclusão da corrida, passos do job, nome do runner).
SEM_MAC = ("failure", 0, "")
FALHOU = ("failure", 3, "GitHub Actions 1")
PASSOU = ("success", 15, "GitHub Actions 1")

GH = '''#!{python}
import json, subprocess, sys
from pathlib import Path
f = Path({estado!r})
e = json.loads(f.read_text())
args = sys.argv[2:]
url = next(a for a in args if a.startswith("repos/"))
fim, passos, runner = e["tentativas"][e["n"] - 1]
if url.endswith("/rerun-failed-jobs"):
    e["n"] += 1
    e["a_correr"] = 1
    r = {{}}
elif "/workflows/" in url:
    r = {{"workflow_runs": [{{"run_number": n}} for n in e["corridas"]]}}
elif "/jobs" in url:
    r = {{"jobs": [{{"conclusion": "cancelled" if not passos else fim, "steps": [{{}}] * passos, "runner_name": runner}}]}}
else:
    correr = e["a_correr"] > 0
    e["a_correr"] -= correr
    r = {{"status": "queued" if correr else "completed", "conclusion": None if correr else fim,
         "run_attempt": e["n"], "run_number": 52, "workflow_id": 7, "head_branch": "main"}}
f.write_text(json.dumps(e))
if "--jq" in args:
    p = subprocess.run(["jq", "-r", args[args.index("--jq") + 1]], input=json.dumps(r), text=True)
    sys.exit(p.returncode)
print(json.dumps(r))
'''


def correr(tmp_path, tentativas, corridas=(52, 51), maximo=4):
    estado = tmp_path / "estado.json"
    estado.write_text(json.dumps({"n": 1, "a_correr": 0, "tentativas": tentativas, "corridas": corridas}))
    gh = tmp_path / "gh"
    gh.write_text(GH.format(python=sys.executable, estado=str(estado)))
    gh.chmod(0o755)
    amb = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "GITHUB_REPOSITORY": "a/b",
           "CORRIDA": "1", "INTERVALO_S": "0", "TENTATIVAS_MAX": str(maximo)}
    r = subprocess.run([str(SCRIPT)], env=amb, capture_output=True, text=True, timeout=60)
    return r, json.loads(estado.read_text())["n"]


def test_repete_ate_haver_um_mac(tmp_path):
    r, n = correr(tmp_path, [SEM_MAC, SEM_MAC, PASSOU])
    assert (r.returncode, n) == (0, 3), r.stderr


def test_uma_falha_a_serio_nao_se_repete(tmp_path):
    r, n = correr(tmp_path, [FALHOU])
    assert (r.returncode, n) == (1, 1)
    assert "falhou num Mac" in r.stdout


def test_falha_a_serio_depois_de_repetir(tmp_path):
    r, n = correr(tmp_path, [SEM_MAC, FALHOU])
    assert (r.returncode, n) == (1, 2)


def test_desiste_ao_fim_do_maximo(tmp_path):
    r, n = correr(tmp_path, [SEM_MAC] * 6)
    assert (r.returncode, n) == (1, 4)
    assert "Não houve um Mac livre" in r.stdout


def test_uma_corrida_mais_nova_nao_e_cancelada(tmp_path):
    r, n = correr(tmp_path, [SEM_MAC, PASSOU], corridas=(53, 52))
    assert (r.returncode, n) == (0, 1)
