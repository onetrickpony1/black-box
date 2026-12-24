"""What the chat's tools do: start an errand, say how it is going, stop it, pass on the owner's answer or a message,
follow one up once it has ended."""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta
from pathlib import Path

import json

from . import ANSWER, MESSAGES, QUESTION, RESULT, RUN, STATUS, STEPS, STOP, codes, committed, is_check, read_json, write_json
from . import next_step
from .channel import ON_IT, still_waits  # and registers the "errand" suggestion action
from .runner import launch, prepare

PARCEL_WORDS = re.compile(r"parcel|package|deliver|courier|tracking|shipment|dhl|ups|fedex|dpd|gls|post", re.IGNORECASE)
STARTING_FOR = 120  # seconds an errand may say "starting" before it counts as failed to start
LATE_FOR = timedelta(days=1)  # how long after a question ran out an answer is still taken to be about it
AT_ONCE = 3  # errands that may run side by side, each on a screen and browser of its own
RECENT_STEPS = 6  # steps errand_status shows, for "what is it doing?"


class ErrandError(ValueError):
    pass


def _booted() -> datetime | None:
    try:
        for line in Path("/proc/stat").read_text().splitlines():
            if line.startswith("btime "):
                return datetime.fromtimestamp(int(line.split()[1]))
    except (OSError, ValueError):
        pass
    return None


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except (OSError, TypeError, ValueError):
        return False
    return True


def folders(data: Path, checks: bool = False) -> list[Path]:
    """The owner's errands, oldest first; or the looks for their repeat checks (../checks.py), which are kept apart."""
    root = Path(data) / "errands"
    if not root.is_dir():
        return []
    return sorted((p for p in root.iterdir() if p.is_dir() and (p / RUN).exists()
                   and is_check(read_json(p / RUN, {}) or {}) == checks), key=lambda p: p.name)


def is_running(folder: Path, now: datetime | None = None) -> bool:
    status = read_json(folder / STATUS, {}) or {}
    state = status.get("state")
    if state == "running":
        booted = _booted()
        if booted and str(status.get("since") or "~") < (booted - timedelta(minutes=2)).isoformat():
            return False  # from before the computer started: that number is another process now
        return _alive(status.get("pid"))
    if state == "starting":
        try:
            since = datetime.fromisoformat(status.get("since", ""))
        except ValueError:
            return False
        return ((now or datetime.now()) - since).total_seconds() < STARTING_FOR
    return False


def running(data: Path) -> list[Path]:
    """The errands running now, oldest first."""
    return [f for f in folders(data) if is_running(f)]


def checking(data: Path) -> list[Path]:
    """The looks for repeat checks running now."""
    return [f for f in folders(data, checks=True) if is_running(f)]


def _make_room(data: Path) -> None:
    """An errand the owner asks for never waits for a repeat check: that one stops, and looks again later."""
    looks = checking(data)
    if looks and len(running(data)) + len(looks) >= AT_ONCE:
        for folder in looks:
            (folder / STOP).write_text(datetime.now().isoformat(timespec="seconds") + "\n", encoding="utf-8")


def current(data: Path) -> Path | None:
    """The newest running errand, or None."""
    found = running(data)
    return found[-1] if found else None


def name_of(folder: Path) -> str:
    run = read_json(folder / RUN, {}) or {}
    return str(run.get("name") or "") or short_name(str(run.get("request", "")))


def short_name(request: str) -> str:
    """A short name for an errand when the chat gave none: its first few words."""
    words = request.split()
    return " ".join(words[:4]) + ("…" if len(words) > 4 else "") if words else "errand"


def _family(folder: Path) -> str:
    """An errand's name without the number that tells it from another of that name ("Umi 2")."""
    return re.sub(r" [2-9]$", "", name_of(folder).lower())


