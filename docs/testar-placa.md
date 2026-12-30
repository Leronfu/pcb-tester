# Testar a placa: `pcbsim testar-placa`

Diz tudo o que se verificou na placa e, sobretudo, o que **não** se verificou. O `pcbsim validar` só mostra os
problemas: uma peça sem o máximo na ficha, ou que não se simula, não dá aviso nenhum e parece bem.

```sh
pcbsim testar-placa examples/reles-4-canais               # tudo, com as contas
pcbsim testar-placa placa.pcb_sim --resumo                # sem a lista das que passaram
pcbsim testar-placa placa.pcb_sim --cenarios              # compila o firmware e corre também os cenários
pcbsim testar-placa placa.pcb_sim --json resultado.json
pcbsim testar-placa placa.pcb_sim --comparar antes.json   # só o que mudou desde esse resultado
```

O código de saída é 1 se alguma prova falhou.

| Estado | |
|---|---|
| `falhou` | a placa não aguenta ou não funciona (o que o `validar` dá como erro) |
| `ver` | funciona, mas há alguma coisa a confirmar (o que o `validar` dá como aviso) |
| `nao_testado` | não se verificou: diz porquê e o que falta para se verificar |
| `passou` | verificou-se, com o valor, o limite e a conta |

O veredicto nunca diz que a placa está boa: diz quantas provas passaram e quantas ficaram por testar.

## Comparar duas versões da placa

Antes de mexer na placa, guarda o resultado. Depois da correção, compara:

```sh
pcbsim testar-placa placa.pcb_sim --json antes.json
pcbsim testar-placa placa.pcb_sim --comparar antes.json
```

Mostra o veredicto da versão atual e as diferenças. Para a lista toda, corre sem `--comparar`. O código de saída é o mesmo: 1 se
alguma prova falha agora. Com `--json`, o ficheiro leva também as diferenças em `comparacao` e pode ser o «antes» da vez seguinte.

| Grupo | |
|---|---|
| Pior | passava e agora falha, está a ver ou não se testa; ou estava a ver e falha; ou falhava e deixou de se testar; ou não se testava e há um problema |
| Resolvido | falhava ou estava a ver, e agora passa |
| Melhor | falhava e agora está a ver, ou não se testava e agora passa |
| Novo, Desapareceu | provas que só há numa das versões |
| Mesmo estado, outro valor | a partir de 2 % do limite, ou de 5 °C; as que mudaram menos só se contam |
| Cenários por correr | correram antes, e nesta versão ainda não: não se sabe se piorou |
| Continua por resolver | o que falha ou está a ver nas duas, sem mudar (não é uma diferença) |

- **Quando é a mesma prova:** a mesma área e o mesmo título. Os avisos com o mesmo título distinguem-se pelas peças e pela mensagem sem os
  valores, ou pela net. As não testadas comparam-se peça a peça. A entrada de um regulador que passou de `+24V` para `+12V` é a mesma prova.
- **Problemas que já não aparecem:** alguns só dão uma prova quando existem (uma ligação em falta, cobre sem net junto ao TS). Contam como
  resolvidos se a mesma verificação se voltou a fazer e a peça e a net ainda estão na placa. Se isso não se sabe, ficam em Desapareceu:
  confirma-os.
- **Referências:** se a R12 passa a R14, são duas peças diferentes. A comparação diz que peças só há numa das versões.
- **Versões do NeoSim:** o ficheiro leva uma impressão do código e das fichas do programa (`codigo`). Se não é a mesma, a comparação avisa, e um
  problema que aparece ou desaparece nunca conta como pior nem como resolvido. Para evitar isso, volta a testar a placa antiga com a versão atual.
- **Ficheiro do projeto:** as diferenças também podem vir do `.pcb_sim` (outra fonte, outra `tensao_v`). O resultado leva uma impressão do que lá
  está (`config`), e a comparação avisa quando não é a mesma.

### Na aba Testes

