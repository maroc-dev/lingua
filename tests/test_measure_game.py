import numpy as np

from tools import measure_game as measure


def test_what_a_game_loses_and_what_is_only_noise():
    quiet = [np.full(500, 0.010) for _ in range(4)]
    assert np.allclose(measure.speed(quiet), (100, 100, 10))
    slower = [np.append(np.full(495, 0.010), np.full(5, 0.020))]
    average, slowest = measure.lost(quiet, slower)
    assert round(average, 1) == 1.0 and round(slowest) == 50
    assert max(measure.spread(quiet, 2)) < 0.001
    assert measure.spread([*quiet, np.full(500, 0.013)], 2)[0] > 3


def test_a_pc_that_gets_slower_is_not_a_loss():
    alone = [np.full(500, 0.010 + 0.001 * n) for n in range(5)]
    lingua = [np.full(500, 0.0105 + 0.001 * n) for n in range(4)]
    assert max(np.abs(measure.lost(measure.fair(alone[1:-1], alone, alone[2:]), measure.fair(lingua, alone, alone[1:])))) < 0.01


def test_a_sentence_given_up_is_not_counted_as_heard_again():
    assert measure.again({"again": [0.8, float("nan"), 1.2]}) == "2 / 1"
    assert measure.again({"again": []}) == "0 / 0"
