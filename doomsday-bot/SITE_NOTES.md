# Star Cineplex site notes

Looked at on 2026-12-16 from a home connection in Bangladesh. "Seen" means seen
on the real site; anything else is marked.

## Avengers: Doomsday

- Listed as **Coming Soon**: <https://starcineplex.com/movies/avengers-doomsday>
  (movie id `644a3bb9-0dca-4b45-87b4-f86c90936dc5`).
- The page says "Bookings open closer to release". International release 18 Dec
  2026; the API has `localReleaseDate` 2026-12-18, but the page shows the BD
  release as "Coming soon", so do not count on the 18th.
- 149 min, 2D and 3D.
- No live showtimes. The API still holds three **cancelled** 3D shows at
  Bashundhara City Hall 3 for 2026-10-16, priced Tk 550 (premium) and Tk 650
  (semi-recliner). The bot ignores cancelled shows.
- The page has an official **"Notify me when tickets open"** (needs sign-in).
  Worth turning on as a backup.

## Branches

| Branch | Code | Area | Screens |
|---|---|---|---|
| Bashundhara City Shopping Mall | BSC | Panthapath, Dhaka, level 8 | 1, 2, 3, 5 (VIP), 6 (Atmos) |
| Shimanto Shambhar | SS | Dhanmondi 2, Dhaka, level 9 | 1, 2, 3 (Atmos) |
| SKS Tower | SKS | Mohakhali, Dhaka, level 3 | 1, 2 (Atmos), 3 (VIP) |
| Sony Square | SNY | Mirpur 2, Dhaka, level 4 | 1, 2, 3 |
| Bangladesh Military Museum | BMM | Bijoy Sarani, Dhaka | 1 |
| Centrepoint | CPU | Uttara, Airport Road, Dhaka, level 5 | 1, 2 (Royal), 3 (VIP), 4 |
| Shimanto Tower | NRG | Jalkuri, Narayanganj, level 8 | 1, 2, 3 |
| Bali Arcade | BLI | Chawkbazar, Chattogram, level 9 | 1, 2, 3 |
| Finlay Square | FLS | East Nasirabad, Chattogram, level 6 | 1, 2 |

Jamuna Future Park is not on the list.

## Prices

Full table per screen: <https://starcineplex.com/ticket-price>. Noted so far,
weekday matinee / weekday evening / weekend and holidays:

| Bashundhara City | Matinee | Evening | Weekend |
|---|---|---|---|
| Halls 1-3 Premium | 400 | 600 | 600 |
| Halls 1-3 Semi-Recliner (row E) | 500 | 700 | 700 |
| Hall 5 VIP | 650 | 900 | 900 |
| Hall 6 Atmos | 600 | 800 | 800 |

From Dune's shows on 17 Dec: SKS Hall 2 was Tk 700-800, SKS Hall 3 recliners
Tk 1,600. Military Museum was Tk 500 for an evening show. The other branches'
price tables were not copied. Doomsday may be priced differently.

## Pages

| What | URL |
|---|---|
| Movie | `/movies/<slug>` |
| All showtimes | `/showtimes` (about 3 days ahead) |
| One branch, its showtimes per hall | `/branches/<slug>` (slug from the venues API) |
| Seat map | `/shows/<show id>/seats` |
| Sign in | `/login?returnTo=...` (email and password) |
| Checkout, payment | `/checkout`, `/payment/` (from robots.txt; not opened) |

`/movies?status=coming-soon` showed 0 films when opened directly, so do not
rely on it. The home page lists coming-soon films.

## JSON API

Base `https://api.kichole.com`. These answered a plain request with no token:

- `/catalog/api/movies/<slug>`, `/catalog/api/venues`, `/catalog/api/halls`
- `/inventory/api/shows?movieId=<id>`: every show with status, price, free seats
- `/inventory/api/shows/<id>/availability`: every seat
- `/inventory/api/shows/<id>/hold-policy`
- `/inventory/api/queue/<id>/active`: waiting room state

Show `status` seen: `Selling`, `Cancelled`. Prices are in paisa.

Seats: `status` is `Available`, `Booked` or `Locked` (someone is holding it).
A jump in `column` is an aisle. Row A is drawn next to the screen. Seat buttons
carry labels such as `Row H seat H3, available, Premium, ...`. Rows further
down are only drawn when scrolled to.

`starcineplex.com/api/read-token` gives the site's own pages a token and
refused a plain script (403 `READ_ACCESS_MINT_REFUSED`). The bot does not use
it or try to get around it.

## Buying

- Choosing seats on the map holds nothing.
- The one hold policy read (Hunger Games, Military Museum) said: **sign-in
  required**, **Cloudflare Turnstile check required**, 10 seats at most.
- The hold lasts **2 minutes** (`holdDurationMinutes`, same on all 53 Dune shows).
- Online sale stops 60 minutes before the show.
- A show can have a waiting room. Just wait in it; opening more tabs will not help.
- Payment methods: not confirmed, checkout needs sign-in. The page code
  mentions SSLCommerz with Bangla QR.

Because of Turnstile, the hold is always made by the person, in their own
browser. robots.txt also asks automated visitors to stay out of `/shows/`,
`/checkout`, `/payment/` and `/api/` on starcineplex.com. The bot itself only
calls the API host above; the seat page is opened in your own Chrome.

## Blockbuster Cinemas, Jamuna Future Park (checked 2026-12-17)

- Another chain with its own site, https://www.blockbusterbd.com. The bot reads
  `/Schedule?date=YYYY-MM-DD`: plain HTML, no sign-in. One block per film,
  one row per hall (Club Royale, Exposure, Utshob, Montage, Iris), and per show
  either a link to `/Booking/Classic/<film id>` (on sale) or "Booking closed".
- The booking link is per film, not per show; no seat map is read.
- On 2026-12-17 Doomsday was not listed there, and 18-20 Dec said
  "No shows scheduled".
