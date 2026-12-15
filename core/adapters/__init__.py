from .. import warehouse as wh
from .fineos import FineosAdapter
from .navalink import NavalinkAdapter
from .workday import WorkdayAdapter

ADAPTERS = {a.source: a for a in (FineosAdapter(), NavalinkAdapter(), WorkdayAdapter())}


def adapter_for_key(key):
    return ADAPTERS[wh.registry(key)["source_system"]]


def run_object(key):
    try:
        return adapter_for_key(key).run(key)
    except Exception as e:
        wh.alert(key, "ERROR", f"Run crashed: {e}")
        return f"FAILED: {e}"
