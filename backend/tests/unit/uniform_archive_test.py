"""Unit tests for the uniform archive sync (backend.helpers.uniform_archive) against an in-memory stand-in for the
tables it reads and writes."""

import json
import re

import pytest

from backend.helpers import helmet_seasons as hs
from backend.helpers import uniform_archive as ua

A = "archive/marks/football/raleigh"


def _design(key="Raleigh/2017 Maroon", year=2017, color="Maroon", shells=None):
    """An export design; *shells* maps shell to (left hash, right hash)."""
    team, design = key.split("/", 1)
    shells = shells or {"speedflex": ("aaaa1111", "bbbb2222")}
    return {
        "key": key,
        "team": team,
        "design": design,
        "year": year,
        "colorway": color,
        "shells": [
            {
                "shell": s,
                "number": None,
                "left": {"prefix": f"{A}/helmets_left/{s}/{left}/", "hash": left + "00000000"},
                "right": {"prefix": f"{A}/helmets_right/{s}/{right}/", "hash": right + "00000000"},
            }
            for s, (left, right) in shells.items()
        ],
    }


def _logo(key="Raleigh/Athletics Primary/standard", prefix="archive/marks/logos/raleigh/c511a7eb/"):
    team, element, treatment = key.split("/")
    return {"key": key, "team": team, "role": "primary", "program": "athletics", "treatment": treatment,
            "prefix": prefix, "element": element}  # fmt: skip


def _export(designs=(), logos=()):
    return {"version": 1, "helmet_designs": list(designs), "logos": list(logos)}


def _load(value):
    """A JSON parameter as the database would store it (None stays None)."""
    return json.loads(value) if value is not None else None


def _answer(worn, dflt=None, finish="Gloss", omit=False):
    """A reviewed answer: *worn* and *dflt* as (start, end) pairs."""
    sp = lambda pairs: [{"start": a, "end": b} for a, b in pairs]  # noqa: E731
    return {"years_worn": sp(worn), "primary_years": sp(dflt) if dflt else None, "finish": finish, "omit": omit}


