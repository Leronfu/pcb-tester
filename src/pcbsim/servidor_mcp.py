"""Servidor MCP do pcbsim: as ferramentas com que a IA prepara a simulação e a corre.

A IA (na app do Claude ou no painel Assistente da janela) usa estas ferramentas para ver a placa,
escrever o `.pcb_sim` e os cenários e corrê-los; a simulação em si nunca chama a IA. O protocolo é o MCP por
stdio (JSON-RPC 2.0, uma mensagem por linha), sem dependências externas.

    pcbsim mcp                 corre o servidor (é o programa da IA que o arranca)
    pcbsim mcp --instalar      acrescenta-o à configuração do Claude Desktop
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import struct
import sys
import tomllib
import traceback
import zlib
from pathlib import Path

from . import __version__, kicad, projeto_sim

LINHAS_REGISTO = 200  # do registo de uma simulação, o que se manda à IA
DURACAO_MAX_S = 60.0
VERSOES = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

INSTRUCOES = """\
pcbsim simula uma PCB desenhada no KiCad com o firmware real do MCU (ESP32/ESP32-S3 no
QEMU, STM32 no Renode). O teu papel é preparar o projeto de simulação (.pcb_sim), testar
a placa e explicar o que falhou e o que ficou por testar. A simulação corre sem IA; o
utilizador vê-a na janela do NeoSim.

O pcbsim tira as ligações do cobre e encontra sozinho o MCU, as peças e o que chega
aos conectores, mas NÃO sabe o que o firmware faz com cada pino nem o que vai estar
ligado do lado de fora. Esse é o teu trabalho: um bom .pcb_sim descreve a bancada de
teste (que fonte alimenta a placa, que sinais entram e saem de cada conector, que
nós CAN e sistemas externos existem).

Passos:
1. `inspecionar_placa` na pasta do projeto KiCad: MCU, GPIOs, conectores, periféricos
   encontrados, peças que a biblioteca não reconhece, o que o firmware faz com cada
   GPIO e os "pontos a rever".
2. `formato` (uma vez) para o formato do .pcb_sim e das fichas de peças.
3. `pinos_firmware`: a direção de cada GPIO no código. Um pino de conector ligado
   diretamente a um GPIO aparece como `sinal` (saída) por omissão; se o firmware o lê
   é `entrada` (ou `botao`/`interruptor`), se faz analogRead é `analogico`. Pinos do
   I2C/SPI/UART/TWAI não são sinais do painel.
4. `listar_perifericos`: catálogo de periféricos externos. Num [[externo]] com uma
   ficha do catálogo, escreve `predefinicao = "<id>"` em vez de repetir os valores.
5. Para cada peça que o pcbsim não reconhece, lê a datasheet antes de escrever a
   ficha [[peca]] (`procurar_componente` com o projeto, `ler_datasheet`). Os valores
   elétricos vêm da datasheet, não de memória: põe `datasheet = "<url>"` e, num
   comentário, a página de cada valor. Depois de a ficha dar certo no .pcb_sim, guarda-a
   com `guardar_ficha` (biblioteca do utilizador) para servir nas próximas placas, e
   tira-a do .pcb_sim. O mesmo para as fichas térmicas [[termico]] que faltarem.
6. `criar_pcb_sim` para partir do que foi encontrado (fica no espaço de trabalho,
   ~/Documents/pcbsim-placas/<id>/), depois `escrever_pcb_sim` com o ficheiro completo
   no mesmo caminho. Nunca escrevas na pasta do KiCad nem na do firmware: são do
   utilizador e só se leem.
7. Lê a validação: o `escrever_pcb_sim` não grava um ficheiro com erros; corrige todos os erros e trata cada "ponto a rever" (corrige-o ou
   diz ao utilizador porque fica assim).

Testar a placa (depois de o .pcb_sim estar certo):
1. `testar_placa`: o que passou, falhou, está por ver e não se testou, com a conta de cada
   valor. Nunca digas que a placa está boa: diz o que passou e o que ficou por testar.
2. `simular`: corre o firmware uns segundos, com entradas que mudam a meio, e devolve a
   porta série, os periféricos, o ecrã, as tensões pedidas e porque é que o MCU parou.
3. `escrever_cenarios`: põe por escrito o que a placa tem de fazer (o que o utilizador
   disse ou o que o firmware mostra; não inventes requisitos). `correr_cenarios` diz quais
   passam. Um cenário que falha pode ser a placa, o firmware ou o próprio cenário: vê o
   registo antes de o dizer, e nunca mudes a espera só para passar.

Regras:
- Uma só fonte ligada (a entrada principal); as outras com `ligado = false`.
- Cada sinal uma vez: pinos na mesma net são o mesmo sinal.
- Não inventes valores que não estão na placa, no firmware ou numa datasheet (tensão
  do acumulador, capacidade do inversor, IDs CAN...): deixa o valor por omissão e
  pergunta ao utilizador. Diz-lhe o que confirmaste e o que supuseste.
- Em `notas`, resume a bancada que o ficheiro descreve (em português de Portugal).
- As ligações vêm sempre do cobre da PCB: o .pcb_sim nunca muda as pistas.

Modelos SPICE (osciloscópio analógico): `modelos_spice_em_falta` diz que peças ficam
fora do ngspice e como lhes dar um modelo a partir da datasheet (`guardar_ficha` com
`modelo_spice`). Um modelo do fabricante ganha a um feito por ti; um feito por ti usa
só valores da datasheet, com a página.

