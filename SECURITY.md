# Security

Saturday Planner is made for one household on a private network. Run it only on a private
network (for example a Tailscale tailnet) or behind a reverse proxy you trust.

## How sign-in works

- `SAT_AUTH=tailscale` trusts the `Tailscale-User-Login` header. That is only safe when
  `tailscale serve` is the one way to reach the app, as in `deploy/stack/` where the app listens
  on loopback inside the Tailscale sidecar. Anyone who can reach the port directly could send
  that header themselves, so never publish the port in this mode.
- `SAT_AUTH=local` uses accounts with scrypt-hashed passwords and a signed session cookie. There
  is no rate limiting on sign-in: keep it off the public internet.
- `SAT_AUTH=none` signs everyone in as the planner. It is for a quick look and for `sat demo`.

## What it holds

- An Anthropic API key, read from the environment and never written to the database or shown in
  the app. Keep `.env` readable only by the account that runs the app.
- An optional Google Maps Platform key, handled the same way. Restrict it to "Places API (New)"
  and, if you want Google's drive times, "Routes API", so it is useless for anything else. A
  place's name and town are sent to look it up; the home town's coordinates and a place ID are
  sent to ask for a drive time.
- First names and ages of the family, the home town, the idea bank and the outing history. No
  home address is needed and none should be entered.
- The calendar feed is protected by a random token in its address. Treat that address like a
  password; anyone who has it can read the discussed plans.

## What Claude can and cannot do

Claude never touches the database. It works through a fixed set of tools: it can read ranked
ideas, forecasts, history, stats and counters, propose a plan (which the rules engine validates
first), file an idea in a review inbox, and keep notes through the memory tool. It cannot mark a
plan decided or discussed, change a house rule or a setting, or add to the idea bank directly.
A request that includes web search has no memory tool, so text on a web page cannot change a
note. Found a way around any of that? Please report it.

## Supported versions

Only the newest release gets security fixes.

## Reporting a vulnerability

Report a vulnerability through GitHub's private vulnerability reporting on this repository
(Security > Report a vulnerability), not in a public issue.
