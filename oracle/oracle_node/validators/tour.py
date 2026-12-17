"""
Guided tour validator (Education / GuidedTour): TIAGo's lab tour.

Checks, against the stops (places) in the service's on-chain description:

    started   a person started the tour at the robot: a CONFIRM event (with an actor)
              before the first stop. A tour task never starts unattended.
    stops     ARRIVE events only at known places of this service. If the task chose projects
              (parameter "demos", e.g. "alfred,once"): at least one stop of every chosen project
              (place ids start with "<project>_") and no stop of a project not chosen (the closing
              and the welcome are always part of a tour). Without that parameter: at least
              TOUR_MIN_STOPS (default 3) different stops.
    spoken    at every stop TIAGo spoke: at least one SAY event between its ARRIVE and the
              next stop's; at least TOUR_MIN_WORDS (default 150) words in all
    complete  the tour ended: a NOTE event "tour_complete" after the last stop
    duration  first to last event at least TOUR_MIN_DURATION_S (default 60 s)
    position  at each stop whose coordinates are on chain, the recorded pose at its ARRIVE
              was within TOUR_PLACE_RADIUS_M (default 1.0 m). Stops without coordinates
              (not yet captured on TIAGo's map) are reported, not failed, unless
              TOUR_REQUIRE_POSITIONS=1.

What an executor must record: CONFIRM (actor) when the tour is started; per stop ARRIVE
with the place id, SAY with each spoken block, DEPART; poses while moving and at stops
(when the robot is localised); NOTE "tour_complete" at the end.
"""
from __future__ import annotations

import os

from rodeo_common.service_description import parse_service_description

from ..proofs import distance, nearest_pose
from . import Verdict, register


ALWAYS = {"closing", "welcome"}      # parts of every tour, not projects to choose


def _f(name, default):
    return float(os.environ.get(name, default))


@register("Education", "GuidedTour")
def validate(ctx) -> Verdict:
    min_stops = int(_f("TOUR_MIN_STOPS", "3"))
    min_words = int(_f("TOUR_MIN_WORDS", "150"))
    min_dur = _f("TOUR_MIN_DURATION_S", "60")
    radius = _f("TOUR_PLACE_RADIUS_M", "1.0")
    require_pos = os.environ.get("TOUR_REQUIRE_POSITIONS", "0") == "1"
    proof, v = ctx.proof, Verdict(ok=True)
    places = parse_service_description(ctx.service_desc or "").places
    ev = proof.events

    if not v.check(bool(places), f"{len(places)} stops in the service's description",
                   "the tour service publishes no stops (settings.publish_places)"):
        return v

    # ------------------------------------------------------------ started by a person
    arrivals = [e for e in ev if e.type == "arrive"]
    first_t = arrivals[0].t if arrivals else float("inf")
    start = next((e for e in ev if e.type == "confirm" and e.actor and e.t <= first_t), None)
    v.check(start is not None, f"started by a person ({start.actor if start else 'no CONFIRM before the first stop'})",
            "the tour was not started by a person at the robot")

    # ------------------------------------------------------------ stops
    unknown = sorted({e.place for e in arrivals if e.place not in places})
    v.check(not unknown, f"every stop is one of the service's places{' (unknown: ' + ', '.join(unknown) + ')' if unknown else ''}",
            "arrived at a place that is not one of the tour's stops")
    visited = []
    for e in arrivals:
        if e.place in places and e.place not in visited:
            visited.append(e.place)
    demos = [d for d in str(proof.params.get("demos") or "").split(",") if d]
    if demos:
        def project(place):
            return place.split("_", 1)[0]
        missed = [d for d in demos if not any(project(p) == d for p in visited)]
        extra = sorted({project(p) for p in visited} - set(demos) - ALWAYS)
        v.check(not missed, f"every chosen project visited ({', '.join(demos)})"
                + (f"; missed: {', '.join(missed)}" if missed else ""), "a chosen project was not shown")
        v.check(not extra, "no project that was not chosen" + (f" (also: {', '.join(extra)})" if extra else ""),
                "TIAGo showed a project the task did not ask for")
        if not v.check(bool(visited), f"{len(visited)} different stops visited", "no tour stops"):
            return v
    elif not v.check(len(visited) >= min_stops, f"{len(visited)} different stops visited (min {min_stops})",
                     "too few tour stops"):
        return v

    # ------------------------------------------------------------ spoken at each stop
    bounds = [e.t for e in arrivals] + [float("inf")]
    silent = [arrivals[i].place for i in range(len(arrivals))
              if not any(s.type == "say" and bounds[i] <= s.t < bounds[i + 1] for s in ev)]
    v.check(not silent, f"spoke at every stop{' (silent: ' + ', '.join(silent) + ')' if silent else ''}",
            "TIAGo did not speak at every stop")
    words = sum(len(s.text.split()) for s in ev if s.type == "say")
    v.check(words >= min_words, f"{words} words spoken (min {min_words})", "too little of the tour was given")

    # ------------------------------------------------------------ complete, duration
    done = next((e for e in ev if e.type == "note" and e.text.strip() == "tour_complete"), None)
    v.check(done is not None and done.t >= arrivals[-1].t, "tour completed (tour_complete after the last stop)",
            "the tour did not complete")
    dur = (ev[-1].t - ev[0].t) if ev else 0.0
    v.check(dur >= min_dur, f"tour lasted {dur:.0f} s (min {min_dur:.0f})", "the tour was too short")

    # ------------------------------------------------------------ positions where measured
    unmeasured = []
    for e in arrivals:
        xy = (places.get(e.place) or {}).get("xy")
        if xy is None:
            unmeasured.append(e.place)
            continue
        pose = nearest_pose(proof, e.t)
        d = distance(pose, xy) if pose else None
        v.check(d is not None and d <= radius,
                f"pose at '{e.place}' {'%.2f m' % d if d is not None else 'missing'} from the stop (max {radius:.2f} m)",
                f"TIAGo was not at the stop '{e.place}'")
    if unmeasured:
        line = f"no coordinates on chain for {len(unmeasured)} stop(s), position not checked: {', '.join(unmeasured)}"
        if require_pos:
            v.check(False, line, "tour stops have no coordinates (TOUR_REQUIRE_POSITIONS=1)")
        else:
            v.lines.append("  INFO  " + line)
    return v
