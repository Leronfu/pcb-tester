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
- O que a NeoSim não faz: tensão nominal dos condensadores, distâncias entre pistas, medidas dos footprints, Wi-Fi e Bluetooth.

## Na janela

`POST /testar` com `{}` devolve o mesmo que o `--json`, mais `cenarios` (`nomes`, `a_correr`, `feitos`, `total`, `quando`,
`erro`). Com `{"correr": true}` começa a correr os cenários do projeto numa thread e responde logo; os pedidos seguintes
dizem quantos já acabaram. Os resultados perdem-se quando o `.pcb_sim`, a placa ou os cenários mudam no disco (uma
mudança só no firmware não se vê: corre-os outra vez).

Cada prova tem `area`, `titulo`, `estado`, `motivo`, `refs`, `valor`, `limite`, `unidade`, `margem_pct`, `como` (a conta),
`falta` (o que fazer para se testar), `pontos` e `linhas` (onde está na placa, em mm). Os nomes dos estados e das áreas
para mostrar vêm em `estados` e `areas`.
