"""Tests for the append-only lap pace history."""

import pytest

from src.historical.lap import Lap
from src.historical.position import Position
from src.historical.race_control import RaceControl
from src.race_state.lap_pace import FinishedLap, LapPace, SectorSplits, SplitFlags
from src.race_state.session_clock import SessionClock

_CLEAR = SplitFlags(False, False, False, False)
_EMPTY = SectorSplits(None, None, None)


def _clock() -> SessionClock:
    return SessionClock(total_laps=57)


def _at(minute: int, second: int = 0) -> str:
    return f"2026-03-29T06:{minute:02d}:{second:02d}+00:00"


def _lap(
    finish: str,
    driver_number: int,
    lap_number: int,
    lap_duration: float | None = 90.0,
    *,
    sector_1: float | None = 30.0,
    sector_2: float | None = 30.0,
    sector_3: float | None = 30.0,
    pit_out: bool = False,
) -> Lap:
    return Lap(
        date_start=finish,
        driver_number=driver_number,
        duration_sector_1=sector_1,
        duration_sector_2=sector_2,
        duration_sector_3=sector_3,
        i1_speed=None,
        i2_speed=None,
        is_pit_out_lap=pit_out,
        lap_duration=lap_duration,
        lap_number=lap_number,
        meeting_key=1,
        segments_sector_1=None,
        segments_sector_2=None,
        segments_sector_3=None,
        session_key=2,
        st_speed=None,
    )


def _flag(
    date: str,
    *,
    flag: str | None = None,
    message: str = "",
    scope: str = "Track",
) -> RaceControl:
    return RaceControl(
        category="Flag",
        date=date,
        driver_number=None,
        flag=flag,
        lap_number=1,
        meeting_key=1,
        message=message,
        qualifying_phase=None,
        scope=scope,
        sector=None,
        session_key=2,
    )


def _position(driver_number: int, position: int) -> Position:
    return Position(
        date="2026-03-29T06:00:00+00:00",
        driver_number=driver_number,
        meeting_key=1,
        position=position,
        session_key=2,
    )


def test_only_a_finished_lap_is_appended() -> None:
    """Sector events stay off the list; the first valid finish takes every best."""
    pace = LapPace()
    clock = _clock()
    pace.apply_lap(_lap(_at(1), 1, 1, None), clock)
    assert pace.laps == []
    pace.apply_lap(_lap(_at(2), 1, 1, 90, sector_1=30, sector_2=31, sector_3=29), clock)
    assert len(pace.laps) == 1
    record = pace.laps[0]
    assert record.driver_number == 1
    assert record.lap_number == 1
    assert record.is_valid_push_lap
    assert record.is_personal_best == SplitFlags(True, True, True, True)
    assert record.is_session_best == SplitFlags(True, True, True, True)
    assert record.rolling_3_lap_avg is None
    assert record.rolling_5_lap_avg is None
    assert record.stint_pace_delta is None
    assert record.sector_deltas_to_leader == _EMPTY
    assert record.sector_deltas_to_ahead == _EMPTY


def test_pit_out_lap_cannot_set_a_best() -> None:
    """An opening out-lap is stored and ignored by the bests."""
    pace = LapPace()
    clock = _clock()
    pace.apply_lap(_lap(_at(1), 1, 1, 70, pit_out=True), clock)
    assert len(pace.laps) == 1
    assert not pace.laps[0].is_valid_push_lap
    assert pace.laps[0].is_personal_best == _CLEAR
    assert pace.laps[0].is_session_best == _CLEAR
    pace.apply_lap(_lap(_at(3), 1, 2, 90), clock)
    assert pace.laps[1].is_valid_push_lap
    assert pace.laps[1].is_personal_best == SplitFlags(True, True, True, True)
    assert pace.laps[1].is_session_best == SplitFlags(True, True, True, True)