def _matching(pool: list[Path], which: str) -> list[Path]:
    """The errands that fit best: by id or whole name, else a name with those words in it, else a request with them."""
    which = " ".join(which.lower().split())
    runs = {f: read_json(f / RUN, {}) or {} for f in pool}
    return ([f for f in pool if which in (f.name.lower(), name_of(f).lower())]
            or [f for f in pool if which in str(runs[f].get("name") or "").lower()]
            or [f for f in pool if which in str(runs[f].get("request") or "").lower()])


def _one_of(found: list[Path]) -> Path | None:
    """The one meant among errands that match: with one name, the running one, else the newest. None when they are
    really different."""
    live = [f for f in found if is_running(f)]
    if len(found) > 1 and (len(live) > 1 or len({_family(f) for f in found}) > 1):
        return None
    return (live or found)[-1]


def pick(data: Path, which: str = "", alive: bool = True, asking: bool = False) -> Path:
    """The errand the chat means: by name, id or words of its request; with none given, the only one there is
    (running when alive, waiting on a question when asking, else the latest). Of several tries at one thing, the running
    one, else the newest."""
    pool = running(data) if alive else folders(data)
    if asking:
        pool = [f for f in pool if read_json(f / QUESTION)]
    if which and which.strip():
        found = _matching(pool, which)
        if not found:
            raise ErrandError(f"no {'running ' if alive else ''}errand matches {which!r}; "
                              + _which_text(running(data) if alive else folders(data)[-5:]))
        one = _one_of(found)
        if one is None:
            newest = {_family(f): f for f in found} if not alive else {f: f for f in found}
            raise ErrandError(f"{len(newest)} different errands match {which!r}: " + _which_text(list(newest.values())))
        return one
    if not pool:
        if asking:
            raise ErrandError("no errand is waiting for an answer")
        raise ErrandError("no errand is running" if alive else "there are no errands yet")
    if len(pool) > 1 and alive:
        raise ErrandError("several errands are " + ("waiting for an answer" if asking else "running")
                          + ": say which with `errand`. " + _which_text(pool))
    return pool[-1]


def _which_text(found: list[Path]) -> str:
    if not found:
        return "none is running."
    return "they are: " + "; ".join(f"\"{name_of(f)}\" ({read_json(f / RUN, {}).get('request', '')})"
                                    for f in found)


def _context(store, request: str, context: str) -> str:
    """What black-box knows that may help, added to what the chat passed: the parcels, for a delivery errand."""
    parts = [context.strip()] if context.strip() else []
    if PARCEL_WORDS.search(request):
        from ..errands import parcels

        found = parcels(store)
        if found:
            parts.append("Parcels black-box knows of (from the owner's mail):\n" + "\n".join(
                "- " + ", ".join(f"{k}: {v}" for k, v in p.items()) for p in found[:8]))
    return "\n\n".join(parts)


def _unique_name(data: Path, name: str, request: str) -> str:
    name = " ".join(str(name or "").split())[:40] or short_name(request)
    taken = {name_of(f).lower() for f in running(data)}
    base, n = name, 2
    while name.lower() in taken:
        name, n = f"{base} {n}", n + 1
    return name


def _whereabouts(store, now: datetime | None) -> dict:
    """Where the owner is, for the errand's prompt: a trip counts too when its clock is the same as at home."""
    from .. import trips
    from ..travel import describe as where

    here = where(store.root, now)
    out = {"place": "" if here.get("on_home_time") else str(here.get("place") or ""),
           "today_text": here.get("local_time", "")}
    try:
        span = trips.at(store.root, now or datetime.now(), now)
    except Exception:  # noqa: BLE001 - only a help
        span = None
    if span:
        out["place"] = out["place"] or span["place"]
        if span["back"] or span["to"]:
            out["away_until"] = trips.day_text(span["back"] or span["to"])
    return out