class FakeDB:
    """The tables the sync touches, and a DB-API connection over them that answers the sync's own queries."""

    def __init__(self, schools=("Raleigh",)):
        self.schools = {s: {} for s in schools}
        self.designs: dict[int, dict] = {}
        self.shells: dict[tuple[int, str], dict] = {}
        self.submissions: dict[int, dict] = {}
        self.logos: dict[int, dict] = {}
        self.log: list[str] = []

    def add_design(self, **row):
        """A helmet_designs row (and its shells: ``shells={shell: (left, right)}``)."""
        shells = row.pop("shells", {})
        design_id = row.setdefault("id", len(self.designs) + 1)
        self.designs[design_id] = {
            "archive_key": None,
            "primary_years": None,
            "years_worn": None,
            "year_last_worn": None,
            **row,
        }
        for shell, (left, right) in shells.items():
            self.shells[(design_id, shell)] = {"image_left": left, "image_right": right,
                                               "archive_left": None, "archive_right": None}  # fmt: skip
        return design_id

    def cursor(self):
        return FakeCursor(self)

    # ------------------------------------------------------------------ queries

    def run(self, q: str, p: tuple) -> list[tuple] | None:
        """Answer *q* with *p*: rows for a SELECT (or a RETURNING), None otherwise."""
        q = " ".join(q.split())
        self.log.append(q)
        if q == "SELECT school FROM schools":
            return [(s,) for s in self.schools]
        if q.startswith("SELECT id, type::text, status::text, payload->>'archive_key' FROM submissions"):
            return [(i, s["type"], s["status"], s["payload"]["archive_key"]) for i, s in self.submissions.items()
                    if s["type"] in p]  # fmt: skip
        if q.startswith("SELECT id, archive_key FROM helmet_designs WHERE archive_key IS NOT NULL"):
            return [(i, d["archive_key"]) for i, d in self.designs.items() if d["archive_key"]]
        if q.startswith("SELECT d.id, array_remove("):
            school, year, color = p
            out = []
            for i, d in sorted(self.designs.items()):
                if (
                    not d["archive_key"]
                    and d["school"] == school
                    and d["year_first_worn"] == year
                    and d["color"].lower() == color.lower()
                ):
                    paths = [
                        v
                        for (di, _), s in self.shells.items()
                        if di == i
                        for v in (s["image_left"], s["image_right"])
                        if v
                    ]
                    out.append((i, paths))
            return out
        if q.startswith("UPDATE helmet_designs SET archive_key = %s WHERE id = %s"):
            self.designs[p[1]]["archive_key"] = p[0]
            return None
        if q.startswith("UPDATE helmet_designs SET year_first_worn"):
            d = self.designs[p[5]]
            d.update(
                year_first_worn=p[0],
                year_last_worn=p[1],
                years_worn=_load(p[2]),
                primary_years=_load(p[3]),
                finish=p[4],
            )
            return None
        if q.startswith("INSERT INTO submissions"):
            sid = len(self.submissions) + 1
            self.submissions[sid] = {"type": p[0], "status": p[1], "school": p[2], "payload": json.loads(p[3]),
                                     "notes": p[4], "helmet_design_id": p[5]}  # fmt: skip
            return None
        if q.startswith("UPDATE submissions SET payload"):
            self.submissions[p[2]].update(payload=json.loads(p[0]), school=p[1])
            return None
        if q.startswith("UPDATE submissions SET status = 'rejected'"):
            self.submissions[p[1]].update(status="rejected", notes=p[0])
            return None
        if q.startswith("INSERT INTO helmet_designs"):
            school, first, last, spans, dflt, color, finish, key = p
            return [(self.add_design(school=school, year_first_worn=first, year_last_worn=last, years_worn=_load(spans),
                                     primary_years=_load(dflt), color=color, finish=finish, archive_key=key),)]  # fmt: skip
        if q.startswith("INSERT INTO helmet_design_shells"):
            self.shells[(p[0], p[1])] = dict(zip(("image_left", "image_right", "archive_left", "archive_right"), p[2:]))
            return None
        if q.startswith("SELECT shell, image_left, image_right, archive_left, archive_right FROM helmet_design_shells"):
            return [(sh, *s.values()) for (di, sh), s in self.shells.items() if di == p[0]]
        if q.startswith("UPDATE helmet_design_shells SET image_left"):
            self.shells[(p[4], p[5])] = dict(zip(("image_left", "image_right", "archive_left", "archive_right"), p[:4]))
            return None
        if q.startswith("SELECT school, year_first_worn, year_last_worn FROM helmet_designs WHERE id"):
            d = self.designs.get(p[0])
            return [(d["school"], d["year_first_worn"], d["year_last_worn"])] if d else []
        if q.startswith("SELECT s.shell, s.image_left, s.image_right FROM helmet_design_shells s"):
            return [(sh, s["image_left"], s["image_right"]) for (di, sh), s in self.shells.items() if di == p[0]]
        if q.startswith("SELECT id, school, logo_type, program, treatment, image_url, archive_key, archive_image"):
            return [(i, *(lg[k] for k in ("school", "logo_type", "program", "treatment", "image_url", "archive_key",
                                          "archive_image"))) for i, lg in self.logos.items()]  # fmt: skip
        if q.startswith("UPDATE team_logos SET archive_key = %s, archive_image = %s, image_url = %s"):
            self.logos[p[3]].update(archive_key=p[0], archive_image=p[1], image_url=p[2])
            return None
        if q.startswith("INSERT INTO team_logos"):
            keys = ("school", "logo_type", "program", "treatment", "image_url", "archive_key", "archive_image")
            self.logos[len(self.logos) + 1] = dict(zip(keys, p))
            return None
        if q.startswith("UPDATE team_logos SET archive_image = %s, image_url = %s"):
            self.logos[p[2]].update(archive_image=p[0], image_url=p[1])
            return None
        if q.startswith("UPDATE team_logos SET archive_key = NULL"):
            self.logos[p[0]]["archive_key"] = None
            return None
        m = re.match(r"UPDATE schools SET logo_(\w+) = COALESCE", q)
        if m:
            school, logo_type = p[0], p[1]
            best = [
                lg["image_url"]
                for lg in self.logos.values()
                if lg["school"] == school
                and lg["logo_type"] == logo_type
                and lg["program"] == "athletics"
                and lg["treatment"] == "standard"
            ]
            self.schools[school][f"logo_{m.group(1)}"] = best[0] if best else ""
            return None
        raise AssertionError(f"unexpected query: {q}")


