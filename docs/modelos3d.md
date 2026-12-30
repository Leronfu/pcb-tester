# Modelos 3D

A vista 3D usa, para cada componente, o primeiro modelo que encontrar por esta ordem:

1. **Associação à mão** num `modelos3d.toml` (ver abaixo): na biblioteca do projeto,
   `<pasta do .pcb_sim>/pcbsim-biblioteca/modelos3d/`, e na do utilizador,
   `~/.pcbsim/biblioteca/modelos3d/`. Ganha ao modelo que o footprint indica.
2. **O modelo do footprint do KiCad** (STEP ou WRL), procurado:
   1. na pasta do projeto (`${KIPRJMOD}`) ou na variável de ambiente com o mesmo nome;
   2. na instalação do KiCad (ou nas variáveis `KICADn_3DMODEL_DIR`);
   3. na cache `~/.pcbsim/modelos3d`;
   4. na biblioteca oficial do KiCad (só STEP), descarregada uma vez para a cache. Se a
      rede falhar, volta a tentar ao fim de 5 minutos. Um modelo que ela não tem conta
      como em falta e só volta a ser pedido com `pcbsim modelos3d <projeto> --descarregar`.
3. **Um modelo criado pelo pcbsim** ao gerar o `.pcb_sim` (ver abaixo). É o último
   recurso: qualquer outro modelo lhe ganha, mesmo que apareça mais tarde.
4. Sem modelo, a peça fica com uma **forma simples** gerada pelo tipo (resistência,
   condensador, CI, conector...), com o tamanho do footprint.

O código está em `src/pcbsim/modelos3d.py`. O STEP é lido na própria janela com o
occt-import-js (`ui/occt-worker.js`).

## Modelos criados ao gerar o `.pcb_sim`

O `pcbsim criar`, a importação no Início e a ferramenta MCP `criar_pcb_sim` criam um
modelo para cada footprint que fica sem nenhum: uma caixa ou um cilindro em pé. Não é
preciso IA.

- A largura, o comprimento e a posição vêm do corpo do footprint (camada Fab). Sem Fab,
  vêm do courtyard ou dos pads, e ficam também como supostos.
- É um cilindro quando o corpo desenhado no footprint é um círculo, ou quando o nome é o
  de uma peça redonda (`CP_Radial`, `CP_Elec`, `LED_D5.0mm`). O resto é uma caixa. O
  desenho muda com o tipo de peça (pinos num header, parafusos num borne, blindagem num
  módulo), sempre dentro das mesmas medidas.
- A **altura é sempre suposta** até alguém a confirmar. Sai do nome do footprint, quando
  ele traz medidas (`..._H8mm`, `RV_Disc_D12mm...`), ou da mediana dos modelos oficiais do
  KiCad dessa biblioteca. É só uma ajuda: noutros 432 modelos oficiais, cerca de dois terços
  tinham a altura a menos de 35 % da suposta e 6 % tinham o dobro ou mais. O resumo da
  geração lista as alturas supostas.
- Uma peça com modelo na biblioteca oficial do KiCad ainda por descarregar não conta
  como em falta. Muitos footprints oficiais apontam para um modelo que a biblioteca não
  tem, por isso a geração pergunta-lhe quais existem (só pergunta, não descarrega nada).
  A resposta fica na cache, num ficheiro `.nao-existe`.
- Sem rede, essas peças ficam para depois e o resumo diz quais são. Volta a tentar com
  `pcbsim modelos3d <projeto> --criar`.
- Um footprint sem pads (logótipo, desenho) não ganha modelo.
- Os ficheiros ficam ao lado do `.pcb_sim`, em `pcbsim-biblioteca/modelos3d/`. Se o
  `.pcb_sim` estiver dentro da pasta do KiCad ou da do firmware, não se cria nenhum.
- Servem para ver e para medir folgas. Não mudam a simulação, o cobre nem o passa/falha.

Gerar outra vez mantém os modelos importados e as medidas confirmadas. Num projeto que já
existe, `pcbsim modelos3d <projeto> --criar` faz o mesmo.