def start(store, request: str, context: str = "", start_url: str = "", dry_run: bool = False, launcher=launch,
          now: datetime | None = None, name: str = "", after: dict | None = None) -> dict:
    """Starts an errand. dry_run: it only finds something out, and ends as soon as it knows. after is what black-box itself does once it is done: {"cancelled": a subscription's key}
    takes that subscription off the list."""
    request = " ".join(str(request or "").split())
    if not request:
        raise ErrandError("say what the errand is")
    busy = running(store.root)
    if len(busy) >= AT_ONCE:
        raise ErrandError(f"{AT_ONCE} errands are running already, the most at once; " + _which_text(busy)
                          + " Wait for one to end, or stop one.")
    if start_url and not re.match(r"https?://", start_url):
        raise ErrandError("start_url must be an http or https address")
    _make_room(store.root)
    label = _unique_name(store.root, name, request)
    folder = prepare(store.root, request, _context(store, request, context), start_url, dry_run, now,
                     name=label, **_whereabouts(store, now), **({"after": after} if after else {}),
                     **({"look": True} if dry_run else {}))
    how = launcher(folder)
    others = [name_of(f) for f in busy]
    return {"id": folder.name, "name": label, "started": how, "dry_run": dry_run,
            "running_alongside": others,
            "say": ON_IT}


def status(store, which: str = "") -> dict:
    """One errand (by name), or the running ones (or the last), and the few before."""
    from .. import checks

    found = folders(store.root)
    also = {"repeat_checks": names} if not which.strip() and (names := checks.names(store)) else {}
    if not found:
        return {"errand": None, "note": "No errands yet.", **also}
    if which and which.strip():
        matching = _matching(found, which)
        one = _one_of(matching) if matching else pick(store.root, which, alive=False)
        if one is None:  # only a look: show each instead of asking which
            newest = {_family(f): f for f in matching if not is_running(f)}
            shown = [f for f in matching if is_running(f)] + list(newest.values())[::-1]
            return {"errands": [describe(f, brief=True) for f in shown[:6]]}
        out = {"errand": describe(one)}
        tries = [f for f in matching if f != one]
        if tries:
            out["earlier_tries"] = [describe(f, brief=True) for f in tries[-3:][::-1]]
        return out
    busy = running(store.root)
    shown = busy or [found[-1]]
    out = {"errand": describe(shown[-1])} if len(shown) == 1 else {"running": [describe(f) for f in shown]}
    earlier = [describe(f, brief=True) for f in found[-8:] if f not in shown][::-1]
    if earlier:
        out["earlier"] = earlier[:5]
    return out | also


def describe(folder: Path, brief: bool = False) -> dict:
    run = read_json(folder / RUN, {}) or {}
    status = read_json(folder / STATUS, {}) or {}
    running = is_running(folder)
    out = {"id": folder.name, "name": name_of(folder), "request": run.get("request"), "state": "running" if running else
           status.get("state") if status.get("state") != "running" else "ended unexpectedly",
           "started": run.get("created")}
    result = read_json(folder / RESULT)
    if result:
        out["outcome"], out["summary"] = result.get("outcome"), result.get("summary")
    if brief:
        return out
    if result:
        out.update({k: result[k] for k in ("details", "offer", "todo", "reminder_line") if result.get(k)})
    if run.get("dry_run"):
        out["dry_run"] = True
    question = read_json(folder / QUESTION)
    if question and running:
        out["waiting_for_answer"] = {k: question.get(k) for k in ("kind", "text", "choices", "alternatives", "until")}
    steps = (folder / STEPS).read_text(encoding="utf-8").splitlines() if (folder / STEPS).exists() else []
    out["steps"] = len(steps)
    asked = []
    for line in steps:
        try:
            step = json.loads(line)
        except ValueError:
            continue
        if step.get("tool") == "ask_owner" and "answer" in step:
            args = step.get("args") or {}
            asked.append({"question": args.get("question"), "answer": step["answer"] or "none in time",
                          **{k: args[k] for k in ("choices", "alternatives") if args.get(k)}})
    if asked:
        out["asked"] = asked[-4:]
    if steps:
        recent = []
        for line in steps[-RECENT_STEPS:]:
            try:
                step = json.loads(line)
            except ValueError:
                continue
            recent.append(f"{step.get('tool')}: {str(step.get('result', ''))[:160]}")
        if recent:
            out["last_step"] = recent[-1]
            out["recent_steps"] = recent
    shots = sorted((folder / "shots").glob("*.jpg")) if (folder / "shots").is_dir() else []
    if shots:  # final.jpg sorts after the numbered ones
        out["latest_screenshot"] = str(shots[-1])
    if (folder / STOP).exists():
        out["stop_asked"] = True
    return out


