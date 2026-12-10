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
          │ BQ25601 charger           │◄───►│ 1S2P Li-ion     │
          │ power path, QON key,      │     │ NTC, DW01A,     │
          │ ship mode, JEITA          │     │ BQ27220 gauge   │
          └─────────────┬─────────────┘     └─────────────────┘
       SYS: 3.5 V min on the dock, the cell itself on battery
      ┌─────────────────┼──────────────────────────┐
      ▼                 ▼                          ▼
┌───────────┐   ┌──────────────┐           ┌──────────────┐
│ load sw.  │   │ 3.3 V LDO    │           │ TPA2013D1    │──► speaker
│ + bulk C  │   │ TLV75733P    │           │ amp, boost   │
└─────┬─────┘   └──────┬───────┘           └──────▲───────┘
      ▼                ▼                          │
┌───────────┐ 1.8 V ┌─────────────────┐  I2S  ┌───┴─────┐
│ A7670SA   │◄─LS──►│ ESP32-S3 module │◄─────►│ ES8311  │─┐ DAC out:
│ + SIM     │ UART  │ 16 MB + 8 MB    │       │ ES7210  │◄┘ echo ref (in 3)
└─────┬─────┘       └─┬────┬────┬─────┘       └───▲─────┘
      ▼               │    │    │                 └── mic
 LTE dipole      Wi-Fi     │    └── WS2812 ring, lever, power key
                antenna    └── I2C: gauge, charger, codecs
 watchdog (open drain) ──► charger QON + LDO EN  LS = level shifter