### Confirmar as medidas

- **Na janela**: na lista dos modelos em falta e criados, escreve a altura e carrega em
  **Confirmar altura**.
- **No terminal**: `--altura`, `--largura` e `--comprimento` em mm, com `--para REF`, e
  `--fonte` para dizer de onde vêm. `--forma caixa|cilindro` muda a forma.

  ```sh
  pcbsim modelos3d ~/Documents/pcbsim-placas/minha-placa --para C3 --altura 12,5 --fonte "datasheet, p. 3"
  ```
- **No ficheiro**: muda o valor no `modelos3d.toml` e corre `--criar`. Um valor mudado à
  mão conta como confirmado. Se o valor suposto estava certo, tira o nome dele de `supostas`.
- **Com a IA**: ela lê as medidas na datasheet e propõe-nas com a página de cada uma
  (`propor_modelo3d`, que não grava nada). Só depois de a pessoa as confirmar é que as
  grava (`guardar_modelo3d`, com o código da proposta).

Uma medida confirmada vale para todas as peças com o mesmo footprint. Numa peça que já tem
modelo do KiCad ou importado, só se confirma a altura. Em Python, depois de
`modelos3d.aplicar`, cada componente da placa traz `altura` e `altura_estado`
(`"confirmada"` ou `"suposta"`).

### Juntar outra origem de modelos

`criar_modelos3d.PASSOS` é a ordem em que se procura um modelo para as peças que o KiCad
não tem. Cada passo recebe as que os anteriores deixaram sem modelo; o último é
`criar_simples`.

## Peças sem modelo

Na janela, o canto inferior direito mostra `Modelos 3D: 57 de 59 peças, 2 sem
modelo`. Carregar em **2 sem modelo** abre a lista, com uma linha por footprint. As
peças com um modelo criado também lá estão, para lhes importar um STEP.

- Carregar numa linha centra a vista na peça.
- **Importar STEP…** abre o diálogo de ficheiros. O modelo escolhido é copiado para a
  biblioteca do utilizador e fica associado ao footprint, nesta placa e em todas as
  outras que o usem. As peças com esse footprint passam logo a mostrá-lo.

No terminal:

```sh
pcbsim modelos3d ~/Documents/pcbsim-placas/minha-placa
pcbsim modelos3d ~/Documents/pcbsim-placas/minha-placa --descarregar
pcbsim modelos3d ~/Documents/pcbsim-placas/minha-placa --importar ~/Downloads/rele.step --para K1
```

- Sem opções, diz de onde vem o modelo de cada peça e quais ficam sem modelo.
- `--descarregar` experimenta já a biblioteca oficial do KiCad para as peças que
  ainda não estão na cache, incluindo os modelos que ela antes não tinha.
- `--importar` aceita um ficheiro ou um endereço http(s) direto para o ficheiro.
  Escolhe a chave com uma de:
  - `--para REF` (o footprint desse componente);
  - `--footprint`;
  - `--mpn`;
  - `--ref` (só esse componente, na biblioteca do projeto).
- `--biblioteca projeto` guarda o modelo na pasta do projeto em vez da do utilizador.
  Só funciona quando o projeto já tem o `.pcb_sim`; o pcbsim nunca escreve na pasta
  do KiCad.
- `--offset "x y z"` (mm), `--rotacao "x y z"` (graus) e `--escala` ajustam o modelo.
- `--substituir` troca um modelo já associado à mesma chave (para um criado pelo pcbsim
  não é preciso; uma altura confirmada passa para o modelo novo).

A IA tem as ferramentas MCP `modelos3d_em_falta` e `associar_modelo3d`, que fazem o
mesmo. Sem `substituir = true`, a IA não troca uma associação que já exista.

## Formato do `modelos3d.toml`

