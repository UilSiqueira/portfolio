"""The leaderboard, against the cluster."""

import threading

import pytest

from rcluster.leaderboard import Leaderboard

pytestmark = pytest.mark.cluster


@pytest.fixture
def board(rc):
    board = Leaderboard(rc, f"{rc.prefix}season")
    for player, points in [("ana", 10), ("bia", 30), ("caio", 20), ("duda", 20), ("enzo", 5)]:
        board.add(player, points)
    return board


def test_top_rank_and_neighbours(board):
    assert board.top(3) == [("bia", 30), ("duda", 20), ("caio", 20)]
    assert board.rank("bia") == 1 and board.rank("enzo") == 5
    assert board.around("caio", 1) == [(2, "duda", 20), (3, "caio", 20), (4, "ana", 10)]
    assert board.around("bia", 2) == [(1, "bia", 30), (2, "duda", 20), (3, "caio", 20)]


def test_equal_scores_are_ordered_by_name_from_z_to_a(board):
    assert board.rank("duda") < board.rank("caio")


def test_points_add_up_and_move_the_player(board):
    assert board.add("enzo", 40) == 45
    assert board.rank("enzo") == 1


def test_a_player_not_on_the_board(board):
    assert board.rank("zoe") is None and board.around("zoe") == []


def test_concurrent_points_are_never_lost(board):
    def score():
        for _ in range(50):
            board.add("ana", 1)

    threads = [threading.Thread(target=score) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert board.top(1) == [("ana", 1010)]