A janela guarda sozinha o último resultado de cada versão da placa. Uma versão é o que está gravado no esquemático e na `.kicad_pcb`: gravar no
KiCad faz outra, e desfazer a mudança volta à que era. Quando a placa muda, a aba abre em **O que mudou**; em **Tudo** está a lista inteira.

- **Com que versão compara:** com a que estava quando abriste o projeto, para as correções de uma sessão se irem juntando. Se a placa já mudou
  com o NeoSim fechado, com a última que ele testou. Em **desde** escolhes outra, pela data em que foi gravada.
- **Onde ficam:** em `.pcbsim/testes/<nome>/`, ao lado do `.pcb_sim`, ou em `~/.pcbsim/testes/` se ele está na pasta do KiCad ou na do
  firmware. São ficheiros como os do `--json`, por isso também servem para o `--comparar`.
- **Quantas:** 20 por projeto. Depois saem as mais antigas, primeiro as que não são a última testada num dia.
- **Cenários:** os resultados perdem-se quando a placa muda, e a comparação diz quais falta correr nesta versão.

## O que conta como não testado

- Uma ficha sem o máximo (tensão, corrente): não se inventa um valor.
- Uma peça por onde não passou corrente em nenhum dos estados experimentados. "0 mA, abaixo do máximo" não prova nada.
- Peças sem ficha, sem modelo SPICE ou sem ficha térmica, e o consumo dos CIs que o modelo não tem.
- LEDs e relés que é o circuito a ligar, e o firmware, até um cenário os ver a trabalhar.
- Condensadores sem a tensão nominal no esquemático, ou entre duas massas.
- Um condensador entre a massa e o lado isolado: a tensão entre os dois vem de fora da placa.
- Um TVS sem a tensão de rutura na ficha, e os pinos da linha dele de que a ficha não diz o máximo absoluto.
- Proteções contra descargas sem a tensão de rutura na ficha, e conectores que vão ter a peças de que não se sabe o que aguentam.
- Os cenários que ainda não acabaram (o motivo diz quantos faltam).
- O que o NeoSim não faz: emissões (CISPR 32), distâncias entre pistas do mesmo lado (só mede as que há
  entre TS e LV, ver abaixo), medidas dos footprints, Wi-Fi e Bluetooth.

## Condensadores

A maior tensão da solução DC (repouso, cada saída a 0 e a 1, cada botão fechado, cada entrada no máximo, tudo ligado) contra a
nominal: acima dela é um erro; acima de 80 % é um aviso (regra de projeto). Um condensador polarizado ao contrário é um
erro. A nominal lê-se do valor (`10uF 25V`), de um campo (`Voltage`, `Tensão`...) ou do número do fabricante nas séries Samsung CL,
Yageo CC, Murata GRM e TDK série C. Os picos ao ligar não contam.

Quando a solução DC não dá a tensão (o BST e o SS de um conversor, as saídas isoladas de um CI), usa-se a tensão entre esses
dois pinos que a ficha do CI traz da datasheet (`v_entre_pinos_v`). Com um sistema de tração, junta-se o caso com o acumulador
ligado.

## TVS

Um TVS bem ligado não protege nada se limitar acima do máximo absoluto das peças da linha: elas estragam-se primeiro (`tvs.py`). Para cada
TVS e cada linha a que está ligado:

`V = Vbr + Rd · I`, contra o menor máximo absoluto dos CIs e transístores da linha

| Estado | |
|---|---|
| `falhou` | já o `vbr_v` passa do máximo, ou passa dele com a corrente que está no `.pcb_sim` |
| `ver` | só passa com a corrente suposta, com a resistência dinâmica suposta, ou com o Vbr no máximo da datasheet (`vbr_max_v`); ou passa do máximo de um pino do MCU |
| `nao_testado` | a ficha do TVS não tem `vbr_v`, ou a de uma peça da linha não diz o máximo do pino (diz qual e que campo falta) |
| `passou` | no pior caso, limita abaixo do que todas aguentam |

A corrente de pico depende do que causa a sobretensão (um cabo comprido, um motor, uma descarga) e não está na placa: escreve-a em
`i_pico_a`, no [`[tvs]`](formato-pcb_sim.md) do `.pcb_sim`. Sem ela supõem-se 16 A, os da IEC 61000-4-2 (8 kV por contacto) aos 30 ns.

