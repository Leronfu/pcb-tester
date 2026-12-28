"""O Claude no painel do assistente, pelo Claude Code instalado no computador.

Arranca o `claude` tal como a Anthropic o publica (`claude -p`, saída em JSON por linhas),
com a sessão que o utilizador iniciou nele. O pcbsim nunca vê, pede nem guarda
credenciais: só pergunta ao `claude auth status` se há sessão, e o `claude auth login`
corre no Terminal.

É um motor do `assistente.py` (ver lá o que um motor tem de dar): traduz os eventos do
Claude Code para os do painel. Regras de uso em docs/assistente.md.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

from . import servidor_mcp
from .assistente import INSTRUCOES, SEM_PERGUNTAR, ErroAssistente, pasta

VERSAO_MINIMA = (2, 1, 259)  # --restricted (2.1.248) e --permission-prompts (2.1.259)
TEMPO_FERRAMENTA_MS = 600_000  # ler uma placa grande com a simulação a correr demora
PREFIXO = "mcp__pcbsim__"


def encontrar() -> str | None:
    """O programa `claude` instalado no computador (o Finder dá um PATH mínimo às apps)."""
    if indicado := os.environ.get("PCBSIM_CLAUDE"):
        return indicado if Path(indicado).is_file() else None
    casa = Path.home()
    for c in (shutil.which("claude"), casa / ".local/bin/claude", "/opt/homebrew/bin/claude", "/usr/local/bin/claude",
              casa / ".claude/local/claude"):
        if c and Path(c).is_file() and os.access(c, os.X_OK):
            return str(c)
    return None


def _versao(texto: str) -> tuple[int, ...]:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", texto)
    return tuple(int(x) for x in m.groups()) if m else ()


def _ambiente() -> dict:
    """O ambiente da janela com o `USER`: sem ele o Claude Code não encontra a sessão no Porta-chaves do Mac."""
    amb = dict(os.environ)
    if not amb.get("USER"):
        import pwd

        amb["USER"] = pwd.getpwuid(os.getuid()).pw_name
    return amb


def _exigir() -> str:
    exe = encontrar()
    if exe is None:
        raise ErroAssistente("o Claude Code não está instalado")
    return exe


class ClaudeCode:
    id = "claude"
    nome = "Claude"
    programa = "Claude Code"

    def verificar(self) -> dict:
        exe = encontrar()
        r = {"nome": self.nome, "programa": self.programa, "instalado": exe is not None, "versao": "", "antigo": False, "sessao": False, "conta": "",
             "paga_a_parte": False, "destino": "a Anthropic",
             "instalar": "curl -fsSL https://claude.ai/install.sh | bash", "atualizar": "claude update"}
        if exe is None:
            return r
        try:
            v = _versao(self._correr(exe, "--version"))
            r.update(versao=".".join(map(str, v)), antigo=v < VERSAO_MINIMA)
            s = json.loads(self._correr(exe, "auth", "status") or "{}")
            r["sessao"] = bool(s.get("loggedIn"))
            # Uma chave da API (do ambiente ou do início de sessão) é paga à parte: tem de se ver.
            r["paga_a_parte"] = str(s.get("authMethod") or "").startswith("api_key")
            plano = str(s.get("subscriptionType") or "")
            r["conta"] = "chave da API" if r["paga_a_parte"] else f"plano {plano.capitalize()}" if plano else ""
        except (OSError, subprocess.SubprocessError, ValueError, AttributeError) as e:
            r["problema"] = f"Não consegui falar com o Claude Code ({type(e).__name__})."
        return r

    @staticmethod
    def _correr(exe: str, *args: str) -> str:
        return subprocess.run([exe, *args], cwd=pasta(), env=_ambiente(), capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL).stdout

    def entrar(self) -> None:
        """Abre o Terminal com o `claude auth login`: a sessão inicia-se no Claude Code, não aqui."""
        exe = _exigir()
        if sys.platform != "darwin":
            raise ErroAssistente("corre `claude auth login` num terminal")
        f = pasta() / "entrar.command"
        f.write_text(f"#!/bin/sh\nexec {shlex.quote(exe)} auth login\n", encoding="utf-8")
        f.chmod(0o700)
        subprocess.run(["open", "-a", "Terminal", str(f)], check=False, timeout=20)

    @staticmethod
    def argumentos(exe: str, sessao: str | None, autorizadas=()) -> list[str]:
        """A linha de comandos do Claude Code (só opções documentadas)."""
        mcp = {"mcpServers": {"pcbsim": {"type": "stdio", "timeout": TEMPO_FERRAMENTA_MS, **servidor_mcp.comando()}}}
        deixar = [PREFIXO + n for n in dict.fromkeys((*SEM_PERGUNTAR, *autorizadas))]
        args = [exe, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
                "--restricted",  # sem os ganchos nem as definições do utilizador
                "--tools", "",  # nem terminal nem ficheiros
                "--strict-mcp-config", "--mcp-config", json.dumps(mcp),
                "--permission-mode", "dontAsk", "--permission-prompts", "none",
                "--allowedTools", ",".join(deixar),
                "--disable-slash-commands", "--system-prompt", INSTRUCOES]
        return args + ["--resume", sessao] if sessao else args

    def responder(self, entrada: str, sessao: str | None, autorizadas=()) -> _Resposta:
        return _Resposta(self.argumentos(_exigir(), sessao, autorizadas), entrada)


class _Resposta:
    """Um processo do Claude Code: iterá-lo dá os eventos do painel, e o último é sempre um "fim"."""

    def __init__(self, args: list[str], entrada: str):
        self._entrada = entrada
        self._erros = tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")
        try:
            self._p = subprocess.Popen(args, cwd=pasta(), env=_ambiente(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._erros,
                                       text=True, encoding="utf-8", errors="replace")
        except OSError as e:
            self._erros.close()
            raise ErroAssistente(f"não consegui arrancar o Claude Code: {e}") from None

    def parar(self) -> None:
        if self._p.poll() is None:
            self._p.send_signal(signal.SIGINT)  # acaba a resposta e guarda a conversa
            t = threading.Timer(3.0, self.matar)
            t.daemon = True
            t.start()

    def matar(self) -> None:
        if self._p.poll() is None:
            self._p.terminate()

    def __iter__(self) -> Iterator[dict]:
        p, fim, ultimo = self._p, None, ""
        try:
            try:
                p.stdin.write(self._entrada)
                p.stdin.close()
            except OSError:  # morreu antes de ler: o motivo está no stderr
                pass
            for linha in p.stdout:
                try:
                    ev = json.loads(linha)
                except json.JSONDecodeError:
                    continue
                if not isinstance(ev, dict) or ev.get("parent_tool_use_id"):
                    continue
                if ev.get("type") == "result":
                    fim = ev
                    continue
                for e in _traduzir(ev):
                    ultimo = e.get("texto", ultimo) if e["tipo"] == "texto" else ultimo
                    yield e
            p.wait()
        finally:
            p.stdout.close()
            self._erros.seek(0)
            stderr = self._erros.read()[-2000:].strip()
            self._erros.close()
        yield self._fim(fim, stderr, ultimo)

    @staticmethod
    def _fim(fim: dict | None, stderr: str, ultimo: str) -> dict:
        if fim is None:
            return {"tipo": "fim", "erro": stderr or "O Claude Code saiu sem responder.", "recusadas": []}
        erro = ""
        if fim.get("is_error"):
            erro = str(fim.get("result") or "; ".join(map(str, fim.get("errors") or [])) or stderr or "O Claude Code deu um erro.")
        return {"tipo": "fim", "erro": erro, "repetido": bool(erro) and erro == ultimo,  # o Claude Code repete o erro como resposta
                "recusadas": [{"id": d.get("tool_use_id"), "nome": str(d["tool_name"]).removeprefix(PREFIXO), "argumentos": d.get("tool_input")}
                              for d in fim.get("permission_denials") or [] if str(d.get("tool_name") or "").startswith(PREFIXO)]}


def _traduzir(ev: dict) -> Iterator[dict]:
    """Um evento do stream-json do Claude Code nos do painel."""
    tipo = ev.get("type")
    if ev.get("session_id"):
        yield {"tipo": "sessao", "id": ev["session_id"]}
    if tipo == "system" and ev.get("subtype") == "init":
        estados = {s.get("name"): s.get("status") for s in ev.get("mcp_servers") or []}
        if estados.get("pcbsim") not in ("connected", "pending"):
            yield {"tipo": "aviso", "texto": "As ferramentas da NeoSim não arrancaram: o Claude não consegue ver a placa."}
    elif tipo == "stream_event":
        e = ev.get("event") or {}
        if e.get("type") == "content_block_delta" and (e.get("delta") or {}).get("type") == "text_delta":
            yield {"tipo": "bocado", "texto": e["delta"].get("text") or ""}
    elif tipo in ("assistant", "user"):
        for b in (ev.get("message") or {}).get("content") or []:
            if not isinstance(b, dict):
                continue
            if tipo == "assistant" and b.get("type") == "text" and b.get("text"):
                yield {"tipo": "texto", "texto": b["text"]}
            elif tipo == "assistant" and b.get("type") == "tool_use":
                yield {"tipo": "ferramenta", "id": b.get("id"), "nome": str(b.get("name") or "").removeprefix(PREFIXO)}
            elif tipo == "user" and b.get("type") == "tool_result":
                yield {"tipo": "resultado", "id": b.get("tool_use_id"), "erro": bool(b.get("is_error"))}
