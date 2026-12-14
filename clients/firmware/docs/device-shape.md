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
`../enclosure/huxcase/device_shapes.py`. `check()` and
`tests/test_device_shapes.py` hold every part at full size against the
case and against each other: speaker, microphone and its sound tube, cells,
board with its antenna notch and screw holes, the modules, jack, USB-C,
talk key over its whole travel, switches, knob, dock, screws and posts.
They also require the board's area, 4.5 mm from each antenna to the nearest
metal, reachable screws, and that moving a part out of place is noticed.

|                   | Today (HX-1)  | Roll          | Spine         | Bar           | Pocket        |
| ----------------- | ------------- | ------------- | ------------- | ------------- | ------------- |
| Body, mm          | 70 × 37 × 104 | 96 × 28 × 88  | 76 × 28 × 107 | 50 × 26 × 148 | 66 × 18 × 102 |
| With key and knob | 73 × 37 × 104 | 104 × 28 × 88 | 79 × 28 × 119 | 54 × 34 × 148 | 69 × 20 × 102 |
| Volume, cm³       | 268           | 160           | 157           | 192           | 120           |
| Cells             | 2 × 18650     | 1 × 21700     | 1 × 21700     | 2 × 21700     | flat pouch    |
| Capacity, mAh     | ~6,000 usable | 5,000         | 5,000         | 10,000        | ~2,600        |
| Full days         | 1.7           | 1.3           | 1.3           | 2.6           | 0.7           |
| Weight, g (est.)  | -             | 165           | 170           | 240           | 135           |
| Speaker, mm       | 40 × 20.5     | 40 × 12       | 40 × 12       | 40 × 12       | 40 × 5        |
| Net board, mm²    | 2,890 (v2)    | 2,258         | 2,252         | 2,687         | 2,286         |
| Volume and power  | voice, rocker | knob          | knob          | knob          | dial          |
| Room for a dock   | -             | yes           | yes           | no            | no            |

