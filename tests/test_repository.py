import pytest

from world_cup_mcp import WorldCupRepository


@pytest.fixture(scope="module")
def repository() -> WorldCupRepository:
    return WorldCupRepository()


def test_lists_all_mens_tournaments(repository: WorldCupRepository) -> None:
    result = repository.list_tournaments("men")

    assert result.count == 22
    assert result.tournaments[0].year == 1930
    assert result.tournaments[-1].year == 2022
    assert result.tournaments[-1].winner == "Argentina"


def test_argentina_2022_record(repository: WorldCupRepository) -> None:
    result = repository.get_team_history("Argentina", from_year=2022, to_year=2022)

    assert result.totals.tournaments == 1
    assert result.totals.matches == 7
    assert result.totals.wins == 6
    assert result.totals.losses == 1
    assert result.totals.shootout_wins == 2
    assert result.tournaments[0].final_position == 1


def test_argentina_france_head_to_head(repository: WorldCupRepository) -> None:
    result = repository.get_head_to_head("Argentina", "France", from_year=2018)

    assert result.summary.matches == 2
    assert result.summary.team_a_wins == 1
    assert result.summary.team_b_wins == 1
    assert result.matches[-1].year == 2022
    assert result.matches[-1].date == "2022-12-18"
    assert result.matches[-1].penalty_score == "4–2"


def test_messi_record_supports_unaccented_search(repository: WorldCupRepository) -> None:
    messi = repository.get_player_record("Lionel Messi")
    mbappe = repository.get_player_record("Kylian Mbappe")

    assert messi.totals.tournaments == 5
    assert messi.totals.goals == 13
    assert messi.totals.final_goals == 2
    assert mbappe.player == "Kylian Mbappé"
    assert mbappe.totals.goals == 12
    assert mbappe.totals.final_goals == 4


def test_unknown_team_returns_suggestion(repository: WorldCupRepository) -> None:
    with pytest.raises(ValueError, match="Did you mean: Argentina"):
        repository.get_team_history("Argentna")


def test_rejects_invalid_year_range(repository: WorldCupRepository) -> None:
    with pytest.raises(ValueError, match="from_year"):
        repository.get_team_history("Argentina", from_year=2022, to_year=2018)


def test_database_connection_is_read_only(repository: WorldCupRepository) -> None:
    with repository._connect() as connection:
        with pytest.raises(Exception, match="readonly|read-only"):
            connection.execute("CREATE TABLE should_not_exist (id INTEGER)")