Modelos 3D (só para a vista e para medir folgas, não mudam a simulação): o `criar_pcb_sim`
já cria uma caixa ou um cilindro para cada footprint sem modelo, com a altura suposta, e
lista-os. `modelos3d_em_falta` diz o estado de cada peça. Se o utilizador tiver o STEP do
fabricante (um ficheiro local ou um endereço direto), `associar_modelo3d` junta-o à
biblioteca e ganha ao criado. Para as alturas supostas, lê o desenho mecânico na datasheet
(`ler_datasheet`) e chama `propor_modelo3d` com cada medida e a página dela: não grava
nada. Mostra a proposta ao utilizador e espera que ele confirme as medidas; só depois
chama `guardar_modelo3d` com o código da proposta. Nunca confirmes por ele, e não
inventes uma medida que a datasheet não traz: essa fica suposta.
"""


class ErroFerramenta(Exception):
    pass


# ---------------------------------------------------------------------------
# Ferramentas


def _caminho(texto: str) -> Path:
    if not texto:
        raise ErroFerramenta("falta o caminho")
    p = Path(os.path.expanduser(texto)).resolve()
    if not p.exists():
        raise ErroFerramenta(f"{p} não existe")
    return p


def _projeto(alvo: Path):
    from .cli import carregar_projeto

    try:
        return carregar_projeto(alvo)
    except SystemExit as e:  # carregar_projeto fala com o terminal
        raise ErroFerramenta(str(e.code))


def _fora_das_origens(destino: Path, *origens) -> None:
    """Recusa escrever dentro da pasta do KiCad ou da do firmware: são do utilizador e só se leem."""
    from . import espaco

    for o in origens:
        if o is None:
            continue
        o = Path(o)
        o = o.parent if o.is_file() else o
        if espaco._dentro(destino, o):
            raise ErroFerramenta(
                f"não escrevo em {destino}: fica dentro de {o}, a pasta do KiCad ou do firmware, que o pcbsim só lê. "
                f"Escreve no espaço de trabalho ({espaco.raiz()}/<id>/) ou noutra pasta fora dessas.")


def recusa_certa(nome: str, a: dict) -> str:
    """Porque é que esta escrita nunca pode acontecer (cai na pasta do KiCad ou na do firmware), ou "".

    Não escreve nada: serve para não pedir ao utilizador autorização para o que a ferramenta recusa sempre."""
    from . import modelos3d

    try:
        if nome == "escrever_pcb_sim" and not a.get("apenas_validar"):
            destino = Path(os.path.expanduser(a.get("caminho") or "")).resolve()
            cfg = projeto_sim.de_dict(tomllib.loads(a.get("conteudo") or ""), destino)
            sch, pcb, fw = cfg.esquematico_path, cfg.pcb_path if cfg.pcb else None, cfg.firmware_path
        elif nome == "criar_pcb_sim" and a.get("destino"):
            destino = Path(os.path.expanduser(a["destino"])).resolve()
            pasta = _caminho(a.get("projeto") or "")
            sch, pcb, fw = pasta, None, None
        elif nome in ("escrever_cenarios", "guardar_modelo3d") or (nome == "associar_modelo3d" and (a.get("ref") or a.get("biblioteca") == "projeto")):
            cfg, sch, pcb, fw, _ = _projeto(_caminho(a.get("projeto") or ""))
            if not cfg.caminho:
                return ""
            destino = Path(cfg.caminho).resolve() if nome == "escrever_cenarios" else modelos3d.dir_projeto(cfg.pasta)
        else:
            return ""
    except (ErroFerramenta, projeto_sim.ErroPcbSim, tomllib.TOMLDecodeError, TypeError, ValueError, OSError):
        return ""  # outro problema: di-lo a ferramenta, quando correr
    try:
        _fora_das_origens(destino, *(p.parent if p is not None and p.is_file() else p for p in (sch, pcb)), fw)
    except ErroFerramenta as e:
        return str(e)
    return ""


def _ambiente(cfg, sch, pcb, usar_cobre):
    from .cli import _build

    nl = kicad.load(sch)
    amb, ver, _, usada = _build(nl, sch, usar_cobre, cfg, pcb)
    return nl, amb, ver, usada


def _texto_ambiente(nl, amb, ver) -> str:
    from .cli import _print_ambiente

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _print_ambiente(nl, amb, ver)
    return buf.getvalue()


def _usos_firmware(fw, amb):
    """O que o firmware faz com cada GPIO (lido no código), ou None sem firmware."""
    if not fw or not Path(fw).is_dir():
        return None
    from . import pinos_firmware

    return pinos_firmware.analisar(fw, amb.mcu.familia if amb.mcu else "esp32")


def _texto_rever(pontos: list[str]) -> str:
    if not pontos:
        return ""
    return "\nPontos a rever (não impedem a simulação, mas o ficheiro provavelmente não descreve bem a placa):\n" + \
        "\n".join(f"- {p}" for p in pontos) + "\n"


def _resumo(cfg, sch, pcb, fw, usar_cobre) -> tuple[str, int]:
    nl, amb, ver, usada = _ambiente(cfg, sch, pcb, usar_cobre)
    from .cli import so_circuito

    circuito = so_circuito(amb)  # placa sem MCU que se simula só pelo circuito
    erros = sum(a.gravidade == "erro" for a in amb.avisos) + (amb.mcu is None and not circuito)
    linhas = [
        f"Ficheiro: {cfg.caminho}" if cfg.caminho else "",
        f"Firmware: {fw or '(não indicado)'}{' · env ' + cfg.env if cfg.env else ''}",
    ]
    if cfg.pecas:
        linhas.append(f"Fichas de peças no ficheiro: {', '.join(p.get('id', '?') for p in cfg.pecas)}")
    texto = "\n".join(x for x in linhas if x) + "\n" + _texto_ambiente(nl, amb, ver)
    from . import revisao

    pontos = revisao.rever(amb, usada, cfg.externos, _usos_firmware(fw, amb))
    texto += _texto_rever(pontos)
    texto += f"\nResultado: {'sem erros' if not erros else f'{erros} erro(s)'}" + (f", {len(pontos)} ponto(s) a rever" if pontos else "") + ("" if amb.mcu else " (sem MCU: simula-se só o circuito)" if circuito else " (não encontrei o MCU)")
    return texto, erros


def _doc_formato(nome: str = "formato-pcb_sim.md") -> str:
    """Um ficheiro de docs/, que também vai no pacote (`pcbsim/docs/` tem ligações para lá)."""
    f = Path(__file__).with_name("docs") / nome
    if not f.is_file():
        raise ErroFerramenta(f"falta o {nome} nesta instalação do pcbsim")
    return f.read_text(encoding="utf-8")


def t_formato(a: dict) -> str:
    """O formato do .pcb_sim e das fichas de peças, ou o dos cenários."""
    from importlib import resources

    assunto = a.get("assunto") or "projeto"
    if assunto == "cenarios":
        return _doc_formato("cenarios.md")
    if assunto != "projeto":
        raise ErroFerramenta('assunto é "projeto" ou "cenarios"')
    partes = [_doc_formato()]
    bib = resources.files("pcbsim").joinpath("biblioteca")
    partes.append(bib.joinpath("LEIA-ME.md").read_text(encoding="utf-8"))
    partes.append(bib.joinpath("perifericos").joinpath("LEIA-ME.md").read_text(encoding="utf-8"))
    ex = bib.joinpath("reles.toml").read_text(encoding="utf-8")
    partes.append("Exemplo de ficha da biblioteca (reles.toml):\n\n```toml\n" + ex.strip() + "\n```")
    return "\n\n---\n\n".join(partes)


def t_listar_perifericos(a: dict) -> str:
    """O catálogo de periféricos (do pcbsim, do utilizador e, com `projeto`, do projeto)."""
    from . import perifericos

    pasta = None
    if a.get("projeto"):
        alvo = _caminho(a["projeto"])
        pasta = alvo if alvo.is_dir() else alvo.parent
    cat = perifericos.catalogo(pasta)
    linhas, atual = [], None
    for f in cat.lista():
        if f.categoria != atual:
            atual = f.categoria
            linhas.append(f"\n## {perifericos.CATEGORIAS[atual]}")
        par = json.dumps(f.parametros, ensure_ascii=False)
        extra = f" Datasheet: {f.datasheet}" if f.datasheet else ""
        origem = "" if f.origem == "pcbsim" else f" [ficha do {f.origem}: {f.ficheiro}]"
        linhas.append(f"- `{f.id}` ({f.motor}): {f.nome}. Parâmetros: {par}.{origem} {f.descricao}{extra}".rstrip())
    texto = "\n".join(linhas).strip()
    texto += (
        "\n\nUso: num [[externo]], `predefinicao = \"<id>\"` (o tipo e os parâmetros vêm da ficha; os `parametros` "
        "do [[externo]] sobrepõem-se). Formato das fichas: ferramenta `formato`."
    )
    if cat.erros:
        texto += "\n\nFichas com erros (não entram no catálogo):\n" + "\n".join(f"- {e}" for e in cat.erros)
    return texto


def t_procurar_componente(a: dict) -> str:
    """Procura no índice local de componentes e datasheets."""
    from . import componentes

    texto, mpn, projeto = (a.get("texto") or "").strip(), (a.get("mpn") or "").strip(), (a.get("projeto") or "").strip()
    if not (texto or mpn or projeto):
        raise ErroFerramenta("diz o que procurar: texto, mpn ou projeto")
    chave = None
    if projeto:
        cfg, sch, pcb, fw, usar = _projeto(_caminho(projeto))
        nl, amb, _, _ = _ambiente(cfg, sch, pcb, usar)
        erro = componentes.registar_seguro(nl, sch, amb.pecas)
        if erro:
            raise ErroFerramenta(erro)
        chave = sch.resolve()
    try:
        with componentes.Indice() as ind:
            if texto:
                res = ind.procurar(texto, mpn=mpn)
                if chave is not None:
                    res = [c for c in res if any(p["projeto"] == str(chave) for p in c["projetos"])]
            elif mpn:
                c = ind.componente(mpn)
                res = [c] if c else []
            else:
                res = ind.listar(projeto=chave)
            onde = ind.pasta
    except componentes.ErroComponentes as e:
        raise ErroFerramenta(str(e))
    if not res:
        dica = (" Os componentes entram no índice quando se abre ou importa um projeto (ou com `procurar_componente` e "
                "`projeto`); uma datasheet que não esteja lá lê-se com `ler_datasheet` e `url`.")
        return "Nada encontrado." + dica
    cab = f"{len(res)} componente(s) no índice local ({onde})."
    corpo = "\n\n".join(componentes.descrever(c) for c in res)
    return f"{cab}\n\n{corpo}\n\nPara ler páginas de uma datasheet: `ler_datasheet` com o mpn e as páginas (ex.: \"1-3\")."


def t_ler_datasheet(a: dict) -> str:
    """O texto de páginas da datasheet de um componente (descarrega-a se for preciso)."""
    from . import componentes

    mpn = (a.get("mpn") or "").strip()
    if not mpn:
        raise ErroFerramenta("falta o mpn")
    ficheiro = (a.get("ficheiro") or "").strip()
    if ficheiro:
        ficheiro = str(_caminho(ficheiro))
    try:
        with componentes.Indice() as ind:
            c = ind.obter(mpn, url=(a.get("url") or "").strip() or None, ficheiro=ficheiro or None)
            c, paginas = ind.ler(mpn, str(a.get("paginas") or ""))
    except componentes.ErroComponentes as e:
        raise ErroFerramenta(str(e))
    ds = c["datasheet"]
    cab = [f"{c['mpn']}{' · ' + c['fabricante'] if c['fabricante'] else ''}: datasheet com {ds['paginas']} página(s).",
           f"PDF local: {ds['ficheiro']}" + (f" (de {ds['url']})" if ds["url"] else "")]
    corpo, total = [], 0
    for n, texto in paginas:
        if total + len(texto) > componentes.MAX_CARACTERES and corpo:
            corpo.append(f"(parei antes da página {n}: o texto já ia longo; pede as seguintes noutra leitura)")
            break
        corpo.append(f"--- página {n} ---\n{texto or '(sem texto: a página pode ser só uma imagem)'}")
        total += len(texto)
    rodape = ("\n\nPara outras páginas: `ler_datasheet` com paginas (ex.: \"10-14\"). Para encontrar uma palavra na "
              "datasheet: `procurar_componente` com texto e mpn. Ao escrever uma ficha [[peca]] com estes valores, "
              "põe `datasheet = \"<url>\"` e, em cada valor, de que página veio.")
    return "\n".join(cab) + "\n\n" + "\n\n".join(corpo) + rodape


def t_inspecionar_placa(a: dict) -> str:
    """Tudo o que a IA precisa de saber sobre a placa para escrever o .pcb_sim."""
    alvo = _caminho(a.get("projeto", ""))
    cfg, sch, pcb, fw, usar = _projeto(alvo)
    nl, amb, ver, usada = _ambiente(cfg, sch, pcb, usar)
    from . import componentes

    componentes.registar_seguro(nl, sch, amb.pecas)
    faltam = []
    for ref in amb.nao_reconhecidas:
        c = usada.components[ref]
        d = componentes.dados_de(nl.components.get(ref, c), sch.parent)
        faltam.append({
            "ref": ref, "valor": c.value, "lib": c.lib_id, "footprint": c.footprint,
            "mpn": d.mpn if d else "", "datasheet": d.url if d else "",
            "pinos": {n: {"nome": p.name, "net": p.net} for n, p in c.pins.items()},
        })
    dados = {
        "esquematico": str(sch),
        "pcb": str(pcb) if pcb else None,
        "firmware": str(fw) if fw else None,
        "pcb_sim": str(cfg.caminho) if cfg.caminho and cfg.caminho.exists() else None,
        "ligacoes": "cobre" if usar else "esquema",
        "mcu": {"ref": amb.mcu.ref, "modelo": amb.mcu.modelo, "gpio_por_pino": amb.mcu.gpio_por_pino} if amb.mcu else None,
        "alimentacao": amb.rails,
        "conectores": projeto_sim.conectores(usada, amb.mcu),
        "externos_encontrados": projeto_sim.externos_atuais(amb),
        "pecas_por_descrever": faltam,
        "tipos_de_externo": projeto_sim.TIPOS,
    }
    from . import revisao

    usos = _usos_firmware(fw, amb)
    if usos is not None:
        dados["gpios_no_firmware"] = {str(g): usos.direcao(g) for g in usos.por_gpio()}
    texto = _texto_ambiente(nl, amb, ver) + _texto_rever(revisao.rever(amb, usada, cfg.externos, usos))
    if usos is not None:
        texto += "\nGPIOs no código do firmware (pinos_firmware tem os pormenores):\n" + usos.texto() + "\n"
    return texto + "\nDados (JSON):\n" + json.dumps(dados, ensure_ascii=False, indent=1, default=str)


def t_pinos_firmware(a: dict) -> str:
    """O que o firmware faz com cada GPIO, comparado com o .pcb_sim."""
    alvo = _caminho(a.get("projeto", ""))
    cfg, sch, pcb, fw, usar = _projeto(alvo)
    if a.get("firmware"):
        fw = _caminho(a["firmware"])
    if not fw:
        raise ErroFerramenta("não encontrei o firmware do projeto; indica a pasta em firmware")
    _, amb, _, usada = _ambiente(cfg, sch, pcb, usar)
    usos = _usos_firmware(fw, amb)
    if usos is None:
        raise ErroFerramenta(f"{fw} não é uma pasta")
    from . import revisao
    from .board import nome_gpio

    texto = usos.texto()
    ligados = {}
    for p in amb.perifericos:
        if p.gpio >= 0:
            ligados.setdefault(p.gpio, []).append(f"{p.ref} ({p.tipo}{', ' + p.conector if p.conector else ''})")
    linhas = []
    for g in usos.por_gpio():
        linhas.append(f"- {nome_gpio(amb.mcu.familia if amb.mcu else None, g)} [{usos.direcao(g)}]: " + (", ".join(ligados[g]) if g in ligados else "nada no .pcb_sim nem na placa"))
    texto += "\n\nO que está em cada um desses GPIOs na simulação:\n" + "\n".join(linhas)
    texto += _texto_rever(revisao.rever(amb, usada, cfg.externos, usos))
    return texto + ("\nÉ uma leitura por padrões do código (pinMode, digitalRead/Write, analogRead, gpio_config, Wire/SPI/Serial.begin, "
                    "TWAI..., e nos STM32 HAL_GPIO_* e LL_GPIO_*, sem os acessos diretos aos registos); confirma no código o que ficou em \"não resolvidos\".")


def t_criar_pcb_sim(a: dict) -> str:
    """Escreve o .pcb_sim com o que o pcbsim encontra sozinho na placa.

    Por omissão no espaço de trabalho (~/Documents/pcbsim-placas/<id>/): a pasta do
    KiCad e a do firmware só são lidas. Com `destino`, num sítio à escolha."""
    from . import componentes, espaco
    from .cli import build_environment, find_pcb, find_project

    pasta = _caminho(a.get("projeto", ""))
    if pasta.is_file():
        pasta = pasta.parent
    notas: list[str] = []
    try:
        sch, fw = find_project(pasta, exigir_firmware=False, notas=notas)
    except SystemExit as e:
        raise ErroFerramenta(str(e.code))
    escolhas = "".join(f"\nAtenção: {n}" for n in notas)
    pcb = find_pcb(sch)
    nome = a.get("nome") or None
    if not a.get("destino"):
        esp = espaco.Espaco.carregar()
        for p in esp.projetos:
            if Path((p.get("origem") or {}).get("pasta") or "/nao/existe").resolve() == pasta and any(Path(pl["pcb_sim"]).exists() for pl in p["placas"]):
                f = next(Path(pl["pcb_sim"]) for pl in p["placas"] if Path(pl["pcb_sim"]).exists())
                if not a.get("substituir"):
                    raise ErroFerramenta(f"este projeto já está no espaço de trabalho: {f}. Lê-o com ler_pcb_sim, ou passa "
                                         "substituir=true para o refazer com o que o pcbsim encontra")
                a = {**a, "destino": str(f)}
                break
        else:
            try:
                extra: list[str] = []
                proj = esp.importar_kicad(pasta, nome=nome, notas=extra)
            except espaco.ErroEspaco as e:
                raise ErroFerramenta(str(e))
            esp.guardar()
            f = Path(proj["placas"][0]["pcb_sim"])
            modelos = "".join(f"\n\n{n}" for n in extra if n not in notas)
            return f"Criado {f} (espaço de trabalho do pcbsim; aparece no Início).{escolhas}{modelos}\n\n```toml\n{f.read_text(encoding='utf-8')}```"
    destino = Path(os.path.expanduser(a["destino"])).resolve()
    if destino.suffix != projeto_sim.EXTENSAO:
        destino = destino / f"{nome or pasta.name}{projeto_sim.EXTENSAO}"
    if not destino.parent.is_dir():
        raise ErroFerramenta(f"a pasta {destino.parent} não existe")
    _fora_das_origens(destino, pasta, sch.parent, pcb.parent if pcb else None, fw)
    cfg = projeto_sim.novo(destino.parent, sch, pcb, fw, nome or destino.stem)
    cfg.notas = "\n".join([cfg.notas, *notas]).strip()
    cfg.caminho = destino
    if destino.exists() and not a.get("substituir"):
        raise ErroFerramenta(f"{destino} já existe: lê-o com ler_pcb_sim, ou passa substituir=true")
    nl = kicad.load(sch)
    amb, _, _ = build_environment(nl, sch, pcb is not None, cfg, pcb)
    cfg.externos = projeto_sim.externos_para_criar(amb, fw)
    f = projeto_sim.guardar(cfg)
    componentes.registar_seguro(nl, sch, amb.pecas)
    from . import criar_modelos3d

    modelos = criar_modelos3d.ao_gerar(cfg, nl, sch, pcb)
    return f"Criado {f}.{escolhas}{chr(10) * 2 + modelos if modelos else ''}\n\n```toml\n{f.read_text(encoding='utf-8')}```"


def t_ler_pcb_sim(a: dict) -> str:
    """Conteúdo de um .pcb_sim e o ambiente que dá."""
    f = _caminho(a.get("caminho", ""))
    if f.is_dir():
        f = projeto_sim.encontrar(f) or f
    if f.suffix != projeto_sim.EXTENSAO:
        raise ErroFerramenta(f"não encontrei um {projeto_sim.EXTENSAO} em {f}")
    cfg, sch, pcb, fw, usar = _projeto(f)
    texto, _ = _resumo(cfg, sch, pcb, fw, usar)
    return f"```toml\n{f.read_text(encoding='utf-8')}```\n\nValidação:\n{texto}"


def t_validar_pcb_sim(a: dict) -> str:
    """Valida um .pcb_sim sem o mudar."""
    f = _caminho(a.get("caminho", ""))
    cfg, sch, pcb, fw, usar = _projeto(f)
    return _resumo(cfg, sch, pcb, fw, usar)[0]


def t_escrever_pcb_sim(a: dict) -> str:
    """Valida e escreve um .pcb_sim completo (texto TOML)."""
    destino = Path(os.path.expanduser(a.get("caminho", ""))).resolve()
    if destino.suffix != projeto_sim.EXTENSAO:
        raise ErroFerramenta(f"o caminho tem de acabar em {projeto_sim.EXTENSAO}")
    if not destino.parent.is_dir():
        raise ErroFerramenta(f"a pasta {destino.parent} não existe")
    conteudo = a.get("conteudo", "")
    try:
        doc = tomllib.loads(conteudo)
    except tomllib.TOMLDecodeError as e:
        raise ErroFerramenta(f"TOML inválido: {e}")
    try:
        cfg = projeto_sim.de_dict(doc, destino)
    except projeto_sim.ErroPcbSim as e:
        raise ErroFerramenta(f"{destino.name}: {e}")
    sch = cfg.esquematico_path
    if sch is None or not sch.exists():
        raise ErroFerramenta(f"o esquemático {cfg.esquematico!r} não existe (os caminhos são relativos ao .pcb_sim)")
    pcb = cfg.pcb_path if cfg.pcb else None
    if pcb is not None and not pcb.exists():
        raise ErroFerramenta(f"a PCB {cfg.pcb!r} não existe")
    from .cli import pcb_do_ficheiro

    # Como o carregar_projeto: sem `pcb =`, a PCB ao lado do esquemático (com aviso), e um erro
    # se não houver nenhuma com ligacoes = "cobre" (nunca o esquemático em silêncio).
    pcb = pcb_do_ficheiro(cfg, sch, pcb)
    texto, erros = _resumo(cfg, sch, pcb, cfg.firmware_path, cfg.ligacoes == "cobre")
    if a.get("apenas_validar"):
        return "Não escrevi nada (apenas_validar).\n\n" + texto
    _fora_das_origens(destino, sch.parent, pcb.parent if pcb else None, cfg.firmware_path)
    if destino.exists() and not a.get("substituir", True):
        raise ErroFerramenta(f"{destino} já existe e substituir=false")
    if erros and not a.get("forcar"):
        raise ErroFerramenta(f"não escrevi {destino}: tem {erros} erro(s). Corrige-os e volta a escrever (ou passa "
                             f"forcar = true para o gravar mesmo assim e dizer ao utilizador o que ficou por corrigir).\n\n{texto}")
    tmp = destino.with_name(destino.name + ".tmp")
    tmp.write_text(conteudo if conteudo.endswith("\n") else conteudo + "\n", encoding="utf-8")
    os.replace(tmp, destino)
    aviso = "" if not erros else "\nAtenção: ficou escrito com erros (forcar = true); corrige-os e volta a escrever."
    return f"Escrito {destino}.{aviso}\n\n{texto}"


def t_guardar_ficha(a: dict) -> str:
    """Guarda uma ficha [[peca]] ou [[termico]] na biblioteca do utilizador ou do projeto."""
    from datetime import date

    from . import biblioteca, espaco, termica

    tipo = a.get("tipo")
    if tipo not in ("peca", "termico"):
        raise ErroFerramenta("tipo é \"peca\" ou \"termico\"")
    conteudo = a.get("conteudo") or ""
    try:
        doc = tomllib.loads(conteudo)
    except tomllib.TOMLDecodeError as e:
        raise ErroFerramenta(f"TOML inválido: {e}")
    fichas, outros = doc.get(tipo), [k for k in doc if k != tipo]
    if outros or not isinstance(fichas, list) or len(fichas) != 1:
        raise ErroFerramenta(f"o conteudo tem de ter uma só [[{tipo}]] e mais nada"
                             + (f" (tem também: {', '.join(outros)})" if outros else ""))
    d = fichas[0]
    try:
        f = biblioteca.validar_ficha(d) if tipo == "peca" else termica.ficha(d, "ficha nova")
    except (biblioteca.ErroFicha, termica.ErroFicha) as e:
        raise ErroFerramenta(str(e))
    if tipo == "termico" and not biblioteca._ID.fullmatch(f.id):
        raise ErroFerramenta(f"id {f.id!r} inválido: letras, algarismos, _, . e - (até 80)")

    onde = a.get("biblioteca") or "utilizador"
    if onde not in ("utilizador", "projeto"):
        raise ErroFerramenta("biblioteca é \"utilizador\" ou \"projeto\"")
    cfg = sch = None
    if a.get("projeto"):
        cfg, sch, _, _, _ = _projeto(_caminho(a["projeto"]))
    if onde == "projeto":
        if cfg is None:
            raise ErroFerramenta("com biblioteca = \"projeto\", indica o projeto (o .pcb_sim)")
        if not (cfg.caminho and cfg.caminho.exists()):
            raise ErroFerramenta("a biblioteca do projeto fica ao lado do .pcb_sim, e este projeto ainda não o tem (criar_pcb_sim)")
        base = cfg.pasta / (biblioteca.PROJECT_DIR if tipo == "peca" else termica.PASTA_PROJETO)
        for o in (sch.parent, cfg.firmware_path):  # a pasta do KiCad e a do firmware só se leem
            if o is not None and espaco._dentro(base, Path(o)):
                raise ErroFerramenta(f"não escrevo em {base}: fica dentro de {o}, a pasta do KiCad ou do firmware, que o "
                                     "pcbsim só lê. Guarda a ficha na biblioteca do utilizador (biblioteca = \"utilizador\").")
    else:
        base = biblioteca.dir_utilizador() if tipo == "peca" else termica.dir_utilizador()
    destino = base / f"{f.id}.toml"
    if destino.exists() and not a.get("substituir"):
        raise ErroFerramenta(f"{destino} já existe: passa substituir = true para a trocar")
    lib_spice = _modelo_spice_da_ficha(f, a.get("modelo_spice"), base) if tipo == "peca" else None
    base.mkdir(parents=True, exist_ok=True)
    if lib_spice is not None:
        lib_destino, lib_texto = lib_spice
        lib_destino.parent.mkdir(parents=True, exist_ok=True)
        tmp = lib_destino.with_name(lib_destino.name + ".tmp")
        tmp.write_text(f"* Modelo escrito pela IA (pcbsim mcp, guardar_ficha) em {date.today().isoformat()} "
                       f"para a ficha {f.id}.\n" + lib_texto.strip() + "\n", encoding="utf-8")
        os.replace(tmp, lib_destino)
    cabeca = f"# Ficha escrita pela IA (pcbsim mcp, guardar_ficha) em {date.today().isoformat()}.\n"
    tmp = destino.with_name(destino.name + ".tmp")
    tmp.write_text(cabeca + conteudo.strip() + "\n", encoding="utf-8")
    os.replace(tmp, destino)

    linhas = [f"Guardada {destino} ({'peça' if tipo == 'peca' else 'térmica'} {f.id!r})."]
    if lib_spice is not None:
        linhas.append(f"Modelo SPICE em {lib_spice[0]} (o ngspice aceitou-o)." if _ngspice_ok()
                      else f"Modelo SPICE em {lib_spice[0]} (sem a libngspice aqui: só verifiquei o nome e as portas).")
    if tipo == "peca" and not d.get("datasheet"):
        linhas.append("Atenção: a ficha não tem `datasheet`; põe o endereço e, num comentário, a página de cada valor.")
    if tipo == "termico" and not d.get("fonte"):
        linhas.append("Atenção: a ficha não tem `fonte` (de onde vêm o θJA e a T máx.).")
    if cfg is not None:
        nl = kicad.load(sch)
        from .cli import _pastas_biblioteca

        if tipo == "peca":
            bib = biblioteca.Biblioteca.carregar(_pastas_biblioteca(cfg, sch), extras=cfg.pecas)
            usam = [c.ref for c in nl.components.values() if (r := bib.identificar(c)) and r.peca.id == f.id]
            if f.spice and usam:
                linhas.append(_estado_spice(_caminho(a["projeto"]), usam))
            if any(p.get("id") == f.id for p in cfg.pecas):
                linhas.append(f"O .pcb_sim tem uma [[peca]] com o id {f.id!r}, que ganha a esta: tira-a de lá com escrever_pcb_sim.")
        else:
            cat = termica.catalogo(cfg.pasta if cfg.caminho else sch.parent)
            usam = [c.ref for c in nl.components.values() if (x := cat.para(c)) and x.id == f.id]
        linhas.append(f"Neste projeto usam-na: {', '.join(sorted(usam, key=biblioteca._natural)) if usam else 'nenhum componente (o reconhecer não bate, ou outra ficha ganha)'}.")
    return "\n".join(linhas)


def _ngspice_ok() -> bool:
    from . import spice

    return spice.disponivel()


def _modelo_spice_da_ficha(f, texto, base: Path):
    """Valida o [peca.spice] da ficha e o texto do modelo; (destino do .lib, texto) ou None."""
    from . import netlist_spice

    sp = f.spice
    if not sp:
        if texto:
            raise ErroFerramenta("deste modelo_spice mas a ficha não tem [peca.spice] (modelo, elemento, pinos, ficheiro)")
        return None
    papeis = sp.get("pinos")
    if not sp.get("modelo") or not isinstance(papeis, list) or not papeis:
        raise ErroFerramenta(f"{f.id}: [peca.spice] precisa de `modelo` e de `pinos` (os papéis da ficha, pela ordem do modelo)")
    mapa = f.unidades[0] if f.unidades else f.pinos
    falta = [p for p in papeis if p not in mapa]
    if falta:
        raise ErroFerramenta(f"{f.id}: os pinos {', '.join(falta)} do [peca.spice] não estão em `pinos` da ficha "
                             f"(papéis da ficha: {', '.join(mapa) or 'nenhum'}). Cada papel diz que pinos do símbolo "
                             "são (nome ou número), ex.: pinos = { txd = [\"TXD\", \"1\"], canh = [\"CANH\", \"7\"] }")
    if not texto:
        return None  # um ficheiro do fabricante que já lá está: o netlist_spice avisa se faltar
    esperado = f"modelos/{f.id}.lib"
    if sp.get("ficheiro") != esperado:
        raise ErroFerramenta(f"com modelo_spice, põe ficheiro = \"{esperado}\" no [peca.spice] (é onde o guardo)")
    erros = netlist_spice.validar_modelo(texto, sp["modelo"], sp.get("elemento") or "X", papeis)
    if erros:
        raise ErroFerramenta("modelo SPICE recusado:\n- " + "\n- ".join(erros))
    return base / esperado, texto


def _estado_spice(projeto: str, refs: list[str]) -> str:
    """Diz se as peças `refs` já entram na netlist SPICE do projeto."""
    from .cli import spice_do_projeto

    try:
        ns = spice_do_projeto(projeto)
    except Exception as e:  # noqa: BLE001 — a ficha já ficou guardada
        return f"Não consegui gerar a netlist SPICE para confirmar: {e}"
    partes = []
    for ref in refs:
        if ns.origem.get(ref) == "fabricante":
            partes.append(f"{ref} entra no ngspice com este modelo")
        else:
            partes.append(f"{ref} continua fora ({ns.omitidos.get(ref, 'outro modelo ganha')})")
    avisos = [x for x in ns.avisos if any(x.startswith(r + ":") for r in refs)]
    return "SPICE: " + "; ".join(partes) + "." + "".join(f"\nAviso: {x}" for x in avisos)


def t_modelos_spice_em_falta(a: dict) -> str:
    """Peças que ficam fora da netlist SPICE (osciloscópio analógico) e o que é preciso para entrarem."""
    from .cli import spice_e_placa

    ns, nl, bib = spice_e_placa(_caminho(a["projeto"]))
    if not ns.omitidos:
        return "Todas as peças entram na netlist SPICE (com campos Sim.*, modelo do fabricante ou modelo pelo tipo)."
    blocos = []
    from .biblioteca import _natural

    for ref in sorted(ns.omitidos, key=_natural):
        c = nl.components.get(ref)
        if c is None:
            continue
        cab = f"{ref} · {c.value or '?'}"
        for campo in ("MPN", "Manufacturer", "Datasheet", "LCSC"):
            v = (c.fields.get(campo) or "").strip()
            if v and v != "~":
                cab += f" · {campo}: {v}"
        r = bib.identificar(c)
        ficha = (f"ficha {r.peca.id} (tipo {r.tipo}, {r.peca.origem}, prioridade {r.peca.prioridade}"
                 + (f", papéis: {', '.join(r.peca.pinos)}" if r.peca.pinos else ", sem pinos") + ")") if r else "sem ficha"
        pinos = ", ".join(f"{p.number}{'/' + p.name if p.name and p.name != p.number else ''} → {p.net or 'solto'}"
                          for p in sorted(c.pins.values(), key=lambda p: (len(p.number), p.number)))
        blocos.append(f"{cab}\n  porquê: {ns.omitidos[ref]}\n  {ficha}\n  footprint: {c.footprint or '?'}\n  pinos: {pinos}")
    return (f"{len(blocos)} peça(s) fora da netlist SPICE (sem elas, as nets que só ligam a estas peças ficam sem "
            "sinal no osciloscópio analógico):\n\n" + "\n\n".join(blocos) + "\n\n" + COMO_MODELO_SPICE)


COMO_MODELO_SPICE = """\
Para pôr uma peça no ngspice:
1. Datasheet: `ler_datasheet` com o mpn (e `url` de um PDF do fabricante, se o esquemático
   não o tiver: procura-o na internet). Se o fabricante publica um modelo SPICE (.lib,
   .mod, .cir), usa esse, tal como está, e diz de onde veio.