A full day is board.md's typical day, 3.5 Ah on LTE, from 90 % of the
capacity. **board.md's target is a day and a half; only Bar meets it.** A
21700 of 5,600 mAh minimum exists (EVE's 58E) and takes Roll and Spine to
1.4 days. Mario's call along with the shape. For scale, Teenage
Engineering's TP-7 recorder is 96 × 68 × 16.

**The board's need is tight**: 2,212 mm² net, which is v2's blocks as laid
out (3,530), a jack section (170, estimate) and two switches (60) on two
faces filled to 85 %. Roll, Spine and Pocket clear it by 2 to 3 %, so the
layout may still push a body out by a few millimetres; Bar has 21 % spare.
Thin strips of board (beside Spine's speaker, under Roll's USB-C) don't
count.

**Recommended: Spine.** The battery is the grip: in the right hand the
fingers curl round it on the left and the thumb lands on the talk key on
the flat right edge. The grip is on the barrel and not on the key, but a
hard squeeze with the thumb resting on the key still presses it: its force
is the first thing to try on a print. The knob is on top. In the left hand
the fingers press the key.

`uv run python -m huxcase.device_shapes out/shapes` also writes
`<id>_blank.stl`: a solid dummy with its key and knob on, to print and hold
before choosing. Its key doesn't move, so it says nothing about the press.

### What the first version got wrong

A fresh critic found these on 2026-12-13, hours after the first four were
committed. The old `check()` passed all of it, because it only compared
the parts it was given.

- Spine's key sat on the battery grip: the key hit the cell before it
  could click, and gripping it would have pressed it. The battery and the
  key are now on opposite sides.
- Three shapes had no talk switch drawn, two had their jack left out of the
  check, and Bar's volume wheel ran through its speaker.
- The board's need was about 400 mm² short, and no screws, knob bodies or
  dock were drawn.

The critic's second look found that **no shape had a microphone**, and that
some of the drawn mic holes led to a post, the USB-C or the battery; that
Spine's margin counted a strip no part fits on; that Bar's volume buttons
sat opposite its talk key, so squeezing to talk would have changed the
volume; and that Roll's SIM holder was smaller than a SIM. All fixed: Bar
now has a knob on its cap, which cost it 7 mm of height.

**Lesson:** a fit check needs a list of what must be there (`NEEDED` in the
tests) and a test that moves every part and expects a complaint.

## The talk key

A bar on the right edge that slides in 1.2 mm and presses two side-press
tact switches on the board's edge, one behind each end and wired in
parallel: it clicks wherever it is pressed, with no lever, wires or plug.
Switches of this kind are stock parts (C&K's PTS845 is 4.5 × 2.55 mm, 160
gf, 0.2 mm of travel); the model leaves 6.5 × 4.5 × 5 mm for each. The
key carries a 1.3 mm soft pad ahead of each switch, which takes up the
travel the switch doesn't have; the press is tuned on a print.

## The microphone

One bottom-port MEMS on the board's back, over a hole in the board, as in
v2. A 3.2 mm tube brings it sound from a hole in the front. Each hole is
clear of where the hand closes, except that Pocket's and Roll's are near
the key or the speaker: how much of the speaker or of a finger they pick up
is a bench question.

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
shake the mic. The case's free air (53-69 cm³) is its back volume; that is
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
- Jacks of this kind are about 14.2 × 6 × 5 mm (SOFNG PJ-320D); the model
  leaves 14.5 × 6.5 × 5 with a nose that fills the wall, so a plug seats
  flush.
- It adds about ten placements (estimate) to the 218 counted against
  PCBWay's 200.

## The knob

On/off and volume in one, as on a pocket radio: a potentiometer with a
click-off switch. Not a magnet and a Hall chip: those have no power while
the board is in ship mode, and the power key needs a real edge to wake it.
The model leaves 12 × 12 × 13 mm; the part is to pin. Pocket is too thin
for one: its dial turns a magnet over a Hall chip and closes a small switch
at its off click. The level it reaches at the bottom is a per-person setting: for
someone who would lose the sound by accident it stays audible, and "off"
can be ignored.

## How they open

Each back comes off with M2.5 screws into printed posts. Roll and Spine
split through the middle of the battery tube, so the cell drops in; Bar and
Pocket have a flat back with two screws at the top and hooks at the bottom.
None of it is drawn in printable pieces yet.

## Open

- The pick, after holding the dummies; and the battery target above.
- The printable pieces, and the knob, switch and jack parts.
- Roll's dock: it balances leaning back 12° with about 4 mm to spare, so a
  dock should hold it.
- The Wi-Fi antenna is 4.5 to 5.1 mm from the nearest metal in every shape
  (v2 had 6.4). Fallback as in board.md: the WROOM-1U on the same pads with
  a flex antenna.

## Sources

[ES8311 datasheet](https://files.waveshare.com/wiki/common/ES8311.DS.pdf),
[TS3A227E](https://www.ti.com/lit/ds/symlink/ts3a227e.pdf),
[Android's wired headset spec](https://source.android.com/docs/core/interaction/accessories/headset/jack-headset-spec),
[LILYGO's schematics](https://github.com/Xinyuan-LilyGO/LilyGoLib/tree/master/schematic),
[DigiKey on mounting speakers](https://www.digikey.com/en/articles/mounting-speakers-important-tips-and-considerations),
[EEVblog on micro speakers](https://eevblog.com/forum/manufacture/how-to-mount-micro-speakers-to-a-pcb),
[TP-7](https://teenage.engineering/products/tp-7),
[EVE 58E listing](https://imrbatteries.com/products/eve-58e-21700-5700mah-18a-battery),
[PTS845 listing](https://www.digikey.com/en/products/detail/c-k/PTS845VM20PSMTR41M-LFS/25906555),
[PJ-320D drawing](https://wmsc.lcsc.com/wmsc/upload/file/pdf/v2/lcsc/2403121516_SOFNG-PJ-320D_C22355740.pdf).
