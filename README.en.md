# pcb-tester

[![tests](https://github.com/rafaelandresmaio2005-ui/pcb-tester/actions/workflows/testes.yml/badge.svg)](https://github.com/rafaelandresmaio2005-ui/pcb-tester/actions/workflows/testes.yml)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
[![Platform: macOS Apple Silicon](https://img.shields.io/badge/platform-macOS%20Apple%20Silicon-lightgrey.svg)](docs/app-mac.md)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

**Language / Idioma:** [Português](README.md) | **English**

The app is called **NeoSim**; the command and the Python package are called `pcbsim`.

> **Currently macOS only (Apple Silicon).** Tests that do not require QEMU also
> run on Linux (where CI runs), but the app and patched QEMU are prepared only
> for Mac. Linux support is on the [ROADMAP](ROADMAP.md).

pcb-tester (`pcbsim`) is a PCB simulator that runs the *real* ESP32 / ESP32-S3
firmware of a board on Espressif's QEMU, before you order it. It imports a KiCad
project, builds the firmware with PlatformIO, and shows the physical board in 3D
in a native window, with off-board peripherals in a side panel. Connectivity
comes from the copper of the PCB (not the schematic), and each part has an
electrical model, so a missing trace or a wrong resistor makes the simulated
board fail. An AI assistant can set up the simulation, run tests and explain the
results, from an external app or from a panel in the window, always through the MCP
server; the simulation and its pass/fail never depend on the AI.

![The 4-relay board in 3D on the Preparar tab, with the tabs, verification and peripherals](docs/imagens/aba-placa.png)

A PCB simulator with the MCU's real firmware, for checking a board before ordering
it. It imports the KiCad project, builds the microcontroller project, runs it on
Espressif QEMU, and shows the physical board in 3D in its own window, with
external peripherals in a panel. Connections come from the PCB copper and every
component has an electrical model, solved in DC and, with ngspice, over time: a
missing trace or an incorrect value makes the board fail. The AI each person chooses can prepare the environment, run tests
and explain the results (through MCP); the simulation and its pass/fail never
depend on it.

The next steps are in the [ROADMAP](ROADMAP.md). To contribute, see
[CONTRIBUTING.md](CONTRIBUTING.md).

## Status

Under development, macOS only (Apple Silicon). It simulates boards with **ESP32**
and **ESP32-S3** and already runs the real firmware of the ELP Precharge (EV02)
precharge board. AI is optional: use it from the Claude app or from the
**Assistente** panel in the window (Claude only, for now); the simulation runs
without it.

What you can do with a board:

- **test it without running it**: copper connections, voltages, currents, temperatures
  and interference, with the calculation behind each value
  ([Testing the board](#testing-the-board));
- **run the real firmware** with the whole board in ngspice
  ([SPICE](#the-whole-board-in-spice-with-the-firmware));
- **measure** with the multimeter and the oscilloscope, and see the power, the current
  in the copper and the heat ([tabs and instruments](#tabs-and-instruments));
- **run scenarios and faults** that pass or fail ([Scenarios](#scenarios-and-faults)).

| In firmware | ESP32 | ESP32-S3 |
| --- | --- | --- |
| GPIO outputs | yes | yes |
| GPIO inputs (buttons, switches, reset) | yes¹ | yes¹ |
| GPIO interrupts (`attachInterrupt`) | yes¹ | yes¹ |
| PWM (LEDC: `ledcWrite`, `analogWrite`) | yes¹ | yes¹ |
| ADC (`analogRead`, RTC mode) | yes¹ | yes¹, with eFuse calibration |
| I2C: SSD1306 display and SHT3x sensor | yes¹ | yes¹ (I2C0) |
| I2C: on-board INA226 current monitor | yes¹ (I2C0) | yes¹ (I2C0) |
| SPI: isolated AMC131M03 ADC on GP-SPI2 | no | yes¹ |
| CAN (TWAI) with one pcbsim node | no | yes¹ |
| `Serial` over USB-Serial-JTAG (USB CDC on boot) | not applicable | yes¹ |
| Wi-Fi, Bluetooth | no | no |

¹ Requires QEMU with the pcbsim patch (`pcbsim instalar-qemu --compilar`).

**Other boards:**

- **STM32**, on [Renode](https://github.com/renode/renode/releases) (installed
  separately; `pcbsim verificar` tells whether it was found). Firmware is built with
  PlatformIO, or given already built (`.hex`, `.elf` or `.bin`, e.g. from STM32CubeIDE) with
  the **Escolher firmware…** button in the Firmware tab, or as `flash` in the `.pcb_sim`.
  The F4 (outputs and ADC), the G431 (outputs, ADC1 and ADC2, clock from the crystal and
  PLL) and the H745 with both cores have already run firmware. The F0, F1, F7, G0, H7, L0,
  L1 and L5 are prepared but have not run any firmware yet. Only the F4 and the G4 have an
  ADC. CAN is not connected, and nothing can be written to the serial port yet.
- **Other MCUs** (STM32L4, ESP32-C3...): the firmware does not run. Pins are set by hand
  in the panel and the rest of the board is simulated. The same with
  `pcbsim simular --sem-firmware`.
- **No MCU**: only the circuit is simulated.

## The app

**NeoSim.app** opens with a double click and needs no venv; Terminal is only needed
[the first time](#opening-the-app-for-the-first-time) (the `.dmg` is on the [Releases](https://github.com/rafaelandresmaio2005-ui/pcb-tester/releases);
build and installation instructions are in [docs/app-mac.md](docs/app-mac.md)).
It is a single window with three tabs, like OrcaSlicer:

- **Início (Home)**: the list of projects in the workspace, with a thumbnail and
  a summary of each board (MCU, components, verification errors and warnings);
  - **importar do KiCad (import from KiCad)**: choose the KiCad project folder and,
    if it lives elsewhere, the firmware folder. The `.pcb_sim` and builds are
    stored in `~/Documents/pcbsim-placas/<id>/`; pcbsim **never writes** to the
    KiCad or firmware folders (PlatformIO also builds there, in `.pcbsim/pio`);
  - **abrir ficheiro (open file)**: adds an existing `.pcb_sim` without copying it;
- **Preparar (Prepare)**: the selected project opens here. It shows the PCB in 3D,
  copper verification, and peripherals without building or starting QEMU. Edit
  external peripherals, import 3D models, and choose the initial state of inputs
  (switches, potentiometers, battery charge, sensors, etc.);
- **Simular (Simulate)**: builds the firmware (output appears in the serial
  monitor) and runs it in QEMU with the inputs configured in Preparar. Going back to
  **Preparar** stops the simulation.

Going to Início does not close the project: the Preparar and Simular tabs return
to it. Opening another project closes the previous one. A KiCad folder dragged
onto the app icon is imported first, and a `.pcb_sim` opens in Preparar when
double-clicked. Details: [docs/app-projetos.md](docs/app-projetos.md).

### Tabs and instruments

In Preparar and Simular, the tabs above the board show:

| Tab | What it shows |
| --- | --- |
| **Placa (Board)** | the PCB in 3D, with working LEDs, relays and buttons |
| **Energia (Power)** | power from the sources to the parts, now or with everything on |
| **Cobre (Copper)** | for each trace and via, the current density (A/mm²), the voltage drop or the heating (IPC-2221) |
| **Calor (Heat)** | the temperature map on the board, the hottest parts and how far each one is from its maximum |
| **Firmware** | what the code does with each pin and what is there on the board, the serial port (also for writing) and restart |
| **Testes (Tests)** | what failed, what needs a look, what was not tested and what passed, plus the project's scenarios; when the board changes in KiCad, what got fixed and what got worse |

![The Calor tab with everything on: the temperature map and the hottest parts](docs/imagens/aba-calor.png)

The instruments are to the right of the tabs, with their probes on the board's pads:

- **Multímetro (multimeter)**: voltage, current, resistance, continuity and diode. The
  last three are measured with the board unpowered, as with a real one.
- **Osciloscópio (oscilloscope)**: four channels, with trigger, cursors and measurements.
  It shows GPIOs, the serial port, CAN and, with ngspice, the voltage of any net that
  ngspice simulates.

The same operations are available on the command line:

```sh
pcbsim inicio                                     # window at Início
pcbsim simular PROJETO --preparar                 # window at the project's Preparar tab
pcbsim projetos                                   # list in the terminal
pcbsim projetos --importar-kicad PASTA [--firmware PASTA_FW] [--nome NOME]
pcbsim projetos --importar FICHEIRO.pcb_sim
pcbsim projetos --remover ID                      # only removes it from the list, not from disk
```

### Opening the app for the first time

The app only has an ad hoc signature, with no Apple developer account, so macOS
cannot verify it and blocks it when it comes from the Internet. Before opening it:

1. Open the `.dmg` and drag NeoSim to the Applications folder. **Do not open it yet.**
2. In Terminal, remove the quarantine mark that macOS puts on downloads:

   ```sh
   xattr -dr com.apple.quarantine /Applications/NeoSim.app
   ```

3. Open NeoSim with a double click. From then on it opens like any other app; after
   installing a new version, repeat step 2.

This command skips the macOS check for this app only: use it only with the `.dmg`
from this repository's Releases.

If you already opened it before step 2 and it kept bouncing in the Dock without
opening a window, step 2 is no longer enough: follow
[these steps](docs/app-mac.md#descarregar-do-github) (in Portuguese).

## Architecture

| Part | Location | How it works |
| --- | --- | --- |
| KiCad import | `src/pcbsim/kicad.py`, `sexpr.py` | Uses `kicad-cli` if KiCad is installed; otherwise, its own reader for `.kicad_sch` files (one or more sheets) calculates nets from wires, labels, and power symbols |
| Internal model | `src/pcbsim/netlist.py` | Components, pins, and nets; every format converts to this model |
| Physical board | `src/pcbsim/kicad_pcb.py` | Reads `.kicad_pcb`: outline, holes, components, pads, traces, vias, zones, and silkscreen |
| Copper connections | `src/pcbsim/cobre.py` | Calculates real connections from copper (pads, traces, vias, filled zones, copper drawings), layer by layer, without trusting the file's nets. Compares them with the schematic (missing traces, shorts, missing parts or pins, pins that should be unconnected) and generates the "as manufactured" netlist used by the simulation |
| Board analysis | `src/pcbsim/board.py` | Finds the MCU (family in `board.FAMILIAS`), maps pins to GPIO, finds LEDs (direct, with resistor, or through an optocoupler or transistor), relays, low-side drivers, and peripherals attached to connectors, and generates warnings (input-only GPIO, strapping pins) |
| Parts and electrical model | `src/pcbsim/biblioteca/`, `biblioteca.py`, `eletrico.py` | TOML datasheet entries per part and DC model (see below) |
| Power | `src/pcbsim/energia.py` | Consumption per rail, regulator drops, batteries, brownout |
| Firmware | `src/pcbsim/firmware.py` | PlatformIO (`pio run`) or, for Arduino sketches, arduino-cli; combines bootloader, partitions, and application into a 4 MB (ESP32) or 8 MB (ESP32-S3) flash image |
| Emulator (ESP32) | `src/pcbsim/qemu.py`, `qemu_patches/` | Espressif QEMU (`-machine esp32` / `esp32s3`) with the pcbsim patch. On classic ESP32, GPIO outputs come from the MMIO write trace (`-trace memory_region_ops_write`); inputs, ADC, and simulated peripherals are changed through QMP |
| Emulator (STM32) | `src/pcbsim/renode.py` | Renode, driven through its monitor; the firmware is loaded as ELF, HEX or BIN |
| DC circuit | `src/pcbsim/dc.py`, `multimetro.py`, `fluxo.py`, `corrente_cobre.py` | Voltage of each net, current and power of each part; the basis of the multimeter, power, copper and thermal views |
| Circuit over time | `src/pcbsim/netlist_spice.py`, `spice.py`, `cosim.py`, `ponte/` | SPICE netlist of the board and ngspice, in the same process, alongside the firmware |
| Oscilloscope | `src/pcbsim/osciloscopio.py` | Logic and analog channels, trigger and measurements |
| Thermal | `src/pcbsim/termica.py`, `grelha_termica.py`, `biblioteca/termicos/` | Steady-state temperature of each part, with conduction in copper and FR4 |
| Board tests | `src/pcbsim/testar_placa.py`, `tolerancias.py`, `condensadores.py`, `esd.py`, `retorno.py` | What passed, failed or was not tested (see [Testing the board](#testing-the-board)) |
| Scenarios and faults | `src/pcbsim/testar.py`, `avarias.py` | `pcbsim testar` (see [Scenarios and faults](#scenarios-and-faults)) |
| Precharge system | `src/pcbsim/precarga.py` | Accumulator, precharge relays, AIR+ and AIR− with auxiliary contacts, inverter capacitor, and isolated ADC dividers |
| Simulation | `src/pcbsim/sim.py` | Connects GPIO to models (LED, relay, load, signal, source/battery, I2C, CAN, precharge) and emits events |
| Simulation project | `src/pcbsim/projeto_sim.py` | `.pcb_sim` file (see below) |
| AI (MCP) | `src/pcbsim/servidor_mcp.py` | `pcbsim mcp`: the only path for AI (see below) |
| Assistente panel | `src/pcbsim/assistente.py`, `ia_claude.py` | The conversation with the AI in the window, on top of the same MCP server |
| Window | `src/pcbsim/janela.py`, `server.py`, `inicio.py`, `espaco.py`, `ui/` | Single native window (pywebview) with Início, Preparar, and Simular tabs; 3D PCB (three.js) and KiCad 3D models; external peripherals only in the side panel; workspace (`~/.pcbsim/espaco.json`). Does not open a browser |
| macOS app | `src/pcbsim/app_mac.py`, `empacotar/mac/` | NeoSim.app and .dmg containing Python, patched QEMU, and arduino-cli |

Examples:

- `examples/reles-4-canais/`: real 4-relay board with ESP32 (open project by
  leomanangka, CERN-OHL-P; see `ORIGEM.md`) and firmware that switches the relays
  in sequence; the SW2 button (IO0) triggers an interrupt that pauses the sequence.
- `examples/blink/`: minimal board (ESP32-WROOM-32, LED on GPIO2 and an external
  LED on connector J1).
- `examples/potenciometro/`: blink with a potentiometer on connector J3 (GPIO34,
  ADC1); the LED blinks faster as voltage increases (`analogRead`).
- `examples/estacao/`: the same with an I2C connector (J4) for an SSD1306 OLED
  display and SHT31 sensor (Adafruit libraries); the display appears in the panel
  and temperature is changed with a slider.
- `examples/sem-mcu/`: board without a microcontroller (button, switch, relay and
  LEDs): only the circuit is simulated.
- `examples/pisca-555/`: board without a microcontroller, with an astable 555 blinking
  an LED; with libngspice the circuit runs over time (`pcbsim simular
  examples/pisca-555/pisca-555.pcb_sim --sem-interface --duracao 3`).

## The whole board in SPICE with the firmware

With libngspice (`brew install libngspice`; the app already includes it), the whole board
runs in ngspice alongside the firmware, step by step: the MCU pins drive the circuit, and
what the firmware reads (levels, ADC, reset through EN, supply drop) is the voltage
ngspice gives at the pin. Without libngspice, with `--tempo-real` or with `--circuito-dc`,
the board uses the DC solution.

Parts without a model are listed in a message at startup. Each part's model comes from
KiCad's `Sim.*` fields (DC current sources included), from the manufacturer's model in
the entry, or from the entry's electrical values. A KiCad DC source with a
non-numeric value (for example, `VDC` or `IDC`) is left out of the netlist with a
warning: give a number in the value or `dc=` in `Sim.Params`.

The DC solution also reads ideal `Sim.Device = V` and `I` sources with an empty or `DC`
`Sim.Type`. The voltage is that of the `+` terminal relative to `-`, and positive current
flows from `+` to `-`. Use `Sim.Pins` to assign the terminals (for example, `1=- 2=+` to
swap them) or leave the field empty to follow the pin number order. The `dc=` parameter
overrides the part's value. With `Sim.Enable = 0`, the source is left out of both
engines. In the DC solution, this field does not remove resistors or other mounted parts.
If both terminals of a voltage source are on fixed rails, the rail voltages take
precedence. If their difference does not match the source's value, a warning is shown and
the rest of the board continues to simulate.

Trace inductance and capacitance, the ripple of switching converters, and SPI and I2C
bits are left out. Serial port and CAN bits only enter with an analog probe nearby (see
the [limits](#parts-library-and-electrical-model)).

```sh
pcbsim spice examples/reles-4-canais                 # the board's SPICE netlist
pcbsim spice examples/reles-4-canais --correr op     # and its operating point in ngspice
```

## Install on Mac

Shortcut: `./scripts/instalar-mac.sh` performs the steps below. To run them
manually in the repository folder (the block has no `#` comments because zsh
does not accept them in pasted commands):

```sh
brew install libgcrypt glib pixman sdl2 libslirp ninja pkg-config libngspice
python3 -m venv ~/.venvs/pcb-tester && source ~/.venvs/pcb-tester/bin/activate
pip install -e '.[firmware,dev]'
pcbsim instalar-qemu
pcbsim instalar-qemu --compilar
pcbsim verificar
```

- `brew install …`: QEMU libraries, `ninja` and `pkg-config` to build it, and ngspice.
- `pip install -e '.[firmware,dev]'`: pcbsim, pywebview, PlatformIO, pytest, and graphify.
- `pcbsim instalar-qemu`: official Espressif QEMU in `~/.pcbsim/qemu`.
- `pcbsim instalar-qemu --compilar`: QEMU with the pcbsim patch (inputs, ADC,
  I2C, SPI, CAN, etc.) in `~/.pcbsim/qemu-pcbsim`. It takes a few minutes.

Build and install the app (NeoSim.app) next, as described in
[docs/app-mac.md](docs/app-mac.md).

The venv is intentionally kept outside the project folder: inside `~/Documents`
(with iCloud), macOS marks `.pth` files as hidden and Python 3.13+ ignores them,
causing `No module named 'pcbsim'`. If you already have a `.venv` in the project,
fix it with `chflags nohidden .venv/lib/python3*/site-packages/*.pth`.

KiCad 7+ is optional: if it is in `/Applications/KiCad`, `kicad-cli` is used
automatically.

**After `git pull`**, if the QEMU patch (`src/pcbsim/qemu_patches/`) changed,
rebuild with `pcbsim instalar-qemu --compilar`. pcbsim records the patch SHA-256
next to the compiled QEMU (`~/.pcbsim/qemu-pcbsim/share/pcbsim-patch.sha256`), and
`pcbsim verificar` and `pcbsim simular` warn when QEMU does not match this
version's patch.

## The simulation uses the board as it will be manufactured

When a `.kicad_pcb` exists next to the schematic, connections come from the
copper rather than the schematic. If a trace is missing, the peripheral on that
trace does not work in the simulation; if power and ground are shorted, the
ESP32 does not boot. Problems appear in "Verificação da placa" (board
verification), and clicking one moves the 3D view to its location (the dashed
line is the missing connection). Use `--so-esquema` to use only the schematic.

Copper bridges inside a component (closed solder jumper, 0 Ω resistor drawn in
copper) count as intentional connections. Saved zones without filling are
approximated by their outline; fill them in KiCad (B key).

## Parts library and electrical model

`src/pcbsim/biblioteca/*.toml` contains one entry per part: how to recognize it
(value, symbol, footprint, reference), the role of each pin, and datasheet
electrical values (LED Vf, hFE, optocoupler CTR, relay coil, regulator, ESP32
drive). There are generic entries (resistor, LED, NPN, etc.) and specific ones
(BC547, PC817, SRD-05VDC-SL-C, AMS1117-3.3, etc.). Custom entries go in
`<project>/pcbsim-biblioteca/` or `~/.pcbsim/biblioteca/` and take precedence over
pcbsim entries. The format is documented in
`src/pcbsim/biblioteca/LEIA-ME.md`.

A part without an entry is recognized, whenever possible, from its KiCad symbol
(`simbolo.py`: logic gates, flip-flops, 555, op amps, comparators, regulators,
transistors, relays, protections, etc.). Whatever the symbol does not say gets a typical
value, and `pcbsim validar` says which; an entry settles it.

**Tested on one board only so far** (the ELP Precharge): the real firmware on the
ESP32-S3, the CAN node, the isolated AMC131M03 ADC and the precharge system. The rest was
tried on 24 boards and examples.

**Tolerances**: `pcbsim validar` warns when an MCU input, or the output of an adjustable
regulator, stops being right with the resistors at their extremes (the tolerance is read
from the value, `10k 1%`, or from the Tolerance field; without it, 5%). Tolerances of
references, capacitors and comparator thresholds are not counted.

**Limits**: positive voltages only; isolated grounds count as 0 V (a wrong connection
between the two sides goes unnoticed); trace resistance counts, inductance and
capacitance do not; an on-board potentiometer stays at its midpoint and a flip-flop
starts with Q at 0; SPI and I2C bits do not enter the circuit, and serial port and CAN
bits only do with an analog oscilloscope probe on those nets or up to two parts away (the
simulation is slower while it is there: on the ELP, from about 2 to 7–8.5 real seconds
per simulated second). The baud rate is always 115200 and the CAN node's drive strength is
the ISO 11898-2 nominal, not that of a specific node.

Using those entries, `src/pcbsim/eletrico.py`:

- builds the power tree (connector source, regulator, fuse) and reports the
  voltage on each rail; if the ESP32 has no voltage, it does not boot;
- solves each GPIO circuit with the pin at 0 and 1 (Newton-Raphson, diode models,
  Ebers-Moll for transistors, optocoupler CTR, coil as resistance). The relay
  closes only when its coil reaches the operating voltage;
- checks the current in LEDs, diodes, transistors and GPIOs against the maximums in the
  entries, and the worst case (minimum datasheet hFE and CTR);
- tells whether the circuit puts a strapping pin at the wrong level at boot.

Parts without an entry appear in verification. The AI can write their entry from the
datasheet, once, and it is kept for the next boards.

### Components and datasheets

pcbsim keeps a local index of parts from imported or opened projects in
`~/.pcbsim/componentes/`: MPN, manufacturer, description, LCSC, and datasheet
address, taken from schematic fields (`Datasheet`, `MPN`, `Manufacturer`, `LCSC`,
`Description`). Datasheets are downloaded there (PDFs go to
`datasheets/<manufacturer>/`) and each page's text enters a search index
(SQLite). This is how AI reads a part's values before writing its entry (MCP
tools `procurar_componente` and `ler_datasheet`). The simulation never uses this
index, and no data comes from commercial APIs (Octopart and Mouser terms do not
allow storing their data).

```sh
pcbsim componentes ~/Documents/pcbsim-placas/minha-placa
pcbsim componentes ~/Documents/pcbsim-placas/minha-placa --descarregar
pcbsim componentes --procurar "dropout voltage"
```

- the first command adds the project's parts to the index and displays them;
- `--descarregar` fetches missing datasheets (PDFs requiring login or HTML pages
  fail: download them in a browser and give the file to AI);
- `--procurar` searches MPN, manufacturer, and datasheet text.

## Usage

```sh
pcbsim importar examples/reles-4-canais/reles-4-canais.kicad_sch   # see what was recognized
pcbsim simular examples/reles-4-canais             # opens the window, builds, and runs
pcbsim simular examples/blink --sem-interface --duracao 10 --esperar-transicoes 4
```

With `--sem-interface`, the exit code is 0 if all went well, 1 if the board does not start
or the simulation failed, 2 if transitions were missing (`--esperar-transicoes`) and 3 if
the MCU lost its supply (`--falhar-com-brownout`).

The first build takes a while (PlatformIO downloads the ESP32 toolchain); in the
window, compiler output appears in the serial monitor.

### Simulation timing

With patched QEMU, the simulation runs in **virtual time steps**: QEMU stops
itself at the end of each step, pcbsim runs the off-chip models (precharge system,
CAN node, power), applies inputs, and tells it to continue. Firmware and models
use the same clock, so a slow or busy Mac does not change what the firmware sees.
The step is 1 ms when the board has a precharge system, isolated ADC, or CAN, and
5 ms otherwise. An input such as `--entrada SW2=1@3` enters at the end of the
step where it occurs (3.000 s with 1 ms steps).

```sh
pcbsim simular pasta --passo-ms 2          # another step size
pcbsim simular pasta --deterministico      # bit-for-bit identical on every run
pcbsim simular pasta --tempo-real          # old mode: QEMU runs without stopping
```

Without `--deterministico`, firmware runs at Mac speed within each step: how many
instructions fit in a virtual millisecond varies between runs. With
`--deterministico`, QEMU uses `-icount` (4 ns per instruction, distributed across
both cores), and two runs with the same inputs give exactly the same result. It
is slower: in the cloud, with the S3 ROM writing continuously to the serial port,
0.5 s of virtual time took 9 real seconds; without `--deterministico`, 0.59 s took
0.9 s. The difference with real firmware remains to be measured.

### Testing the board

`pcbsim testar-placa` reports what passed, what failed and what was not tested, with the
calculation behind each value. It checks:

- the copper connections against the schematic, the supplies and shorts;
- voltages and currents against the maximums in the entries, and the voltage and polarity
  of capacitors;
- the clamping voltage of each TVS against the maximum of the parts it protects;
- resistor tolerances and the temperature of each part;
- interference, as an estimate: electrostatic discharge at the connectors and fast traces
  over gaps in the ground plane. These give points to look at, never a failure, and do not
  replace the lab test;
- on high-voltage boards, the clearance and creepage distances between the TS side and the
  LV side, against the Formula Student limits or those in `[isolamento]` in `.pcb_sim`.

It does not check emissions or distances between traces on the same side (use KiCad's DRC
for that). The exit code is 1 if any test failed.
Details in [docs/testar-placa.md](docs/testar-placa.md) (in Portuguese).

```sh
pcbsim testar-placa examples/reles-4-canais
pcbsim testar-placa examples/reles-4-canais --resumo      # without the list of passed tests
pcbsim testar-placa examples/sem-mcu --cenarios           # also runs the project's scenarios
pcbsim testar-placa examples/sem-mcu --comparar antes.json  # only what changed since that result
```

### Scenarios and faults

`pcbsim testar` runs scenarios with the real firmware and reports which ones pass: how the board starts, what changes
midway and what to expect on the serial port, CAN, peripherals and voltages. With `--avarias` it cuts tracks, bridges
neighboring pads, changes supply voltages and swaps values in copies of the board and reports what the checks miss.
With `--condensadores` it runs the scenarios with each capacitor 100 times larger and 100 times smaller. The format is described in
[docs/cenarios.md](docs/cenarios.md) (in Portuguese).

```sh
pcbsim testar examples/sem-mcu
pcbsim testar examples/blink --avarias
```

## `.pcb_sim` simulation project

Everything the simulation needs is in one `.pcb_sim` file (TOML text): the board,
firmware, inputs and outputs attached to connectors, and entries for new parts.
AI can generate it and pcbsim opens it ready to run; edits made in the window
(**Editar** button in the peripherals panel) are saved to the same file, so it is
possible to simulate without AI. Format:
[docs/formato-pcb_sim.md](docs/formato-pcb_sim.md).

```sh
pcbsim criar examples/reles-4-canais        # writes the .pcb_sim to the workspace (-o for another location)
pcbsim validar examples/reles-4-canais/reles-4-canais.pcb_sim
pcbsim simular examples/reles-4-canais/reles-4-canais.pcb_sim
```

### Peripheral catalog

Common external peripherals have entries: bench power supplies (5, 12, and
24 V), USB 2.0 port and USB charger, 18650 cell and LiPo 1S, button, switch,
potentiometer, LED, lamp or fan on a relay, SSD1306 OLED, and SHT31. In an
`[[externo]]`, `predefinicao = "fonte-bancada-24v"` uses the entry, and parameters
in the file override it. In the window: **Editar** → **+ Do catálogo**. Custom
entries go to `~/.pcbsim/biblioteca/perifericos/` or
`<project>/pcbsim-biblioteca/perifericos/` (format in
`src/pcbsim/biblioteca/perifericos/LEIA-ME.md`).

```sh
pcbsim perifericos                          # catalog by category
```

## Development

To prepare the environment, run tests, and open a PR:
[CONTRIBUTING.md](CONTRIBUTING.md).

```sh
pytest                       # tests
graphify update .            # code graph in graphify-out/ (without AI)
graphify god-nodes           # most connected modules
```

`graphify-out/` is not committed; it is generated locally.

QEMU and `kicad-cli` tests are skipped when those tools are absent; to run the
patched-QEMU tests:
`PCBSIM_QEMU_ENTRADAS=~/.pcbsim/qemu-pcbsim/bin/qemu-system-xtensa pytest`.
GitHub Actions (`.github/workflows/testes.yml`) runs the others on every push and
pull request on Linux with Python 3.11 and 3.14.

## Known limitations

- Inputs, ADC, and simulated peripherals reach firmware only with QEMU built
  with the pcbsim patch (`pcbsim instalar-qemu --compilar`); with official QEMU,
  inputs remain only in the window.
- ADC is read in RTC mode (used by `analogRead`); DMA/I2S mode is not simulated,
  and the result is ideal (no noise or nonlinearity). eFuse calibration exists
  only on ESP32-S3.
- ESP32-S3 I2C is a pcbsim model (Espressif QEMU does not have it): controller
  mode only, and each transaction is instantaneous (bus timing is not counted).
- With official QEMU or `--tempo-real`, time for external models (precharge
  system, CAN node, power) follows the Mac clock rather than QEMU's virtual
  clock: timing with little margin can vary between runs.
- With `--deterministico`, when both ESP32 cores are busy, each runs at roughly
  half the speed of a real 240 MHz core.
- Per-part currents, power and temperatures use the DC solution (steady state).
  Transients and analog signals come from ngspice, only for parts with a SPICE model.
- In ngspice, a PWM enters with its edges up to 20 kHz and, above that, as its average.
  In the DC solution it always enters as its average.
- Temperatures are steady-state and assume that all of each part's power goes into the
  board (pessimistic).
- macOS only (Apple Silicon); the app is ad hoc signed (see
  [docs/app-mac.md](docs/app-mac.md)).

## Power: consumption, regulators, and batteries

Using the currents calculated by the electrical model for each GPIO (at 0, at 1,
or floating), plus MCU and module consumption, pcbsim sums what each rail uses
and works up the power tree: an LDO draws output current from its input and drops
voltage according to current (`dropout_min_v` to `dropout_v` in the entry).
`pcbsim validar` displays idle consumption and consumption with all outputs on,
and warns if the source (`corrente_max_a`) or regulator (`i_max_a`) cannot handle
it.

During simulation, the source card shows voltage and current in real time, and
the battery card shows charge, autonomy, and a slider to change it (with ×60,
×3600, etc. to discharge faster). If the MCU falls below its minimum voltage, the
chip enters reset (brownout, drawing only ~2 mA) until voltage returns. Without
the window: `--acelerar-bateria 3600`, `--falhar-com-brownout` (exit code 3), and
`--entrada BAT1=10@5` (charge in %).

## I2C display and sensor

An `ecra` (SSD1306 128x64 OLED) or `sensor` (SHT3x) connected to a connector with
SDA and SCL appears in the panel: the display shows what firmware draws, and the
sensor has temperature and humidity sliders. Both are models in the pcbsim QEMU
patch, on I2C0 of classic ESP32 and ESP32-S3. Without the window:
`--entrada SHT1=30/70@4` (°C/%), and at the end the display is written to the
terminal.

## INA226 (current and voltage)

An INA226 on the board is found automatically: pcbsim reads its address from pins A0 and
A1 and looks for the shunt resistor between IN+ and IN−. The firmware reads over I2C the
real drop across that resistor and the voltage at VBUS. With the board in ngspice, the
drop includes that of the traces up to the INA226 pins, so a badly routed connection to
the resistor shows up in the reading. Without ngspice, the voltage is the DC solution's
current times the resistance.

The model has all the registers, conversion times, averaging, triggers and alerts (only
through the Mask/Enable register). Not modeled: the ALERT pin, the chip's offset and gain
errors, and boards with more than four INA226 or with them on a controller other than
I2C0. Voltages reach the chip at the end of each clock step (1 ms). It requires the
rebuilt QEMU (`pcbsim instalar-qemu --compilar`).

## AI preparing and running the simulation (MCP)

There are two places to talk to the AI: the Claude app (or Claude Code), and the
**Assistente** button in the window's top bar, which uses the Claude Code installed on
the Mac with each person's own login. The panel is built to take other AIs, but only
Claude is connected for now; anything it saves or downloads asks for permission (see
[docs/assistente.md](docs/assistente.md), in Portuguese). Both use the same MCP server.

`pcbsim mcp` is an MCP server: the AI uses it to inspect the board, write the `.pcb_sim`
and run tests, while the simulation continues to run without AI. The tools:

| For | Tools |
| --- | --- |
| Inspecting the board | `inspecionar_placa` (MCU, connectors with each pin's GPIO, peripherals, parts needing descriptions), `pinos_firmware` (what the code does with each GPIO) |
| Testing and running | `testar_placa`, `simular`, `escrever_cenarios`, `correr_cenarios` |
| Measuring | `medir` (multimeter), `temperaturas`, `netlist_spice` |
| Preparing the `.pcb_sim` | `formato`, `listar_perifericos`, `criar_pcb_sim`, `ler_pcb_sim`, `validar_pcb_sim`, `escrever_pcb_sim` |
| Parts and datasheets | `procurar_componente`, `ler_datasheet`, `guardar_ficha` (kept in the library for the next boards), `modelos_spice_em_falta` |
| 3D models | `modelos3d_em_falta`, `associar_modelo3d`, `propor_modelo3d`, `guardar_modelo3d` (only after you confirm the dimensions) |

`escrever_pcb_sim` validates before writing and returns errors for the AI to correct; with
errors it does not save, unless `forcar = true`. No tool writes inside the KiCad or
firmware folders: the `.pcb_sim` and the project library stay in the workspace.

In the Mac app, the **Ligar ao Claude Desktop** (connect to Claude Desktop) button in
Início does the same with the app's own Python (see [docs/app-mac.md](docs/app-mac.md)).
In the terminal:

```sh
pcbsim mcp --instalar        # adds it to Claude Desktop (saves a copy of the configuration)
claude mcp add pcbsim -- "$(which python)" -m pcbsim mcp   # in Claude Code
```

Then, in the conversation: "prepare the simulation for the board in
~/projetos/minha-placa".

## 3D models

The window shows the same 3D models as KiCad (STEP or WRL specified for each
footprint), in this order: project folder (`${KIPRJMOD}`), KiCad installation
(or `KICADn_3DMODEL_DIR` variables), cache in `~/.pcbsim/modelos3d`, and finally
the official KiCad library, which is downloaded once and cached. STEP files are
read in the window itself with occt-import-js (`src/pcbsim/modelos3d.py`,
`ui/occt-worker.js`).

For parts without a model (custom footprints or unavailable models), pcbsim creates a
box or a cylinder when it generates the `.pcb_sim`, sized from the footprint. The height
is marked as assumed until you confirm it.

There is also a library of manually associated models. In the window, **N sem modelo** (bottom
right) lists them by footprint, with **Importar STEP…**. The model is stored in
`~/.pcbsim/biblioteca/modelos3d/` and serves every board with the same footprint.
It can also be associated by MPN or by reference in the project library. Parts
without a model keep the simple generated shape for their type.

```sh
pcbsim modelos3d pasta                                   # where each model comes from and which are missing
pcbsim modelos3d pasta --importar rele.step --para K1    # associate it with K1's footprint
pcbsim modelos3d pasta --criar                           # create the missing ones (as when generating the .pcb_sim)
pcbsim modelos3d pasta --para C3 --altura 12.5           # confirm the height of C3
```

`modelos3d.toml` format and options: [docs/modelos3d.md](docs/modelos3d.md).

## Inputs (buttons and analog signals)

Buttons on the board itself (for example SW2 on IO0) are pressed in the 3D view,
and those attached to connectors are pressed in the panel. The level reaches
firmware through the ESP32 GPIO_IN register thanks to a patch to Espressif QEMU
(`src/pcbsim/qemu_patches/entradas-gpio.patch`). A button on EN resets the chip.
GPIO interrupts (`attachInterrupt`: edges and levels) work on both classic ESP32 and
ESP32-S3.

An `analogico` signal on a connector (potentiometer, sensor) has a slider in the
panel card; voltage reaches `analogRead` through ADC1 or ADC2 (ESP32: GPIO32-39
and 10 other pins; ESP32-S3: GPIO1-20), with the attenuation and resolution
chosen by firmware.

Without the window, for tests:
`pcbsim simular pasta --sem-interface --entrada SW2=1@3 --entrada SW2=0@5`, or
for an analog input, `--entrada J3.1=2.5@2` (volts).

## Support the project

NeoSim is free of charge and free software. If it saved you from ordering a faulty
board, you can support its development with a one-time or monthly donation on
[GitHub Sponsors](https://github.com/sponsors/rafaelandresmaio2005-ui). It is voluntary
and gives nothing in return: the app is the same for everyone. Reporting bugs and
[contributing](CONTRIBUTING.md) help too.

## Third-party code

- The interface uses code from
  [OrcaSlicer](https://github.com/SoftFever/OrcaSlicer) (**AGPL-3.0**) in
  `src/pcbsim/ui/orca/`: the list and license are in
  `src/pcbsim/ui/orca/ORIGEM.md`. Therefore all of pcbsim is
  AGPL-3.0-or-later: anyone distributing the app must also provide the source
  code.
- three.js, occt-import-js, and OCCT in `src/pcbsim/ui/vendor/` (licenses in the
  same folder).
- The QEMU patch (`src/pcbsim/qemu_patches/`) modifies QEMU and is distributed
  under QEMU's license, **GPL-2.0-or-later**.
- `examples/reles-4-canais/` is an open third-party project (CERN-OHL-P; see
  `ORIGEM.md` and `LICENSE` in that folder).

## License

pcbsim is free software under the **GNU Affero General Public License v3.0 or
later** ([LICENSE](LICENSE)), because it includes OrcaSlicer code (AGPL-3.0).
Exceptions are listed under [Third-party code](#third-party-code).
