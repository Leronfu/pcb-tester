# Testar a placa: `pcbsim testar-placa`

Diz tudo o que se verificou na placa e, sobretudo, o que **não** se verificou. O `pcbsim validar` só mostra os
problemas: uma peça sem o máximo na ficha, ou que não se simula, não dá aviso nenhum e parece bem.

```sh
pcbsim testar-placa examples/reles-4-canais               # tudo, com as contas
pcbsim testar-placa placa.pcb_sim --resumo                # sem a lista das que passaram
pcbsim testar-placa placa.pcb_sim --cenarios              # compila o firmware e corre também os cenários
pcbsim testar-placa placa.pcb_sim --json resultado.json
```

O código de saída é 1 se alguma prova falhou.

| Estado | |
|---|---|
| `falhou` | a placa não aguenta ou não funciona (o que o `validar` dá como erro) |
| `ver` | funciona, mas há alguma coisa a confirmar (o que o `validar` dá como aviso) |
| `nao_testado` | não se verificou: diz porquê e o que falta para se verificar |
| `passou` | verificou-se, com o valor, o limite e a conta |

O veredicto nunca diz que a placa está boa: diz quantas provas passaram e quantas ficaram por testar.

## O que conta como não testado

- Uma ficha sem o máximo (tensão, corrente): não se inventa um valor.
- Uma peça por onde não passou corrente em nenhum dos estados experimentados. "0 mA, abaixo do máximo" não prova nada.
- Peças sem ficha, sem modelo SPICE ou sem ficha térmica, e o consumo dos CIs que o modelo não tem.
- LEDs e relés que é o circuito a ligar, e o firmware, até um cenário os ver a trabalhar.
- Condensadores sem a tensão nominal no esquemático, ou entre duas massas.
- Proteções contra descargas sem a tensão de rutura na ficha, e conectores que vão ter a peças que não são CIs.
- O que a NeoSim não faz: emissões (CISPR 32), distâncias entre pistas, medidas dos footprints, Wi-Fi e Bluetooth.

## Condensadores

A maior tensão da solução DC (repouso, cada saída a 0 e a 1, cada botão fechado, cada entrada no máximo, tudo ligado) contra a
nominal: acima dela é um erro; acima de 80 % é um aviso (regra de projeto). Um condensador polarizado ao contrário é um
erro. A nominal lê-se do valor (`10uF 25V`), de um campo (`Voltage`, `Tensão`...) ou do número do fabricante nas séries Samsung CL,
Yageo CC e Murata GRM. Os picos ao ligar não contam.

## Interferências

Só no `testar-placa` (não no `validar`). São estimativas com valores supostos: dão `ver`, nunca `falhou`, e não substituem o ensaio.

**Descargas eletrostáticas** (`esd.py`): IEC 61000-4-2, 8 kV por contacto, em cada pino de conector que não é massa.

- Sem proteção, com um CI do outro lado (ou atrás de uma resistência até 1 kΩ): lista os pinos, com a corrente que lhe chega.
- Com um TVS: calcula o pico de corrente e de tensão no pino do CI, com a indutância das pistas da placa até ao TVS, do TVS à
  massa e até ao CI. Limite: 1,33 A, o pico do ensaio HBM de 2 kV. Supostos: 1 Ω no díodo do pino, 0,5 nH no TVS e, se a ficha não
  a tem, 1 Ω de resistência dinâmica.
- Numa alimentação: quanto ela sobe com os 1,2 µC da descarga na capacidade que tem à massa (limite de 0,5 V, suposto).

**Retorno das pistas rápidas** (`retorno.py`): segue relógios, SPI, SDIO, USB, CAN, Ethernet e cristais (pelo nome da net ou do pino do
CI) e vê se têm plano na camada ao lado. Assinala um troço de 2 mm sem plano, uma mudança de plano, ou um corte que obriga a corrente de
retorno a andar mais 5 mm (valores supostos). Não vê os saltos de camada nas vias nem o cobre à volta da pista.

## Na janela

`POST /testar` com `{}` devolve o mesmo que o `--json`, mais `cenarios` (`nomes`, `a_correr`, `feitos`, `total`, `quando`,
`erro`). Com `{"correr": true}` começa a correr os cenários do projeto numa thread e responde logo; os pedidos seguintes
dizem quantos já acabaram. Os resultados perdem-se quando o `.pcb_sim`, a placa ou os cenários mudam no disco (uma
mudança só no firmware não se vê: corre-os outra vez).

Cada prova tem `area`, `titulo`, `estado`, `motivo`, `refs`, `valor`, `limite`, `unidade`, `margem_pct`, `como` (a conta),
`falta` (o que fazer para se testar), `pontos` e `linhas` (onde está na placa, em mm). Os nomes dos estados e das áreas
para mostrar vêm em `estados` e `areas`.