def test_pit_in_is_patched_when_the_out_lap_starts() -> None:
    """The lap before an out-lap loses its push status, bests, and place in the windows."""
    pace = LapPace()
    clock = _clock()
    pace.apply_lap(_lap(_at(2), 1, 1, 90), clock)
    for lap_number in range(1, 6):
        pace.apply_lap(_lap(_at(2 + lap_number), 44, lap_number, 90), clock)
    pace.apply_lap(_lap(_at(8), 44, 6, 70), clock)
    assert pace.laps[-1].is_valid_push_lap
    assert pace.laps[-1].is_personal_best.lap
    assert pace.laps[-1].is_session_best.lap
    before = len(pace.laps)
    pace.apply_lap(_lap(_at(9), 44, 7, None, pit_out=True), clock)
    assert len(pace.laps) == before
    patched = pace.laps[-1]
    assert patched.driver_number == 44
    assert patched.lap_number == 6
    assert not patched.is_valid_push_lap
    assert patched.is_personal_best == _CLEAR
    assert patched.is_session_best == _CLEAR
    assert patched.rolling_3_lap_avg == 90
    assert patched.rolling_5_lap_avg == 90
    pace.apply_lap(_lap(_at(11), 44, 7, 120, pit_out=True), clock)
    assert pace.laps[-1].lap_number == 7
    assert not pace.laps[-1].is_valid_push_lap
    pace.apply_lap(_lap(_at(13), 1, 2, 88), clock)
    assert pace.laps[-1].is_personal_best.lap
    assert pace.laps[-1].is_session_best.lap
    assert pace.laps[0].is_session_best.lap


@pytest.mark.parametrize(
    ("flag", "message"),
    [
        ("YELLOW", ""),
        ("DOUBLE YELLOW", ""),
        (None, "SAFETY CAR DEPLOYED"),
        (None, "VIRTUAL SAFETY CAR DEPLOYED"),
    ],
)
def test_track_caution_during_the_lap_is_not_a_push_lap(flag: str | None, message: str) -> None:
    """Yellow, double yellow, SC, and VSC inside the lap window block a push lap."""
    pace = LapPace()
    clock = _clock()
    clock.apply_race_control(_flag(_at(0, 30), flag=flag, message=message))
    pace.apply_lap(_lap(_at(1, 40), 1, 1, 100), clock)
    assert not pace.laps[0].is_valid_push_lap
    assert pace.laps[0].is_personal_best == _CLEAR
    assert pace.laps[0].is_session_best == _CLEAR


def test_caution_outside_the_lap_window_stays_valid() -> None:
    """A flag that starts as the lap ends, or ends as it starts, leaves the lap valid."""
    pace = LapPace()
    clock = _clock()
    clock.apply_race_control(_flag("2026-03-29T05:59:00+00:00", flag="YELLOW"))
    clock.apply_race_control(_flag(_at(0), flag="GREEN"))
    pace.apply_lap(_lap(_at(1, 40), 1, 1, 100), clock)
    assert pace.laps[0].is_valid_push_lap
    clock.apply_race_control(_flag(_at(2), flag="YELLOW"))
    pace.apply_lap(_lap(_at(1, 40), 1, 2, 100), clock)
    assert pace.laps[1].is_valid_push_lap


def test_red_and_sector_yellow_do_not_invalidate_a_lap() -> None:
    """Only a track yellow, SC, or VSC removes push-lap status."""
    pace = LapPace()
    clock = _clock()
    clock.apply_race_control(_flag(_at(0, 30), flag="RED"))
    clock.apply_race_control(_flag(_at(0, 40), flag="YELLOW", scope="Sector"))
    pace.apply_lap(_lap(_at(1, 40), 1, 1, 100), clock)
    assert pace.laps[0].is_valid_push_lap
    clock.apply_race_control(_flag(_at(2), flag="YELLOW"))
    clock.apply_race_control(_flag(_at(2, 30), flag="RED"))
    pace.apply_lap(_lap(_at(4), 1, 2, 60), clock)
    assert pace.laps[1].is_valid_push_lap