def stop(store, which: str = "") -> str:
    """Stops one errand, or every running one with which="all"."""
    busy = running(store.root)
    if not busy:
        return "No errand is running." + _what_else(store)
    targets = busy if which.strip().lower() == "all" else [pick(store.root, which)]
    done = [f for f in targets if read_json(f / RESULT)]
    if done and len(targets) == 1:
        result = read_json(done[0] / RESULT)
        return (f"\"{name_of(done[0])}\" had already finished ({result.get('outcome')}): {result.get('summary', '')} "
                "Nothing was stopped; its result is on its way to the chat.")
    for folder in targets:
        if folder not in done:
            (folder / STOP).write_text(datetime.now().isoformat(timespec="seconds") + "\n", encoding="utf-8")
    pressed = [name_of(f) for f in targets if f not in done and committed(f)]
    return "Stopped " + ", ".join(f"\"{name_of(f)}\"" for f in targets if f not in done) + (
        f". But the last button of {', '.join(pressed)} had been pressed: it may have gone through." if pressed else
        ". Nothing was sent or booked. Say so in a few words: no other message comes.")


def _what_else(store) -> str:
    """What a stop with nothing running may have meant: the errand that has just ended, or a repeat check."""
    from .. import checks

    out = ""
    ended = folders(store.root)[-1:]
    result = (read_json(ended[0] / RESULT) or {}) if ended else {}
    at = next_step.parse(result.get("at"))
    if at and datetime.now() - at < LATE_FOR:
        out += (f" The last one, \"{name_of(ended[0])}\", ended before this ({result.get('outcome')}): "
                f"{result.get('summary', '')}")
    if names := checks.names(store):
        out += f" Still being checked for: {', '.join(names)} (stop_checking stops that)."
    return out


def answer(store, text: str, which: str = "") -> str:
    """The owner's answer to an errand's open question: a choice, "no", "done" or anything else."""
    text = " ".join(str(text or "").split())[:500]  # as much as tell passes on
    if not text:
        raise ErrandError("say what the owner answered")
    if which and which.strip():
        folder = pick(store.root, which)
    else:
        try:
            folder = pick(store.root, asking=True)
        except ErrandError as exc:
            if "no errand is waiting" in str(exc):
                raise ErrandError("no errand is waiting for an answer" + _too_late(store)) from None
            raise
    question = read_json(folder / QUESTION)
    if not question:
        raise ErrandError(f"\"{name_of(folder)}\" isn't waiting for an answer: use tell_errand to pass this on")
    if waits := still_waits(question, text):
        return waits
    write_json(folder / ANSWER, {"n": question.get("n"), "answer": text,
                                 "at": datetime.now().isoformat(timespec="seconds")})
    _settle(store, folder, question.get("n"), _state(text, question))
    if question.get("kind") == codes.KIND:
        _unsay(text)
        return f"\"{name_of(folder)}\" has it. It works once: don't repeat it or keep it anywhere. {ON_IT}"
    return f"\"{name_of(folder)}\" has the answer ({text}). {ON_IT}"