Os pinos do MCU (os GPIO e o EN, não a alimentação) nunca dão `falhou`: ficam a `ver`, com as duas tensões. Um TVS que não conduza a 3,3 V só
tem 0,3 V até aos 3,6 V que o pino aguenta, e para limitar 16 A aí precisava de menos de 0,02 Ω. Até uma proteção habitual passa disso: o
USBLC6-2 no USB do ESP32-S3 só conduz aos 7,2 V. Supõe-se que os díodos internos do pino levam a parte da descarga que o TVS deixa passar; a
corrente que lá chega está em Interferências, quando a linha vem de um conector.

A linha é a net do TVS e o que está do outro lado de um fusível, de uma bobine, de um 0 Ω ou shunt (menos de 0,1 Ω), ou do próprio TVS (os
pinos 1 e 6 do USBLC6). Com vários TVS na mesma linha, conta o que limita mais abaixo.

Vê também se o TVS fica sem conduzir em funcionamento normal: a tensão da linha (a do rail ou, num sinal, a maior da solução DC) contra a
tensão de trabalho dele (`v_rwm_v`). Acima dela é «a ver»; acima da tensão de rutura, ou com o TVS ao contrário, falha.

O que não vê: a indutância das pistas (que soma tensão), os condensadores da linha (que a seguram), as peças atrás de uma resistência ou de um
díodo, e os condensadores, LEDs, díodos e relés da própria linha.

## Isolamento TS/LV

Nas placas com alta tensão, mede no cobre as distâncias entre o lado TS e o lado LV (`isolamento.py`). O lado TS começa nas nets com
nome de alta tensão (`TS_POS`, `HV-`, `DC_LINK+`, `+400V`), ou nas que o `[isolamento]` do `.pcb_sim` indicar, e segue pelas peças que
não isolam. Sem nenhuma, só diz que não mediu.

| Prova | O que mede |
|---|---|
| No ar (clearance) | a direito entre cobre da mesma face |
| Pela superfície (creepage) | o caminho mais curto pelas faces, à volta dos rasgos e furos com 1,5 mm ou mais e pelos bordos da placa |
| Dentro da placa | na mesma camada interior, e entre camadas pela profundidade do empilhamento |
| `REF` liga os dois lados | uma peça que não isola (resistência, díodo, transístor) entre TS e LV |
| `REF` sobre a barreira | a distância entre os pads TS e LV da mesma peça |
| Furos de fixação | do bordo do furo ao cobre TS: um parafuso de metal leva a caixa até lá |
| Cobre sem net junto ao TS | planos, vias e pads sem net: contam como metal no caminho |
| Entre polos do TS | cobre da mesma camada de duas nets TS que saem por conectores |
| Marcação na serigrafia | se «TS» e «LV» estão escritos |

Os limites são os da tabela 3 da EV 4.3.6 (Formula Student Rules 2027 v1.1), pela tensão máxima do TS:

| TS até | no ar | pela superfície | com revestimento |
|---|---|---|---|
| 50 V | 1,0 mm | 4 mm | 1,0 mm |
| 150 V | 1,0 mm | 5 mm | 1,0 mm |
| 300 V | 1,5 mm | 10 mm | 2,0 mm |
| 600 V | 3,0 mm | 20 mm | 4,0 mm |

Sem `tensao_v` no `.pcb_sim`, supõe 600 V (o máximo das regras) e o que fica abaixo do limite é «a ver», não uma falha. Com ela, falha.

A máscara de solda não conta como revestimento (EV 4.3.6). O que supõe: dentro do FR4, para o qual as regras não dão limite, usa-se a coluna do revestimento (por isso dá sempre «a ver», menos com
`interior_mm`); uma net que vai a um conector pode ter a tensão toda do TS. O que não vê: o creepage do corpo das peças e o isolamento
dentro delas, as cabeças dos parafusos, a caixa, e se o revestimento está bem aplicado.