```

## Keep, fix, add, drop

Read off Waveshare's schematic v1.1 (`../enclosure/reference/`).

**Keep, copied verbatim** (proven in his walkie; the firmware's audio path
runs unchanged):

- ESP32-S3 with 16 MB flash and 8 MB PSRAM (the 4 MB playback ring)
- ES8311 codec, ES7210 mic ADC, one analog MEMS mic (the firmware uses
  one; the second footprint stays empty)
- The echo loop: the ES8311's DAC outputs (OUTP/OUTN, before the amp)
  through the passive network into ES7210 input 3 (the echo gate measured
  100 % of tone and speech frames gated, 2026-10-14)
- The WS2812 lights (power-on rainbow, voice lights): seven in a bar
  above the cells and one under the faceplate's light hole (the floorplan)

**Fix**: battery measurement, charging status, the power switch, GPIO0,
the always-on LED (table above), and the amp: louder on a cell.

**Add**: LTE modem + SIM behind level shifters (the island), fuel gauge,
power-path charger with a key and a thermistor, an external watchdog on
that key and the 3.3 V enable, a resettable fuse per cell, a load switch so the ESP can power-cycle a hung modem, dock
pads, test pads.

**Drop**: LCD and touch connectors, camera connector and its two LDOs, TF
slot, RTC chip (the ESP keeps time, SNTP or the network sets it), TCA9555
expander (enough GPIOs once the camera and LCD are gone), FSUSB42 USB
switch, the 2 x 9 header.

**Later**: a haptic motor (DRV2605L, as in LILYGO's design). No row in
the table asks for it yet.

## Parts

**References to copy.**

- The charger block is TI's **BQ25601EVM**, schematic and layout copied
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

| Block        | Part                                                                                                                                                                                                                  | LCSC                                                         | Why                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| ------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Modem        | **SIMCom A7670SA-LASC** (LTE Cat-1, the Latin America model), locked to LTE in firmware, on pads that also take the SIM7670G                                                                                          | C18548276 (584)                                              | US$7.61, half the SIM7670G's US$15.05. Covers B1/2/3/4/5/7/8/28/66, every LTE band in Colombia; the A7670 family is the one ESP32 boards already run (LILYGO T-A7670). Its 2G hardware stays off: firmware locks it to LTE. Fallback SIM7670G (Cat-1bis, LTE only, no GSM, FCC/PTCRB) on the same pads; check the -LASC suffix's bands in its own datasheet                                                                                                                                                                                                                                                                            |
| Modem I/O    | TXS0108E 8-line auto-direction translator, the 1.8 V side fed from the modem's VDD_EXT; PWRKEY and RESET through open-drain transistors                                                                               | C17206 (53.6k)                                               | The modem's UART is 1.8 V (2.1 V absolute max) and the ESP reads high only above 2.48 V: wired straight, neither side works. One chip for TXD, RXD, RTS, CTS, DTR, RI (US$0.45 against two 2T45s at US$1.04); with the modem unpowered its outputs go high-impedance. Not BSS138: no on-resistance spec below 4.5 V gate, and 1.8 V can't drive it; SIMCom's transistor circuit stops at 115200 baud. An intent test: no 3V3 net touches a 1.8 V modem pin                                                                                                                                                                             |
| Modem supply | Load switch with controlled slew, then ≥ 600 µF at the modem pins                                                                                                                                                     | to pin                                                       | The A7670SA keeps 2G hardware (2 A peaks) even locked to LTE: SIMCom asks ≥ 600 µF when the source droops over 300 mV, and springs, FETs and the sense resistor do. Firmware also re-asserts LTE-only at every boot. The ESP cuts power only after an AT power-off or on a hang (SIMCom §3.1.2). The modem's USB, VBUS and USB_BOOT go to test pads: its firmware updates over USB only                                                                                                                                                                                                                                                |
| SIM          | Nano-SIM push-push socket + ESD                                                                                                                                                                                       | to pin                                                       | A Claro prepaid line; an MFF2 eSIM chip only pays with an IoT SIM                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Antennas     | LTE: ground-plane-independent flex dipole on u.FL, ≥ 15 mm from the cells. Wi-Fi: the module's u.FL                                                                                                                   | to pin                                                       | No matching network on the board: a dipole needs none, and without a network analyser nobody could tune one. Both flat on the inside of the roof, 22 mm from the cell cans and away from his hand (the floorplan)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| SoC          | ESP32-S3-WROOM-1U-N16R8                                                                                                                                                                                               | to pin                                                       | The same chip, memory and firmware; a pre-certified module, so no RF matching of our own; u.FL puts the antenna where the hand isn't                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Charger      | **BQ25601**, copied from the BQ25601EVM                                                                                                                                                                               | C468236 (4.3k)                                               | 3 A buck charger with power path (SYS min 3.5 V), QON key, ship mode 17 µA (~25 mAh a month), JEITA on a 103AT NTC into TS; charge at 1-1.5 A; no LED on STAT; firmware kicks its 40 s watchdog. US$1.22 against the BQ25622's US$4.75; what that loses is covered: no ADC (the gauge counts current), TS only works on the dock (a second NTC on the gauge reads the cells on battery), its QON reset needs the adapter absent (the watchdog also cuts the 3.3 V enable). Firmware clears EN_HIZ after every ship-mode exit or the dock won't charge (SLUSCK5A p.28). Fallback BQ25622 (QON reset on the dock with BATFET_CTRL_WVBUS) |
| Fuel gauge   | **BQ27220** + 10 mΩ 1 % sense resistor, laid out as TI's system-side gauge; a 10k NTC on BIN                                                                                                                          | C528617 (40.9k)                                              | Counts charge and reports signed current (±80 mV across 10 mΩ reads up to 8 A) and the cells' temperature on battery. Its CEDV setup lives in RAM: firmware rewrites capacity and EDV thresholds at every power-on and keeps the learned capacity in NVS, since a cell swap resets it; GPOUT to a GPIO. DSBGA at 0.5 mm pitch is within both fabs' limits. Fallback: voltage-only gauging                                                                                                                                                                                                                                           |
| Watchdog     | Supervisor with a watchdog input and open-drain output, stretched, to QON and to the 3.3 V LDO's enable (STWD100 or TPS3828 class; TPL5010 is not stocked at JLC)                                                     | C46043 candidate (33k); output type checked in the pin table | A hang recovers with nobody holding a button for 15 s, docked or not: off the dock QON power-cycles the board; on the dock the LDO's enable resets the ESP (the TLV75733P discharges its output), and the ESP resets the modem                                                                                                                                                                                                                                                                                                                                                                                                         |
| Protection   | DW01A + 2 × FS8205A in parallel                                                                                                                                                                                       | C351410 / C2830320                                           | Two FETs move the trip from ~3 A to ~6 A for modem bursts. Whether DW01A releases only when the load goes away is a bench question                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| 3.3 V        | TLV75733P 1 A LDO from SYS                                                                                                                                                                                            | C485517 (64k)                                                | US$0.20 against US$1.02 for the TPS63802 and its inductor, one loading fee fewer. Same efficiency on one Li-ion cell (3.3 V out of a 3.5-4.2 V cell is 79-94 %, a buck-boost ~90 %). Dropout ≤ 425 mV at 1 A, the ESP's 3.0 V floor and 355 mA Wi-Fi peaks hold from 3.4 V, below the gauge's 0 % at 3.5 V. The modem and amp run from SYS, not 3.3 V                                                                                                                                                                                                                                                                                  |
| Audio        | ES8311 + ES7210, unchanged                                                                                                                                                                                            | C962342 / C365743                                            | Firmware drives them today. ES7210 stock was thin in an older snapshot: buy on the day                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Amp          | **TPA2013D1** (boost built in), kept                                                                                                                                                                                  | C129808 (792)                                                | 2.7 W into 4 Ω, steady as the cell drains (SLOS520A). Not the HT6872 (US$0.11): no boost, 1.1 W at 1 % into 4 Ω at 3.6 V, sagging with the cell, and its anti-clipping pumps the gain on modem bursts, breaking the echo loop. Loudness is the feature for him. Its input network is recomputed: its 15 kΩ input won't take Waveshare's 150 kΩ (a copy loses ~10x gain). Fallback NS4150B on a TPS61023 5 V boost                                                                                                                                                                                                                      |
| Mics         | 1 × GTA3526BA-2 analog MEMS; a second footprint left empty                                                                                                                                                            | C50275763                                                    | -38 dBV, 66 dB SNR (Espressif asks for -38 dBV and 62 dB). The firmware uses one mic plus the echo loop (the other ES7210 channels are unused), so the second is fitted only if beamforming ever earns it                                                                                                                                                                                                                                                                                                                                                                                                                              |
| Dock         | A bought 4-pin magnetic pogo receptacle (hard-gold contacts, magnets built in) in the case floor, wired to a plug on the board, an ideal-diode OR behind it; the mating pogo half (2 pins per rail) + USB-C on the dock                                                                                                      | C2988082                                                     | Nothing on the device wears; magnets key it; USB-C never puts 5 V on the exposed pads; a TVS on the pads; the charger's VBUS status says "docked"                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Lever, key   | Keyed connectors, a TVS on each line                                                                                                                                                                                  | to pin                                                       | Lines a hand touches                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Cells        | Two 18650s in the case's spring holders (HX-1 already holds them, with a bar that presses them in a drop); each holder on its own plug and its own resettable fuse (3 A hold), joined on the board ahead of the DW01A | SMD1812P300 (C2892380)                                       | A pre-welded pack costs about US$25; the holders take cells we have. Loose parallel cells add a fault no board protection stops: a reversed cell or two at different charge dump current into each other. The per-cell fuses trip it. Charge both to within 0.05 V before fitting (the enclosure README's rule). 0 % is set from the modem's VBAT measured in a TX burst through springs, FETs and BATFET; a logged drop test                                                                                                                                                                                                          |

**The power key, as the BQ25601 behaves** (datasheet SLUSCK5A §9.4.4):

- **Off on battery**: firmware hears the press, says goodbye and writes
  ship mode (17 µA). A QON press or docking wakes it; firmware then clears
  EN_HIZ, or the dock won't charge.
- **Off on the dock**: ship mode can't be held with power present, so
  docking an "off" walkie boots it. Off on the dock is therefore a
  firmware state: speaker, lights and mic silent, still charging, still
  reachable. That is T1.57's intent ("off should be completely silent")
  with the charge it lacked.
- **A hung board**: off the dock, QON held low for the reset time
  power-cycles it (tell him 15 s). On the dock QON can't, so the watchdog
  also pulls the 3.3 V LDO's enable: the ESP restarts and power-cycles
  the modem. The watchdog, not the button, is what guarantees recovery.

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
- **MAX17048 gauge**: voltage only, US$1.95 against the BQ27220's
  US$0.63.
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
  commercial. Cat-1 or Cat-1bis on plain LTE works on every network.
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
  PPP over UART on an A7670 is the common ESP32 setup (LILYGO's T-A7670
  boards); nobody has published it on the SIM7670G (Waveshare's board
  uses USB), one more reason the A7670SA is the default. Proven on any
  ESP32 + A7670 board before spin 1 if one is at hand, else on spin 1.
  Fallback: TLS inside the modem over AT commands, the way xiaozhi's
  `esp-ml307` does it.
  Mario's LILYGO T-SIM7080-S3 can't stand in: its SIM7080G is Cat-M and
  NB-IoT only, Claro runs neither, and Movistar sells its Cat-M network
  to business M2M lines only (checked 2026-12-09).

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

- **The A7670SA's idle is the open question.** SIMCom lists 23 mA idle
  and 2 mA asleep (A7670 hardware design V1.04, Table 40) against the
  SIM7670G's 4.2 mA and 0.8 mA. If PPP keeps the modem awake that is
  about 0.45 Ah more a day. Spin 1 measures it; past ~0.3 Ah a day the
  SIM7670G goes on the same pads for US$7.44 more.
- **A typical day** (19 h idle, 1 h talking, 4 h listening) is about
  3.5 Ah on LTE: **1.7 days on two cells, 0.85 on one.** Keep two cells.
- **On battery, SYS is the cell.** The charger holds SYS at 3.52 V only
  with power present; on battery SYS follows the cell, minus the drops
  through protection, sense resistor and battery FET. The modem degrades
  below 3.4 V and shuts down soon after, so the gauge's 0 % (EDV0) sits at
  the modem's floor (~3.5 V loaded), and below it the firmware drops to
  Wi-Fi only and says so. The LDO keeps the ESP up to the end: it holds
  3.3 V down to about 3.4 V.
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
| Fit               | KiCad STEP into `../enclosure` (build123d) fit tests                                            | Board outline, antenna keep-outs, button and dock positions checked against the case before anything is ordered; the floorplan's blocks already run there (`huxcase/board_floorplan.py`) |
| Review            | kicad-happy (power tree, dividers, ESD), fresh Claude critics, the fab's DFM, r/PrintedCircuitBoard | Several independent readers; none is sign-off on its own                                                        |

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
3. **The board measures itself.** The BQ27220 reports battery current,
   voltage and the cells' temperature, and the BQ25601 reports charging
   and input status, so every state (idle on Wi-Fi, idle on LTE, talking, playing loud) is logged by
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
7. **Order five, plan two spins.** Five 4-layer PCBs, two or three
   assembled, at JLC or PCBWay (picked at the quote). Spin 1 is for learning; spin 2 (fixes, the case) is the one
   that goes to him.

## Where we push, and where we don't

Mario asked where to push (2026-12-09); a fresh critic checked the answer. About six
to eight of these boards will ever exist. A spin that fails costs about
US$210 and five weeks. Every IC swap left is worth about US$20 over
the product's life, and moves a block away from its vendor's reference.
Going from 18 to 24 part types costs at most about US$50, once. So the
effort goes, in order, to:

1. **A first spin that works and measures everything.**
2. **The product targets** below, each one measured.
3. **Cost**, as a tie-breaker between equals, never against 1 or 2.

**Settled, so nobody reopens them:**

- **The parts.** The ICs are locked (tier A below). The commodity parts
  are chosen by rule while the schematic is drawn (tier B).
- **The assembly.** Both faces, the heavy parts on the front, at
  PCBWay, which assembles both for its US$29 offer. One face was the
  rule until the floorplan (2026-12-09) showed the parts can't fit one
  face of the board the case holds.
- **The method.** Targets and envelope first, then the design, with
  every check running on every commit.

**What "best" means: targets.** Today's walkie is the floor: it gets
measured now on the same bench, and nothing on the new board does
worse. Spin 1 measures every target; spin 2 goes to him when each passes.
The bench stays silent: a 4 Ω load resistor replaces the speaker.

What he feels:

| Target           | Pass                                                                                                       | Measured by                                  |
| ---------------- | ---------------------------------------------------------------------------------------------------------- | -------------------------------------------- |
| Loud             | Drive at full volume at least today's walkie's; no clipping with the cell at 3.5 V                         | Amp output into the load resistor            |
| A day and a half | A typical day on LTE (19 h idle, 1 h talking, 4 h listening) uses at most 2/3 of the cells                 | The gauge's log; decides A7670SA or SIM7670G |
| An honest level  | Gauge current within 2 % of a meter; level within 5 points over a full discharge, after one learning cycle | Gauge against a meter and the charge counted |
| Always reachable | Wi-Fi to LTE and back with nobody touching it; LTE turn latency within 0.3 s of Wi-Fi                      | Server and firmware logs                     |
| Calls as today   | The echo gate holds                                                                                        | The firmware's shadow test                   |
| Comes back alone | A hang recovers, on battery and on the dock                                                                | Scripted watchdog test                       |
| Off is off       | Ship-mode draw at most 40 µA; on the dock it charges                                                       | A meter across the battery's 0 Ω link        |
| Same hands       | Lever, key, dock and case as today                                                                         | Enclosure fit tests, then Mario              |

What keeps it alive:

| Target                | Pass                                                                                                                                            |
| --------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| No desense            | LTE RSRP and SINR and Wi-Fi RSSI in the closed case move less than 3 dB with the charger, amp and LEDs each on                                  |
| Quiet under TX        | Mic and echo-reference noise floor unchanged with the modem at full transmit power                                                              |
| No brownout           | No reset with the cell at 3.5 V and the amp, modem and Wi-Fi peaking together                                                                   |
| Soft starts           | The modem's 600 µF charges through a slewed switch (gate RC designed) without tripping the DW01A or a fuse; dock hot-plug too                   |
| Flat pack             | A 3.0 V pack charges on the dock with the ESP held in reset                                                                                     |
| Safe if firmware dies | With the charger's I2C watchdog lapsed (defaults, ~2 A) charging stays safe: input capped in hardware by ILIM, NTC on a cell can, not the board |
| Dark is dark          | The LED ring's supply is switched off when dark (each WS2812 draws ~1 mA lit or not)                                                            |
| Exposed pins survive  | Every exposed line (dock, USB, SIM) clamps below the next part's absolute maximum (the LM66100 is a 5.5 V part); an intent test per line        |
| Safe charging         | Full overnight; a closed-case charge at 35 °C keeps the cells at or below 45 °C                                                                 |

**Parts in three tiers.**

- **A, locked:** module, modem, charger, gauge, codec, mic ADC, amp,
  LDO, level shifter, ideal diodes, watchdog, protection IC and FETs; 13
  part types, each on its vendor's reference. Changed only by a spin 1
  measurement against a target; the A7670SA's idle is the one open.
  Phase 1 re-checks the two swaps that needed extra circuits: the
  BQ25601's ship-mode exit and the watchdog on the LDO enable, and the
  TXS0108E on a push-pull UART against SIMCom's recommended translation
  (if there is none, the two 2T45s come back for US$0.59).
- **B, chosen by rule:** passives, connectors, fuses, bulk capacitors,
  TVS and ESD, NTCs, inductors, LEDs, switches. A JLC Basic or Preferred
  part first; every connector SMD (a through-hole leg means Standard
  assembly or hand soldering); one connector family; one value where two
  blocks can share; an extended part only when no Basic one meets the
  datasheet, with the reason written down.
- **C, footprint only:** second mic, extra bulk capacitance, haptics.
  Empty unless spin 1 asks.

**The envelope, fixed now.** Both faces (the floorplan), 0402 minimum,
0.4 mm IC pitch, 0.5 mm BGA. ENIG: flat for the LGA modem and the 0.5 mm DSBGA gauge through two
reflows, US$6 over OSP at PCBWay; no contact touches the board (the
dock is a bought receptacle in the case floor). 1.6 mm board on the standard 4-layer stackup, locked now
because the LTE feed's geometry depends on it. No via in pad, so the
gauge's centre ball must route out between its neighbours (checked in
the layout).

**The fab: PCBWay,** because it assembles both faces for its US$29
offer (three boards, ENIG, about US$207-220 landed); JLC's two-face
assembly lands at US$348-370 and is the fallback. The offer caps a
board at 200 placements and promises nothing until review, so the
schematic freeze counts placements (about 170-230 expected; empty
footprints don't count) and PCBWay confirms in writing before the
order. Expect 22-24 part types; PCBWay charges no fee per type.
PCBWay buys parts by manufacturer number, so its quote must show the
A7670SA-LASC sourced.

**Gates, in order.** After each, a change needs a reason in triage.

1. **Now:** targets, envelope, tier A.
2. **Baseline:** today's walkie measured on the bench: drive into the
   load resistor, idle draw, Wi-Fi RSSI.
3. **Rough floorplan:** which face points where, the dock contacts, the
   connector edges, the antennas, the jig's pads. Mario signs off the 3D
   render before the schematic freezes. Drawn 2026-12-09 (below);
   waiting for his sign-off.
4. **Schematic freeze:** tests green, critics closed, the type and
   placement counts reported, every target traced to a part or a test.
   Tier A stock checked the same day: stock is thin (584 modems, 792 amps at LCSC on
   2026-12-09). PCBWay buys by manufacturer number; a part it can't
   source is bought at LCSC and sent to it as customer-supplied stock.
5. **Layout freeze:** a fresh critic, kicad-happy, the fab's DFM check
   and a rotation check of the placement file; the test jig printed and fitted to the board's
   STEP.
6. **Firmware ready before the boards land:** charger, gauge and key
   drivers, ship mode, the watchdog, PPP, and the board check list in
   `tools/bench.py`.
7. **Quote both fabs** with the real files; order.
8. **First power-up by a written procedure:** a current-limited supply,
   the 0 Ω links closed one block at a time, each rail checked before
   the next.

## Rough floorplan

Drawn 2026-12-09 in the HX-1 model (`../enclosure/huxcase/board_floorplan.py`;
`tests/test_board_floorplan.py` fits it to the case); the renders and the
labelled plan are on the board page. Blocks are courtyards of part groups:
the floorplan fixes faces, outline, holes, plugs, antennas and dock, and
leaves placement inside each block to the layout. A fresh critic checked it.

- **Two faces.** The board the case holds is about 3,140 mm² a face: the
  free section above the speaker, inside the tub's screw blocks, the
  USB-C boss and the lever's pivot. The courtyards total about 2,800
  mm², 89 % of one face, where a first spin of this kind routes at 40-55
  %. On two faces: 52 % front, 37 % back. No one-face layout exists: no
  slot behind the board takes a separate modem board, and the cell
  bridge leaves 2.1 mm behind it.
- **Front, toward the faceplate (6 mm of room):** the heavy, tall parts,
  reflowed last and right side up: modem (bottom centre, beside the
  charger and the cell plugs), ESP32-S3 module (top left), USB-C,
  charger, the modem's bulk capacitors, amp (beside the speaker). Also
  what must face out: the mic under the faceplate's port, a light under
  its light hole.
- **Back, toward the cells:** light parts (at most 1.2 mm under the cell
  bridge), the SIM, the jig's pads, and the plugs in the channel between
  the cells, where every wire already comes up: cells × 2, the two NTCs,
  speaker, dock, key; the lever's plug near its switch.
- **What stays.** The board's front face stays where today's is, so the
  USB-C meets its hole. The faceplate keeps its outside, both mic ports
  (the second mic is an empty footprint) and the light hole; it is
  reprinted with standoffs at the three new holes and without today's
  centring posts. No keys on the board (the case has no key holes); boot
  goes to a jig pad.
- **Antennas.** The roof is the one place 15 mm from the cells (22 mm
  from the cans) and away from his hand: the LTE flex dipole on its back
  two thirds, the Wi-Fi flex on its front third near the module's u.FL.
  The Wi-Fi one sits over the board's top edge, the floorplan's weakest
  point: spin 1 measures its RSSI against today's walkie in the closed
  case, and the fallback is the back wall above the cells.
- **Dock.** Its pads can't be board copper: the board ends 44 mm above
  the floor. A bought 4-pin magnetic pogo receptacle (hard-gold
  contacts, magnets built in) sits in the floor between the cell
  holders, wired to the dock plug. That changes the tub's base, so it
  comes with spin 2's case revision; spin 1 tests it on a lead.
- **Lights.** Seven WS2812s in a bar above the cells, where they light
  the frosted top (four of today's seven sit behind the cell holders),
  and one under the faceplate's light hole, under firmware control.
- **The jig:** four pad groups on the back (power, ESP, the modem's USB,
  audio), two 1.5 mm tooling holes, fiducials on both faces.

## Phases

| #   | Phase             | Done when                                                                                                                                    |
| --- | ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| 0   | Now, no board     | The 4G pocket router covers his network (T1.63); a Claro SIM in any phone at his bedside shows LTE signal                                    |
| 1   | Schematic as code | Baseline measured; rough floorplan signed; `pcb test`, ERC and pin-table tests green; type count reported; critics closed; tier A pre-bought |
| 2   | Layout            | DRC green with schematic parity; layout critics and the fab's DFM closed; the STEP passes the fit tests; the jig fits; firmware ready            |
| 3   | Spin 1            | Both fabs quoted; first power-up by the procedure; every target measured; PPP over UART works or the island stays empty                      |
| 4   | Case + spin 2     | HX case revised; every target passes; a week on the bench; then it replaces his walkie                                                       |

## What it costs, and the cost-down

Priced from JLC's parts data (jlcsearch, 2026-12-09, unit price at low
quantity), JLC's Economic assembly fees (its price page, updated
2026-10-22) and live JLC and PCBWay quotes with shipping to Colombia
(2026-12-09). The exact figure comes from the quote page once phase 1
writes the BOM; a test prices it. Rule for every cut: the walkie does everything it did, as well.

**Parts: about US$24 a board, from US$35.**

| Block         | Was                 | Now                         | Saves     | What keeps the feature                                     |
| ------------- | ------------------- | --------------------------- | --------- | ---------------------------------------------------------- |
| Modem         | SIM7670G, US$15.05  | A7670SA-LASC, US$7.61       | 7.44      | Same bands, one antenna, LTE-only in firmware, 600 µF bulk |
| Charger       | BQ25622, US$4.75    | BQ25601, US$1.22            | 3.53      | Gauge counts current; NTC on the gauge; watchdog on LDO EN |
| 3.3 V         | TPS63802 + inductor | TLV75733P LDO               | 0.82      | Same efficiency on one cell; holds to 3.4 V, below 0 %     |
| Modem I/O     | 2 × SN74AXC2T45     | 1 × TXS0108E                | 0.59      | Same lines and speed, one chip                             |
| Mics          | 2 × GTA3526BA-2     | 1, second footprint empty   | 0.27      | The firmware uses one mic                                  |
| Added         |                     | Per-cell fuses, 600 µF, NTC | -1.54     | Safety for loose cells; the modem's 2G-class peaks         |
| **Per board** | **35.05**           | **23.94**                   | **11.11** |                                                            |

**Per walkie: the cells.** A pre-welded 1S2P pack is about US$25; the
case already holds two 18650s in spring holders, with a fuse per cell on
the board. For his walkie the cells and holders exist: US$25 saved, about
US$13 when cells must be bought.

**Spin 1 landed in Colombia: about US$207-220 for three boards,** at
PCBWay with ENIG and parts on both faces, which the floorplan settled
(2026-12-09). Each fab at its best discount, from live quotes on
2026-12-09, Colombian IVA included; JLC's cheaper rows needed one face:

| Spin 1, three boards, landed with IVA | JLC US$     | PCBWay US$       |
| ------------------------------------- | ----------- | ---------------- |
| One face, OSP, at most 20 part types  | 180-187     | 200-213          |
| One face, OSP, 22-24 part types       | 222-230     | 200-213          |
| One face, ENIG                        | 228-250     | 207-220          |
| **Both faces, ENIG (the floorplan)**  | 348-370     | **207-220**      |

Best discount means:

- **JLC:** the US$20 monthly PCBA coupon (one coupon per order; the
  month's others are US$6, US$9 and US$10 for EasyEDA files) and the
  desktop app's price (US$2 off the board).
- **PCBWay:** the US$29 assembly offer (list US$91 for one face, US$142
  for both) and its shipping deduction, which covers the US$16 postal
  line.

PCBWay's parts are assumed 10-25 % over LCSC; its quote after review
settles that. A new PCBWay account's US$5 coupon comes off too.

**The US$150 line.** JLC's postal line to Colombia (US$10-12, 14-18
business days) takes parcels declared at up to US$150, and JLC declares
the true value. Over that the cheapest is a courier at US$35-42; with
IVA, crossing costs about US$28. Whether JLC counts the value before or
after the coupon shows only at a signed-in checkout.

The cheapest JLC order (one face, so ruled out by the floorplan), item by item:

| Item                                          | US$         |
| --------------------------------------------- | ----------- |
| PCBs, 4-layer 60 × 60 mm, 5, OSP, desktop app | 6           |
| Setup 8.18 and stencil 1.53                   | 10          |
| Loading, 3.07 per extended part type (18-20)  | 55-61       |
| Placement and X-ray (gauge, modem)            | 12          |
| Parts, 3 × 23.94, plus minimum-buy slack      | 76          |
| Monthly PCBA coupon (over US$100)             | -20         |
| Postal line (the order stays under US$150)    | 12          |
| IVA, 19 % of goods plus shipping              | 29-30       |
| **Landed**                                    | **180-187** |

**How we order** (each rule is a saving, none costs a feature):

- **Both faces, at PCBWay.** The parts don't fit one face of the board
  the case holds (the floorplan). PCBWay assembles both faces for the
  same US$29. JLC's two-face Standard assembly adds a US$51 setup, a
  US$16 stencil, fixtures and a fee on every part type, about US$79,
  and takes three boards past US$200 and Colombia's 10 % duty
  (US$348-370 landed): the fallback if PCBWay's review drops the offer.
- **A standard bare board, ENIG:** standard
  4-layer stackup (the LTE feed is a coplanar line designed for it), 0.3
  mm vias, no via in pad, no castellations, no impedance order. ENIG
  (the envelope above).
- **As few part types as fit,** phase 1's cost test: PCBWay charges no
  fee per type, but each is a part to source and a line to check; at
  JLC (the fallback) each costs US$3.07. A JLC Basic or Preferred part
  wherever one fits (passives, diodes, the AO3401A load switch), one
  connector family, one inductor value where two blocks allow it.
- **PCBWay's offer and shipping:** the US$29 assembly, its free postal
  line (US$16, deducted) and a new account's US$5 coupon. The flex
  antennas ride in the same box.
- **Goods under US$200** per order: Colombia charges no duty below that
  on courier imports, only IVA, which from China applies from the first
  dollar ([Nu](https://blog.nu.com.co/comprar-por-internet-en-colombia-impuestos-topes-y-reglas/),
  [Plenti](https://www.plenti.com.co/blog-post/impuestos-compras-temu-shein-aliexpress-colombia)).
  Three boards stay under it; five go over.
- **Two or three assembled, decided at the quote:** the third board is
  the one the power-fault tests may kill, and is worth up to about
  US$40. At JLC it costs about US$33 while the order stays under US$150
  and about US$61 when it crosses; at PCBWay US$31-36.
- **Quote both with the same files before paying,** and get PCBWay's written yes that the US$29 covers both faces at our placement count. PCBWay's assembly
  is US$29 for up to 20 boards, either face, with no fee per part type,
  and its postal shipping is free; its PCBs cost US$32 with HASL, US$56
  with OSP and US$62 with ENIG, and it prices parts only after review.
  The cheaper of the two wins.
- **Timing saves nothing:** JLC's coupons renew monthly and there was no
  December sale; Chinese New Year (6 February 2027) closes the factories
  for about two weeks, so order before late January or after
  mid-February.

**Looked at and ruled out:** NextPCB's free first assembly (up to
US$500) takes only parts its HQ Online store stocks, which has no A7670
or SIM7670 modem and no BQ25601. No student discount exists at JLC or
PCBWay; both sponsor student teams and open-source projects instead
(below). Routing through a US forwarding address, whose parcels under
US$200 skip the IVA, would add US tariffs on Chinese boards. PCBWay's KiCad
promotion (last year: 3 % off the bare board) is worth about US$1.

| Assembled, order US$ landed | JLC, one face (ruled out) | PCBWay, both faces, ENIG |
| --------------------------- | --------------------- | ------------------- |
| 2                           | 147-154                   | 176-184                  |
| 3                           | 180-187                   | 207-220                  |

Five go over US$200, where Colombia adds 10 % duty.

**Looked at and kept**, because the cut loses something:

- **TPA2013D1 amp** (the HT6872 saves US$1.43): no boost, 1.1 W against
  2.7 W, sagging with the cell, and its anti-clipping breaks the echo
  loop. Loudness is the feature for him.
- **ES7210** (US$0.90 and a type): the call's echo gate reads the
  speaker through it. A spin 2 candidate: the gate could use the samples
  the ESP sends to the DAC instead; the firmware's shadow mode can compare
  both on today's board first.
- **ESP32-S3 module** (the bare chip saves ~US$1): RF matching we can't
  tune without a network analyser. The N16R8 is also cheaper than the
  N8R8 (US$5.15 against 5.79).
- **LM66100 ideal diodes** (Schottkys save US$0.35): 0.35 V lost on the
  dock, and the charger throttles at 4.5 V in.
- **The lights, the watchdog, the 4-layer board**: the family sees
  the lights; the watchdog is how a hung board comes back with nobody
  there; LTE and Wi-Fi need the ground planes.

**Why a mass-produced audio board sells for about US$15**: thousands per
batch turn the one-time costs into cents, chips cost less in volume, it
uses the bare ESP32-S3 chip (~US$3) instead of a module, and it has no
LTE. A retail ESP32 + LTE board (LILYGO T-SIM7670G-S3) is about US$60.
Our parts cost less than that; a small first order is what costs.

Beyond the boards: a flex LTE dipole (a few dollars) and a Claro prepaid
SIM (COP 24k).

## Open for Mario

- **Dock or USB-C only.** The spec assumes a magnetic dock (the enclosure
  brief raised it); it changes the case and adds a second small build.
- **The name.** "HX board" is a placeholder.
- **A sponsorship.** PCBWay sponsors student and open-source projects,
  case by case, for credit and a public project page; Huxley's repo is
  already public. It might cover part of a spin; it is an application in
  Mario's name and ties the order to PCBWay.
- **An ESP32-S3 + A7670SA board, about US$50 landed** (LILYGO
  T-A7670SA-S3, no GPS: US$30.07 plus US$12 shipping, on Tindie
  2026-12-09). It breaks the no-dev-kits rule, for one reason: before
  layout it proves PPP over UART, the LTE-only lock and the modem's idle
  draw, which settles the one open tier A part, and the LTE firmware gets
  written before the boards exist. The critic's top recommendation.
- **Money.** Two spins at about US$207-220 each landed with IVA (above), and the SIM. No dev kits, no paid review unless spin 1 fails in the power
  path.

Decided here, reversible: off on the dock is silent but charging (T1.57's
intent); the modem is an island a spin can leave out; haptics wait for a
reason.
