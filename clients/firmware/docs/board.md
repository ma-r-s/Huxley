# The walkie's own board (T1.64)

Status: **proposal, 2026-12-09**. Nothing designed or ordered yet. This
file is the dream spec: what the walkie's custom PCB must fix, what it
keeps, what it drops, how we design it with AI help, and how we make the
first spin work. "HX board" is a working name.

Today the walkie is a Waveshare ESP32-S3-AUDIO-Board in the HX-1 case,
two 18650 cells in holders, a rocker in the battery lead and a lever on
GPIO7 ([`../README.md`](../README.md), [`../enclosure/README.md`](../enclosure/README.md)).
It works, and two months at the home showed exactly where the hardware,
not the firmware, is the limit.

## Why: what the field showed

Each row comes from production logs on the Pi, a triage entry or the
enclosure brief.

| Problem                         | Evidence                                                                                                                                                                                                        | On the board                                                                 |
| ------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| No network without Wi-Fi        | At the home the walkie rides his phone's hotspot. It was **offline 18 days straight** (Oct 19 to Nov 6) because the hotspot stays off after the phone restarts, and he can't see that (T1.63).                  | LTE modem + SIM; Wi-Fi stays the first choice                                |
| Battery level is not a level    | A divider on the cell, read by the ADC (F-0025). The log shows **4368 mV** (no Li-ion cell rests above 4.2 V: it reads the charger), **96 % to 6 % in 86 min** (Dec 8-9) and **100 % to 3 % in 2.3 h** (Nov 8). | A fuel gauge that counts charge in and out, and reports current              |
| Can't tell if it is charging    | Only a 5V divider hack in the harness could (W7).                                                                                                                                                               | The charger's status and ADC on I2C                                          |
| Off means no charge, cold boots | The rocker cuts the battery (T1.57): **111 of 186** connects in the kept logs follow a cold boot (`reset=POWERON`); switched off it can't charge.                                                               | Battery always on the charger; a power key the firmware reads                |
| Stuck in download mode          | GPIO0 shared with the expander's INT# booted download mode until a power cut (F-0020); no reset pinhole (dropped).                                                                                              | GPIO0 only for BOOT; a watchdog, or a 15 s hold, power-cycles it in hardware |
| Wires to the header             | The lever reaches GPIO7 through a ribbon and the header that also carries 5V and 3V3 (a short there hits the cell).                                                                                             | Lever, key and cells on keyed connectors                                     |
| An always-on green light        | The charger's STAT LED (LED1), not firmware's.                                                                                                                                                                  | Every light under firmware control                                           |
| Hunting for USB-C blind         | The enclosure brief already asked for a dock (pogo pins).                                                                                                                                                       | Dock pads on the case's bottom face                                          |

