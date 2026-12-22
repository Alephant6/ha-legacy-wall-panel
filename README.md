# Legacy wall panel for Home Assistant

A small wall panel for tablets that are too old for the Home Assistant frontend, such as an iPad mini 2, mini 3 or
the first iPad Air. These stop at iOS 12, and Home Assistant
[raised its lowest supported version to iOS 15.4](https://github.com/home-assistant/frontend/pull/55138) in October 2026.

![The panel at 1024 x 768](docs/panel.png)

- **Plain ES5 page.** No build step, no framework, no polyfills.
- **The token stays on the server.** The tablet never receives it.
- **The config file is the allowlist.** The tablet can see and control only the entities you list. Locks can be locked but
  never unlocked.
- **A guard against runaway taps.** Too many actions in a short time pause the controls.
- **One Python file on the server**, standard library only, in one container.

## Is this the right tool for you?

| You want | Use |
|---|---|
| Your existing dashboards on the old tablet | [ha-legacy-dashboard](https://github.com/balexandre/ha-legacy-dashboard), which renders them on the server |
| One fixed screen with a few large buttons, and a tablet that can do only that | this project |

## Status

A private version of this panel has run on an iPad mini 2 (iOS 12.5.8) since late October 2026. This public version is a
cleaned-up rewrite of it. It was tried on the same iPad with a real Home Assistant in December 2026: the pages and the light
buttons worked. The lock and media player buttons have only been tested against a fake Home Assistant, and other old tablets
are untested, so reports are welcome.

## Install

You need a computer on your network that runs Docker, for example the one that runs Home Assistant Container or a NAS.

1. In Home Assistant, create a separate user without administrator rights that can only log in from the local network.
   Log in as that user and create a long-lived access token on its profile page, under **Security**.
2. On that computer:

   ```sh
   git clone https://github.com/Alephant6/ha-legacy-wall-panel.git
   cd ha-legacy-wall-panel
   cp .env.example .env                  # fill in HA_URL and HA_TOKEN
   cp config.example.json config.json    # fill in your entities
   docker compose up -d --build
   docker logs legacy-panel              # lists entities that do not exist in Home Assistant
   ```

3. On the tablet, open `http://<address of that computer>:8098` in Safari. Add it to the Home Screen to use it full screen.
4. On the tablet, set **Auto-Lock** to **Never** and use **Guided Access** to keep the panel open.

After a change in `config.json`, run `docker compose restart` and reload the page. Add `?demo` to the address to see the
panel with invented data; nothing is sent to Home Assistant then.

## Configuration

See [config.example.json](config.example.json). Everything is optional.

| Key | Meaning |
|---|---|
| `language` | `en` or `zh` |
| `clock_24h` | `true` for a 24-hour clock |
| `night_dim` | Hours in which the screen is dimmed. A touch wakes it for 5 minutes and also presses the button |
| `weather`, `people`, `lock` | The cards at the top |
| `tiles` | The buttons on the first screen. Five with one `big` tile fill a landscape iPad |
| `rooms` | The **More** screen: `temperature`, `humidity`, `presence` and `tiles` for each room |
| `guard` | See below |

Options of a tile:

| Option | Meaning |
|---|---|
| `big` | Double height. Shows the temperature and humidity of the room that also lists this entity |
| `confirm` | Needs a second tap within 4 seconds |
| `read_only` | Shows the state, cannot be tapped |
| `settle_seconds` | For TVs that restart in standby after they are switched off. Home Assistant then shows `unavailable` and a short false `on`. The tile stays off for this long after such a change |

Tiles can be lights, switches, fans, input booleans, media players (power only), climate devices (on and off), scripts
and scenes. Any other entity is shown as text.

### Guard

By default, more than 20 actions in a minute or 100 in 10 minutes pause all controls for 15 minutes and create a
notification in Home Assistant. Reading states keeps working.

Set `"helper": "input_boolean.your_helper"` in `guard` to pause until someone turns that helper off in Home Assistant.
You can also turn it on to pause the panel by hand. The panel itself can never change the helper.

## Security

- There is no login. Anyone on an allowed address can use the listed controls. Set `ALLOW_CLIENTS` in `.env` to the address
  of the tablet if you can. Do not put the panel on the internet.
- The connection between tablet and panel is plain HTTP. Old tablets often no longer trust current certificates.
- iOS 12 gets no more security fixes. Use the tablet for the panel, not for browsing or for your accounts.
- A tablet from 2013 that is always charging can develop a swollen battery. Check it now and then.

## Tests

```sh
python3 -m unittest discover tests
npm install --no-save acorn && node tests/check_es5.js
```

[Notes on writing pages for iOS 12 Safari](docs/ios12-notes.md)

This project was written with the help of Claude (AI). MIT license.
