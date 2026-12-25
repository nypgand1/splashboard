# -*- coding: utf-8 -*-
import pandas as pd
import numpy as np
import json

from synergy_inbounder.communicator import Communicator, SynergyAuthError
from synergy_inbounder import frame_store
from synergy_inbounder.http_wave import run_wave
from synergy_inbounder.logs import data as log_data
from synergy_inbounder.logs import unexpected as log_unexpected
from synergy_inbounder.player_minutes_log import note_player_minutes
from synergy_inbounder.runtime_cache import (
    cached_fixture_status,
    get_cached_id_table,
    get_cached_season_df,
    should_use_live_endpoints,
)

class Parser:
    @staticmethod
    def parse_season_game_list_df(org_id, season_id, allow_stale=False, wait_timeout=None):
        return get_cached_season_df(
            org_id,
            season_id,
            lambda: Parser._load_season_game_list_df(org_id, season_id),
            allow_stale=allow_stale,
            wait_timeout=wait_timeout,
        )

    @staticmethod
    def _load_season_game_list_df(org_id, season_id):
        cols = [
            'startTimeLocal', 'startTimeUTC', 'fixtureId', 'fixtureType',
            'venueId', 'status', 'teamIdHome', 'teamScoreHome',
            'teamIdAway', 'teamScoreAway',
        ]
        season_game_list = Communicator.get_season_game_list(org_id, season_id).get('data') or []
        records = []
        for item in season_game_list:
            if not isinstance(item, dict):
                continue
            comps = item.get('competitors') or []
            home = next((c for c in comps if isinstance(c, dict) and c.get('isHome')), None)
            away = next((c for c in comps if isinstance(c, dict) and c is not home), None)
            if home is None and len(comps) >= 2:
                home = comps[1] if isinstance(comps[1], dict) else None
                away = comps[0] if isinstance(comps[0], dict) else None
            records.append({
                'startTimeLocal': item.get('startTimeLocal'),
                'startTimeUTC': item.get('startTimeUTC'),
                'fixtureId': item.get('fixtureId'),
                'fixtureType': item.get('fixtureType'),
                'venueId': item.get('venueId'),
                'status': item.get('status'),
                'teamIdHome': home.get('entityId') if isinstance(home, dict) else None,
                'teamScoreHome': home.get('score') if isinstance(home, dict) else None,
                'teamIdAway': away.get('entityId') if isinstance(away, dict) else None,
                'teamScoreAway': away.get('score') if isinstance(away, dict) else None,
            })
        return pd.DataFrame(records, columns=cols)

    @staticmethod
    def find_game_row(org_id, game_id, season_ids):
        if not game_id:
            return None
        wanted = str(game_id)
        for season_id in season_ids:
            frame = Parser.parse_season_game_list_df(org_id, season_id)
            if frame is None or getattr(frame, 'empty', True):
                continue
            if 'fixtureId' not in frame.columns:
                continue
            matched = frame[frame['fixtureId'].astype(str) == wanted]
            if not matched.empty:
                row = matched.iloc[0].copy()
                row['seasonId'] = season_id
                return row
        return None

    @staticmethod
    def parse_game_pbp_df(org_id, game_id):
        live = should_use_live_endpoints(game_id=game_id, organization_id=org_id)
        return Parser._pbp_df_from_json(Communicator.get_game_play_by_play_synergy(org_id, game_id, live=live))

    @staticmethod
    def parse_game_stats_df(org_id, game_id):
        live = should_use_live_endpoints(game_id=game_id, organization_id=org_id)
        return Parser._stats_from_json(
            Communicator.get_game_team_stats_synergy(org_id, game_id, live=live),
            Communicator.get_game_team_stats_periods_synergy(org_id, game_id, live=live),
            Communicator.get_game_player_stats_synergy(org_id, game_id, live=live),
        )

    @staticmethod
    def _pbp_df_from_json(pbp_json):
        raw_rows = pbp_json.get('data') or []
        rows = [
            row for row in raw_rows
            if not (isinstance(row, dict) and str(row.get('status') or '').strip().lower() == 'deleted')
        ]
        df = pd.DataFrame(rows)
        for col in ['entityId', 'personId', 'eventType', 'subType', 'timestamp',
                    'sequence', 'periodId', 'clock', 'success', 'options', 'scores', 'x', 'y']:
            if col not in df.columns:
                df[col] = np.nan
        df['options'] = df['options'].apply(lambda x: json.dumps(x) if pd.notna(x) else np.nan)
        df['scores'] = df['scores'].apply(lambda x: json.dumps(x) if pd.notna(x) else np.nan)
        return df

    @staticmethod
    def _stats_from_json(team_json, periods_json, player_json):
        def team_stats_row(t):
            stats = dict(t.get('statistics') or {})
            stats['entityId'] = t.get('entityId')
            return stats
        team_stats_df = pd.DataFrame([team_stats_row(t) for t in team_json.get('data') or []])

        def team_stats_periods_row(t):
            stats = dict(t.get('statistics') or {})
            stats['entityId'] = t.get('entityId')
            stats['periodId'] = t.get('periodId')
            return stats
        team_stats_periods_df = pd.DataFrame([team_stats_periods_row(t) for t in periods_json.get('data') or []])

        def player_stats_row(p):
            stats = dict(p.get('statistics') or {})
            stats['entityId'] = p.get('entityId')
            stats['personId'] = p.get('personId')
            stats['starter'] = bool(p.get('starter'))
            stats['participated'] = bool(p.get('participated'))
            return stats
        player_stats_list = [player_stats_row(p) for p in (player_json.get('data') or [])]
        player_stats_df = pd.DataFrame(player_stats_list)

        team_id_list = team_stats_df['entityId'].to_list() if not team_stats_df.empty else []
        starter_dict = Parser.starter_dict_from_rows(player_stats_list, team_id_list)

        return team_stats_df, team_stats_periods_df, player_stats_df, starter_dict

    @staticmethod
    def starter_dict_from_rows(rows, team_ids=None):
        """Map team id to starter person ids.

        Pass ``team_ids`` to keep a key for every team, including an empty
        list. Omit it to keep only teams that have a starter. Game page
        bundles and Team Stats player-stat fetches both use this.
        """
        people = [
            row for row in rows or []
            if isinstance(row, dict) and row.get('personId')
        ]
        if team_ids is None:
            team_ids = []
            for row in people:
                entity = row.get('entityId')
                if row.get('starter') and entity is not None and entity not in team_ids:
                    team_ids.append(entity)
        return {
            team_id: [
                row['personId'] for row in people
                if row.get('starter') and row.get('entityId') == team_id
            ]
            for team_id in team_ids
        }

    @staticmethod
    def _shirt_number(person):
        nested = person.get('person') if isinstance(person.get('person'), dict) else {}
        stats = person.get('statistics') or {}
        for key in ('bib', 'shirtNumber', 'jerseyNumber', 'number'):
            for source in (person, nested, stats):
                value = source.get(key) if isinstance(source, dict) else None
                if value not in (None, ''):
                    return str(value)
        return None

    @staticmethod
    def _roster_from_json(player_json):
        roster = []
        for person in player_json.get('data') or []:
            if not person.get('personId'):
                continue
            roster.append({
                'personId': person.get('personId'),
                'entityId': person.get('entityId'),
                'starter': bool(person.get('starter')),
                'participated': bool(person.get('participated')),
                'shirtNumber': Parser._shirt_number(person),
            })
        return roster

    @staticmethod
    def _roster_from_fixture_json(roster_json):
        roster = []
        for person in roster_json.get('data') or []:
            person_id = person.get('personId')
            if not person_id and isinstance(person.get('person'), dict):
                person_id = person['person'].get('personId')
            if not person_id:
                continue
            entity_id = person.get('entityId')
            if not entity_id and isinstance(person.get('entity'), dict):
                entity_id = person['entity'].get('entityId')
            roster.append({
                'personId': person_id,
                'entityId': entity_id,
                'starter': bool(person.get('starter')),
                'participated': True,
                'shirtNumber': Parser._shirt_number(person),
            })
        return roster

    @staticmethod
    def _merge_roster(fixture_roster, stats_roster):
        if not fixture_roster:
            return stats_roster
        by_id = {row['personId']: row for row in stats_roster}
        has_stats = bool(by_id)
        merged = []
        seen = set()
        for row in fixture_roster:
            person_id = row['personId']
            seen.add(person_id)
            extra = by_id.get(person_id, {})
            merged.append({
                'personId': person_id,
                'entityId': row.get('entityId') or extra.get('entityId'),
                'starter': bool(row.get('starter') or extra.get('starter')),
                'participated': extra.get('participated', not has_stats),
                'shirtNumber': row.get('shirtNumber') or extra.get('shirtNumber'),
            })
        for person_id, extra in by_id.items():
            if person_id not in seen:
                merged.append(extra)
        return merged

    @staticmethod
    def parse_game_bundle(org_id, game_id):
        live = should_use_live_endpoints(game_id=game_id, organization_id=org_id)
        status = '' if live else cached_fixture_status(org_id, game_id)
        frame = None if live else frame_store.peek(org_id, game_id)
        reused = {}

        def _reuse(piece, attr):
            if live or not frame_store.piece_fresh(frame, piece):
                return False
            reused[attr] = getattr(frame, piece)
            return True

        def _soft(call):
            if not live:
                return call()
            try:
                return call()
            except SynergyAuthError:
                raise
            except Exception as exc:
                log_data.debug('live stats unavailable: %s', exc)
                return {'_stats_failed': True, 'data': []}

        def _team():
            if _reuse('team_df', 'team'):
                return {'data': []}
            return _soft(lambda: Communicator.get_game_team_stats_synergy(
                org_id, game_id, live, fixture_status=status,
            ))

        def _periods():
            if _reuse('periods_df', 'periods'):
                return {'data': []}
            return _soft(lambda: Communicator.get_game_team_stats_periods_synergy(
                org_id, game_id, live, fixture_status=status,
            ))

        def _pbp():
            if _reuse('playbyplay_df', 'pbp'):
                return {'data': []}
            return Communicator.get_game_play_by_play_synergy(
                org_id, game_id, None, live, fixture_status=status,
            )

        def _roster():
            try:
                return Communicator.get_fixture_roster_synergy(
                    org_id, game_id, fixture_status=status,
                )
            except Exception:
                log_unexpected.exception('fixture roster failed game=%s', game_id)
                return {'data': []}

        (
            team_json, periods_json, player_json, player_periods_json,
            pbp_json, roster_json, id_table,
        ) = run_wave([
            _team,
            _periods,
            lambda: _soft(lambda: Communicator.get_game_player_stats_synergy(
                org_id, game_id, live, fixture_status=status,
            )),
            lambda: Parser._load_player_periods(org_id, game_id, live, status),
            _pbp,
            _roster,
            lambda: Parser.parse_id_tables(org_id),
        ])

        team_stats_df, team_stats_periods_df, player_stats_df, starter_dict = Parser._stats_from_json(
            team_json, periods_json, player_json)
        if 'team' in reused:
            team_stats_df = reused['team']
        if 'periods' in reused:
            team_stats_periods_df = reused['periods']
        playbyplay_df = reused['pbp'] if 'pbp' in reused else Parser._pbp_df_from_json(pbp_json)
        stats_failed = any(
            isinstance(payload, dict) and payload.get('_stats_failed')
            for payload in (team_json, periods_json, player_json)
        )
        playbyplay_df.attrs['stats_failed'] = stats_failed
        playbyplay_df.attrs['is_live'] = live
        roster_rows = Parser._roster_from_fixture_json(roster_json)
        stats_rows = Parser._roster_from_json(player_json)
        roster = Parser._merge_roster(roster_rows, stats_rows)
        if roster:
            team_ids = team_stats_df['entityId'].to_list() if not team_stats_df.empty else []
            roster_starters = Parser.starter_dict_from_rows(roster, team_ids)
            if any(roster_starters.values()):
                starter_dict = roster_starters
        player_periods_df = Parser._player_periods_from_json(player_periods_json)
        note_player_minutes(
            org_id,
            game_id,
            live,
            status or cached_fixture_status(org_id, game_id),
            player_json,
            player_periods_json,
        )
        if not live:
            frame_store.store(
                org_id,
                game_id,
                status=status,
                playbyplay_df=playbyplay_df,
                team_df=team_stats_df,
                periods_df=team_stats_periods_df,
                roster=roster,
                starters=starter_dict,
                touch=tuple(
                    name for name, flag in (
                        ('playbyplay_df', 'pbp'),
                        ('team_df', 'team'),
                        ('periods_df', 'periods'),
                    )
                    if flag not in reused
                ),
            )
            if roster_rows or stats_rows or roster:
                frame_store.absorb_fixture_facts(
                    org_id, game_id, roster_rows, stats_rows, roster,
                )
            if starter_dict:
                frame_store.set_fixture_starters(org_id, game_id, starter_dict)
        return (
            team_stats_df, team_stats_periods_df, player_stats_df, starter_dict,
            playbyplay_df, id_table, roster, player_periods_df,
        )

    @staticmethod
    def _load_player_periods(org_id, game_id, live, fixture_status=None):
        try:
            return Communicator.get_game_player_stats_periods_synergy(
                org_id, game_id, live, fixture_status=fixture_status,
            )
        except Exception as exc:
            log_data.debug('player period stats unavailable game=%s: %s', game_id, exc)
            return {'data': []}

    @staticmethod
    def _player_periods_from_json(payload):
        rows = []
        for item in (payload or {}).get('data') or []:
            stats = dict(item.get('statistics') or {})
            stats['entityId'] = item.get('entityId')
            stats['personId'] = item.get('personId')
            stats['periodId'] = item.get('periodId')
            rows.append(stats)
        return pd.DataFrame(rows)

    @staticmethod
    def parse_id_tables(org_id, allow_stale=False, wait_timeout=None):
        return get_cached_id_table(
            org_id,
            lambda: Parser._load_id_tables(org_id),
            allow_stale=allow_stale,
            wait_timeout=wait_timeout,
        )

    @staticmethod
    def _load_id_tables(org_id):
        persons_payload, entities_payload, venues_payload = run_wave([
            lambda: Communicator.get_org_persons_synergy(org_id),
            lambda: Communicator.get_org_entities_synergy(org_id),
            lambda: Communicator.get_org_venues_synergy(org_id),
        ])
        persons_json_list = persons_payload['data']
        id_table = {p['personId']: p['nameFullLocal'] for p in persons_json_list}

        entities_json_list = entities_payload['data']
        id_table.update({t['entityId']: t['nameFullLocal'] for t in entities_json_list})

        venues_json_list = venues_payload['data']
        id_table.update({t['venueId']: t['nameLocal'] for t in venues_json_list})

        return id_table
