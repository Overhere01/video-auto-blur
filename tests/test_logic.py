import numpy as np
import pytest

from auto_blur import link, plan_masks, redact, spans


def face(x, conf=0.9, size=40):
    return ("face", conf, x, 100, x + size, 100 + size)


def test_gap_is_filled_along_the_path_and_flagged():
    frames = [[face(0)], [], [], [face(30)]]
    tracks = link(frames, max_gap=30)
    masks, check = plan_masks(tracks, 4, hold=0, padding=0)
    assert len(tracks) == 1
    assert masks[1] == [(10, 100, 50, 140)] and masks[2] == [(20, 100, 60, 140)]
    assert check == {1, 2}


def test_frames_before_and_after_a_sighting_are_covered_where_it_was_heading():
    frames = [[]] * 3 + [[face(100)], [face(110)]] + [[]] * 3
    masks, _ = plan_masks(link(frames, 30), 8, hold=2, padding=0)
    assert [len(m) for m in masks] == [0, 1, 1, 1, 1, 1, 1, 0]
    assert masks[1][0][0] == 80  # moving right, so it came from the left
    assert masks[6][0][2] == 170


def test_two_people_stay_separate_and_far_jumps_start_a_new_track():
    assert len(link([[face(0), face(300)], [face(305), face(5)]], 30)) == 2
    assert len(link([[face(0)], [face(500)]], 30)) == 2


def test_only_clear_subjects_turning_faint_are_flagged():
    _, check = plan_masks(link([[face(0)], [face(1, 0.3)]], 30), 2, 0, 0)
    assert check == {1}
    masks, check = plan_masks(link([[face(0, 0.3)]], 30), 1, 0, 0)
    assert masks[0] and not check


@pytest.mark.parametrize("style", ["mosaic", "gaussian", "solid"])
@pytest.mark.parametrize("size", [12, 60, 400])
def test_redaction_destroys_detail_inside_and_touches_nothing_outside(style, size):
    before = np.random.default_rng(0).integers(0, 256, (500, 500, 3), np.uint8)
    after = before.copy()
    redact(after, [(20, 30, 20 + size, 30 + size)], style)
    inside = np.zeros((500, 500), bool)
    inside[30:30 + size, 20:20 + size] = True
    assert (after[~inside] == before[~inside]).all()
    if style != "gaussian":
        assert len(np.unique(after[inside], axis=0)) <= 36  # 6 x 6 blocks, however big the face
    assert after[inside].std() < before[inside].std() / 1.5


def test_boxes_over_the_edge_or_outside_are_safe():
    frame = np.full((50, 50, 3), 200, np.uint8)
    redact(frame, [(-20, -20, 10, 10), (45, 45, 90, 90), (60, 60, 70, 70), (-9, -9, -2, -2)], "solid")
    assert frame[0, 0].sum() == 0 and frame[49, 49].sum() == 0 and frame[25, 25, 0] == 200


def test_spans():
    assert spans({0, 1, 2, 10, 100}, 30) == [[0.0, 0.37], [3.33, 3.37]]