def test_bests_follow_valid_splits_and_ignore_ties_and_invalid_laps() -> None:
    """Each split is its own best, ties do not count, and a caution lap cannot take one."""
    pace = LapPace()
    clock = _clock()
    pace.apply_lap(_lap(_at(2), 1, 1, 100, sector_1=30, sector_2=40, sector_3=30), clock)
    pace.apply_lap(_lap(_at(5), 1, 2, 101, sector_1=29, sector_2=40, sector_3=30), clock)
    assert pace.laps[1].is_personal_best == SplitFlags(False, True, False, False)
    assert pace.laps[1].is_session_best == SplitFlags(False, True, False, False)
    pace.apply_lap(_lap(_at(8), 1, 3, 100, sector_1=30, sector_2=39, sector_3=30), clock)
    assert pace.laps[2].is_personal_best == SplitFlags(False, False, True, False)
    pace.apply_lap(_lap(_at(11), 44, 1, 101, sector_1=31, sector_2=41, sector_3=31), clock)
    assert pace.laps[3].is_personal_best == SplitFlags(True, True, True, True)
    assert pace.laps[3].is_session_best == _CLEAR
    pace.apply_lap(_lap(_at(14), 44, 2, 99, sector_1=29, sector_2=39, sector_3=29), clock)
    assert pace.laps[4].is_personal_best == SplitFlags(True, True, True, True)
    assert pace.laps[4].is_session_best == SplitFlags(True, False, False, True)
    clock.apply_race_control(_flag(_at(15), flag="YELLOW"))
    pace.apply_lap(_lap(_at(17), 1, 4, 90, sector_1=20, sector_2=20, sector_3=20), clock)
    assert not pace.laps[5].is_valid_push_lap
    assert pace.laps[5].is_personal_best == _CLEAR
    assert pace.laps[5].rolling_3_lap_avg == pytest.approx((100 + 101 + 100) / 3)
    clock.apply_race_control(_flag(_at(17, 30), flag="GREEN"))
    pace.apply_lap(_lap(_at(20), 1, 5, 95, sector_1=28, sector_2=39, sector_3=29), clock)
    assert pace.laps[6].is_valid_push_lap
    assert pace.laps[6].is_personal_best == SplitFlags(True, True, False, True)
    assert pace.laps[6].is_session_best == SplitFlags(True, True, False, False)
    assert pace.laps[6].rolling_3_lap_avg == pytest.approx((101 + 100 + 95) / 3)
    assert pace.laps[0].is_session_best == SplitFlags(True, True, True, True)


def test_rolling_averages_cross_stints_and_delta_uses_the_current_stint() -> None:
    """Session windows keep running after a stop; the stint delta waits for three new laps."""
    pace = LapPace()
    clock = _clock()
    for lap_number, lap_time in enumerate((80.0, 82.0, 84.0, 86.0), start=1):
        pace.apply_lap(_lap(_at(lap_number), 1, lap_number, lap_time), clock)
    assert pace.laps[-1].rolling_3_lap_avg == 84
    assert pace.laps[-1].rolling_5_lap_avg is None
    assert pace.laps[-1].stint_pace_delta == 2
    pace.apply_lap(_lap(_at(5), 1, 5, 100), clock)
    pace.apply_lap(_lap(_at(6), 1, 6, None, pit_out=True), clock)
    pace.apply_lap(_lap(_at(7), 1, 6, 120, pit_out=True), clock)
    flying = (81.0, 83.0, 85.0, 90.0)
    rolling = (
        (84 + 86 + 81) / 3,
        (86 + 81 + 83) / 3,
        (81 + 83 + 85) / 3,
        (83 + 85 + 90) / 3,
    )
    deltas: tuple[float | None, ...] = (None, None, 0, 3)
    for offset, lap_time in enumerate(flying):
        pace.apply_lap(_lap(_at(8 + offset), 1, 7 + offset, lap_time), clock)
        record = pace.laps[-1]
        assert record.rolling_3_lap_avg == pytest.approx(rolling[offset])
        if deltas[offset] is None:
            assert record.stint_pace_delta is None
        else:
            assert record.stint_pace_delta == pytest.approx(deltas[offset])
    assert pace.laps[-4].rolling_5_lap_avg == pytest.approx((80 + 82 + 84 + 86 + 81) / 5)


