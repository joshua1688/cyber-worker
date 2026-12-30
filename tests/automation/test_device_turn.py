"""设备转方向时整台一起转：横竖同一个中心、往哪边转、续着告诉手机 App 正在投屏。"""
import math

from cyber_worker.automation import frame_board
from cyber_worker.automation.io.android import frame, mirrored
from cyber_worker.automation.io.mac.device_turn import crop_box, start_angle

SCREEN = (3000.0, 0.0, 1920.0, 1080.0)


def test_both_directions_share_one_centre_so_the_device_only_spins():
    for kind, natural in (("手机", (1080, 2400)), ("平板", (2064, 3096))):
        a, b = (frame.fit(SCREEN, natural, kind, wide) for wide in (False, True))
        assert math.isclose(a[0] + a[2] / 2, b[0] + b[2] / 2) and math.isclose(a[1] + a[3] / 2, b[1] + b[3] / 2)
        assert math.isclose(a[2], b[3]) and math.isclose(a[3], b[2])


def test_it_turns_back_the_way_it_came():
    assert start_angle("手机", True) == -start_angle("手机", False) == -math.pi / 2
    assert start_angle("平板", False) == -start_angle("平板", True) == -math.pi / 2


def test_the_phone_app_is_told_now_and_then_and_at_the_end(monkeypatch):
    said, clock = [], [100.0]
    monkeypatch.setattr(mirrored.time, "monotonic", lambda: clock[0])
    flag = mirrored.MirroredFlag(type("A", (), {"shell": lambda self, cmd, check=True: said.append(cmd)})())
    flag.tick()
    flag.tick()
    clock[0] += mirrored.BEAT
    flag.tick()
    flag.clear()
    assert said == [f"setprop {mirrored.PROPERTY} $(date +%s)"] * 2 + [f"setprop {mirrored.PROPERTY} 0"]


def test_the_picture_before_turning_is_cut_out_of_the_screen():
    assert crop_box((3100.0, 50.0, 400.0, 800.0), SCREEN, (1920, 1080)) == (100, 50, 500, 850)


def test_another_process_gets_the_picture_from_a_moment_ago_until_recording_stops():
    n = 990_001
    see = lambda at: frame_board.picture_at(n, at, same_process=True)  # noqa: E731
    assert see(9.0) is None
    board = frame_board.FrameBoard(n)
    assert see(9.0) is None  # 还没有画面
    for k in range(frame_board.SLOTS + 3):  # 写满一圈又盖掉最早的三帧
        board.post(b"f%d" % k, at=float(k))
    assert see(7.5) == b"f7" and see(99.0) == b"f%d" % (frame_board.SLOTS + 2)
    assert see(0.0) == b"f3"  # 那么早的已经盖掉了：给最早的
    board.close()
    assert see(9.0) is None


def test_on_your_desktop_it_turns_about_where_it_stands():
    from cyber_worker.automation.io.mac.device_shell import turned_rect
    area = (10.0, 40.0, 1900.0, 940.0)
    there = turned_rect((850.0, 198.0, 306.0, 680.0), area)
    assert there == (663.0, 385.0, 680.0, 306.0)
    assert turned_rect(there, area) == (850.0, 198.0, 306.0, 680.0)  # 转回来还在原处


def test_near_an_edge_it_moves_in_and_shrinks_only_when_it_must():
    from cyber_worker.automation.io.mac.device_shell import turned_rect
    area = (10.0, 40.0, 1900.0, 940.0)
    assert turned_rect((20.0, 198.0, 306.0, 680.0), area) == (10.0, 385.0, 680.0, 306.0)
    _x, y, w, h = turned_rect((100.0, 200.0, 1600.0, 720.0), area)
    assert (y, h) == (40.0, 940.0) and math.isclose(w / h, 720 / 1600)


def test_a_device_with_only_software_encoders_is_mirrored_lighter():
    from cyber_worker.automation.io.android.mirror import software_only
    sw = "    --video-codec=h264 --video-encoder=c2.android.avc.encoder         (sw)\n"
    hw = "    --video-codec=h264 --video-encoder=c2.exynos.h264.encoder         (hw) [vendor]\n"
    other = "    --video-codec=h265 --video-encoder=c2.exynos.hevc.encoder         (hw) [vendor]\n"
    assert software_only(sw + other)
    assert not software_only(hw + sw)
    assert not software_only("")  # 没问到：照常


def test_a_device_that_turned_while_borrowed_goes_home_in_its_new_direction():
    from cyber_worker.automation.io.mac.app_borrowed import home_turned
    assert home_turned((663, 385), (680, 306), (3000, 80, 394, 876)) == ((850, 198), (306, 680))
    assert home_turned((663, 385), (680, 306), (3000, 80, 876, 394)) == ((663, 385), (680, 306))


def test_only_the_video_grows_and_it_goes_back_to_its_place():
    from cyber_worker.automation.io.mac.device_turn import scene
    tall, wide = (0, 0, 300, 600), (0, 0, 600, 300)
    box = (0.0, 0.25, 1.0, 0.25)  # 300 x 150，比例 2，全屏正好占满
    into = scene(False, tall, wide, box)
    assert into.page == (1.0, 1.0) and into.fade
    assert into.video == ((0.0, 75.0, 300.0, 150.0), (0.0, 0.0, 600.0, 300.0))
    back = scene(True, wide, tall, box)
    assert back.video == (into.video[1], into.video[0])


def test_without_a_video_the_old_picture_just_fades():
    from cyber_worker.automation.io.mac.device_turn import scene
    tall, wide = (0, 0, 300, 600), (0, 0, 600, 300)
    assert scene(False, tall, wide, None) == ((1.0, 1.0), True, None)  # 打开横屏游戏：旧页面不放大，原样淡掉
    assert scene(True, wide, tall, None) == ((1.0, 1.0), True, None)  # 退出游戏：也不缩成一小条
    assert scene(True, tall, wide, None) == ((0.5, 1.0), False, None)  # 拿到的已经是横的新画面


def test_the_device_log_tells_which_way_it_turned():
    from cyber_worker.automation.io.android.turn_signal import wide_of
    line = ("12-16 23:26:01.948  1400  2010 I ActivityTaskManager: Config changes=20000480 {1.0 ?mcc?mnc [zh_CN] ldltr sw411dp "
            "w818dp h411dp 420dpi nrml long hdr widecg %s finger -keyb/v/h -nav/h winConfig={ mBounds=Rect(0, 0 - 2400, 1080)")
    assert wide_of(line % "land") is True and wide_of(line % "port") is False
    assert wide_of("12-16 23:26:01.985  1400  2010 W ActivityTaskManager: Current config: {1.0 land finger}") is None
    assert wide_of("I ActivityTaskManager: START u0 {act=android.intent.action.MAIN}") is None
    assert wide_of("turning from port\n") is True and wide_of("turning from land\n") is False  # 还没转，先说一声
