# CB100C dimming benchmark

[Back to the README](../README.md) · [Raw samples](cb100c.jsonl) · [Test script](cb100c.py)

On 16 December 2026 we ran four Home Assistant integrations against the same
simulated CB100C. Each row links to the exact code tested. The Extended
integration files match [release 0.4.0](https://github.com/Konermann/neewer-ble-homeassistant/releases/tag/0.4.0).

| Integration | Idle (ms) | Power read pending (ms) | Final color | Final white point |
| --- | ---: | ---: | --- | --- |
| [Extended 0.4.0](https://github.com/Konermann/neewer-ble-homeassistant/tree/e448de5edc2ec009c39105e3dc446e88701f4133) | 0.122 | 0.248 | Green | 5600 K |
| [darinlarimore 0.3.0](https://github.com/darinlarimore/neewer-ble-homeassistant/tree/341b253797949dd81db878243264d54616cf2f0a) | 0.004 | 2001.265 | Green | 5600 K |
| [phtg 0.4.0-beta.3](https://github.com/phtg/neewer-ble-homeassistant/tree/67da3a4fc44dd3c36a593b359a424fa2c10458fb) | 0.004 | 0.018 | Green | 3200 K |
| [yurijmikhalevich 0.3.0](https://github.com/yurijmikhalevich/neewer-ble-homeassistant/tree/d64c668680dfadcedfd064f1024d73d6138adadd) | 0.021 | No power query | White | 3200 K |

## What the tests measure

Each test ran seven times on macOS 26.6.2 arm64 with Python 3.14.7 and Home
Assistant Core 2026.12.2. Each run started with a fresh device, a connected
mock client and the light on at 100%. All four detected the CB100C from
`NW-20220051`. We enabled persistent connections where needed.

**Write delay** is the median time from calling the light entity's
`async_turn_on(brightness=204)` to the 80% write reaching the mock client.
We measured once with the connection idle and again just after sending a
power query that never gets a reply. Each integration used its own timeout.
Extended interrupts the read. The original integration waits for its
[two-second timeout](https://github.com/darinlarimore/neewer-ble-homeassistant/blob/341b253797949dd81db878243264d54616cf2f0a/custom_components/neewer_ble/neewer_device.py#L776-L834).
[phtg](https://github.com/phtg/neewer-ble-homeassistant/blob/67da3a4fc44dd3c36a593b359a424fa2c10458fb/custom_components/neewer_ble/neewer_device.py#L659-L722)
can write while the query continues. The fourth implementation has no
equivalent power query.

**Dimming** used nine brightness calls from 10% to 90% in steps of 10.
Sequential calls produced nine writes on all four integrations. When we
held the first write open until the other eight calls were queued, all four
wrote 10% and then 90%. We checked the final Infinity frames in two separate
runs of this burst.

- The color test started at a hue of 120° and 80% saturation. We checked whether dimming kept that green.
- The white test started at 3200 K. The fifth call also requested 5600 K. We checked which temperature reached the final write.

The client checks the address, length and checksum of each measured control
frame. The tests exclude the dashboard, Home Assistant service routing,
radio latency, connection setup and the physical lamp. Small differences
below 1 ms depend on host scheduling. These results cannot predict how long
a lamp takes to change or how many writes a particular drag will produce.

## Reproduce

Use Python 3.14 and clean local checkouts of the revisions linked above.
Run from the root of Extended. Each invocation imports code from the
chosen checkout, so use trusted sources and a separate process for each.

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements-test.txt
.venv/bin/python -I -B docs/cb100c.py .
.venv/bin/python -I -B docs/cb100c.py /path/to/another/checkout
```

Each process prints one JSON record. The script checks that repeated bursts
produce identical frames and reports all seven timing samples in milliseconds.
