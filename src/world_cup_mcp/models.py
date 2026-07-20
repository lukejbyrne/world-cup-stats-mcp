"""Structured results returned by the World Cup MCP tools."""

from typing import Literal

from pydantic import BaseModel

Gender = Literal["men", "women"]


class TournamentSummary(BaseModel):
    """The small set of facts returned for one tournament."""

    year: int
    name: str
    host_country: str
    winner: str
    team_count: int


class TournamentListResult(BaseModel):
    """The complete result returned by the list_tournaments tool."""

    gender: Gender
    count: int
    tournaments: list[TournamentSummary]


class TeamTournamentRecord(BaseModel):
    """One country's results at one World Cup."""

    year: int
    tournament: str
    performance: str
    final_position: int | None = None
    matches: int
    wins: int
    draws: int
    losses: int
    goals_for: int
    goals_against: int
    shootout_wins: int
    shootout_losses: int


class TeamTotals(BaseModel):
    """One country's results added together across several World Cups."""

    tournaments: int
    matches: int
    wins: int
    draws: int
    losses: int
    goals_for: int
    goals_against: int
    shootout_wins: int
    shootout_losses: int


class TeamHistoryResult(BaseModel):
    """The complete result returned by the get_team_history tool."""

    team: str
    gender: Gender
    from_year: int
    to_year: int
    best_finish: str | None
    totals: TeamTotals
    tournaments: list[TeamTournamentRecord]


class HeadToHeadMatch(BaseModel):
    """One World Cup match played between the requested countries."""

    year: int
    tournament: str
    date: str
    stage: str
    home_team: str
    away_team: str
    score: str
    penalty_score: str | None = None
    winner: str | None = None


class HeadToHeadSummary(BaseModel):
    """The combined head-to-head wins, draws, and goals."""

    matches: int
    team_a_wins: int
    draws: int
    team_b_wins: int
    team_a_goals: int
    team_b_goals: int


class HeadToHeadResult(BaseModel):
    """The complete result returned by the get_head_to_head tool."""

    team_a: str
    team_b: str
    gender: Gender
    from_year: int
    to_year: int
    summary: HeadToHeadSummary
    matches: list[HeadToHeadMatch]


class PlayerTournamentRecord(BaseModel):
    """One player's appearances and goals at one World Cup."""

    year: int
    tournament: str
    team: str
    team_performance: str
    team_final_position: int | None = None
    appearances: int
    starts: int
    goals: int
    knockout_appearances: int
    knockout_goals: int
    appeared_in_final: bool
    final_goals: int


class PlayerTotals(BaseModel):
    """One player's numbers added together across several World Cups."""

    tournaments: int
    appearances: int
    starts: int
    goals: int
    knockout_appearances: int
    knockout_goals: int
    final_appearances: int
    final_goals: int


class PlayerRecordResult(BaseModel):
    """The complete result returned by the get_player_record tool."""

    player: str
    gender: Gender
    birth_date: str | None
    teams: list[str]
    from_year: int
    to_year: int
    totals: PlayerTotals
    tournaments: list[PlayerTournamentRecord]
