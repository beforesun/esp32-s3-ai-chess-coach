from chess_coach.device.bridge import DeviceBridge
from chess_coach.speech.local_speech import tone_wav


def test_playback_blocks_a_new_recording():
    bridge = DeviceBridge()
    bridge.queue_play(tone_wav())
    assert bridge.request_record() is False
    assert bridge.pending()["action"] == "play"
    assert bridge.take_playback()[:4] == b"RIFF"
    bridge.play_done()
    assert bridge.request_record() is True
    assert bridge.pending()["action"] == "record"
    idle = DeviceBridge()
    idle.play_done()
    assert idle.status()["connected"] is False


def test_a_second_hello_does_not_clear_the_bridge():
    bridge = DeviceBridge()
    bridge.hello_from({"firmware": "h2e-chess-coach", "camera": "unset"})
    bridge.request_capture()
    bridge.hello_from({"firmware": "h2e-chess-coach", "camera": "unset"})
    assert bridge.action == "capture"
    assert bridge.status()["connected"] is True
