# Splashboard Domain Glossary

Schedule, team season statistics, and single-game views for PLG and EASL fixtures. Related docs: [Product Spec](docs/spec.md) · [Synergy / DataCore Contract](docs/synergy.md) · [Setup & Deploy](README.md) · [Agent Entry](AGENTS.md).

## Language

| Term | Definition | Avoid |
|---|---|---|
| **Team** | A competitor entity that plays a fixture, identified by its competitor entity id. On the schedule and tables its label is `nameFullLocal`. | TBD (as a Team), display string, home side, away side, club |
| **Center-line zone** | Area 13 on the half-court diagram along the midcourt line. Includes field goals landing inside that band plus opposite-half 3pt field goals that do not qualify for opposite-basket orientation rescue (`domain/shot_zones.py`). | heave |
| **TBD** | The fallback label for a missing competitor entity id, team name, or venue name on Home and the Game banner, and for missing team names in Box Score and Report tables (plus Report page headers where venue is shown). It is not a Team. | — |
| **Results** | The Home Show filter option whose games are `FINISHED` or `CONFIRMED`. The stored value is `results`. | Finished (as the name of that Show) |
