# The device's shape

Status 2026-12-13: **four shapes proposed, waiting for Mario's pick.** The
shape comes first and the board is laid out to fit it. Floorplan v2 in
[`board.md`](./board.md#rough-floorplan) is parked: it assumed the HX-1
case, which Mario doesn't want to keep. The board's parts, circuits and
fab choices in that doc still stand.

## The brief (Mario, 2026-12-13)

- As Teenage Engineering as possible: compact, useful, tactile.
- The talk button stays on the side, like a walkie-talkie.
- A 3.5 mm headphone jack that also takes the headset's mic. A must.
- The speaker, and who mounts it, decided along with the shape.

## The four

Modelled around the real parts in
`../enclosure/huxcase/device_shapes.py`; `tests/test_device_shapes.py`
checks that every part fits its cavity, none overlap, the board has the
area it needs and the LTE antenna keeps its distance from metal.

|                  | Today (HX-1)  | Roll         | Spine         | Bar           | Pocket        |
| ---------------- | ------------- | ------------ | ------------- | ------------- | ------------- |
| Size, mm         | 70 × 37 × 104 | 88 × 28 × 88 | 76 × 28 × 104 | 49 × 26 × 133 | 66 × 18 × 102 |
| Volume, cm³      | 268           | 147          | 153           | 169           | 120           |
| Cells            | 2 × 18650     | 1 × 21700    | 1 × 21700     | 2 × 21700     | flat pouch    |
| Capacity, mAh    | ~6,000 usable | 5,000        | 5,000         | 10,000        | ~2,600        |
| Full days        | 1.7           | 1.3          | 1.3           | 2.6           | 0.7           |
| Weight, g (est.) | -             | 160          | 165           | 230           | 135           |
| Speaker, mm      | 40 × 20.5     | 40 × 12      | 40 × 12       | 40 × 12       | 40 × 5        |
| Board, mm²       | 2,959 (v2)    | 1,820        | 2,188         | 1,801         | 2,048         |

A full day is board.md's typical day, 3.5 Ah on LTE, from 90 % of the
capacity. For scale, Teenage Engineering's TP-7 recorder is 96 × 68 × 16.

**Recommended: Spine.** The battery is the grip, the knob is on top and the
talk key under the thumb, so each is found by touch; it has the most room
for the board. Its risk is the key being squeezed while gripping: the
spring's force is the first thing to try on a print.

`uv run python -m huxcase.device_shapes out/shapes` also writes
`<id>_blank.stl`: a solid dummy with its key and knob on, to print and hold
before choosing.

## Why round cells

A 5,000 mAh 21700 takes 31 cm³ of box. The 5,000 mAh pouches a small buyer
finds take about 42-48 cm³ (6.4 × 64 × 103, 9.3 × 55.5 × 93.5). A round cell
also gives the shape something to be: Roll's foot, Spine's grip.

## The speaker

**In the case, on wires with a plug; the fab solders the mating socket.**

| Way                       | Who uses it                                            | For us                                     |
| ------------------------- | ------------------------------------------------------ | ------------------------------------------ |
| Wires and a 2-pin plug    | LILYGO's T-LoRa Pager (schematic), the Waveshare board | **Yes**: no soldering, swapped in a minute |
| Wires soldered to the PCB | One-off builders                                       | Works; every repair is a resoldering       |
| Spring contacts on pads   | Volume products, with a moulded seat and a gasket      | A printed case doesn't hold the distance   |
| Surface-mount speaker     | Small ones, placed by the fab                          | Too quiet for a voice                      |

It doesn't go on the board because it needs a sealed, stiff seat in the
case (a foam gasket round the rim: a leak costs the lows) and it would
shake the mic. The case's free air (55-67 cm³) is its back volume; that is
fine here because the mic is never open while the speaker plays.

Candidate: Same Sky CMS-4012-34L200-X7 (40 × 12 mm, 4 Ω, 3 W, wire leads).
Its datasheet refused our download, so its loudness is unread: compare it
against today's speaker on the bench before ordering. If it ships without a
plug, one crimped lead is the only hand work.

## The headset jack

- A four-contact 3.5 mm jack with an insertion switch, on the board's edge,
  soldered by the fab.
- **Out:** the ES8311 has a headphone driver of its own (register 0x13,
  HPSW), so its output goes to both ears and the speaker's amp is switched
  off. Pops and level into 32 Ω: bench.
- **In:** the headset's mic goes to one of the ES7210's unused inputs.
- **Detection:** TI's TS3A227E tells a plain 3-contact plug from a headset
  and swaps mic and ground for the old OMTP wiring by itself (16-pin,
  2.5-4.5 V, I2C). No mic on the plug: the device keeps its own.
- **Talking is still the side key.** A headset's button shorts its mic to
  ground (70 Ω or less in Android's spec), so it can't be held to talk.
- It adds about ten placements (estimate) to the 218 counted against
  PCBWay's 200.

## The knob

On/off and volume in one, as on a pocket radio. The level it reaches at
the bottom is a per-person setting: for someone who would lose the sound by
accident it stays audible, and "off" can be ignored.

## Open

- The pick, after holding the dummies.
- How each body splits into printable pieces, with screws and no glue.
- The knob's sensor (a magnet and a Hall angle chip, or an encoder).
- Wi-Fi antenna: the module's own, or a second flex under the roof.
- Dock contacts: Roll needs one to stand firm (it balances leaning back
  12°, with about 4 mm to spare).

## Sources

[ES8311 datasheet](https://files.waveshare.com/wiki/common/ES8311.DS.pdf),
[TS3A227E](https://www.ti.com/lit/ds/symlink/ts3a227e.pdf),
[Android's wired headset spec](https://source.android.com/docs/core/interaction/accessories/headset/jack-headset-spec),
[LILYGO's schematics](https://github.com/Xinyuan-LilyGO/LilyGoLib/tree/master/schematic),
[DigiKey on mounting speakers](https://www.digikey.com/en/articles/mounting-speakers-important-tips-and-considerations),
[EEVblog on micro speakers](https://eevblog.com/forum/manufacture/how-to-mount-micro-speakers-to-a-pcb),
[TP-7](https://teenage.engineering/products/tp-7).