## Interferências

Só no `testar-placa` (não no `validar`). São estimativas com valores supostos: dão `ver`, nunca `falhou`, e não substituem o ensaio.

**Descargas eletrostáticas** (`esd.py`): IEC 61000-4-2, 8 kV por contacto, em cada pino de conector que não é massa.

- Sem proteção, com um CI do outro lado (ou atrás de uma resistência até 1 kΩ): lista os pinos, com a corrente que lhe chega.
- Com um TVS: calcula o pico de corrente e de tensão no pino do CI, com a indutância das pistas da placa até ao TVS, do TVS à
  massa e até ao CI. Limite: 1,33 A, o pico do ensaio HBM de 2 kV. Supostos: 1 Ω no díodo do pino, 0,5 nH no TVS e, se a ficha não
  a tem, 1 Ω de resistência dinâmica.
- Pinos que o CI já aguenta: se a ficha dá os volts por contacto da IEC 61000-4-2 (`esd_contacto_v`) e são 8 kV ou mais, passa.
- Atrás de mais de 1 kΩ: 8 kV / (330 Ω + R) contra os mesmos 1,33 A. Supõe que não salta um arco por cima das resistências.
- No dreno de um MOSFET: o pico e a energia (1,2 µC · 1,3 · VDS máximo) contra a avalanche da ficha.
- Com díodos de sinal às alimentações (BAT54S) em vez de um TVS: o pico contra o `ifsm_a`.
- Numa alimentação: quanto ela sobe com os 1,2 µC da descarga na capacidade que tem à massa (limite de 0,5 V, suposto).

**Retorno das pistas rápidas** (`retorno.py`): segue relógios, SPI, SDIO, USB, CAN, Ethernet e cristais (pelo nome da net ou do pino do
CI) e vê se têm plano na camada ao lado. Assinala um troço de 2 mm sem plano, uma mudança de plano, ou um corte que obriga a corrente de
retorno a andar mais 5 mm (valores supostos). Não vê os saltos de camada nas vias nem o cobre à volta da pista.

## Na janela

`POST /testar` com `{}` devolve o mesmo que o `--json`, mais `cenarios` (`nomes`, `a_correr`, `feitos`, `total`, `quando`,
`erro`) e `comparacao` (`null` enquanto só há uma versão da placa). Com `{"correr": true}` começa a correr os cenários do
projeto numa thread e responde logo; os pedidos seguintes dizem quantos já acabaram. Os resultados perdem-se quando o
`.pcb_sim`, a placa ou os cenários mudam no disco (uma mudança só no firmware não se vê: corre-os outra vez).

Cada prova tem `area`, `titulo`, `estado`, `motivo`, `refs`, `valor`, `limite`, `unidade`, `margem_pct`, `como` (a conta),
`falta` (o que fazer para se testar), `pontos` e `linhas` (onde está na placa, em mm). Os nomes dos estados e das áreas
para mostrar vêm em `estados` e `areas`.
`pecas` e `nets` são as da placa testada, e `formato`, `versao`, `pcbsim` e `codigo` dizem quem escreveu o ficheiro (para o `--comparar`).

Com `--comparar`, `comparacao` tem `contagem` por grupo, `pequenas` (as que mudaram pouco), `notas` e `diferencas`: cada uma com `tipo`
(`pior`, `resolvido`, `melhor`, `novo`, `desapareceu`, `valor`, `por_correr` ou `continua`) e as provas `antes` e `agora`. Uma delas é `null` quando
não há prova desse lado; num `resolvido` ou num `pior`, quer dizer que a verificação se fez e não havia o problema. Para mostrar: `titulo`,
`frase` («falhava, agora passa») e `textos` (o que dizia antes e o que diz agora).

No `/testar`, `comparacao` tem ainda `versao` (a da placa aberta), `nova` (testada pela primeira vez desde que se abriu o projeto), `com` (a versão
com que se comparou) e `versoes`, as que se podem escolher: `id`, `gravada`, `falhou` e `ver`. Com `{"comparar": "<id>"}` compara-se com essa.