class FakeCursor:
    """A DB-API cursor over FakeDB."""

    def __init__(self, db):
        self.db, self.rows = db, []

    def execute(self, q, p=()):
        self.rows = self.db.run(q, p) or []

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


# --------------------------------------------------------------------- reading the export


def test_the_export_is_read_with_its_shells_and_logos():
    """Designs carry their shells' prefixes; logos their role as logo_type."""
    designs = ua.parse_designs(_export([_design(shells={"speed": ("aaaa1111", "bbbb2222")})]))
    assert designs[0].key == "Raleigh/2017 Maroon" and designs[0].year == 2017 and designs[0].color == "Maroon"
    assert designs[0].shells == (
        ua.ArchiveShell("speed", f"{A}/helmets_left/speed/aaaa1111/", f"{A}/helmets_right/speed/bbbb2222/"),
    )
    assert designs[0].payload()["shells"][0]["left"].endswith("aaaa1111/")
    logo = ua.parse_logos(_export(logos=[_logo()]))[0]
    assert (logo.logo_type, logo.program, logo.treatment) == ("primary", "athletics", "standard")


def test_fetch_export_sends_the_engines_name_and_checks_the_version(monkeypatch):
    """Cloudflare refuses Python's own name; an export of another version isn't read."""
    seen = {}

    class Res:
        def __init__(self, body):
            self.body = body

        def raise_for_status(self):
            pass

        def json(self):
            return self.body

    def get(url, headers, timeout):
        seen.update(url=url, headers=headers)
        return Res(seen.get("body", {"version": 1}))

    monkeypatch.setattr(ua.requests, "get", get)
    monkeypatch.setenv("IMAGE_BASE_URL", "https://images.unisdatabase.com")
    assert ua.fetch_export() == {"version": 1}
    assert seen["url"] == "https://images.unisdatabase.com/archive/export/v1/football.json"
    assert seen["headers"]["User-Agent"].startswith("mshsfootball-engine")
    seen["body"] = {"version": 2}
    with pytest.raises(ValueError, match="version 2"):
        ua.fetch_export()


def test_path_hash_reads_engine_and_archive_prefixes():
    assert ua.path_hash("engine/helmets/3/speed/left/c61f93b9/") == "c61f93b9"
    assert ua.path_hash("archive/marks/x/0350114de2b500fa/") == "0350114d"
    assert ua.path_hash("helmets/left/Raleigh_1") is None and ua.path_hash(None) is None


