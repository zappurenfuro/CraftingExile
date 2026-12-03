"""Shared workflow randomization, independent of the recorded item route."""
import math
import random
from .windows import BackendError, RANDOM_DELAY_SPREAD

# Workflow crafting either keeps its fixed, proven delays ("stable") or uses
# the Action and Post-move delays from the main Settings ("mine"). Only these
# two delays follow the setting; the currency pickup gap and the post-click
# wait stay fixed in both modes (shorter values caused missed clicks and
# stale reads in 1.0.22 and 1.0.29).
CRAFT_TIMING_MODES = ("stable", "mine")
STABLE_CRAFT_TIMINGS = dict(click_delay=0.08, move_delay=0.12)


def craft_timings(settings):
    """Validated Action and Post-move delays from the main Settings."""
    result = {}
    for key, label in (("click_delay", "Action delay"), ("move_delay", "Post-move delay")):
        value = settings.get(key)
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or not 0.01 <= value <= 5):
            raise BackendError(f"{label} in Settings must be between 0.01 and 5 seconds")
        result[key] = float(value)
    return result


def craft_timing_mode(config):
    mode = config.get("craft_timing", "stable")
    if mode not in CRAFT_TIMING_MODES:
        raise BackendError("Choose a craft timing in Workflow > Settings")
    return mode


def craft_timing_override(config):
    """Delays to apply to craft input, or None to keep the fixed stable ones.

    "mine" uses the copy of the main Settings taken at Resume."""
    if craft_timing_mode(config) != "mine":
        return None
    return craft_timings(config.get("craft_timings") or {})


def input_settings(settings):
    result={key:settings.get(key,default) for key,default in (
        ('random_click_position',False),('random_delay',False),('click_radius',3))}
    if any(type(result[key]) is not bool for key in ('random_click_position','random_delay')):
        raise BackendError('Randomization settings must be enabled or disabled')
    radius=result['click_radius']
    if type(radius) is not int or not 1<=radius<=8:
        raise BackendError('Maximum click offset must be between 1 and 8 pixels')
    return result


def click_point(backend,point,max_radius=8):
    """Offset from the verified center each time; never alter saved coordinates."""
    center=tuple(point)
    enabled,radius=backend._validate_click_randomization()
    if not enabled:return center
    radius=min(radius,max_radius)
    return center[0]+random.randint(-radius,radius),center[1]+random.randint(-radius,radius)


def wait_action(backend,seconds):
    """Randomize an input action's delay once, by at most RANDOM_DELAY_SPREAD."""
    delay=max(0,float(seconds))
    if getattr(backend,'settings',{}).get('random_delay',False) is True:
        delay*=random.uniform(1-RANDOM_DELAY_SPREAD,1+RANDOM_DELAY_SPREAD)
    backend._wait(delay)
