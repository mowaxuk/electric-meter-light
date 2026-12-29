# The electric meter that tells you what it costs

**See what your home is using right now, in watts and in pounds, by watching the light on your electricity meter.**

An ESP32 and a small light sensor count the meter's flashes. A small web page turns them into cost by the hour, day and month, and estimates your next bill. Nothing is wired to the meter or the mains.

![A little robot in a hard hat, counting the flashes of an electricity meter](pics/cover.jpg)

**[Read the illustrated guide (PDF)](the-electric-meter-that-tells-you-what-it-costs.pdf)**

**Status:** working on a real meter. Soon after fitting, it read 533 W when the supplier's own in-home display said 524 W. The count hasn't been compared with the meter's screen over a full day yet.

## Try it first, no parts needed

You need [Python](https://www.python.org/downloads/) 3.9 or newer.

1. [Download the project](https://github.com/mowaxuk/electric-meter-light/archive/refs/heads/main.zip) and unzip it.
2. Open a terminal in the unzipped folder, the one with `demo.py` in it.
3. Start the demo:

**Windows**
```
py -m pip install tzdata
py demo.py
```

**Mac or Linux**
```
python3 demo.py
```

The dashboard opens in your browser with made-up figures. If it doesn't, go to `http://localhost:8112` **on the same computer, while the demo is running**. Press Ctrl+C to stop it.

![The dashboard with made-up figures](pics/dashboard.png)

## How it works

Look for **imp/kWh** on your meter. **1000 imp/kWh** means its light flashes 1000 times for every unit (kWh), so one flash is one watt-hour.

- **Units used** = flashes ÷ 1000
- **Watts now** = 3600 ÷ seconds between two flashes

```
METER LIGHT  ~ flash ~>  LIGHT SENSOR  --D27-->  ESP32  --Wi-Fi-->  app.py  -->  web page
```

## Parts

- ESP32-WROOM-32 board
- LM393 light sensor board, **photodiode** type (the LDR type reacts more slowly)
- 3 female to female jumper wires
- USB phone charger. The battery pack we tried switched itself off, probably because the board uses so little power.
- Blu Tack. Quite a lot of it.
- A computer that stays on, such as a Raspberry Pi or NAS, with Python 3.9 or newer

## Wiring

| Light sensor | ESP32 |
|---|---|
| VCC | **3V3** (not VIN, which is 5 V) |
| GND | GND |
| DO | **D27** (GPIO27) |

![The sensor looking at the meter's light](pics/close-up.jpg)

*The sensor is drawn away from the meter so you can see the light. The real one sits right against it.*

## Set up the board

1. If your meter isn't 1000 imp/kWh, change `watts_factor` at the top of `elec-meter.yaml`. It's 60000 divided by your number.
2. Copy `secrets.yaml.example` to `secrets.yaml` and fill it in.
3. Install `elec-meter.yaml` on the board with [ESPHome](https://esphome.io). If it won't start loading over USB, hold **BOOT** and tap **EN**.
4. Give the board a fixed address in your router.

## Test it on the bench first

![The light sensor board, with the clear bulb, the blue dial and the pin names](pics/bench-sensor.jpg)

The clear bulb on the left sees the light. The blue dial sets how bright a flash has to be. **PWR-LED** shows it has power, and **DO-LED** lights when it sees a flash.

![The sensor and ESP32 powered up on the bench, joined with crocodile clips](pics/bench-test.jpg)

Crocodile clips are fine for this: GND and D27 along the top, 3V3 at the bottom.

1. Power the board, and turn the dial until **DO-LED** just goes out.
2. Shine a phone torch at the bulb. **DO-LED** should come on, then go off when you take the torch away.
3. Open `http://your-board-address` and flash the torch. **Flashes** should go up. A few extra counts from waving a torch about are normal, and so are some silly watts. Ours claimed 65,000.

## Fit it to the meter

1. Plug the board in and hold the sensor's bulb against the meter's flashing light.
2. Shade it, then turn the dial on the sensor until its **DO** light blinks once for each flash.
3. Seal round it with Blu Tack to keep other light out. Leave the screen and any oval window clear, as the oval one is the meter's own data port.
4. Fix the board to the wall so it can't fall or pull on the sensor.
5. Compare the watts with your in-home display if you have one.

**If the Wi-Fi is patchy,** move the board, not the sensor. Ours lost 22 of 30 pings on top of the meter, with the consumer unit between it and the Wi-Fi. Moved below the consumer unit, it lost none.

## Set up the dashboard

On the computer that stays on:

```
sudo mkdir -p /opt/electric-meter/data
sudo chown -R $USER /opt/electric-meter
cp app.py index.html /opt/electric-meter/
cp settings.json.example /opt/electric-meter/settings.json
python3 -m venv /opt/electric-meter/venv
```

Fill in `/opt/electric-meter/settings.json`:

| Setting | What to put |
|---|---|
| `prices` | Unit price and daily standing charge in pence, including VAT. When they change, **add** a line with the new date. |
| `bill` | Start date and meter reading from your last bill, and the date of the next one |
| `readings` | The reading on the meter's screen now, with the time. Add it within 2 hours of starting the sensor, or the bill estimate won't use the live count. |
| `meter` | The board's address and your imp/kWh number |
| `free` | Any free electricity hours, such as `{"start": "2026-01-10 11:00", "end": "2026-01-10 15:00"}`. Whole hours only. |
| `plugs` | Optional, see below |

Then set `User=` in `electric-meter.service`, and start it:

```
sudo cp electric-meter.service /etc/systemd/system/
sudo systemctl enable --now electric-meter
```

Open `http://your-computer:8112`. The live bill estimate starts at the next full hour.

### Tapo energy plugs (optional)

P110 plugs show what individual things cost, and the rest becomes "everything else". They are only read, never switched.

1. `/opt/electric-meter/venv/bin/pip install python-kasa`
2. Copy `tapo.env.example` to `/etc/electric-meter/tapo.env`, fill it in and `chmod 600` it.
3. Add each plug to `plugs` as `{"mac": "AA:BB:CC:DD:EE:FF", "ip": "192.168.1.60"}`, with the MAC in capitals. Give plugs fixed addresses.
4. Restart the service.

## Good to know

- **Neither web page has a login.** Keep the board and the dashboard on your home network, and don't open them to the internet.
- If the dashboard computer goes off, the board keeps counting and the missed units are shared over the gap. If the **board** loses power, flashes during that time are missed.
- Some meters also list **imp/kvarh** and may flash a second light. If the count runs ahead of the meter's screen, that could be why.
- It's for your own information. Your supplier bills from the meter, not from this.
- Prices are in pounds and times are UK time. Change `TZ` in `app.py` for somewhere else.

## Licence

MIT
