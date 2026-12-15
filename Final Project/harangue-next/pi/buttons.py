"""Button timing, kept apart from the hardware so it can be tested on any computer."""


class Button:
    """Turns a raw pressed/released reading into 'press' and 'long' events.

    A short push gives 'press' when the button is released. Holding it gives one
    'long' as soon as the hold time is reached, and no 'press' on release.
    """

    def __init__(self, long_seconds=1.5, debounce=0.03):
        self.long_seconds = long_seconds
        self.debounce = debounce
        self.down_since = None
        self.long_sent = False

    def update(self, pressed, stamp):
        if pressed:
            if self.down_since is None:
                self.down_since = stamp
                self.long_sent = False
            elif not self.long_sent and stamp - self.down_since >= self.long_seconds:
                self.long_sent = True
                return "long"
            return None
        if self.down_since is None:
            return None
        held = stamp - self.down_since
        self.down_since = None
        # A slow frame may have skipped the threshold sample. Never interpret
        # that hold as a tap (e.g. pressing for info could otherwise start a mic).
        if self.long_sent or held < self.debounce or held >= self.long_seconds:
            return None
        return "press"


def next_mode_for_a(mode):
    """Button A is the mute switch. From sleep it wakes the device."""
    return "muted" if mode == "listening" else "listening"


def next_mode_for_b_hold(mode):
    """Holding B ends the day, or wakes the device if the day is already closed."""
    return "listening" if mode == "sleeping" else "sleeping"