def test_the_reviewed_answers_ship_with_the_engine():
    """The owner's answers for the archive's designs: all 253, each one's seasons usable as stored (in order, the
    default seasons among the seasons worn), a known finish, and one default per season for each school."""
    reviewed = ua.load_reviewed()
    assert len(reviewed) == 253
    for answer in reviewed.values():
        ua.answer_seasons(answer)  # raises when they don't make sense
    assert {a["finish"] for a in reviewed.values()} <= {None, "Gloss", "Matte", "Metallic", "Chrome", "Satin"}
    assert (
        reviewed["Hazlehurst/2014 Maroon B"]["primary_years"]
        and not reviewed["Hazlehurst/2014 Maroon A"]["primary_years"]
    )
    assert reviewed["Raleigh/2025 Maroon"]["primary_years"] == [{"start": 2025, "end": 2025}]
    by_school: dict[str, list] = {}
    for key, a in reviewed.items():
        if not a["omit"] and a["primary_years"]:
            by_school.setdefault(key.split("/")[0], []).append(a["primary_years"])
    for school, defaults in by_school.items():
        for i, a in enumerate(defaults):
            assert not any(hs.overlaps(a, b) for b in defaults[i + 1 :]), school
    assert ua.load_reviewed(ua.REVIEWED.with_name("nothing-here.json")) == {}


# --------------------------------------------------------------------- the sync


def test_the_engines_copy_of_a_design_is_linked_and_its_drawings_become_the_archives():
    """Same school, first season, color and drawing: linked, its answers applied, our copies returned to delete."""
    db = FakeDB()
    db.add_design(school="Raleigh", year_first_worn=2017, color="maroon", finish="Gloss",
                  shells={"speedflex": ("engine/helmets/1/speedflex/left/aaaa1111/", "engine/helmets/1/speedflex/right/bbbb2222/")})  # fmt: skip
    answer = _answer([(2017, 2019)], [(2017, 2019)], finish="Matte")
    report = ua.sync(db, _export([_design()]), {"Raleigh/2017 Maroon": answer}, 2026)
    assert report.linked == ["Raleigh/2017 Maroon"]
    d = db.designs[1]
    assert (d["archive_key"], d["year_last_worn"], d["finish"]) == ("Raleigh/2017 Maroon", 2019, "Matte")
    assert d["primary_years"] == [{"start": 2017, "end": 2019}] and d["years_worn"] is None
    shell = db.shells[(1, "speedflex")]
    assert shell["image_left"] == shell["archive_left"] == f"{A}/helmets_left/speedflex/aaaa1111/"
    assert sorted(report.to_delete) == [
        "engine/helmets/1/speedflex/left/aaaa1111/",
        "engine/helmets/1/speedflex/right/bbbb2222/",
    ]
    assert ua.sync(db, _export([_design()]), {"Raleigh/2017 Maroon": answer}, 2026).lines() == ["Nothing to change."]


def test_a_design_with_another_drawing_isnt_linked():
    """Same school, season and color but different drawings: the archive's waits in the queue instead."""
    db = FakeDB()
    db.add_design(school="Raleigh", year_first_worn=2017, color="Maroon",
                  shells={"speedflex": ("engine/x/left/99999999/", "engine/x/right/88888888/")})  # fmt: skip
    report = ua.sync(db, _export([_design()]), {}, 2026)
    assert report.linked == [] and report.queued_new == ["Raleigh/2017 Maroon"]
    assert db.designs[1]["archive_key"] is None


def test_a_new_design_waits_in_the_queue_once():
    """Not reviewed: one pending queue item, kept up to date, never a second."""
    db = FakeDB()
    ua.sync(db, _export([_design()]), {}, 2026)
    assert [(s["type"], s["status"], s["school"]) for s in db.submissions.values()] == [(ua.NEW, "pending", "Raleigh")]
    moved = _design(shells={"speedflex": ("cccc3333", "dddd4444")})
    report = ua.sync(db, _export([moved]), {}, 2026)
    assert report.queued_new == [] and len(db.submissions) == 1
    assert db.submissions[1]["payload"]["shells"][0]["left"].endswith("cccc3333/")


