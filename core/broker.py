"""File-backed topic queue (one JSONL file per topic) standing in for Confluent Kafka."""
import json
import threading

from .config import QUEUE

_lock = threading.Lock()


def _path(topic):
    return QUEUE / f"{topic}.jsonl"


def create_topic(topic):
    _path(topic).touch(exist_ok=True)


def produce(topic, events):
    produce_raw(topic, *[json.dumps(e) for e in events])


def produce_raw(topic, *lines):
    if not lines:
        return
    with _lock, open(_path(topic), "a") as f:
        f.write("".join(line + "\n" for line in lines))


def consume(topic, offset, max_messages=5000):
    p = _path(topic)
    if not p.exists():
        return []
    with _lock, open(p) as f:
        lines = f.read().splitlines()
    return list(enumerate(lines))[offset: offset + max_messages]


def size(topic):
    p = _path(topic)
    return sum(1 for _ in open(p)) if p.exists() else 0


def topics():
    return sorted(p.stem for p in QUEUE.glob("*.jsonl"))