2. Um 555, um ampop, um comparador ou uma porta lógica não precisa de modelo escrito: o
   pcbsim tem um modelo comportamental para os tipos `temporizador`, `ampop`, `comparador`
   e `logica`. Basta `guardar_ficha` com uma [[peca]] desse tipo, os `pinos` (papéis) e os
   números da datasheet no `eletrico` (página num comentário), sem `modelo_spice`; os
   papéis e os campos estão no LEIA-ME da biblioteca (ferramenta `formato`).
   Para as outras peças, sem modelo do fabricante, escreve um modelo comportamental para o
   ngspice com os números da datasheet (página de cada um num comentário `*`): fontes B/E/G,
   interruptores S, díodos D, R e C. Só o que a placa precisa (ex.: transcetor CAN:
   CANH/CANL dominante/recessivo pelo TXD, RXD pelo diferencial; TVS: díodos com a
   tensão de rutura; cristal: o circuito equivalente RLC). Sem .include nem ficheiros.
3. `guardar_ficha` com uma [[peca]] nova só para essa peça: id próprio (ex.: o MPN),
   o tipo da ficha que a reconhece hoje, `reconhecer` pelo valor/MPN dela (as fichas do
   pcbsim juntam peças diferentes, ex.: todos os TVS) e prioridade maior que a dessa
   ficha, para ganhar; `pinos` com os papéis; e um [peca.spice] com
   `modelo`, `elemento = "X"`, `pinos` (os papéis pela ordem das portas do .subckt) e
   `ficheiro = "modelos/<id>.lib"`, e o texto do modelo em `modelo_spice`. O pcbsim
   valida-o no ngspice e diz se a peça já entra.