def test_reviewed_designs_are_added_or_left_out_with_a_record():
    """A reviewed design is added with its answers (an approved queue item says so); one left out isn't."""
    db = FakeDB()
    reviewed = {
        "Raleigh/2017 Maroon": _answer([(2009, 2013), (2017, None)], [(2010, 2010), (2024, 2024)]),
        "Raleigh/2026 Blue America": _answer([(2026, 2026)], finish=None, omit=True),
    }
    report = ua.sync(db, _export([_design(), _design("Raleigh/2026 Blue America", 2026, "Blue")]), reviewed, 2026)
    assert report.added == ["Raleigh/2017 Maroon"] and report.left_out == ["Raleigh/2026 Blue America"]
    ((design_id, d),) = db.designs.items()
    assert (d["year_first_worn"], d["years_worn"]) == (
        2009,
        [{"start": 2009, "end": 2013}, {"start": 2017, "end": None}],
    )
    assert d["primary_years"] == [{"start": 2010, "end": 2010}, {"start": 2024, "end": 2024}]
    assert (d["archive_key"], d["finish"], d["year_last_worn"]) == (
        "Raleigh/2017 Maroon",
        "Gloss",
        None,
    )
    assert db.shells[(design_id, "speedflex")]["image_right"] == f"{A}/helmets_right/speedflex/bbbb2222/"
    statuses = {s["payload"]["archive_key"]: (s["status"], s["helmet_design_id"]) for s in db.submissions.values()}
    assert statuses == {"Raleigh/2017 Maroon": ("approved", design_id), "Raleigh/2026 Blue America": ("rejected", None)}
    # A design deleted on /moderate later isn't added back: its queue item says it was handled.
    del db.designs[design_id]
    assert ua.sync(db, _export([_design()]), reviewed, 2026).added == []


def test_a_new_shell_is_added_and_a_changed_drawing_followed_but_ours_kept():
    """The archive's next drawing replaces its last one; a drawing uploaded here stays, and only the archive's path
    moves; a shell the archive added is added."""
    db = FakeDB()
    old_left, old_right = f"{A}/helmets_left/speedflex/aaaa1111/", f"{A}/helmets_right/speedflex/bbbb2222/"
    db.add_design(school="Raleigh", year_first_worn=2017, color="Maroon", archive_key="Raleigh/2017 Maroon",
                  shells={"speedflex": (old_left, "engine/helmets/1/speedflex/right/eeee5555/")})  # fmt: skip
    db.shells[(1, "speedflex")].update(archive_left=old_left, archive_right=old_right)
    newer = _design(shells={"speedflex": ("aaaa9999", "bbbb9999"), "speed": ("ffff0000", "ffff1111")})
    report = ua.sync(db, _export([newer]), {}, 2026)
    flex = db.shells[(1, "speedflex")]
    assert flex["image_left"] == f"{A}/helmets_left/speedflex/aaaa9999/"  # followed the archive
    assert flex["image_right"] == "engine/helmets/1/speedflex/right/eeee5555/"  # ours, kept
    assert flex["archive_right"] == f"{A}/helmets_right/speedflex/bbbb9999/"
    assert db.shells[(1, "speed")]["image_left"] == f"{A}/helmets_left/speed/ffff0000/"
    assert report.kept_ours == ["Raleigh/2017 Maroon speedflex"]
    assert report.to_delete == []  # the archive's old drawing is the archive's to delete


def test_a_dropped_design_waits_in_the_queue_and_a_dropped_queue_item_closes():
    """A linked design the archive no longer lists: queued once, as it was; a pending new one it dropped: closed."""
    db = FakeDB()
    db.add_design(school="Raleigh", year_first_worn=2017, year_last_worn=2019, color="Maroon",
                  archive_key="Raleigh/2017 Maroon", shells={"speed": ("archive/l/", "archive/r/")})  # fmt: skip
    ua.sync(db, _export([_design("Raleigh/2026 White", 2026, "White")]), {}, 2026)
    report = ua.sync(db, _export(), {}, 2026)
    gone = [s for s in db.submissions.values() if s["type"] == ua.GONE]
    assert len(gone) == 1 and gone[0]["status"] == "pending"
    assert gone[0]["payload"] == {"archive_key": "Raleigh/2017 Maroon", "helmet_design_id": 1, "design": "2017 Maroon",
                                  "year_first_worn": 2017, "year_last_worn": 2019,
                                  "shells": [{"shell": "speed", "left": "archive/l/", "right": "archive/r/"}]}  # fmt: skip
    assert report.closed_new == ["Raleigh/2026 White"]
    assert ua.sync(db, _export(), {}, 2026).queued_gone == []  # not twice


