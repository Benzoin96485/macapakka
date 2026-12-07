"""Rebuild this revision from the first Prime run's raw observations and the same recording."""

from features import PARENT, WORK, prepare
from timing import clock, keyboard
from harmony import chart
from melody import foreground
from ensemble import build
from publish import publish
from vibacappella.storage import read_json, write_json


def main():
    prepare()
    timing, bars = clock()
    raw = read_json(PARENT / "work/automatic-evidence.json")
    harmonies = chart(timing, bars, raw)
    write_json(WORK / "harmonies.json", harmonies)
    lines = foreground(timing, bars, harmonies, raw)
    write_json(WORK / "foreground.json", dict(lines, keyboard=keyboard(timing)))
    build()
    publish()


if __name__ == "__main__":
    main()