4. `netlist_spice` com `analise = "op"` para confirmar as tensões.
Limites: o ngspice anda com passos de até 10 µs (sinais acima de ~50 kHz não se veem),
e o CAN do S3 é por tramas no QEMU: os pinos do TWAI não mostram bits."""


def _placa_com_modelos(alvo: Path):
    """(cfg, sch, pcb, placa, nl, associações) com os modelos associados à mão já postos."""
    from . import kicad_pcb, modelos3d
    from .cli import find_pcb

    cfg, sch, pcb, _, _ = _projeto(alvo)
    pcb = pcb or find_pcb(sch)
    if pcb is None:
        raise ErroFerramenta(f"não há .kicad_pcb ao lado de {sch.name}: sem placa não há modelos 3D")
    placa = kicad_pcb.parse_pcb(pcb)
    nl = kicad.load(sch)
    ass = modelos3d.associacoes(cfg.pasta)
    modelos3d.aplicar(placa, cfg.pasta, modelos3d.mpns(nl, sch.parent), ass)
    return cfg, sch, pcb, placa, nl, ass


def t_modelos3d_em_falta(a: dict) -> str:
    """Peças sem modelo 3D na janela, e de onde vem o modelo das outras."""
    from . import modelos3d

    cfg, sch, pcb, placa, nl, ass = _placa_com_modelos(_caminho(a.get("projeto", "")))
    itens = modelos3d.estado(placa, pcb.parent)
    mpns = modelos3d.mpns(nl, sch.parent)
    faltam = [{**i, "mpn": mpns.get(i["ref"], "")} for i in itens if i["estado"] in modelos3d.FALTAM]
    contagem = {k: n for k in modelos3d.ESTADOS if (n := sum(1 for i in itens if i["estado"] == k))}
    linhas = [f"{pcb.name}: {len(itens)} componente(s) montado(s)."]
    linhas += [f"- {modelos3d.ESTADOS[k]}: {n}" for k, n in contagem.items()]
    if not faltam:
        linhas.append("Todos têm modelo 3D.")
    for e in ass.erros:
        linhas.append(f"Erro na biblioteca de modelos: {e}")
    dados = {
        "faltam": faltam,
        "criados": [{**i, "mpn": mpns.get(i["ref"], "")} for i in itens if i["estado"] == "criado"],
        "associados": [i for i in itens if i["estado"] == "associado"],
        "biblioteca_utilizador": str(modelos3d.dir_utilizador()),
        "biblioteca_projeto": str(modelos3d.dir_projeto(cfg.pasta)),
        "pcb_sim": str(cfg.caminho) if cfg.caminho and cfg.caminho.exists() else None,
    }
    return "\n".join(linhas) + "\n\nDados (JSON):\n" + json.dumps(dados, ensure_ascii=False, indent=1)


def t_associar_modelo3d(a: dict) -> str:
    """Junta um modelo STEP/VRML à biblioteca e associa-o a um footprint, MPN ou referência."""
    from . import modelos3d

    para, footprint, ref = a.get("para") or "", a.get("footprint") or "", a.get("ref") or ""
    biblioteca = a.get("biblioteca") or "utilizador"
    if biblioteca not in ("utilizador", "projeto"):
        raise ErroFerramenta("biblioteca é \"utilizador\" ou \"projeto\"")
    cfg = sch = placa = nl = None
    if a.get("projeto"):
        cfg, sch, _, placa, nl, _ = _placa_com_modelos(_caminho(a["projeto"]))
    elif para or ref or biblioteca == "projeto":
        raise ErroFerramenta("com para, ref ou biblioteca = \"projeto\", indica o projeto")
    if para:
        fp = next((c for c in placa["componentes"] if c["ref"] == para), None)
        if fp is None:
            raise ErroFerramenta(f"não há {para} na placa")
        if not fp["lib"]:
            raise ErroFerramenta(f"o {para} não tem footprint; usa ref = \"{para}\" (biblioteca do projeto)")
        footprint = fp["lib"]
    pasta = None
    if biblioteca == "projeto" or ref:
        if not (cfg.caminho and cfg.caminho.exists()):
            raise ErroFerramenta("a biblioteca do projeto fica ao lado do .pcb_sim, e este projeto ainda não o tem (criar_pcb_sim)")
        pasta = cfg.pasta
        _fora_das_origens(modelos3d.dir_projeto(pasta), sch.parent, cfg.firmware_path)
    try:
        assoc = modelos3d.importar(
            a.get("ficheiro") or "", footprint=footprint, mpn=a.get("mpn") or "", ref=ref, pasta_projeto=pasta,
            offset=a.get("offset_mm"), rotacao=a.get("rotacao_graus"), escala=a.get("escala"),
            substituir=bool(a.get("substituir")),
        )
    except modelos3d.JaAssociado as e:
        raise ErroFerramenta(f"{e}; para o trocar, passa substituir = true")
    except modelos3d.ErroModelo as e:
        raise ErroFerramenta(str(e))
    texto = f"Associado: {assoc.descrever()}\nFicheiro: {assoc.caminho}\nEntrada em {assoc.toml}."
    if placa is not None:
        modelos3d.aplicar(placa, cfg.pasta, modelos3d.mpns(nl, sch.parent))
        usam = [c["ref"] for c in placa["componentes"] if (c.get("modelos") or [{}])[0].get("ficheiro") == str(assoc.caminho)]
        texto += f"\nNeste projeto usam-no: {', '.join(usam) if usam else 'nenhum componente (outra associação ganha a esta?)'}."
    return texto + ("\nSe ficar fora do sítio na janela, acerta offset_mm e rotacao_graus (como no KiCad) e volta a associar "
                    "com substituir = true, ou edita o modelos3d.toml.")


def _proposta_modelo3d(a: dict):
    """(resultado de criar_modelos3d.preparar, argumentos para o confirmar) de propor/guardar_modelo3d."""
    from . import criar_modelos3d, modelos3d

    cfg, sch, pcb, placa, nl, _ = _placa_com_modelos(_caminho(a.get("projeto", "")))
    pedidas = a.get("medidas")
    if not isinstance(pedidas, dict) or not pedidas:
        raise ErroFerramenta("medidas é um objeto, ex.: {\"altura_mm\": {\"valor\": 12.5, \"pagina\": 3}}")
    datasheet = str(a.get("datasheet") or "").strip()
    if not datasheet:
        raise ErroFerramenta("falta a datasheet (o endereço, ou o MPN com que a leste)")
    medidas, paginas = {}, []
    for k, v in pedidas.items():
        pag = v.get("pagina") if isinstance(v, dict) else None
        if not isinstance(pag, int) or isinstance(pag, bool) or pag < 1:
            raise ErroFerramenta(f"{k}: diz o valor em mm e a página da datasheet onde está, ex.: {{\"valor\": 12.5, \"pagina\": 3}}")
        medidas[k] = v.get("valor")
        paginas.append(f"{k.removesuffix('_mm')} p. {pag}")
    try:
        pasta = criar_modelos3d.pasta_do_projeto(cfg, sch, pcb)
        args = (placa, pasta, modelos3d.mpns(nl, sch.parent), a.get("para") or "", medidas, f"{datasheet}: {', '.join(paginas)}", a.get("forma") or "")
        return criar_modelos3d.preparar(*args), args
    except modelos3d.ErroModelo as e:
        raise ErroFerramenta(str(e))


def t_propor_modelo3d(a: dict) -> str:
    """Medidas lidas na datasheet para o modelo 3D de uma peça. Não grava nada."""
    from . import criar_modelos3d

    r, _ = _proposta_modelo3d(a)
    return (f"Proposta para {', '.join(r['refs'])} (ainda não gravei nada):\n{criar_modelos3d.descrever(r)}\nFonte: {r['fonte']}\n\n"
            f"Código da proposta: {criar_modelos3d.codigo(r)}\nMostra estas medidas, com as páginas, ao utilizador. Só depois de ele as "
            "confirmar, chama guardar_modelo3d com os mesmos argumentos e este código.")


def t_guardar_modelo3d(a: dict) -> str:
    """Grava uma proposta do propor_modelo3d que o utilizador confirmou."""
    from . import criar_modelos3d, modelos3d

    r, args = _proposta_modelo3d(a)
    if a.get("codigo") != criar_modelos3d.codigo(r):
        raise ErroFerramenta("o código não é o desta proposta (as medidas mudaram, ou ainda não chamaste propor_modelo3d): "
                             "propõe outra vez e mostra as medidas ao utilizador antes de gravar")
    try:
        r = criar_modelos3d.confirmar(*args)
    except modelos3d.ErroModelo as e:
        raise ErroFerramenta(str(e))
    return f"Gravado para {', '.join(r['refs'])} em {modelos3d.dir_projeto(args[1]) / modelos3d.TOML}:\n{criar_modelos3d.descrever(r)}"


def _solucao(a: dict):
    """Placa, ambiente e solução DC com os níveis de GPIO pedidos (para medir e temperaturas)."""
    alvo = _caminho(a.get("projeto", ""))
    cfg, sch, pcb, fw, usar = _projeto(alvo)
    _, amb, _, _ = _ambiente(cfg, sch, pcb, usar)
    placa = amb.dc
    if placa is None:
        raise ErroFerramenta("não consegui montar o circuito da placa")
    niveis = _niveis(a)
    fechados = _interruptores(a)
    if mal := placa.interruptor_desconhecido(fechados):
        raise ErroFerramenta(mal)
    if amb.alimentacao:
        return amb, placa, niveis, placa.resolver(niveis, {n: 0.0 for n in placa.rails}, None, fechados)
    if amb.energia is None or not amb.energia.fontes:
        return amb, placa, niveis, placa.resolver(niveis, None, None, fechados)
    return amb, placa, niveis, amb.energia.situacao(placa, niveis, fechados)[1]


def _interruptores(a: dict) -> dict[str, bool]:
    """Os argumentos `fechados` e `abertos` das ferramentas: {"SW1": True, "SW2": False}."""
    fechados, abertos = a.get("fechados") or [], a.get("abertos") or []
    if not all(isinstance(x, list) and all(isinstance(ref, str) for ref in x) for x in (fechados, abertos)):
        raise ErroFerramenta('fechados e abertos são listas de referências, ex.: ["SW1"]')
    return {**dict.fromkeys(fechados, True), **dict.fromkeys(abertos, False)}


def _nome_gpio(amb, g: int) -> str:
    from .board import nome_gpio

    return nome_gpio(amb.mcu.familia if amb.mcu else None, g)


def _niveis(a: dict) -> dict[int, str]:
    """O argumento `gpios` das ferramentas: {"2": "1"} -> {2: "1"}."""
    try:
        from .board import stm32_gpio

        def numero(g: str) -> int:  # "2", "GPIO2" ou, num STM32, "PA5"
            n = stm32_gpio(g) if g.startswith("P") else None
            return n if n is not None else int(g.removeprefix("GPIO"))

        niveis = {numero(str(g).strip().upper()): str(v).lower() for g, v in (a.get("gpios") or {}).items()}
    except (ValueError, AttributeError):
        raise ErroFerramenta('gpios é um objeto {"2": "1", "4": "0", "5": "z"}') from None
    if any(v not in ("0", "1", "z") for v in niveis.values()):
        raise ErroFerramenta('o nível de cada GPIO é "0", "1" ou "z"')
    return niveis


def t_temperaturas(a: dict) -> str:
    """Câmara térmica: temperatura de cada peça em regime permanente."""
    from . import termica

    ta = a.get("ambiente_c")
    if ta is not None and (isinstance(ta, bool) or not isinstance(ta, (int, float)) or not -60 <= ta <= 200):
        raise ErroFerramenta(f"ambiente_c tem de ser um número entre -60 e 200 °C (deu {ta!r})")
    amb, _, niveis, sol = _solucao(a)
    temps = amb.termica.calcular(sol, float(ta) if isinstance(ta, (int, float)) else None)
    n = lambda x, c=1: f"{x:.{c}f}".replace(".", ",")  # noqa: E731
    linhas = [f"Ambiente {n(float(ta) if isinstance(ta, (int, float)) else amb.termica.t_ambiente)} °C · "
              f"GPIOs: {', '.join(f'{_nome_gpio(amb, g)}={v}' for g, v in sorted(niveis.items())) or 'todos em entrada'}"]
    for ref, d in sorted(temps.items(), key=lambda kv: -(kv[1].get("t_c") or 0)):
        if d.get("t_c") is None:
            linhas.append(f"{ref}: {n(d['p_w'] * 1000)} mW, sem ficha térmica")
        else:
            viz = f", +{n(d['vizinhos_c'])} °C das vizinhas" if d.get("vizinhos_c", 0) >= 0.05 else ""
            linhas.append(f"{ref}: {n(d['t_c'])} °C ({n(d['p_w'] * 1000)} mW{viz}, máx. {n(d['t_max_c'], 0)} °C, ficha {d['ficha']}){' · ' + d['estado'].upper() if d['estado'] != 'ok' else ''}")
    ult = amb.termica.ultima
    if ult is not None:
        ta_ = float(ta) if isinstance(ta, (int, float)) else amb.termica.t_ambiente
        m = ult.mapa(ta_)
        linhas.append(f"Placa (grelha de {n(m['h'], 2)} mm): {n(m['min_c'])} a {n(m['max_c'])} °C")
    elif amb.termica._sem_grelha:
        linhas.append(f"Sem grelha térmica ({amb.termica._sem_grelha}): cada peça como se estivesse sozinha.")
    for av in termica.avisos(temps):
        linhas.append(f"[{av.gravidade}] {av.mensagem}")
    for av in amb.avisos:
        if av.mensagem.startswith("Ficha térmica ignorada"):
            linhas.append(f"[{av.gravidade}] {av.mensagem}")
    return "\n".join(linhas)


def t_netlist_spice(a: dict) -> str:
    """Netlist SPICE da placa pelo cobre; com `analise`, o resultado do ngspice."""
    from .cli import spice_do_projeto

    ns = spice_do_projeto(_caminho(a["projeto"]), _niveis(a), _interruptores(a))
    partes = [ns.texto]
    if ns.omitidos:
        partes.append("Fora da simulação (precisam de modelo SPICE na ficha [peca.spice] ou de campos Sim.* no esquemático): "
                      + ", ".join(f"{k} ({v})" for k, v in sorted(ns.omitidos.items())))
    partes += [f"Aviso: {x}" for x in ns.avisos]
    if a.get("analise"):
        from . import spice

        r = spice.Ngspice.carregar().correr(ns.texto, str(a["analise"]))
        if r.plot.startswith("op"):
            linhas = []
            for net, no in sorted(ns.nos.items()):
                if no != "0" and no.lower() in {k.lower() for k in r.vetores}:
                    linhas.append(f"{net}: {r[no][0]:.4f} V".replace(".", ","))
            partes.append("Ponto de funcionamento (ngspice):\n" + "\n".join(linhas))
        else:
            partes.append(f"{r.plot}: {len(r.vetores)} vetores")
    return "\n\n".join(partes)


def t_medir(a: dict) -> str:
    """Multímetro sobre a solução DC da placa (sem correr o firmware)."""
    from . import multimetro

    amb, placa, niveis, sol = _solucao(a)
    modo = a.get("modo") or "v"
    try:
        m = multimetro.medir(placa, sol, modo, a.get("vermelha") or "", a.get("preta") or None, a.get("ref") or "",
                             _interruptores(a), redes=getattr(getattr(amb, "quedas", None), "redes", None))
    except multimetro.ErroMedida as e:
        raise ErroFerramenta(str(e))
    if m.modo == "a":
        linha = f"Corrente no {m.ref}: {m.texto}"
    else:
        linha = f"{m.texto} entre {m.vermelha.lstrip('/')} (vermelha) e {m.preta.lstrip('/')} (preta)"
    if m.modo == "continuidade":
        linha += " · apita" if m.bip else " · não apita"
    if m.nota:
        linha += f"\n{m.nota}"
    if m.modo in ("v", "a"):
        linha += f"\nGPIOs: {', '.join(f'{_nome_gpio(amb, g)}={v}' for g, v in sorted(niveis.items())) or 'todos'}" + (" (os outros em entrada)" if niveis else " em entrada")
        if amb.alimentacao:
            linha += f"\nA placa não tem energia: {amb.alimentacao}"
    return linha + "\n" + json.dumps(m.para_dict(), ensure_ascii=False)


def _para_correr(a: dict):
    """(projeto, pasta de trabalho): os builds e os registos nunca ficam na pasta do KiCad nem na do firmware."""
    from . import espaco, testar

    alvo = _caminho(a["projeto"])
    cfg, sch, pcb, fw, _ = _projeto(alvo)
    work = testar.pasta_de_trabalho(alvo)
    try:
        _fora_das_origens(work, sch.parent, pcb.parent if pcb else None, fw)
    except ErroFerramenta:
        work = espaco.casa() / "testar" / (alvo.stem or "placa")
    return alvo, work


def _registo(caminho: str, linhas: int = LINHAS_REGISTO) -> str:
    try:
        todas = Path(caminho).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    if not todas:
        return ""
    if len(todas) > linhas:  # o princípio (arranque) e o fim
        meio = len(todas) - linhas
        todas = [*todas[:linhas // 4], f"[... {meio} linhas a menos; o registo todo em {caminho}]", *todas[-(linhas - linhas // 4):]]
    return "\nRegisto ([segundos] o que aconteceu):\n" + "\n".join(todas)


def _ecras(r: dict) -> list[dict]:
    """As imagens dos ecrãs no fim da corrida, como PNG (o que se vê no vidro, 4 vezes maior)."""
    from .sim import ecra_pixeis

    out = []
    for ref, e in (r.get("ecras") or {}).items():
        if not (e.get("estado") or {}).get("ligado"):
            continue
        px = ecra_pixeis(e["imagem"], e["estado"])
        out += [{"type": "text", "text": f"Ecrã {ref} no fim:"},
                {"type": "image", "data": base64.b64encode(_png(px, 4)).decode(), "mimeType": "image/png"}]
    return out


def _png(px: list[list[int]], escala: int) -> bytes:
    """Um PNG em tons de cinzento, sem dependências."""
    def bloco(tipo: bytes, dados: bytes) -> bytes:
        return struct.pack(">I", len(dados)) + tipo + dados + struct.pack(">I", zlib.crc32(tipo + dados))

    linhas = b"".join((b"\0" + b"".join((b"\xff" if x else b"\0") * escala for x in linha)) * escala for linha in px)
    return (b"\x89PNG\r\n\x1a\n" + bloco(b"IHDR", struct.pack(">IIBBBBB", len(px[0]) * escala, len(px) * escala, 8, 0, 0, 0, 0))
            + bloco(b"IDAT", zlib.compress(linhas)) + bloco(b"IEND", b""))


def _duracao(v, omissao: float) -> float:
    v = omissao if v is None else v
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= DURACAO_MAX_S:
        raise ErroFerramenta(f"duracao_s tem de ser um número entre 0 e {DURACAO_MAX_S:g} s (deu {v!r})")
    return float(v)


def t_testar_placa(a: dict) -> str:
    """O que passou, falhou e não se testou (sem correr o firmware)."""
    from . import testar_placa

    alvo = _caminho(a["projeto"])
    _projeto(alvo)
    return testar_placa.do_projeto(alvo).texto(tudo=not a.get("resumo"))


def t_simular(a: dict):
    """Corre a placa e devolve o que se passou."""
    from . import testar

    alvo, work = _para_correr(a)
    dur = _duracao(a.get("duracao_s"), 3.0)
    listas = {k: a.get(k) or [] for k in ("inicio", "entradas", "tensoes", "avarias")}
    if mal := next((k for k, v in listas.items() if not isinstance(v, list) or not all(isinstance(x, str) for x in v)), None):
        raise ErroFerramenta(f"{mal} é uma lista de textos")
    diz: list[str] = []
    try:
        flash = None if a.get("sem_firmware") else testar.firmware_do_projeto(alvo, work=work, log=diz.append)
        r = testar.explorar(alvo, dur, flash, work=work, rapido=bool(a.get("rapido")), **listas)
    except testar.ErroCenario as e:
        raise ErroFerramenta(str(e))
    v = lambda x: "—" if x is None else f"{x:.3f} V".replace(".", ",")  # noqa: E731
    out = [f"Simulados {r['simulado_s']:g} s em {r['real_s']:g} s.".replace(".", ",", 2) if r["simulado_s"] else "A simulação não correu."]
    out += [f"Problema: {x}" for x in r["falhas"]] + [f"Nota: {x}" for x in [*(d for d in diz if d.startswith("Aviso")), *r["notas"]]]
    if r.get("mcu_parado"):
        out.append(f"No fim: {r['mcu_parado']}")
    if r.get("estado"):
        out.append("\nPeriféricos no fim:\n" + "\n".join(f"  {k}: {x}" for k, x in r["estado"].items()))
    if r.get("tensoes"):
        out.append("\nTensões (mínimo · máximo · no fim), vistas no fim de cada passo" + (" no ngspice:" if r.get("circuito_no_tempo") else " pela solução DC:") + "\n"
                   + "\n".join(f"  {k}: {v(d['min_v'])} · {v(d['max_v'])} · {v(d['fim_v'])}" for k, d in r["tensoes"].items()))
    texto = "\n".join(out) + "\n" + _registo(r["registo"])
    return [{"type": "text", "text": texto}, *_ecras(r)]


def t_escrever_cenarios(a: dict) -> str:
    """Valida e escreve o ficheiro de cenários ao lado do .pcb_sim."""
    from . import testar

    alvo = _caminho(a["projeto"])
    cfg, sch, pcb, fw, _ = _projeto(alvo)
    if not cfg.caminho or not Path(cfg.caminho).exists():
        raise ErroFerramenta("este projeto ainda não tem .pcb_sim: cria-o primeiro com criar_pcb_sim")
    ps = Path(cfg.caminho).resolve()
    destino = ps.with_name(f"{ps.stem}.cenarios.toml")
    if not destino.exists() and (ps.parent / "cenarios.toml").exists():
        destino = ps.parent / "cenarios.toml"
    _fora_das_origens(destino, sch.parent, pcb.parent if pcb else None, fw)
    if destino.exists() and not a.get("substituir"):
        raise ErroFerramenta(f"{destino} já existe. Lê-o antes (vem a seguir) e passa substituir = true com o ficheiro completo, para não perder "
                             f"o que lá está.\n\n```toml\n{destino.read_text(encoding='utf-8')}```")
    conteudo = a["conteudo"] if a["conteudo"].endswith("\n") else a["conteudo"] + "\n"
    tmp = destino.with_name(f".{destino.name}.tmp")
    try:
        tmp.write_text(conteudo, encoding="utf-8")
        f = testar.ler(tmp)
        if f.projeto != ps:
            raise testar.ErroCenario(f"projeto tem de ser \"{ps.name}\"")
        os.replace(tmp, destino)
    except testar.ErroCenario as e:
        raise ErroFerramenta(f"não escrevi os cenários: {str(e).replace(tmp.name, destino.name)}")
    finally:
        tmp.unlink(missing_ok=True)
    return f"Escrito {destino} com {len(f.cenarios)} cenário(s): {', '.join(c.nome for c in f.cenarios)}. Corre-os com correr_cenarios."


def t_correr_cenarios(a: dict) -> str:
    """Corre os cenários do projeto e diz quais passam."""
    from . import testar

    alvo, work = _para_correr(a)
    diz: list[str] = []
    try:
        f = testar.ler(testar.ficheiro_do_projeto(alvo))
        quero = testar.escolher(f, [a["cenario"]] if a.get("cenario") else None)
        flash = testar.firmware_do_projeto(f.projeto, work=work, log=diz.append) if any(c.simula for c in quero) else None
        rs = testar.correr_todos(f.projeto, quero, flash, work=work, rapido=bool(a.get("rapido")))
    except testar.ErroCenario as e:
        raise ErroFerramenta(str(e))
    out = [f"{sum(r['passou'] for r in rs)} de {len(rs)} cenário(s) passaram ({f.caminho})."] + [x for x in diz if x.startswith("Aviso")]
    for r in rs:
        out.append(f"\n{'PASSOU' if r['passou'] else 'FALHOU'}: {r['nome']} ({r['simulado_s']:g} s simulados)".replace(".", ","))
        out += [f"  problema: {x}" for x in r["falhas"]]
        out += [f"  {'certo' if e['passou'] else 'errado'}: {e['texto']}" + (f" ({e['porque']})" if e["porque"] else "") for e in r["esperas"]]
        out += [f"  nota: {x}" for x in r["notas"]]
        if not r["passou"] and (reg := _registo(r["registo"], 60)):
            out.append(reg)
    return "\n".join(out)


_P = lambda d: {"type": "string", "description": d}  # noqa: E731
_REFS = lambda d: {"type": "array", "items": {"type": "string"}, "description": d}  # noqa: E731
_TRES = lambda d: {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3, "description": d}  # noqa: E731

_MODELO3D = {
    "projeto": _P("O .pcb_sim"),
    "para": _P("Referência da peça (ex.: C3); vale para todas as peças com o mesmo footprint"),
    "medidas": {"type": "object", "description": "Medidas do corpo em mm, cada uma com a página: largura_mm (X do footprint), comprimento_mm "
                "(Y do footprint) e altura_mm (acima da placa, com a peça montada). Só as que a datasheet traz. Numa peça que já "
                "tem modelo, só altura_mm.",
                "properties": {k: {"type": "object", "properties": {"valor": {"type": "number"}, "pagina": {"type": "integer"}},
                                   "required": ["valor", "pagina"]} for k in ("largura_mm", "comprimento_mm", "altura_mm")},
                "additionalProperties": False},
    "datasheet": _P("Endereço da datasheet, ou o MPN com que a leste"),
    "forma": {"type": "string", "enum": ["caixa", "cilindro"], "description": "Se a do footprint não serve (opcional)"},
}

FERRAMENTAS = {
    "testar_placa": (
        t_testar_placa,
        "Testa a placa sem correr o firmware: cobre, tensões contra os máximos das fichas, correntes, calor, LEDs e relés, pinos de "
        "arranque. Cada prova passou, falhou, está por ver ou NÃO FOI TESTADA (com o motivo e o que falta), com a conta de onde vem o "
        "valor. Diz sempre ao utilizador o que ficou por testar.",
        {"projeto": _P("Pasta do projeto ou .pcb_sim"),
         "resumo": {"type": "boolean", "description": "Não lista as provas que passaram, só as conta (por omissão, lista)"}},
        ["projeto"],
    ),
    "simular": (
        t_simular,
        "Compila o firmware e corre a placa uns segundos, com o relógio determinístico, sem a janela. Devolve a porta série e os "
        "periféricos com os instantes, o estado no fim, a imagem do ecrã I2C, as tensões pedidas e porque é que o MCU parou, se parou. "
        "Serve para ver o que o firmware faz antes de escrever cenários. A primeira compilação pode levar minutos.",
        {"projeto": _P("Pasta do projeto ou .pcb_sim"),
         "duracao_s": {"type": "number", "description": "Segundos a simular (por omissão 3, no máximo 60)"},
         "inicio": _REFS('Estado antes de ligar a placa, ex.: ["J3.1=2.5", "SW2=1"]'),
         "entradas": _REFS('O que muda a meio, REF=valor@segundos, ex.: ["SW2=1@1", "SW2=0@1.5"]'),
         "tensoes": _REFS('Nets de que queres o mínimo, o máximo e o valor no fim, ex.: ["+3V3", "EN"]'),
         "avarias": _REFS('Estraga uma cópia da placa antes de a correr, ex.: ["cortar +3V3", "curto U1.3 U1.4", "valor R1 = 10", "tensao J1 = 24"]'),
         "sem_firmware": {"type": "boolean", "description": "Só o circuito: os pinos do MCU mudam com as entradas (ex.: \"U1.GPIO5=1@1\")"},
         "rapido": {"type": "boolean", "description": "Sem icount: mais rápido, mas os instantes podem mudar entre corridas"}},
        ["projeto"],
    ),
    "escrever_cenarios": (
        t_escrever_cenarios,
        "Valida e escreve os cenários do projeto (<projeto>.cenarios.toml, ao lado do .pcb_sim): como a placa arranca, o que muda a meio "
        "e o que se espera ver. O formato vem da ferramenta `formato` com assunto = \"cenarios\". Nunca escreve na pasta do KiCad nem na do firmware.",
        {"projeto": _P("O .pcb_sim"), "conteudo": _P("O ficheiro completo, em TOML"),
         "substituir": {"type": "boolean", "description": "Reescreve o ficheiro se já existir (por omissão, não)"}},
        ["projeto", "conteudo"],
    ),
    "correr_cenarios": (
        t_correr_cenarios,
        "Corre os cenários do projeto com o firmware e as ligações do cobre e diz quais passam, o que se esperava e o que se viu. "
        "Dos que falham, traz também o registo.",
        {"projeto": _P("Pasta do projeto ou .pcb_sim"), "cenario": _P("Só os que têm este texto no nome (opcional)"),
         "rapido": {"type": "boolean", "description": "Sem icount: mais rápido, mas os instantes podem mudar entre corridas"}},
        ["projeto"],
    ),
    "formato": (t_formato, "Formato do ficheiro .pcb_sim, das fichas de peças [[peca]] e das fichas de periféricos [[periferico]], com um exemplo; com assunto = \"cenarios\", o dos ficheiros de cenários. Lê uma vez antes de escrever.",
                {"assunto": {"type": "string", "enum": ["projeto", "cenarios"], "description": "O que vais escrever (por omissão, projeto)"}}, []),
    "listar_perifericos": (
        t_listar_perifericos,
        "Catálogo de periféricos externos (fontes de bancada, USB, baterias, botões, potenciómetros, LEDs, ecrãs e sensores I2C...), "
        "por categoria, com o id a usar em `predefinicao` num [[externo]] e os parâmetros de cada ficha.",
        {"projeto": _P("Pasta do projeto ou .pcb_sim, para incluir as fichas do projeto (opcional)")},
        [],
    ),
    "procurar_componente": (
        t_procurar_componente,
        "Procura no índice local de componentes e datasheets (peças dos projetos abertos, com MPN, fabricante, descrição, "
        "ficha do pcbsim e o texto das datasheets já descarregadas). Com `projeto`, junta as peças desse projeto e, sem "
        "texto, lista-as. Com `mpn` e `texto`, procura só na datasheet desse componente (diz em que páginas).",
        {"texto": _P("Palavras a procurar (todas na mesma página), ex.: \"dropout voltage\" ou \"AMS1117\""),
         "mpn": _P("MPN de um componente (opcional)"),
         "projeto": _P("Pasta do projeto ou .pcb_sim (opcional)")},
        [],
    ),
    "ler_datasheet": (
        t_ler_datasheet,
        "Lê páginas da datasheet de um componente (texto extraído do PDF). Descarrega o PDF do campo Datasheet do "
        "esquemático na primeira vez e guarda-o em ~/.pcbsim/componentes. Se o esquemático não tiver o endereço, "
        "dá `url` (de um PDF do fabricante) ou `ficheiro` (PDF já descarregado). Máx. 20 páginas por leitura.",
        {"mpn": _P("MPN (ou valor) do componente, ex.: \"AMS1117-3.3\""),
         "paginas": _P("Páginas, ex.: \"1-3,7\" (por omissão, 1-3)"),
         "url": _P("Endereço http(s) do PDF, se o esquemático não o tiver (opcional)"),
         "ficheiro": _P("Caminho de um PDF local (opcional)")},
        ["mpn"],
    ),
    "guardar_ficha": (
        t_guardar_ficha,
        "Guarda uma ficha de peça [[peca]] (de uma peça que a biblioteca não reconhece, ou para dar um modelo SPICE a "
        "uma que o pcbsim reconhece sem modelo: id próprio, reconhecer pelo MPN e prioridade maior) ou uma ficha térmica [[termico]] "
        "na biblioteca, para valer nas próximas placas em vez de ficar só neste .pcb_sim. Valida-a antes (id, tipo, "
        "reconhecer, expressões regulares) e diz que componentes do projeto passam a usá-la. Por omissão fica na "
        "biblioteca do utilizador (~/.pcbsim/biblioteca/); com biblioteca = \"projeto\", ao lado do .pcb_sim.",
        {"tipo": {"type": "string", "enum": ["peca", "termico"], "description": "Que ficha é"},
         "conteudo": _P("Uma só [[peca]] ou [[termico]] em TOML, no formato da ferramenta `formato`, com datasheet/fonte e a página de cada valor"),
         "projeto": _P("Pasta do projeto ou .pcb_sim: diz que peças a usam (obrigatório com biblioteca = \"projeto\")"),
         "biblioteca": {"type": "string", "enum": ["utilizador", "projeto"], "description": "Onde guardar (por omissão, utilizador)"},
         "substituir": {"type": "boolean", "description": "Troca uma ficha com o mesmo id já guardada (por omissão, não)"},
         "modelo_spice": _P("Texto do modelo SPICE (.subckt ou .model) da peça, para o ngspice: fica em "
                            "modelos/<id>.lib ao lado da ficha, que tem de ter [peca.spice] com ficheiro = "
                            "\"modelos/<id>.lib\", modelo, elemento e pinos. É validado no ngspice antes de guardar.")},
        ["tipo", "conteudo"],
    ),
    "modelos_spice_em_falta": (
        t_modelos_spice_em_falta,
        "Peças da placa que ficam fora da netlist SPICE (osciloscópio analógico, co-simulação com o ngspice), com o "
        "porquê, a ficha que as reconhece, o MPN/datasheet e cada pino com a net. Termina com os passos para lhes dar "
        "um modelo (datasheet → modelo do fabricante ou comportamental → guardar_ficha com modelo_spice).",
        {"projeto": _P("Pasta do projeto ou .pcb_sim")},
        ["projeto"],
    ),
    "modelos3d_em_falta": (
        t_modelos3d_em_falta,
        "Peças da placa que ficam sem modelo 3D na janela (o footprint não indica nenhum, ou o que indica não existe), "
        "com o footprint e o MPN de cada uma, e de onde vem o modelo das outras (KiCad, biblioteca oficial, associado à mão).",
        {"projeto": _P("Pasta do projeto ou .pcb_sim")},
        ["projeto"],
    ),
    "associar_modelo3d": (
        t_associar_modelo3d,
        "Junta um modelo 3D STEP ou VRML (ficheiro local ou endereço http(s) direto para o ficheiro) à biblioteca de modelos "
        "e associa-o a um footprint (`para` uma referência usa o footprint dela), a um MPN ou, só na biblioteca do projeto, "
        "a uma referência. Por omissão fica na biblioteca do utilizador e vale para todas as placas. Uma associação ganha "
        "ao modelo que o footprint do KiCad indica. Não substitui uma associação que já exista sem substituir = true.",
        {"ficheiro": _P("Caminho do .step/.stp/.wrl, ou endereço http(s) do ficheiro"),
         "projeto": _P("Pasta do projeto ou .pcb_sim (precisa dele com para, ref ou biblioteca = \"projeto\")"),
         "para": _P("Referência de um componente (ex.: K1): associa ao footprint dele"),
         "footprint": _P("Footprint, ex.: \"Relay_THT:Relay_SPDT_Finder_36.11\" (sem a biblioteca vale para todas)"),
         "mpn": _P("MPN: vale para todas as peças com esse MPN"),
         "ref": _P("Referência: só esse componente deste projeto (fica na biblioteca do projeto)"),
         "biblioteca": {"type": "string", "enum": ["utilizador", "projeto"], "description": "Onde guardar (por omissão, utilizador)"},
         "offset_mm": _TRES("Deslocamento [x, y, z] em mm, como no KiCad"),
         "rotacao_graus": _TRES("Rotação [x, y, z] em graus, como no KiCad"),
         "escala": {"type": ["number", "array"], "items": {"type": "number"}, "description": "Escala: um número ou [x, y, z]"},
         "substituir": {"type": "boolean", "description": "Troca o modelo já associado à mesma chave (por omissão, não)"}},
        ["ficheiro"],
    ),
    "propor_modelo3d": (
        t_propor_modelo3d,
        "Prepara o modelo 3D de uma peça que não tem nenhum (ou só um criado pelo pcbsim) com as medidas lidas na datasheet, cada uma com "
        "a página, ou só a altura de uma peça que já tem modelo. Não grava nada: devolve as medidas para mostrares ao utilizador e um código.",
        _MODELO3D,
        ["projeto", "para", "medidas", "datasheet"],
    ),
    "guardar_modelo3d": (
        t_guardar_modelo3d,
        "Grava uma proposta do propor_modelo3d na biblioteca do projeto, ao lado do .pcb_sim. Só depois de o utilizador ter visto e "
        "confirmado as medidas: passa os mesmos argumentos e o código da proposta.",
        {**_MODELO3D, "codigo": _P("O código que o propor_modelo3d devolveu")},
        ["projeto", "para", "medidas", "datasheet", "codigo"],
    ),
    "medir": (
        t_medir,
        "Multímetro na placa (solução DC pelo cobre, sem correr o firmware). Modos: v (tensão entre as pontas, com a "
        "placa alimentada e os GPIOs no nível dado), a (corrente numa peça), ohm, continuidade e diodo (com a placa sem "
        "energia, como um multímetro real). As pontas são um pino (\"R1.1\", \"U1.25\") ou uma net (\"+3V3\"); a preta "
        "fica na massa se não for dada.",
        {"projeto": _P("Pasta do projeto ou .pcb_sim"),
         "modo": {"type": "string", "enum": ["v", "a", "ohm", "continuidade", "diodo"], "description": "Escala (por omissão, v)"},
         "vermelha": _P("Ponta vermelha: REF.pino ou net"),
         "preta": _P("Ponta preta: REF.pino ou net (por omissão, GND)"),
         "ref": _P("Modo a: a peça onde se mede a corrente, ex.: K1"),
         "gpios": {"type": "object", "additionalProperties": {"type": "string", "enum": ["0", "1", "z"]},
                   "description": "Nível de cada GPIO para v e a, ex.: {\"2\": \"1\"}, ou {\"PA5\": \"1\"} num STM32 (os outros ficam em entrada)"},
         "fechados": _REFS("Botões premidos e interruptores ligados (refs)"),
         "abertos": _REFS("Interruptores desligados (refs); os que estão em série na alimentação começam ligados")},
        ["projeto"],
    ),
    "netlist_spice": (
        t_netlist_spice,
        "Netlist SPICE da placa a partir das ligações do cobre (as da simulação), com os campos Sim.* do KiCad, os "
        "modelos dos fabricantes das fichas ([peca.spice]) ou o modelo pelo tipo da ficha. Diz que peças ficam de fora "
        "por falta de modelo. Com `analise` (ex.: \"op\") corre-a no ngspice do pcbsim.",
        {"projeto": _P("Pasta do projeto ou .pcb_sim"),
         "gpios": {"type": "object", "additionalProperties": {"type": "string", "enum": ["0", "1", "z"]},
                   "description": "Nível de cada GPIO de saída, ex.: {\"2\": \"1\"}"},
         "fechados": _REFS("Botões/interruptores fechados (refs)"),
         "abertos": _REFS("Interruptores abertos (refs); os que estão em série na alimentação começam fechados"),
         "analise": {"type": "string", "description": "Análise do ngspice, ex.: \"op\" ou \"tran 10u 5m\""}},
        ["projeto"],
    ),
    "temperaturas": (
        t_temperaturas,
        "Câmara térmica: temperatura de cada peça em regime permanente (T = ambiente + P·θJA, com a potência da solução DC "
        "pelo cobre e as fichas térmicas por encapsulamento), com avisos acima da temperatura ou potência máxima. As peças "
        "que dissipam sem ficha térmica precisam de uma [[termico]] (formato em biblioteca/termicos/LEIA-ME.md).",
        {"projeto": _P("Pasta do projeto ou .pcb_sim"),
         "ambiente_c": {"type": "number", "description": "Temperatura ambiente (°C, por omissão 25)"},
         "gpios": {"type": "object", "additionalProperties": {"type": "string", "enum": ["0", "1", "z"]},
                   "description": "Nível de cada GPIO, ex.: {\"21\": \"0\"} (os outros ficam em entrada)"}},
        ["projeto"],
    ),
    "inspecionar_placa": (
        t_inspecionar_placa,
        "Mostra a placa de uma pasta de projeto KiCad (ou de um .pcb_sim): MCU e GPIOs, alimentação, conectores com o GPIO de cada pino, "
        "periféricos externos que o pcbsim encontrou, peças que a biblioteca não reconhece (com pinos e nets) e avisos.",
        {"projeto": _P("Pasta do projeto (com o .kicad_sch, .kicad_pcb e o firmware) ou ficheiro .pcb_sim")},
        ["projeto"],
    ),
    "pinos_firmware": (
        t_pinos_firmware,
        "O que o firmware faz com cada GPIO, lido no código-fonte (pinMode, digitalRead/Write, analogRead, interrupções, "
        "gpio_config, PWM, I2C/SPI/UART/TWAI), com o ficheiro e a linha, e o que está nesse GPIO na simulação. Usa-o para "
        "escolher o tipo de cada [[externo]] (entrada, sinal, analogico...): o pcbsim só vê o cobre e não sabe a direção.",
        {"projeto": _P("Pasta do projeto ou .pcb_sim"),
         "firmware": _P("Pasta do firmware, se não for a do projeto (opcional)")},
        ["projeto"],
    ),
    "criar_pcb_sim": (
        t_criar_pcb_sim,
        "Cria o .pcb_sim com o que o pcbsim encontra sozinho (ponto de partida para ajustar). Por omissão fica no espaço de "
        "trabalho do pcbsim (~/Documents/pcbsim-placas/<id>/, aparece no Início), nunca na pasta do KiCad nem na do "
        "firmware; com `destino`, onde se pedir.",
        {"projeto": _P("Pasta do projeto KiCad (só é lida)"), "nome": _P("Nome do projeto de simulação (opcional)"),
         "destino": _P("Ficheiro .pcb_sim ou pasta onde o escrever (opcional; por omissão, o espaço de trabalho)"),
         "substituir": {"type": "boolean", "description": "Reescreve se já existir (por omissão, não)"}},
        ["projeto"],
    ),
    "ler_pcb_sim": (
        t_ler_pcb_sim,
        "Lê um .pcb_sim (ou o da pasta) e mostra o texto e o ambiente que dá, com erros e avisos.",
        {"caminho": _P("Ficheiro .pcb_sim ou pasta do projeto")},
        ["caminho"],
    ),
    "validar_pcb_sim": (
        t_validar_pcb_sim,
        "Valida um .pcb_sim já escrito, sem o mudar.",
        {"caminho": _P("Ficheiro .pcb_sim ou pasta do projeto")},
        ["caminho"],
    ),
    "escrever_pcb_sim": (
        t_escrever_pcb_sim,
        "Valida e escreve um .pcb_sim completo. Os caminhos dentro do ficheiro são relativos à pasta dele. "
        "Devolve o ambiente que dá. Com erros não escreve (corrige e volta a escrever). Nunca escreve dentro da pasta "
        "do KiCad nem na do firmware.",
        {"caminho": _P("Onde escrever (tem de acabar em .pcb_sim)"), "conteudo": _P("O ficheiro completo, em TOML"),
         "apenas_validar": {"type": "boolean", "description": "Só valida, não escreve"},
         "substituir": {"type": "boolean", "description": "Reescreve se já existir (por omissão, sim)"},
         "forcar": {"type": "boolean", "description": "Grava mesmo com erros (por omissão, não: com erros não escreve)"}},
        ["caminho", "conteudo"],
    ),
}


# ---------------------------------------------------------------------------
# Protocolo


def _lista() -> list[dict]:
    out = []
    for nome, (_, desc, props, req) in FERRAMENTAS.items():
        out.append({
            "name": nome, "description": desc,
            "inputSchema": {"type": "object", "properties": props, "required": req, "additionalProperties": False},
        })
    return out


def _erro(mid, codigo: int, mensagem: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": codigo, "message": mensagem}}


def _argumentos(nome: str, args) -> dict:
    """Confere os argumentos com o esquema da ferramenta (o cliente pode não o fazer)."""
    if not isinstance(args, dict):
        raise ErroFerramenta("os argumentos têm de ser um objeto JSON")
    _, _, props, req = FERRAMENTAS[nome]
    desconhecidos = [k for k in args if k not in props]
    if desconhecidos:
        raise ErroFerramenta(f"argumento desconhecido: {', '.join(desconhecidos)} ({nome} aceita: {', '.join(props) or 'nenhum'})")
    faltam = [k for k in req if args.get(k) is None]
    if faltam:
        raise ErroFerramenta(f"falta o argumento {', '.join(faltam)}")
    return args


def tratar(msg) -> dict | None:
    """Uma mensagem JSON-RPC -> resposta (None para notificações)."""
    if not isinstance(msg, dict):
        return _erro(None, -32600, "pedido inválido: tem de ser um objeto JSON")
    metodo, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return None
    ok = lambda r: {"jsonrpc": "2.0", "id": mid, "result": r}  # noqa: E731
    params = msg.get("params")
    if params is not None and not isinstance(params, dict):
        return _erro(mid, -32602, "params tem de ser um objeto JSON")
    if metodo == "initialize":
        pedida = (params or {}).get("protocolVersion")
        return ok({
            "protocolVersion": pedida if pedida in VERSOES else VERSOES[1],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "pcbsim", "version": __version__},
            "instructions": INSTRUCOES,
        })
    if metodo == "ping":
        return ok({})
    if metodo == "tools/list":
        return ok({"tools": _lista()})
    if metodo == "tools/call":
        p = params or {}
        nome = p.get("name")
        f = FERRAMENTAS.get(nome) if isinstance(nome, str) else None
        if f is None:
            return _erro(mid, -32602, f"ferramenta desconhecida: {nome}")
        from .firmware import FirmwareError
        from .qemu import QemuError
        from .sexpr import SExprError
        from .spice import ErroSpice

        try:
            texto, erro = f[0](_argumentos(nome, p.get("arguments") or {})), False
        except (ErroFerramenta, projeto_sim.ErroPcbSim, kicad.KicadError, ErroSpice, SExprError, FirmwareError, QemuError) as e:
            texto, erro = f"Erro: {e}", True
        except SystemExit as e:  # as funções do cli param com SystemExit("mensagem"): nunca sair do servidor
            texto, erro = f"Erro: {e.code}", True
        except Exception:  # a IA tem de ver o que falhou para o poder contornar
            texto, erro = "Erro inesperado no pcbsim:\n" + traceback.format_exc(limit=6), True
        return ok({"content": texto if isinstance(texto, list) else [{"type": "text", "text": texto}], "isError": erro})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"método desconhecido: {metodo}"}}


def servir(entrada=None, saida=None) -> int:
    """Lê pedidos do stdin e responde no stdout. O resto (kicad-cli, prints) vai para o stderr."""
    if saida is None:
        fd = os.dup(1)
        os.dup2(2, 1)  # nada de texto solto no canal do protocolo
        sys.stdout = sys.stderr
        saida = os.fdopen(fd, "w", encoding="utf-8", buffering=1)
    entrada = entrada or sys.stdin
    for linha in entrada:
        linha = linha.strip()
        if not linha:
            continue
        try:
            msg = json.loads(linha)
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "JSON inválido"}}
        else:
            try:
                if isinstance(msg, list):  # lotes (versões antigas do protocolo)
                    resp = [r for r in (tratar(m) for m in msg) if r is not None] or None
                else:
                    resp = tratar(msg)
            except Exception as e:  # noqa: BLE001 — um pedido estranho nunca derruba o servidor
                mid = msg.get("id") if isinstance(msg, dict) else None
                resp = _erro(mid, -32603, f"erro interno do pcbsim: {type(e).__name__}: {e}")
        if resp is not None:
            saida.write(json.dumps(resp, ensure_ascii=False) + "\n")
            saida.flush()
    return 0


# ---------------------------------------------------------------------------
# Instalação no Claude Desktop


def config_claude_desktop() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", "")) / "Claude" / "claude_desktop_config.json"
    return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"


def comando() -> dict:
    """A entrada de mcpServers que arranca este pcbsim (o Python que está a correr: o do venv ou o da app)."""
    return {"command": sys.executable, "args": ["-m", "pcbsim", "mcp"]}


def _translocada() -> bool:
    """A app aberta numa cópia temporária do macOS (App Translocation): o caminho desaparece."""
    return "/AppTranslocation/" in sys.executable


def _ler_config(caminho: Path) -> tuple[dict, str | None]:
    if not caminho.exists():
        return {}, None
    texto = caminho.read_text(encoding="utf-8")
    try:
        doc = json.loads(texto) if texto.strip() else {}
    except json.JSONDecodeError as e:
        raise ErroFerramenta(f"{caminho} não é JSON válido ({e}); corrige-o à mão antes de instalar") from e
    if not isinstance(doc, dict) or not isinstance(doc.get("mcpServers", {}), dict):
        raise ErroFerramenta(f"{caminho} não tem o formato esperado (um objeto com mcpServers)")
    return doc, texto


def estado_claude_desktop(caminho: Path | None = None) -> dict:
    """Se o Claude Desktop já arranca o pcbsim, e se é este (só lê a configuração)."""
    caminho = caminho or config_claude_desktop()
    este = comando()
    out = {"config": str(caminho), "existe": caminho.exists(), "ligado": False, "igual": False, "atual": None,
           "este": este, "problema": None}
    try:
        doc, _ = _ler_config(caminho)
    except ErroFerramenta as e:
        out["problema"] = str(e)
        return out
    atual = doc.get("mcpServers", {}).get("pcbsim")
    out.update(ligado=atual is not None, atual=atual, igual=atual == este)
    if _translocada():
        out["problema"] = ("A app está a correr numa cópia temporária do macOS (App Translocation). Move o NeoSim.app "
                           "para a pasta Aplicações e abre-o de lá antes de o ligar ao Claude Desktop.")
    elif isinstance(atual, dict) and atual.get("command") and not Path(str(atual["command"])).exists():
        out["problema"] = f"O Claude Desktop arranca o NeoSim com {atual['command']}, que já não existe."
    return out


def instalar_com_copia(caminho: Path | None = None) -> tuple[Path, Path | None]:
    """Acrescenta (ou atualiza) o pcbsim em mcpServers, sem mexer no resto.

    Antes de escrever, guarda a configuração que lá estava: `<nome>.antes-do-pcbsim` só da
    primeira vez (a de antes do pcbsim) e `<nome>.<data-hora>` de cada vez. Devolve
    (configuração, cópia datada ou None se não havia configuração)."""
    from datetime import datetime

    if _translocada():
        raise ErroFerramenta("a app está a correr numa cópia temporária do macOS (App Translocation): move o NeoSim.app "
                             "para Aplicações e abre-o de lá; senão o Claude Desktop fica a apontar para um caminho que desaparece")
    caminho = caminho or config_claude_desktop()
    doc, texto = _ler_config(caminho)
    copia = None
    if texto is not None:
        primeira = caminho.with_name(caminho.name + ".antes-do-pcbsim")
        if not primeira.exists():  # só da primeira vez: a cópia é a configuração antes do pcbsim
            primeira.write_text(texto, encoding="utf-8")
        copia = caminho.with_name(f"{caminho.name}.{datetime.now():%Y%m%d-%H%M%S}")
        copia.write_text(texto, encoding="utf-8")
    doc.setdefault("mcpServers", {})["pcbsim"] = comando()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_name(caminho.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, caminho)
    return caminho, copia


def instalar(caminho: Path | None = None) -> Path:
    """Acrescenta (ou atualiza) o pcbsim em mcpServers, sem mexer no resto (com cópias)."""
    return instalar_com_copia(caminho)[0]
