"""Read-only queries over the local Fjelstul World Cup SQLite database."""

from __future__ import annotations

import difflib
import os
import sqlite3
import unicodedata
from datetime import date, timedelta
from pathlib import Path

from .models import (
    Gender,
    HeadToHeadMatch,
    HeadToHeadResult,
    HeadToHeadSummary,
    PlayerRecordResult,
    PlayerTotals,
    PlayerTournamentRecord,
    TeamHistoryResult,
    TeamTotals,
    TeamTournamentRecord,
    TournamentListResult,
    TournamentSummary,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _default_database_path() -> Path:
    """Find the project-owned database in source and installed launches."""
    candidates = (
        Path.cwd() / "data" / "worldcup.db",
        PROJECT_ROOT / "data" / "worldcup.db",
    )
    return next((path for path in candidates if path.is_file()), candidates[0])


def _normalise(value: str) -> str:
    """Make name searches ignore accents, capitalization, hyphens, and spacing."""
    decomposed = unicodedata.normalize("NFKD", value)
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(without_marks.casefold().replace("-", " ").split())


def _player_name(row: sqlite3.Row) -> str:
    """Join a player's given and family names from a database row."""
    given = row["given_name"]
    family = row["family_name"]
    if not given or given == "not applicable":
        return str(family)
    return f"{given} {family}"


def _format_date(value: str) -> str:
    """Convert the upstream R/SQLite day offset to an ISO date."""
    try:
        days_since_epoch = int(float(value))
    except (TypeError, ValueError):
        return value
    return (date(1970, 1, 1) + timedelta(days=days_since_epoch)).isoformat()


def _finish_rank(record: TeamTournamentRecord) -> tuple[int, int]:
    """Turn a tournament finish into a value that can be sorted best-first."""
    if record.final_position is not None:
        return record.final_position, -record.year

    performance = record.performance.casefold()
    ranks = {
        "final": 2,
        "third-place match": 4,
        "semi-finals": 4,
        "quarter-final": 8,
        "quarter-finals": 8,
        "round of 16": 16,
        "second group stage": 24,
        "round of 32": 32,
        "group stage": 64,
    }
    return ranks.get(performance, 99), -record.year


class WorldCupRepository:
    """A small query layer that always opens SQLite in read-only mode."""

    def __init__(self, database_path: str | Path | None = None) -> None:
        """Locate the SQLite file and stop early when it is missing."""
        configured_path = database_path or os.environ.get("WORLDCUP_DB_PATH")
        self.database_path = Path(configured_path or _default_database_path()).expanduser().resolve()
        if not self.database_path.is_file():
            raise FileNotFoundError(f"World Cup database not found: {self.database_path}")

    def _connect(self) -> sqlite3.Connection:
        """Open SQLite in read-only mode so no tool can change the data."""
        connection = sqlite3.connect(
            f"{self.database_path.as_uri()}?mode=ro",
            uri=True,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        return connection

    def health_check(self) -> bool:
        """Return whether the read-only database can answer a trivial query."""
        with self._connect() as connection:
            return connection.execute("SELECT 1").fetchone()[0] == 1

    @staticmethod
    def _gender_condition(gender: Gender, alias: str = "t") -> str:
        """Build the small SQL filter that selects men's or women's tournaments."""
        if gender == "women":
            return f"{alias}.tournament_name LIKE '%Women%'"
        return f"{alias}.tournament_name NOT LIKE '%Women%'"

    @staticmethod
    def _validate_year_range(from_year: int, to_year: int) -> None:
        """Reject dates outside the dataset or a backwards year range."""
        if from_year < 1930 or to_year > 2022:
            raise ValueError("The local dataset covers tournaments from 1930 through 2022.")
        if from_year > to_year:
            raise ValueError("from_year must be less than or equal to to_year.")

    def list_tournaments(self, gender: Gender = "men") -> TournamentListResult:
        """Return every available tournament for the requested competition."""
        gender_condition = self._gender_condition(gender)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT year, tournament_name, host_country, winner, count_teams
                FROM tournaments t
                WHERE {gender_condition}
                ORDER BY year
                """
            ).fetchall()

        tournaments = [
            TournamentSummary(
                year=row["year"],
                name=row["tournament_name"],
                host_country=row["host_country"],
                winner=row["winner"],
                team_count=row["count_teams"],
            )
            for row in rows
        ]
        return TournamentListResult(
            gender=gender,
            count=len(tournaments),
            tournaments=tournaments,
        )

    def _resolve_team(self, connection: sqlite3.Connection, requested: str) -> sqlite3.Row:
        """Match a typed country name or code and suggest close alternatives."""
        rows = connection.execute(
            "SELECT team_id, team_name, team_code FROM teams ORDER BY team_name"
        ).fetchall()
        query = _normalise(requested)

        exact_name = [row for row in rows if _normalise(row["team_name"]) == query]
        if len(exact_name) == 1:
            return exact_name[0]

        exact_code = [row for row in rows if row["team_code"].casefold() == requested.casefold()]
        if len(exact_code) == 1:
            return exact_code[0]

        partial = [row for row in rows if query in _normalise(row["team_name"])]
        if len(partial) == 1:
            return partial[0]
        if len(partial) > 1:
            names = ", ".join(row["team_name"] for row in partial[:10])
            raise ValueError(f"Team name is ambiguous. Possible matches: {names}")

        name_map = {_normalise(row["team_name"]): row["team_name"] for row in rows}
        suggestions = difflib.get_close_matches(query, name_map, n=5, cutoff=0.55)
        hint = ", ".join(name_map[item] for item in suggestions)
        suffix = f" Did you mean: {hint}?" if hint else ""
        raise ValueError(f"Unknown team: {requested}.{suffix}")

    def _resolve_player(
        self,
        connection: sqlite3.Connection,
        requested: str,
        gender: Gender,
    ) -> sqlite3.Row:
        """Match a typed player name and explain ambiguous or unknown names."""
        female = 1 if gender == "women" else 0
        rows = connection.execute(
            """
            SELECT player_id, given_name, family_name, birth_date
            FROM players
            WHERE female = ?
            ORDER BY family_name, given_name
            """,
            (female,),
        ).fetchall()
        query = _normalise(requested)
        named_rows = [(row, _player_name(row)) for row in rows]

        exact = [row for row, name in named_rows if _normalise(name) == query]
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            candidates = ", ".join(
                f"{_player_name(row)} ({row['birth_date'] or 'birth date unknown'})"
                for row in exact[:10]
            )
            raise ValueError(f"Player name is ambiguous. Possible matches: {candidates}")

        partial = [row for row, name in named_rows if query in _normalise(name)]
        if len(partial) == 1:
            return partial[0]
        if len(partial) > 1:
            candidates = ", ".join(_player_name(row) for row in partial[:10])
            raise ValueError(f"Player name is ambiguous. Possible matches: {candidates}")

        name_map = {_normalise(name): name for _, name in named_rows}
        suggestions = difflib.get_close_matches(query, name_map, n=5, cutoff=0.6)
        hint = ", ".join(name_map[item] for item in suggestions)
        suffix = f" Did you mean: {hint}?" if hint else ""
        raise ValueError(f"Unknown player: {requested}.{suffix}")

    def get_team_history(
        self,
        team: str,
        gender: Gender = "men",
        from_year: int = 1930,
        to_year: int = 2022,
    ) -> TeamHistoryResult:
        """Return one country's tournament records and combined totals."""
        self._validate_year_range(from_year, to_year)
        gender_condition = self._gender_condition(gender)

        with self._connect() as connection:
            resolved_team = self._resolve_team(connection, team)
            rows = connection.execute(
                f"""
                SELECT
                    t.year,
                    t.tournament_name,
                    q.performance,
                    ts.position AS final_position,
                    COUNT(ta.match_id) AS matches,
                    COALESCE(SUM(ta.win), 0) AS wins,
                    COALESCE(SUM(ta.draw), 0) AS draws,
                    COALESCE(SUM(ta.lose), 0) AS losses,
                    COALESCE(SUM(ta.goals_for), 0) AS goals_for,
                    COALESCE(SUM(ta.goals_against), 0) AS goals_against,
                    COALESCE(SUM(CASE WHEN ta.penalty_shootout = 1 AND ta.win = 1 THEN 1 ELSE 0 END), 0)
                        AS shootout_wins,
                    COALESCE(SUM(CASE WHEN ta.penalty_shootout = 1 AND ta.lose = 1 THEN 1 ELSE 0 END), 0)
                        AS shootout_losses
                FROM qualified_teams q
                JOIN tournaments t ON t.tournament_id = q.tournament_id
                JOIN team_appearances ta
                    ON ta.tournament_id = q.tournament_id AND ta.team_id = q.team_id
                LEFT JOIN tournament_standings ts
                    ON ts.tournament_id = q.tournament_id AND ts.team_id = q.team_id
                WHERE q.team_id = ?
                    AND {gender_condition}
                    AND t.year BETWEEN ? AND ?
                GROUP BY
                    t.tournament_id,
                    t.year,
                    t.tournament_name,
                    q.performance,
                    ts.position
                ORDER BY t.year
                """,
                (resolved_team["team_id"], from_year, to_year),
            ).fetchall()

        if not rows:
            raise ValueError(
                f"{resolved_team['team_name']} has no {gender}'s World Cup appearances "
                f"between {from_year} and {to_year}."
            )

        tournament_records = [
            TeamTournamentRecord(
                year=row["year"],
                tournament=row["tournament_name"],
                performance=row["performance"],
                final_position=row["final_position"],
                matches=row["matches"],
                wins=row["wins"],
                draws=row["draws"],
                losses=row["losses"],
                goals_for=row["goals_for"],
                goals_against=row["goals_against"],
                shootout_wins=row["shootout_wins"],
                shootout_losses=row["shootout_losses"],
            )
            for row in rows
        ]

        best = min(tournament_records, key=_finish_rank)
        best_finish = (
            f"{best.performance} (position {best.final_position}, {best.year})"
            if best.final_position is not None
            else f"{best.performance} ({best.year})"
        )
        totals = TeamTotals(
            tournaments=len(tournament_records),
            matches=sum(record.matches for record in tournament_records),
            wins=sum(record.wins for record in tournament_records),
            draws=sum(record.draws for record in tournament_records),
            losses=sum(record.losses for record in tournament_records),
            goals_for=sum(record.goals_for for record in tournament_records),
            goals_against=sum(record.goals_against for record in tournament_records),
            shootout_wins=sum(record.shootout_wins for record in tournament_records),
            shootout_losses=sum(record.shootout_losses for record in tournament_records),
        )
        return TeamHistoryResult(
            team=resolved_team["team_name"],
            gender=gender,
            from_year=from_year,
            to_year=to_year,
            best_finish=best_finish,
            totals=totals,
            tournaments=tournament_records,
        )

    def get_head_to_head(
        self,
        team_a: str,
        team_b: str,
        gender: Gender = "men",
        from_year: int = 1930,
        to_year: int = 2022,
    ) -> HeadToHeadResult:
        """Return every meeting between two countries plus the combined record."""
        self._validate_year_range(from_year, to_year)
        gender_condition = self._gender_condition(gender)

        with self._connect() as connection:
            resolved_a = self._resolve_team(connection, team_a)
            resolved_b = self._resolve_team(connection, team_b)
            if resolved_a["team_id"] == resolved_b["team_id"]:
                raise ValueError("Choose two different teams for a head-to-head comparison.")

            rows = connection.execute(
                f"""
                SELECT
                    t.year,
                    t.tournament_name,
                    m.match_date,
                    m.stage_name,
                    home.team_name AS home_team,
                    away.team_name AS away_team,
                    m.home_team_id,
                    m.away_team_id,
                    m.score,
                    m.home_team_score,
                    m.away_team_score,
                    m.penalty_shootout,
                    m.score_penalties,
                    m.home_team_win,
                    m.away_team_win,
                    m.draw
                FROM matches m
                JOIN tournaments t ON t.tournament_id = m.tournament_id
                JOIN teams home ON home.team_id = m.home_team_id
                JOIN teams away ON away.team_id = m.away_team_id
                WHERE {gender_condition}
                    AND t.year BETWEEN ? AND ?
                    AND (
                        (m.home_team_id = ? AND m.away_team_id = ?)
                        OR
                        (m.home_team_id = ? AND m.away_team_id = ?)
                    )
                ORDER BY t.year, m.match_date
                LIMIT 50
                """,
                (
                    from_year,
                    to_year,
                    resolved_a["team_id"],
                    resolved_b["team_id"],
                    resolved_b["team_id"],
                    resolved_a["team_id"],
                ),
            ).fetchall()

        matches: list[HeadToHeadMatch] = []
        team_a_wins = team_b_wins = draws = team_a_goals = team_b_goals = 0
        for row in rows:
            winner: str | None = None
            if row["home_team_win"]:
                winner = row["home_team"]
            elif row["away_team_win"]:
                winner = row["away_team"]

            if winner == resolved_a["team_name"]:
                team_a_wins += 1
            elif winner == resolved_b["team_name"]:
                team_b_wins += 1
            else:
                draws += 1

            if row["home_team_id"] == resolved_a["team_id"]:
                team_a_goals += row["home_team_score"]
                team_b_goals += row["away_team_score"]
            else:
                team_a_goals += row["away_team_score"]
                team_b_goals += row["home_team_score"]

            matches.append(
                HeadToHeadMatch(
                    year=row["year"],
                    tournament=row["tournament_name"],
                    date=_format_date(row["match_date"]),
                    stage=row["stage_name"],
                    home_team=row["home_team"],
                    away_team=row["away_team"],
                    score=row["score"],
                    penalty_score=row["score_penalties"] if row["penalty_shootout"] else None,
                    winner=winner,
                )
            )

        return HeadToHeadResult(
            team_a=resolved_a["team_name"],
            team_b=resolved_b["team_name"],
            gender=gender,
            from_year=from_year,
            to_year=to_year,
            summary=HeadToHeadSummary(
                matches=len(matches),
                team_a_wins=team_a_wins,
                draws=draws,
                team_b_wins=team_b_wins,
                team_a_goals=team_a_goals,
                team_b_goals=team_b_goals,
            ),
            matches=matches,
        )

    def get_player_record(
        self,
        player: str,
        gender: Gender = "men",
        from_year: int = 1930,
        to_year: int = 2022,
    ) -> PlayerRecordResult:
        """Return one player's appearances and goals by tournament and in total."""
        self._validate_year_range(from_year, to_year)
        gender_condition = self._gender_condition(gender)

        with self._connect() as connection:
            resolved_player = self._resolve_player(connection, player, gender)
            appearance_rows = connection.execute(
                f"""
                SELECT
                    t.tournament_id,
                    t.year,
                    t.tournament_name,
                    tm.team_name,
                    q.performance,
                    ts.position AS final_position,
                    COUNT(DISTINCT pa.match_id) AS appearances,
                    COALESCE(SUM(pa.starter), 0) AS starts,
                    COALESCE(SUM(CASE WHEN m.knockout_stage = 1 THEN 1 ELSE 0 END), 0)
                        AS knockout_appearances,
                    COALESCE(SUM(CASE WHEN lower(m.stage_name) = 'final' THEN 1 ELSE 0 END), 0)
                        AS final_appearances
                FROM player_appearances pa
                JOIN tournaments t ON t.tournament_id = pa.tournament_id
                JOIN matches m ON m.match_id = pa.match_id
                JOIN teams tm ON tm.team_id = pa.team_id
                LEFT JOIN qualified_teams q
                    ON q.tournament_id = pa.tournament_id AND q.team_id = pa.team_id
                LEFT JOIN tournament_standings ts
                    ON ts.tournament_id = pa.tournament_id AND ts.team_id = pa.team_id
                WHERE pa.player_id = ?
                    AND {gender_condition}
                    AND t.year BETWEEN ? AND ?
                GROUP BY
                    t.tournament_id,
                    t.year,
                    t.tournament_name,
                    tm.team_name,
                    q.performance,
                    ts.position
                ORDER BY t.year
                """,
                (resolved_player["player_id"], from_year, to_year),
            ).fetchall()

            goal_rows = connection.execute(
                f"""
                SELECT
                    t.tournament_id,
                    COUNT(g.goal_id) AS goals,
                    COALESCE(SUM(CASE WHEN m.knockout_stage = 1 THEN 1 ELSE 0 END), 0)
                        AS knockout_goals,
                    COALESCE(SUM(CASE WHEN lower(m.stage_name) = 'final' THEN 1 ELSE 0 END), 0)
                        AS final_goals
                FROM goals g
                JOIN matches m ON m.match_id = g.match_id
                JOIN tournaments t ON t.tournament_id = g.tournament_id
                WHERE g.player_id = ?
                    AND g.own_goal = 0
                    AND {gender_condition}
                    AND t.year BETWEEN ? AND ?
                GROUP BY t.tournament_id
                """,
                (resolved_player["player_id"], from_year, to_year),
            ).fetchall()

        if not appearance_rows:
            raise ValueError(
                f"{_player_name(resolved_player)} has no {gender}'s World Cup appearances "
                f"between {from_year} and {to_year}."
            )

        goals_by_tournament = {
            row["tournament_id"]: {
                "goals": row["goals"],
                "knockout_goals": row["knockout_goals"],
                "final_goals": row["final_goals"],
            }
            for row in goal_rows
        }
        tournament_records: list[PlayerTournamentRecord] = []
        for row in appearance_rows:
            goal_data = goals_by_tournament.get(
                row["tournament_id"],
                {"goals": 0, "knockout_goals": 0, "final_goals": 0},
            )
            tournament_records.append(
                PlayerTournamentRecord(
                    year=row["year"],
                    tournament=row["tournament_name"],
                    team=row["team_name"],
                    team_performance=row["performance"],
                    team_final_position=row["final_position"],
                    appearances=row["appearances"],
                    starts=row["starts"],
                    goals=goal_data["goals"],
                    knockout_appearances=row["knockout_appearances"],
                    knockout_goals=goal_data["knockout_goals"],
                    appeared_in_final=bool(row["final_appearances"]),
                    final_goals=goal_data["final_goals"],
                )
            )

        totals = PlayerTotals(
            tournaments=len(tournament_records),
            appearances=sum(record.appearances for record in tournament_records),
            starts=sum(record.starts for record in tournament_records),
            goals=sum(record.goals for record in tournament_records),
            knockout_appearances=sum(
                record.knockout_appearances for record in tournament_records
            ),
            knockout_goals=sum(record.knockout_goals for record in tournament_records),
            final_appearances=sum(
                1 for record in tournament_records if record.appeared_in_final
            ),
            final_goals=sum(record.final_goals for record in tournament_records),
        )
        return PlayerRecordResult(
            player=_player_name(resolved_player),
            gender=gender,
            birth_date=resolved_player["birth_date"],
            teams=sorted({record.team for record in tournament_records}),
            from_year=from_year,
            to_year=to_year,
            totals=totals,
            tournaments=tournament_records,
        )