def test_teams_left_out_for_now_are_skipped_even_with_a_school_of_that_name():
    db = FakeDB(schools=("Raleigh", "Heritage"))
    report = ua.sync(db, _export([_design("Heritage/2020 Navy", 2020, "Navy")]), {}, 2026)
    assert report.skipped_teams == ["Heritage"] and not db.submissions


def test_teams_the_engine_doesnt_have_are_skipped():
    db = FakeDB()
    report = ua.sync(
        db, _export([_design("MRA/2020 Navy", 2020, "Navy")], [_logo("MRA/Athletics Primary/standard")]), {}, 2026
    )
    assert report.skipped_teams == ["MRA"] and not db.submissions and not db.logos


def test_logos_are_linked_added_refreshed_and_dropped():
    """Our copy of the same logo is linked; a new one added; a changed one followed unless ours; a dropped one
    reported once and unlinked. The school's cached logo follows."""
    db = FakeDB(schools=("Raleigh", "Taylorsville"))
    db.logos[1] = {"school": "Raleigh", "logo_type": "primary", "program": "athletics", "treatment": "standard",
                   "image_url": "engine/logos/1/c511a7eb/", "archive_key": None, "archive_image": None}  # fmt: skip
    t_logo = _logo("Taylorsville/Athletics Primary/standard", "archive/marks/logos/taylorsville/12345678/")
    report = ua.sync(db, _export(logos=[_logo(), t_logo]), {}, 2026)
    assert report.logos_linked == ["Raleigh/Athletics Primary/standard"]
    assert report.logos_added == ["Taylorsville/Athletics Primary/standard"]
    assert report.to_delete == ["engine/logos/1/c511a7eb/"]
    assert db.schools["Raleigh"]["logo_primary"] == "archive/marks/logos/raleigh/c511a7eb/"
    assert db.schools["Taylorsville"]["logo_primary"] == "archive/marks/logos/taylorsville/12345678/"
    db.logos[2]["image_url"] = "engine/logos/2/99999999/"  # a moderator's own, on Taylorsville's
    changed = [_logo(prefix="archive/marks/logos/raleigh/d0d0d0d0/"),
               _logo("Taylorsville/Athletics Primary/standard", "archive/marks/logos/taylorsville/87654321/")]  # fmt: skip
    report = ua.sync(db, _export(logos=changed), {}, 2026)
    assert sorted(report.logos_refreshed) == [
        "Raleigh/Athletics Primary/standard",
        "Taylorsville/Athletics Primary/standard",
    ]
    assert db.logos[1]["image_url"] == "archive/marks/logos/raleigh/d0d0d0d0/"
    assert db.logos[2]["image_url"] == "engine/logos/2/99999999/"
    report = ua.sync(db, _export(logos=changed[:1]), {}, 2026)
    assert report.logos_gone == ["Taylorsville/Athletics Primary/standard"] and db.logos[2]["archive_key"] is None
    assert ua.sync(db, _export(logos=changed[:1]), {}, 2026).logos_gone == []


def test_the_report_reads_as_lines():
    report = ua.SyncReport(linked=["A/1"], skipped_teams=["MRA"])
    assert report.lines() == [
        "Designs linked to the archive (1): A/1",
        "Teams skipped (not schools here, or left out for now) (1): MRA",
    ]


def test_refresh_logo_cache_names_only_known_slots():
    with pytest.raises(ValueError):
        ua.refresh_logo_cache(FakeDB().cursor(), "Raleigh", "primary; DROP TABLE schools", 2026)
