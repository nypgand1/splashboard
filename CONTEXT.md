# Splashboard Domain Glossary

Schedule, team season statistics, roster On/Off & WOWY splits, single-game views, and allowlist administration for PLG and EASL fixtures. Related docs: [Product Spec](docs/spec.md) · [Synergy / DataCore Contract](docs/synergy.md) · [Setup & Deploy](README.md) · [Agent Entry](AGENTS.md).

## Language

| Term | Definition | Avoid |
|---|---|---|
| **PLG** | P. LEAGUE+ (Taiwan professional basketball league, Synergy organization `b1vqz`, 48-minute regulation / 12:00 quarters). | — |
| **EASL** | East Asia Super League (Synergy organization `b1e0z`, 40-minute regulation / 10:00 quarters). | — |
| **TFB** | Taipei Fubon Braves (the primary club this dashboard serves). | — |
| **Team** | A competitor entity that plays a fixture, identified by its competitor entity id. On the schedule and tables its label is `nameFullLocal`. | TBD (as a Team), display string, home side, away side, club |
| **Game Type** | Fixture competition phase (`fixtureType`, e.g., `REGULAR`, `PLAYOFF`, `FINAL`) shown as segmented chips on Home, Team Stats, and On/Off. | stage |
| **Team Box** | Single-game team counting-stat table (`t_df`) on Box Score and Report (Report's builtin menu displays the UI label `"Team Stats"`). Distinct from the `/team-stats` page (`Team Stats`). | Team Stats (when referring to `t_df` in prose) |
| **Bib** | Player jersey / shirt number (`bib` on fixture roster, `shirtNumber` fallback on player stats). | — |
| **Center-line zone** | Area 13 on the half-court diagram along the midcourt line. Includes field goals landing inside that band plus opposite-half 3pt field goals that do not qualify for opposite-basket orientation rescue (`domain/shot_zones.py`). | heave |
| **TBD** | The fallback label for a missing competitor entity id, team name, or venue name on Home and the Game banner, and for missing team names in Box Score and Report tables (plus Report page headers where venue is shown). It is not a Team. | — |
| **Results** | The Home Show filter option whose games are `FINISHED` or `CONFIRMED`. The stored value is `results`. | Finished (as the name of that Show) |
| **Kill / `3+ STOPS`** | Three or more consecutive defensive possessions holding the opponent to zero points on a single team's defensive sequence. | — |
| **Run** | A sustained single-team scoring run highlighted on the Rotation timeline; exact net-point, opponent-cap, and termination thresholds live in [Rotation](docs/spec.md#rotation). | — |
| **On/Off** | Per-player comparison of team offensive and defensive efficiency while that player is on the floor (`On`) versus off the floor (`Off`), plus `Diff = On − Off`. | — |
| **Played-In** | Roster On/Off toggle (`Played-In Games Only`) restricting a player's `Off` denominator to games in which that player logged at least one on-court stint. | — |
| **WOWY** | With-or-Without-You: 2^k combination split for 2–4 selected players (own team or own + single opponent). | — |