```toml
# Relé do exemplo reles-4-canais (STEP do fabricante)
[[modelo]]
footprint = "local_lib:RELAY_SRD-05VDC-SL-C"
ficheiro = "SRD-05VDC-SL-C-1a2b3c4d.step"
origem = "SRD-05VDC-SL-C.step"
rotacao_graus = [0.0, 0.0, 90.0]

[[modelo]]
mpn = "AMS1117-3.3"
ficheiro = "SOT-223-5e6f7a8b.step"

# Só no modelos3d.toml do projeto:
[[modelo]]
ref = "J3"
ficheiro = "borne-3-vias.wrl"
offset_mm = [0.0, -1.27, 0.0]
```

```toml
# Criado pelo pcbsim, com a altura por confirmar
[[modelo]]
footprint = "Capacitor_THT:CP_Radial_D10.0mm_P5.00mm"
ficheiro = "CP_Radial_D10.0mm_P5.00mm-0f1e2d3c.wrl"
origem = "criado pelo pcbsim"
forma = "cilindro"
largura_mm = 10.0
comprimento_mm = 10.0
altura_mm = 16.0
supostas = ["altura_mm"]
do_footprint = ["largura_mm", "comprimento_mm"]

# Só a altura de uma peça que já tem modelo
[[modelo]]
mpn = "SRD-05VDC-SL-C"
altura_mm = 15.5
```

(Os nomes dos ficheiros e os 8 carateres do SHA-256 são ilustrativos.)

| Campo | Obrigatório | O que é |
|---|---|---|
| `footprint`, `mpn` ou `ref` | um (e só um) | A que peças se aplica. Um `footprint` com a biblioteca (`Lib:Nome`) só vale para essa biblioteca; só com o nome vale para todas. O `mpn` compara-se sem espaços, sem maiúsculas/minúsculas e sem sufixos de embalagem (`#PBF`, `-TR`...). A `ref` só vale na biblioteca do projeto. |
| `ficheiro` | sim, exceto se a entrada só disser a altura | O modelo, `.step`, `.stp` ou `.wrl`, relativo à pasta do `modelos3d.toml` e dentro dela. |
| `offset_mm` | não | Deslocamento `[x, y, z]` em mm, como no KiCad. |
| `rotacao_graus` | não | Rotação `[x, y, z]` em graus, como no KiCad. |
| `escala` | não | Um número ou `[x, y, z]`. |
| `origem` | não | De onde veio o ficheiro (o pcbsim escreve o endereço ou o nome original). |
| `nome` | não | Nota livre. |
| `altura_mm` | não | Altura da peça acima da placa, em mm. Serve em qualquer entrada. Uma altura confirmada ganha a uma suposta. |
| `supostas` | não | Quais das medidas ninguém confirmou, ex.: `["altura_mm"]`. |
| `do_footprint` | não | Quais das medidas vêm do corpo do footprint: mudam com ele ao gerar outra vez. |
| `fonte_medidas` | não | De onde vêm as medidas confirmadas (datasheet e página). |
| `forma` | não | `caixa` ou `cilindro`: a entrada é um modelo criado pelo pcbsim. Precisa das três medidas. |
| `largura_mm`, `comprimento_mm` | com `forma` | Tamanho em X e em Y do footprint. Num cilindro são o diâmetro. |

Quando duas associações servem à mesma peça, ganha a do projeto. Dentro de cada
biblioteca, a referência ganha ao MPN e o MPN ganha ao footprint. Entradas com erros
não contam e aparecem no `pcbsim modelos3d`, no início do `pcbsim simular` e na
ferramenta `modelos3d_em_falta`.

O pcbsim acrescenta as entradas no fim do ficheiro sem mexer no resto, comentários
incluídos. Os ficheiros importados ficam com um pedaço do SHA-256 no nome
(ex.: `SRD-05VDC-SL-C-1a2b3c4d.step`), por isso um modelo novo nunca apaga outro.

### Acertar a posição

Um STEP do fabricante nem sempre tem a origem no mesmo sítio do footprint. Se o
modelo aparecer deslocado ou rodado, há duas formas de o acertar:

- mudar `offset_mm` e `rotacao_graus` no `modelos3d.toml` e reabrir a janela;
- voltar a importar com `--offset`/`--rotacao` e `--substituir`.

Os valores são os mesmos do diálogo de modelos 3D das propriedades do footprint no
KiCad.