def test_sector_deltas_use_the_last_three_valid_sectors() -> None:
    """P1 is the zero line, and the car ahead is whoever sits one place up."""
    pace = LapPace()
    clock = _clock()
    pace.apply_position(_position(1, 1))
    pace.apply_position(_position(16, 2))
    pace.apply_position(_position(44, 3))

    def finish(
        driver: int,
        lap_number: int,
        minute: int,
        sectors: tuple[float, float, float],
    ) -> None:
        sector_1, sector_2, sector_3 = sectors
        pace.apply_lap(
            _lap(
                _at(minute),
                driver,
                lap_number,
                sector_1 + sector_2 + sector_3,
                sector_1=sector_1,
                sector_2=sector_2,
                sector_3=sector_3,
            ),
            clock,
        )

    leader = (30.0, 40.0, 20.0)
    ahead = (31.0, 42.0, 21.0)
    last = (33.0, 44.0, 22.0)
    for lap_number in range(1, 4):
        finish(1, lap_number, lap_number, leader)
        finish(16, lap_number, 10 + lap_number, ahead)
        finish(44, lap_number, 20 + lap_number, last)
    assert pace.laps[0].sector_deltas_to_leader == _EMPTY
    leader_row = next(
        row for row in reversed(pace.laps) if row.driver_number == 1 and row.lap_number == 3
    )
    middle_row = next(
        row for row in reversed(pace.laps) if row.driver_number == 16 and row.lap_number == 3
    )
    last_row = next(
        row for row in reversed(pace.laps) if row.driver_number == 44 and row.lap_number == 3
    )
    assert leader_row.sector_deltas_to_leader == SectorSplits(0, 0, 0)
    assert leader_row.sector_deltas_to_ahead == _EMPTY
    assert middle_row.sector_deltas_to_leader == SectorSplits(1, 2, 1)
    assert middle_row.sector_deltas_to_ahead == SectorSplits(1, 2, 1)
    assert last_row.sector_deltas_to_leader == SectorSplits(3, 4, 2)
    assert last_row.sector_deltas_to_ahead == SectorSplits(2, 2, 1)
    finish(1, 4, 30, (27.0, 40.0, 20.0))
    finish(44, 4, 31, last)
    updated = pace.laps[-1]
    assert updated.driver_number == 44
    assert updated.sector_deltas_to_leader == SectorSplits(4, 4, 2)
    assert updated.sector_deltas_to_ahead == SectorSplits(2, 2, 1)


def test_finished_laps_for_returns_times_sectors_and_stint() -> None:
    """The public read copies duration, sectors, validity, and the current stint id."""
    pace = LapPace()
    clock = _clock()
    pace.apply_lap(_lap(_at(1), 1, 1, 90, sector_1=29, sector_2=31, sector_3=30), clock)
    pace.apply_lap(_lap(_at(2), 44, 1, 91, sector_1=30, sector_2=31, sector_3=30), clock)
    pace.apply_lap(_lap(_at(3), 1, 2, 88, sector_1=28, sector_2=30, sector_3=30), clock)
    assert pace.get_finished_laps_of_driver(1) == [
        FinishedLap(1, 1, 1, 90, 29, 31, 30, True),
        FinishedLap(1, 2, 1, 88, 28, 30, 30, True),
    ]
    assert pace.get_finished_laps_of_driver(44) == [
        FinishedLap(44, 1, 1, 91, 30, 31, 30, True),
    ]
    assert pace.get_finished_laps_of_driver(16) == []


def test_finished_laps_for_marks_a_patched_pit_in_invalid() -> None:
    """After the out-lap arrives, the previous lap is no longer a valid push lap."""
    pace = LapPace()
    clock = _clock()
    pace.apply_lap(_lap(_at(1), 1, 1, 90), clock)
    pace.apply_lap(_lap(_at(2), 1, 2, 70), clock)
    assert pace.get_finished_laps_of_driver(1)[-1].valid
    pace.apply_lap(_lap(_at(3), 1, 3, None, pit_out=True), clock)
    patched = pace.get_finished_laps_of_driver(1)
    assert [lap.lap_number for lap in patched] == [1, 2]
    assert patched[0].valid
    assert not patched[1].valid
    pace.apply_lap(_lap(_at(4), 1, 3, 120, pit_out=True), clock)
    out_lap = pace.get_finished_laps_of_driver(1)[-1]
    assert out_lap.lap_number == 3
    assert out_lap.stint_id == 2
    assert not out_lap.valid


def test_finished_laps_for_increments_stint_id_after_an_out_lap() -> None:
    """Flying laps after a stop belong to the next stint."""
    pace = LapPace()
    clock = _clock()
    pace.apply_lap(_lap(_at(1), 1, 1, 90), clock)
    pace.apply_lap(_lap(_at(2), 1, 2, 91), clock)
    pace.apply_lap(_lap(_at(3), 1, 3, None, pit_out=True), clock)
    pace.apply_lap(_lap(_at(4), 1, 3, 120, pit_out=True), clock)
    pace.apply_lap(_lap(_at(5), 1, 4, 89), clock)
    laps = pace.get_finished_laps_of_driver(1)
    assert [(lap.lap_number, lap.stint_id, lap.valid) for lap in laps] == [
        (1, 1, True),
        (2, 1, False),
        (3, 2, False),
        (4, 2, True),
    ]
