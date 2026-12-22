# Notes on writing pages for iOS 12 Safari

What we ran into while building a wall panel for an iPad mini 2 (iOS 12.5.8). Versions in the tables come from
[MDN browser-compat-data](https://github.com/mdn/browser-compat-data) (`safari_ios`), read in December 2026.

Other browsers on iOS 12 do not help: they all use the system's WebKit.

## Missing in iOS 12

| Feature | First iOS version | Use instead |
|---|---|---|
| `gap` in flex layouts | 14.5 | margins, or a grid with `grid-gap` |
| `aspect-ratio` | 15 | fixed sizes |
| `inset` | 14.5 | `top`, `right`, `bottom`, `left` |
| `clamp()` | 13.4 | media queries |
| `prefers-color-scheme` | 13 | `sun.sun` from Home Assistant |
| `?.` and `??` | 13.4 | plain checks |
| `BigInt` | 14 | cannot be transpiled |
| Pointer events | 13 | `click` and touch events |
| `ResizeObserver` | 13.4 | `resize` event |
| `<dialog>` | 15.4 | a positioned `div` |

Missing `gap` is easy to overlook: the property is ignored without an error and items just touch each other.

## Available in iOS 12

CSS grid (10.3), custom properties (9.3), `max()` (11.3), `env()` (11.3) and `hidden` all work.

## Things that cost us time

- **Dates.** `Date.parse()` returns `NaN` for timestamps with microseconds, which is what Home Assistant sends. Cut them
  to milliseconds first: `s.replace(/(\.\d{3})\d+/, '$1')`.
- **`hidden` and grid.** `display: grid` in your CSS wins over the `hidden` attribute, in every browser. Add
  `[hidden] { display: none !important; }`.
- **Redrawing.** Rebuild only the parts that changed. Replacing everything every few seconds restarts transitions.
- **Dimming at night.** Give the dark layer `pointer-events: none`. Otherwise the first tap only wakes the panel and people
  think the button is broken.
- **Old pages stay in memory.** A full-screen page can run for weeks on old code. Let it reload itself once a day.
- **Slow devices.** Cloud devices can take seconds to confirm. Show the expected state at once and drop it after 6 seconds
  if Home Assistant does not confirm.
- **Check the syntax by machine.** A single `?.` stops the whole script in iOS 12, and all you see is an empty page. A parser set to ES5, as in
  `tests/check_es5.js`, finds that before the tablet does. It does not find missing functions such as
  `String.replaceAll`.

## Why not put a token in the page?

A long-lived token in a page can be read by anyone who opens the page, and Home Assistant tokens are not limited to a few
entities. A small server in between can hold the token and pass on only what the panel needs. Filter reads as well:
`/api/states` also contains things like camera access tokens and the coordinates of people.
