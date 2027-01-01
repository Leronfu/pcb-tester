# Roadmap

O que já existe, o que está a ser feito e o que fica para depois. As prioridades
podem mudar; para propor algo, abre uma issue. As marcadas com **ajuda bem-vinda**
são boas para quem quer contribuir.

## Feito

- Importação de projetos KiCad (esquemático e PCB) e ligações calculadas a partir do
  **cobre** da PCB, com a verificação contra o esquemático.
- Firmware real do **ESP32** e do **ESP32-S3** no QEMU da Espressif, compilado com o
  PlatformIO ou o arduino-cli.
- Patch ao QEMU: entradas e interrupções de GPIO, ADC, I2C (ecrã SSD1306, sensor
  SHT3x e monitor de corrente INA226), SPI com o AMC131M03, CAN (TWAI) e USB-Serial-JTAG no S3.
- Relógio por passos de tempo virtual e modo determinístico.
- Modelo elétrico DC por peça (fichas TOML), energia (rails, reguladores, baterias,
  brownout) e solução DC da placa inteira.
- Multímetro (V, A, Ω, continuidade, díodo) na janela e no MCP.
- Osciloscópio lógico e analógico (GPIO, porta série, CAN e tensões do ngspice), com
  trigger, cursores e medições.
- **ngspice** dentro da app (`libngspice`), para simulação no tempo a par do firmware
  e osciloscópio analógico, com os modelos SPICE dos fabricantes e os campos `Sim.*`.
- Fichas térmicas por encapsulamento, temperatura de cada componente, grelha térmica
  (condução no cobre e no FR4) e mapa de cores na vista 3D.
- **STM32** no Renode: F4 (saídas e ADC), G431 (saídas, ADC1 e ADC2, relógio pelo
  cristal e PLL) e H745 com dois núcleos já correram firmware; aceita firmware já
  compilado (`.hex`, `.elf` ou `.bin`).
- `pcbsim testar-placa`: ligações do cobre, alimentação, curtos, tensões, correntes,
  condensadores, proteção por TVS, tolerâncias, temperatura, estimativa de
  interferências (ESD e pistas rápidas), distâncias de isolamento (clearance/creepage)
  entre alta e baixa tensão (TS/LV) e comparação entre versões (`--comparar`).
- Cenários e avarias (`pcbsim testar`, com `--avarias`, `--condensadores` e relatório
  JUnit XML).
- Janela nativa com a PCB em 3D e os modelos 3D do KiCad; separadores Início,
  Preparar e Simular; abas Placa, Energia, Cobre, Calor, Firmware e Testes; app do
  macOS (.dmg).
- Formato `.pcb_sim`, servidor MCP para a IA preparar a simulação e painel **Assistente**
  na janela (por agora só com o Claude).

## Em curso

Plano original em [docs/planos/2026-12-04-plano-stm32-instrumentos-termica.md](docs/planos/2026-12-04-plano-stm32-instrumentos-termica.md).

- **STM32 no Renode** (partes por terminar):
  - confirmar as restantes famílias (F0, F1, F7, G0, H7, L0, L1 e L5) além do F4,
    do G431 e do H745 ([#57](https://github.com/rafaelandresmaio2005-ui/pcb-tester/issues/57));
  - ADC nas famílias além do F4 e do G4 ([#58](https://github.com/rafaelandresmaio2005-ui/pcb-tester/issues/58));
  - escrever na porta série ([#107](https://github.com/rafaelandresmaio2005-ui/pcb-tester/issues/107)),
    ligar o CAN e periféricos I2C ([#108](https://github.com/rafaelandresmaio2005-ui/pcb-tester/issues/108)).

## A seguir

- Por definir; para propor prioridades novas, abre uma issue.

## Mais tarde / ideias

- **Suporte a Linux** (app e QEMU com o patch). *Ajuda bem-vinda.*
- Outros chips da Espressif (ESP32-C3, C6...), dependendo do que o QEMU da Espressif
  suporta. *Ajuda bem-vinda.*
- Mais periféricos no catálogo e mais fichas de peças na biblioteca. *Ajuda bem-vinda.*
- Importação de outros formatos (Altium, Eagle, EasyEDA).
- Conta opcional na NeoSim (só para saber quem usa a app; sincronizar ou partilhar
  projetos precisaria de um servidor). Estudado em dez 2026 e adiado enquanto a app for
  de uso interno: começar pelo GitHub (device flow, sem servidor nem segredo), depois o
  Google (browser do sistema com PKCE); a Apple exige conta paga, domínio e servidor. A
  app continua a simular sem conta e sem internet, e a conta não dá acesso a nenhuma IA.
- Documentação em `docs/` em inglês (o README já está em [README.en.md](README.en.md)). *Ajuda bem-vinda.*

## Fora do âmbito (por agora)

- Wi-Fi e Bluetooth.
- Simulação ou passa/falha que dependam da IA: a IA prepara, corre testes e explica, mas a simulação nunca a chama.