def _unsay(text: str) -> None:
    """Takes a one-time code out of the owner's last messages, which said.py keeps."""
    from .. import said

    try:
        said.without(lambda message: codes.clean(message, codes.maybe(text)))
    except OSError:
        pass  # the errand has its answer all the same


def _too_late(store) -> str:
    """What to do with an answer when the question ran out not long ago, or ""."""
    for folder in reversed(folders(store.root)):
        result = read_json(folder / RESULT, {}) or {}
        ended = next_step.parse(result.get("at"))
        if result.get("lapsed") and ended and datetime.now() - ended < LATE_FOR:
            return (f". The question of \"{name_of(folder)}\" ran out and it ended: call follow_up_errand with what the "
                    "owner says now. It takes it up again, and asks once more before its last step")
        if ended and datetime.now() - ended >= LATE_FOR:
            break
    return ""


def _state(text: str, question: dict) -> str:
    """How an answered question's suggestion ends. A no that turns nothing down ("no" to "Do you have a loyalty card?")
    is shown neither as a yes nor as a no."""
    from .session import picked, said_no, turned_down

    asked, choices = str(question.get("text") or ""), question.get("choices") or []
    if turned_down(text, str(question.get("kind") or ""), asked, choices):
        return "declined"
    return "closed" if said_no(text) and not picked(text, choices) else "accepted"


def _settle(store, folder: Path, n, state: str) -> None:
    """Closes the question's suggestion, so a later bare yes or no doesn't land on it. n is "next" for the one at the
    end."""
    from .. import suggestions

    key = (next_step.key(folder) if n == "next" else f"errand|{folder.name}|{n}").casefold()
    for item in suggestions._load(store):
        if item.get("key") == key and item.get("state") == "open":
            suggestions.settle(store, item["id"], state)


def tell(store, text: str, which: str = "") -> str:
    """Something the owner wants the running errand to know or do, sent at any time. When the errand is waiting on a
    question, it is the answer."""
    text = " ".join(str(text or "").split())[:500]
    if not text:
        raise ErrandError("say what to tell the errand")
    if not running(store.root):
        raise ErrandError("no errand is running: to carry on from one that has ended, use follow_up_errand"
                          + _too_late(store))
    folder = pick(store.root, which)
    if (folder / RESULT).exists():
        raise ErrandError(f"\"{name_of(folder)}\" has just finished, so it can't read this: wait for its result in the "
                          "chat (a few seconds), then use follow_up_errand to carry on with it")
    if read_json(folder / QUESTION):
        return answer(store, text, folder.name)
    with open(folder / MESSAGES, "a", encoding="utf-8") as f:
        f.write(json.dumps({"text": text, "at": datetime.now().isoformat(timespec="seconds")},
                           ensure_ascii=False) + "\n")
    os.chmod(folder / MESSAGES, 0o600)
    return f"\"{name_of(folder)}\" has it and takes it into account. {ON_IT}"


TRY_AGAIN = re.compile(r"(?:please )?(?:(?:try|do|run|start) (?:it |that |this )?)?(?:again|over|retry)(?: please)?|retry|yes(?: please)?")
FOLLOW_STEPS = 40  # steps of the earlier errand told to its follow-up