The cheap answer to the first row exists and stays valid: a USB-powered
4G pocket router with its own SIM next to his bed (T1.63, "Not chosen
now"). It fixes the network this month for about the price of one board,
and touches nothing.

LTE is also what drives most of this board's complexity: two cells, bulk
capacitors, level shifters, a monthly top-up, a second antenna. So the
modem is designed as an **island a spin can leave unpopulated**. If PPP
over UART fails on spin 1, or a month on the router shows it is enough,
the first boards ship Wi-Fi only and nothing else changes. Every other
row needs the board either way.

## The board in one picture

```
      USB-C ──┐   ideal-diode OR   ┌── dock pads (5V, GND)
              └─────────┬──────────┘
                        ▼
          ┌───────────────────────────┐     ┌─────────────────┐
          │ BQ25622 charger           │◄───►│ 1S2P Li-ion     │
          │ power path, QON key,      │     │ NTC, DW01A,     │
          │ ship mode, ADC            │     │ BQ27220 gauge   │
          └─────────────┬─────────────┘     └─────────────────┘
       SYS: 3.52 V min on the dock, the cell itself on battery
      ┌─────────────────┼──────────────────────────┐
      ▼                 ▼                          ▼
┌───────────┐   ┌──────────────┐           ┌──────────────┐
│ load sw.  │   │ 3.3 V        │           │ TPA2013D1    │──► speaker
│ + bulk C  │   │ buck-boost   │           │ amp, boost   │
└─────┬─────┘   └──────┬───────┘           └──────▲───────┘
      ▼                ▼                          │
┌───────────┐ 1.8 V ┌─────────────────┐  I2S  ┌───┴─────┐
│ SIM7670G  │◄─LS──►│ ESP32-S3 module │◄─────►│ ES8311  │─┐ DAC out:
│ + SIM     │ UART  │ 16 MB + 8 MB    │       │ ES7210  │◄┘ echo ref (in 3)
└─────┬─────┘       └─┬────┬────┬─────┘       └───▲─────┘
      ▼               │    │    │                 └── 2 mics
 LTE dipole      Wi-Fi     │    └── WS2812 ring, lever, power key
                antenna    └── I2C: gauge, charger, codecs
 watchdog (open drain) ──► charger QON           LS = level shifter
```

## Keep, fix, add, drop

Read off Waveshare's schematic v1.1 (`../enclosure/reference/`).

**Keep, copied verbatim** (proven in his walkie; the firmware's audio path
runs unchanged):

- ESP32-S3 with 16 MB flash and 8 MB PSRAM (the 4 MB playback ring)
- ES8311 codec, ES7210 mic ADC, two analog MEMS mics
- The echo loop: the ES8311's DAC outputs (OUTP/OUTN, before the amp)
  through the passive network into ES7210 input 3 (the echo gate measured
  100 % of tone and speech frames gated, 2026-10-14)
- The WS2812 ring (power-on rainbow, voice lights)

**Fix**: battery measurement, charging status, the power switch, GPIO0,
the always-on LED (table above), and the amp: louder on a cell.

**Add**: LTE modem + SIM behind level shifters (the island), fuel gauge,
power-path charger with a key and a thermistor, an external watchdog on
that key, a load switch so the ESP can power-cycle a hung modem, dock
pads, test pads.

**Drop**: LCD and touch connectors, camera connector and its two LDOs, TF
slot, RTC chip (the ESP keeps time, SNTP or the network sets it), TCA9555
expander (enough GPIOs once the camera and LCD are gone), FSUSB42 USB
switch, the 2 x 9 header.

**Later**: a haptic motor (DRV2605L, as in LILYGO's design). No row in
the table asks for it yet.

## Parts

**References to copy.**

- The charger block is TI's **BQ25622EVM**, schematic and layout copied
  verbatim: the block that decides whether the board turns on must be a
  proven one.
- LILYGO's **T-LoRa Pager** shows the same pattern working: an ESP32-S3
  handheld whose charger QON pin is the power key, with a BQ27220 gauge
  and ES8311 + NS4150B audio (its charger is the BQ25896). Its schematic
  is public
  ([LilyGoLib/schematic](https://github.com/Xinyuan-LilyGO/LilyGoLib/tree/master/schematic)).
- Espressif's **Korvo-2 V3.1** for the mics and the echo loop.
- SIMCom's **A7670 hardware design guide** for the modem's supply, level
  shifting and PWRKEY.

Stock was checked in JLCPCB's library (jlcsearch mirror) on 2026-12-09.
None of these is a JLC Basic part, so each one adds a loading fee.

| Block        | Part                                                                                                                             | LCSC                                                         | Why                                                                                                                                                                                                                                   |
| ------------ | -------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Modem        | **SIMCom SIM7670G** (LTE Cat-1bis, LTE only) on pads that also take the A7670SA                                                  | C45935408                                                    | Covers B2/4/5/7/28/66, every LTE band in Colombia; no GSM, so ~0.6 A peaks; sleep 0.8 mA; FCC/PTCRB/GCF/CE. Fallback A7670SA, forced LTE-only                                                                                         |
| Modem I/O    | 2T45-class translators (74AXC/LVC), the 1.8 V side fed from the modem's VDD_EXT; PWRKEY and RESET through open-drain transistors | to pin                                                       | The modem's UART is 1.8 V (2.1 V absolute max) and the ESP reads high only above 2.48 V: wired straight, neither side works. An intent test: no 3V3 net touches a 1.8 V modem pin                                                     |
| Modem supply | Load switch with controlled slew, then ≥ 100 µF at the modem pins (≥ 300 µF if the A7670SA goes on)                              | to pin                                                       | The ESP cuts power only after an AT power-off or on a hang (SIMCom §3.1.2). The modem's USB, VBUS and USB_BOOT go to test pads: its firmware updates over USB only                                                                    |
| SIM          | Nano-SIM push-push socket + ESD                                                                                                  | to pin                                                       | A Claro prepaid line; an MFF2 eSIM chip only pays with an IoT SIM                                                                                                                                                                     |
| Antennas     | LTE: ground-plane-independent flex dipole on u.FL, ≥ 15 mm from the cells. Wi-Fi: the module's u.FL                              | to pin                                                       | No matching network on the board: a dipole needs none, and without a network analyser nobody could tune one. Both on the case walls away from his hand                                                                                |
| SoC          | ESP32-S3-WROOM-1U-N16R8                                                                                                          | to pin                                                       | The same chip, memory and firmware; a pre-certified module, so no RF matching of our own; u.FL puts the antenna where the hand isn't                                                                                                  |
| Charger      | **BQ25622**, copied from the BQ25622EVM                                                                                          | C6135214 (5.9k)                                              | 3.5 A buck charger with power path, QON key, ship mode 0.15 µA, ADC for VBUS, VBAT and both currents. A 103AT NTC on the cells into TS (JEITA); charge at 1-1.5 A; no LED on STAT; firmware kicks its 50 s watchdog. Fallback BQ25895 |
| Fuel gauge   | **BQ27220** + 10 mΩ 1 % sense resistor, laid out as TI's system-side gauge                                                       | C528617 (40.9k)                                              | Counts charge and reports signed current (±80 mV across 10 mΩ reads up to 8 A). Its CEDV setup lives in RAM: firmware rewrites capacity and EDV thresholds after every gauge reset; GPOUT to a GPIO. Fallback: the charger's own ADC  |
| Watchdog     | Supervisor with a watchdog input and open-drain output to QON (STWD100 or TPS3828 class; TPL5010 is not stocked at JLC)          | C46043 candidate (33k); output type checked in the pin table | A hang recovers with nobody holding a button for 15 s, docked or not                                                                                                                                                                  |
| Protection   | DW01A + 2 × FS8205A in parallel                                                                                                  | C351410 / C2830320                                           | Two FETs move the trip from ~3 A to ~6 A for modem bursts. Whether DW01A releases only when the load goes away is a bench question                                                                                                    |
| 3.3 V        | TPS63802 buck-boost                                                                                                              | C2845237 (33k)                                               | 2 A from 2.3 V in, against ~1 A worst-case 3.3 V load: the ESP stays up while the modem drags the cell down                                                                                                                           |
| Audio        | ES8311 + ES7210, unchanged                                                                                                       | C962342 / C365743                                            | Firmware drives them today. ES7210 stock was thin in an older snapshot: buy on the day                                                                                                                                                |
| Amp          | **TPA2013D1** (boost built in)                                                                                                   | C129808 (792)                                                | 2.2 W into 4 Ω at 1 % distortion from a 3.6 V cell, steady as it drains. Its input network is recomputed: its 15 kΩ input won't take Waveshare's 150 kΩ (a copy loses ~10x gain). Fallback NS4150B on a TPS61023 5 V boost            |
| Mics         | 2 × GTA3526BA-2 analog MEMS                                                                                                      | C50275763                                                    | -38 dBV, 66 dB SNR (Espressif asks for -38 dBV and 62 dB); 4-6.5 cm apart                                                                                                                                                             |
| Dock         | Gold pads + two magnets on the device, an ideal-diode OR behind them; pogo pins (2 per rail) + USB-C on the dock                 | C2988082                                                     | Nothing on the device wears; magnets key it; USB-C never puts 5 V on the exposed pads; a TVS on the pads; the charger's VBUS status says "docked"                                                                                     |
| Lever, key   | Keyed connectors, a TVS on each line                                                                                             | to pin                                                       | Lines a hand touches                                                                                                                                                                                                                  |
| Cells        | A matched, pre-welded 1S2P pack of 18650s rated 8-10 A (Molicel M35A, Samsung 35E), the NTC on it                                | n/a                                                          | Barely sag on modem bursts; welded, because a spring holder dropped is a brownout                                                                                                                                                     |

**The power key, as the BQ25622 actually behaves** (datasheet SLUSEG2D
§8.3.9):

- **Off on battery**: firmware hears the press, says goodbye and writes
  ship mode (0.15 µA). A press or docking wakes it. BATFET_DLY goes to
  25 ms (its default is 12.5 s).
- **Off on the dock**: ship mode can't be entered with power present, and
  docking exits it, so docking an "off" walkie boots it. Off on the dock
  is therefore a firmware state: speaker, lights and mic silent, still
  charging, still reachable. That is T1.57's intent ("off should be
  completely silent") with the charge it lacked.
- **A hung board**: QON held low 9.0-14.5 s (12.5 typical) power-cycles
  it; tell him 15 s. On the dock that works only after firmware sets
  BATFET_CTRL_WVBUS, which resets to 0 with every ship-mode or
  undervoltage exit. So the watchdog on QON, not the button, is what
  guarantees recovery.

**Echo reference** as on Korvo-2: the ES8311's DAC output through a
divider into ES7210 input 3, after the DAC and before the amp, so any amp
works with it, peaking at -3 to -5 dB at full volume. Do not use amps
with automatic level control or anti-clipping (TPA2028D1, NS4158, HT6872).
They make the echo path nonlinear, so compress speech digitally before
the DAC instead. The biggest loudness lever is the speaker itself: 4 Ω,
3 W, as large as the case allows, in a sealed back volume.

**Not chosen:**

- **X-Powers AXP2101 PMU** (LILYGO and M5Stack use it): the whole system
  is capped at 2 A, its charger is linear at 1 A (7 h and 1.3 W of heat
  for 7 Ah), and its gauge reads voltage only.
- **MAX17048 gauge**: voltage only, and the charger's ADC already reads
  VBAT and signed battery current.
- **Qi charging:** a 30-50 mm ferrite coil kept away from the steel cells,
  a transmitter base, heat, and a blind user still needs a cradle to line
  it up.
- **Smart amps** (TAS2563, AW88298): a digital echo reference, hard
  packages, and JLC stock of 6 to 250.
- **Thin or no JLC stock:** MAX17049, STC3117, BQ25620, BQ25896, MAX16150.

## Cellular in Colombia

- **Bands.** Claro runs B2, B4, B7 and B28; Tigo B4 and B28; WOM B4, B7
  and B28; Movistar B2, B4, B5 and B28. The 2023 auction sold only
  3.5 GHz, so this map is stable. A module needs B2, B4 (or B66), B5, B7
  and B28.
- **No LTE-M.** Only Movistar launched Cat-M1 (2024), and Tigo finished
  buying Movistar in 2026, so its future is unclear. NB-IoT isn't
  commercial. Cat-1bis on plain LTE works on every network.
- **No 2G fallback.** There is no national shutdown date and Movistar has
  already switched 2G off. The design is LTE-only.
- **SIM and cost.** Claro prepaid: 12 GB for 30 days is COP 24,000; 30 GB
  is COP 34,000, both allowed in "módems". The package must be bought
  again every 30 days, and on a prepaid line a lapsed package means no
  data at all, so huxley-watch needs a "data runs out in N days" alert.
  IoT SIMs (Hologram, 1NCE, Telnyx) cost US$30-125 a month for the same
  data: rejected.
- **IMEI.** Since October 2025 (CRC Resolution 7811) operators can't
  refuse a device for lack of homologation, but an unregistered IMEI is
  still blocked. Register the module's IMEI on the line (Mi Claro app or
  \*611#).
- **The first thing to prove.** esp_modem runs PPP with any modem, but
  nobody has published PPP over UART on the SIM7670G yet (Waveshare's
  board uses USB). That is the first test on the dev board. Fallbacks:
  the A7670SA, or TLS inside the modem over AT commands, the way
  xiaozhi's `esp-ml307` does it.

## Power and data

Estimated from datasheets and the firmware's own readings; spin 1
replaces each with the board's own measurement (the gauge reads battery
current; two 18650s, ~6 Ah usable).

| State                                 | Draw                                         | Two cells |
| ------------------------------------- | -------------------------------------------- | --------- |
| Idle on Wi-Fi, power save off (today) | ~110 mA                                      | ~55 h     |
| Idle on Wi-Fi, power save on          | 25-45 mA                                     | 130-240 h |
| Idle on LTE, 30 s keepalive           | 25-60 mA, more if Claro holds the radio long | 100-240 h |
| Talking on LTE                        | 450-800 mA                                   | 7.5-13 h  |
| Playing loud on LTE                   | ~550 mA                                      | ~11 h     |

- **A typical day** (19 h idle, 1 h talking, 4 h listening) is about
  3.5 Ah on LTE: **1.7 days on two cells, 0.85 on one.** Keep two cells.
- **On battery, SYS is the cell.** The charger holds SYS at 3.52 V only
  with power present; on battery SYS follows the cell, minus the drops
  through protection, sense resistor and battery FET. The modem degrades
  below 3.4 V and shuts down soon after, so the gauge's 0 % (EDV0) sits at
  the modem's floor (~3.5 V loaded), and below it the firmware drops to
  Wi-Fi only and says so. The buck-boost keeps the ESP up to the end.
- **What sets idle power on LTE** is the keepalive interval, not the
  modem. Each keepalive wakes the radio for the operator's inactivity
  timer (5-20 s). On cellular, stretch the keepalive to just under
  Claro's NAT timeout, measured on spin 1.
- **Data.** Opus at 32 kbps is about 21 MB per hour of playback with
  every header counted. The busiest day in the kept logs was 3.6 h of
  audio and 48 MB down. Plan **2-4 GB a month**; the 12 GB package covers
  it with room.
- **Heat.** Charging 7 Ah in a closed PLA case (PLA softens near 55-60 °C,
  Li-ion should not charge above 45 °C): 1-1.5 A overnight, the NTC with
  JEITA on, and a closed-case charge at 35 °C ambient before he gets it.
- **Today's cheapest battery gain** is Wi-Fi power save, a firmware
  change for the current board (W7 left it to a measurement).

## How we design it

**Where AI-assisted PCB design stands (checked 2026-12-09).** AI is good
at four jobs: schematic as code, part lookup, running the checks, and
being a second reader. Layout is still where the work and the risk are.
Every credible first-spin success follows the same pattern: the
schematic is generated from text, an outside tool checks each stage, and
a person does the floorplan and the critical nets.

- Closest to us: **TouchSynth**, a 4-layer mixed-signal board made with
  Claude Code, KiCad 10, Freerouting and JLCPCB. It took 19 h from the
  first prompt to the order, and the first spin worked (one solder bridge
  on a hand-soldered part). The person's main job was the floorplan,
  after a 2-layer attempt failed to route
  ([write-up](https://cpldcpu.github.io/2026/11/14/touchsynth/)).
- **Anthropic with Diode**: Claude designed three 4-layer prototypes,
  one of them a voice-assistant hub, and Diode built them from its files.
  They were not electrically validated and had no antenna tuning; the
  model scored 69 % on Diode's placement-and-routing benchmark
  ([Anthropic](https://anthropic.com/research/claude-electronics-design)).
- **Quilter** did the layout of an 843-part, 8-layer Linux board. Its own
  CEO says "a solid man-week" of human work still went in, and Quilter's
  docs tell you to place antennas yourself
  ([project](https://www.quilter.ai/project-speedrun)). Its free tier
  is an optional second opinion on layout. (Boards on the free tier may
  be used to train its engine.)
- Failures worth learning from:
  - A header with its pins numbered the other way put every signal in
    the wrong place
    ([post](https://tinycomputers.io/posts/what-routing-314-nets-taught-me-about-ai-assisted-pcb-design.html)).
  - A short between two nets passed ERC as a mere warning; only a
    pin-by-pin netlist comparison caught it
    ([JLCPCB](https://jlcpcb.com/blog/kicad-mcp-how-to-design-a-pcb-with-claude-code)).
  - Nobody publishes accuracy figures for AI schematic review, so it
    counts as an extra reader, never as sign-off.

**Our toolchain**, the enclosure's pattern applied to copper: the design
is text in git, tests assert what it must be, and fresh critics review it.

| Job               | Tool                                                                                            | Why                                                                                                             |
| ----------------- | ----------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| Schematic as code | Diode's `pcb` (Zener, Starlark), pinned; SKiDL 3.0 as the fallback                              | Python-like, written for Claude, writes plain KiCad 10 projects, `pcb test` asserts nets and values             |
| Board and checks  | KiCad 10.0.x + `kicad-cli` (`sch erc`, `pcb drc --schematic-parity`, JSON out)                  | Runs headless; pytest reads the JSON and fails the build on any violation                                       |
| Routing           | By hand: RF feeds, USB pair, modem power, charger and amp loops. Freerouting 2.6 for the rest   | Automated routing is fine for ordinary nets, not for the nets that decide whether the board works               |
| Parts             | LCSC part numbers pinned; stock checked with jlcparts/jlcsearch in a test                       | A part out of stock on order day fails a test, not the order                                                    |
| JLC files         | KiBot (BOM, placement with rotation fixes)                                                      | Wrong part rotation in assembly is the classic JLC loss                                                         |
| Fit               | KiCad STEP into `../enclosure` (build123d) fit tests                                            | Board outline, antenna keep-outs, button and dock positions checked against the case before anything is ordered |
| Review            | kicad-happy (power tree, dividers, ESD), fresh Claude critics, JLC's DFM, r/PrintedCircuitBoard | Several independent readers; none is sign-off on its own                                                        |

KiCad MCP servers exist (kicad-mcp-pro is maintained and read-only by
default), but we generate files and run CLIs, and use MCP to read only.
Pin every tool's version: the area moves monthly, and KiCad 11 (expected
around February 2027) drops the old Python bindings.

**Rules the agent works under:**

1. **No pin from memory.** Symbols and footprints come only from the
   vendor or from JLC's library, keyed by LCSC number. Each IC gets a
   test comparing its symbol's pins against the datasheet's pin table,
   and a separate critic extracts that table from the datasheet.
2. **Intent tests, not just ERC.** Every I2S line from codec to ESP, no
   strapping pin used as an input, the charger's current-set resistor
   math, the gauge's sense resistor, the USB-C CC resistors, ESD on the
   SIM and USB, a decoupling cap on every power pin.
3. **Cite or abstain.** Every value in the schematic cites its datasheet
   page or reference design. An agent that can't cite one says so.
4. **A person signs off the floorplan.** The agent proposes it from the
   case (where the lever, the dock, the speaker and the two antennas sit)
   and Mario checks it rendered in 3D before anything is routed.

## How we make the first spin work

1. **Copy circuits, don't invent them.** Waveshare's audio block is
   already proven in his walkie; the charger is TI's EVM verbatim; the
   module, modem and gauge each follow their vendor's reference. The only
   new design is how they connect (and the amp's input network, which
   can't be copied).
2. **Spin 1 is the prototype; no dev kits.** Five boards from JLC cost
   less than an evaluation-board rig plus a spin, and they test the real
   layout, which a rig can't. The scripted cases a rig would have run
   (the key on battery and on the dock, a cold boot with a flat pack on a
   weak dock supply, DW01A overcurrent recovery, the modem's droop near
   3.5 V, PPP over UART) run on spin 1 instead. Decided 2026-12-09.
3. **The board measures itself.** The BQ27220 reports battery current
   and the BQ25622's ADC reports VBUS, VBAT and both currents, so every
   state (idle on Wi-Fi, idle on LTE, talking, playing loud) is logged by
   the firmware with no meter. Modem bursts are too fast for either: bulk
   capacitance is sized from SIMCom's hardware design guide with
   unpopulated footprints for more.
4. **Footprints are cheap, respins are slow.** The modem island can be
   left unpopulated; a 0 Ω link in every rail lets it be cut, or a
   multimeter put in series; a test point on every rail and bus.
5. **Bring-up is a script.** `tools/bench.py` grows a `board` check list
   run through a pogo-pin jig: rails in range, gauge and charger answer
   on I2C, the watchdog's power cycle fires, the modem registers on the
   network, the audio loopback self-test passes (it exists), the lever and
   the key register, Wi-Fi and LTE RSSI against the old board side by
   side.
6. **Free reviews first.** Fresh AI critics, kicad-happy and
   r/PrintedCircuitBoard read the schematic and the power and RF
   floorplan before ordering. A paid hour of an EE who has shipped Li-ion
   cellular products only if spin 1 fails in the power path.
7. **Order five, plan two spins.** JLCPCB 4-layer, five PCBs, three
   assembled. Spin 1 is for learning; spin 2 (fixes, the case) is the one
   that goes to him.

## Phases

| #   | Phase             | Done when                                                                                                                        |
| --- | ----------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| 0   | Now, no board     | The 4G pocket router covers his network (T1.63); a Claro SIM in any phone at his bedside shows LTE signal                        |
| 1   | Schematic as code | `pcb test`, ERC and pin-table tests green; every part in stock at JLC; critics' findings closed                                  |
| 2   | Layout            | Floorplan from the case, signed off in 3D; DRC green with schematic parity; the STEP passes the enclosure fit tests              |
| 3   | Spin 1            | Five PCBs, three assembled; the bring-up script and the scripted power cases pass; PPP over UART works or the island stays empty |
| 4   | Case + spin 2     | HX case revised for the board; a closed-case charge at 35 °C passes; a week on the bench; then it replaces his walkie            |

## What spin 1 costs

Priced from JLC's parts data (jlcsearch, 2026-12-09, unit price at low
quantity) and JLC's published assembly fees. The exact figure comes from
JLC's quote page once phase 1 writes the BOM; a test prices it.

| Per board                                                 | US$    |
| --------------------------------------------------------- | ------ |
| ESP32-S3-WROOM-1U-N16R8 module                            | 5.15   |
| BQ25622 charger                                           | 4.75   |
| Everything else in the core (gauge, rails, audio, lights) | 9.00   |
| **Core**                                                  | **19** |
| SIM7670G modem module                                     | 15.05  |
| Level shifters, SIM socket, u.FL, load switch, bulk caps  | 2.00   |
| **Modem island**                                          | **17** |

| Order (five 4-layer PCBs, shipped to Colombia) | Total US$ |
| ---------------------------------------------- | --------- |
| **Three assembled, modem on all** (the plan)   | 185-250   |
| Five assembled, modem on all                   | 255-325   |
| Five assembled, Wi-Fi only                     | 170-235   |

The range is JLC's fees: about 25 non-basic part types at US$1.5-3 each
to load, and US$8 (economic) or US$25 (standard) setup if a part needs
standard assembly. Colombian import charges not included. A typical
hobby board lands near US$100 for five because it carries no modules;
this one carries US$20 of modules per board.

Beyond the boards: the pre-welded 1S2P pack with its NTC (about US$25
per walkie), a flex LTE dipole (a few dollars) and a Claro prepaid SIM
(COP 24k), all parts of the walkie itself.

## Open for Mario

- **Dock or USB-C only.** The spec assumes a magnetic dock (the enclosure
  brief raised it); it changes the case and adds a second small build.
- **The name.** "HX board" is a placeholder.
- **Money.** Two spins at about US$185-250 each (above), the pack and
  the SIM. No dev kits, no paid review unless spin 1 fails in the power
  path.

Decided here, reversible: off on the dock is silent but charging (T1.57's
intent); the modem is an island a spin can leave out; haptics wait for a
reason.