def _story(folder: Path) -> str:
    """What an ended errand did, briefly: its request, outcome and summary, then its steps."""
    run = read_json(folder / RUN, {}) or {}
    result = read_json(folder / RESULT, {}) or {}
    lines = [f"The earlier errand: \"{run.get('request', '')}\"" + (" (a dry run: nothing final was done)"
                                                                   if run.get("dry_run") else ""),
             f"It ended {result.get('outcome', 'unfinished')}: {result.get('summary', '')}"]
    if result.get("details"):
        lines.append(f"Details: {result['details']}")
    if result.get("reminder") and result.get("todo"):
        lines.append(f"A reminder is set for the owner: {result['todo'].get('what')} (by {result['todo'].get('by')})")
    if result.get("url"):
        lines.append(f"It ended on {result['url']}")
    try:
        steps = (folder / STEPS).read_text(encoding="utf-8").splitlines()
    except OSError:
        steps = []
    if steps:
        lines.append("Its steps" + (f" (the last {FOLLOW_STEPS})" if len(steps) > FOLLOW_STEPS else "") + ":")
    for line in steps[-FOLLOW_STEPS:]:
        try:
            step = json.loads(line)
        except ValueError:
            continue
        args = {k: v for k, v in (step.get("args") or {}).items() if k in ("what", "text", "url", "key", "question")}
        said = f" (owner: {step['answer']})" if step.get("answer") else ""
        lines.append(f"- {step.get('tool')} {json.dumps(args, ensure_ascii=False)[:160]}: "
                     f"{str(step.get('result', ''))[:140]}{said}")
    return "\n".join(lines)


def follow_up(store, text: str, dry_run: bool | None = None, launcher=launch, now: datetime | None = None,
              which: str = "", again: bool = False, offered: bool = False) -> dict:
    """A new errand that carries on from the last one, after it has ended: it is told what that one did, and its
    browser opens where that one stopped. again: it starts over instead. offered: this is the yes to that one's question
    at the end, which is closed otherwise."""
    text = " ".join(str(text or "").split())
    if not text and not again:
        raise ErrandError("say what the follow-up should do")
    ended = [f for f in folders(store.root) if not is_running(f)]
    if which and which.strip():
        last = pick(store.root, which, alive=False)
        if is_running(last):
            raise ErrandError(f"\"{name_of(last)}\" is still running: use tell_errand to pass this on")
    elif ended:
        last = ended[-1]
    elif running(store.root):
        raise ErrandError("the errand is still running: use tell_errand to pass this on")
    else:
        raise ErrandError("there is no earlier errand to follow up")
    if len(running(store.root)) >= AT_ONCE:
        raise ErrandError(f"{AT_ONCE} errands are running already, the most at once")
    _make_room(store.root)
    run = read_json(last / RUN, {}) or {}
    result = read_json(last / RESULT, {}) or {}
    if not offered and TRY_AGAIN.fullmatch(text.casefold().strip(" .!")):  # "again", or a yes to what it ended with
        found = next_step.follow(last, run, result)
        if found is None and text.casefold().startswith("yes"):
            raise ErrandError(f"\"{name_of(last)}\" ended with no question, so a yes starts nothing: say what to do")
        _, data = found or ("", {})
        if data.get("check") and text.casefold().startswith("yes"):
            raise ErrandError(f"\"{name_of(last)}\" asked whether to keep checking: that yes goes to answer_suggestion, "
                              "or to keep_checking when the question has closed")
        text, again = data.get("text", ""), not data.get("text")
        dry_run = data.get("dry_run") if dry_run is None else dry_run
    request = f"{run.get('request', '')} (then: {text})" if text else str(run.get("request", ""))
    start_url = (not again and result.get("url")) or run.get("start_url") or ""
    dry = bool(run.get("dry_run")) if dry_run is None else bool(dry_run)
    context = "\n\n".join(p for p in (_story(last), str(run.get("context") or "").strip()) if p)
    label = _unique_name(store.root, name_of(last), request)
    folder = prepare(store.root, request, context, start_url, dry, now, follows=last.name, name=label,
                     **_whereabouts(store, now), **({"after": run["after"]} if run.get("after") else {}),
                     **({"look": True} if dry and (run.get("look") or not run.get("dry_run")) else {}),
                     **({"again": True, "tries": int(run.get("tries") or 1) + 1,
                        "worked": result.get("outcome") in ("done", "ready")} if again else {}))
    if not offered:
        _settle(store, last, "next", "closed")
    how = launcher(folder)
    return {"id": folder.name, "name": label, "follows": last.name, "started": how, "dry_run": dry,
            "say": ON_IT}
