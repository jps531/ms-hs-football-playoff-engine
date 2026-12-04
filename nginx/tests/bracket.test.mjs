import { test } from "node:test";
import assert from "node:assert/strict";
import {
  positionName, sideLabel, layoutResults, occupants, lockedTeam, gameState, hosting, matchups, byeSide, pathTo,
  matchupWays, championOdds, projectedChampion,
  teamInGame, opponentsFor, pathGames, bracketStructure, treeColumns, treeLayout, roundPicks, shownFirst,
} from "../html/static/js/bracket.js";

const occ = (team, p, pw = p, locked = false) => ({ team, p_reach: p, p_reach_weighted: pw, is_locked: locked });
const mu = (a, b, p, pw, hostA, hostAw = hostA) => ({
  team_a: a, team_b: b, p_matchup: p, p_matchup_weighted: pw, p_host_a: hostA, p_host_a_weighted: hostAw,
});

const QF = {
  id: "N-2-0", round: "Quarterfinals", half: "N", decided: false,
  side_a: { feeders: [{ region: 1, seed: 1 }, { region: 2, seed: 4 }], occupants: [occ("Taylorsville", 0.6, 0.7), occ("Mize", 0.4, 0.3)] },
  side_b: { feeders: [{ region: 3, seed: 2 }], occupants: [occ("Bay Springs", 0.5, 0.5), occ("Richton", 0.5, 0.5)] },
  matchups: [
    mu("Taylorsville", "Bay Springs", 0.3, 0.35, 1),
    mu("Taylorsville", "Richton", 0.3, 0.35, 0.25),
    mu("Mize", "Bay Springs", 0.2, 0.15, 0),
    mu("Mize", "Richton", 0.2, 0.15, 0.5),
  ],
  other: { p_matchup: 0, p_matchup_weighted: 0 },
  notes: [],
};

test("positions and sides read the MHSAA way", () => {
  assert.equal(positionName({ region: 3, seed: 1 }), "Region 3 #1 Seed");
  assert.equal(positionName({ region: 4, seed: 2 }), "Region 4 #2 Seed");
  assert.equal(sideLabel([{ region: 3, seed: 1 }]), "Region 3 #1 Seed");
  assert.equal(sideLabel(QF.side_a.feeders), "Region 1 #1 Seed or Region 2 #4 Seed");
  const pos = (pairs) => pairs.map(([region, seed]) => ({ region, seed }));
  assert.equal(sideLabel(pos([[1, 1], [2, 4], [1, 3], [2, 2]])), "Region 1 (#1 Seed, #3 Seed), Region 2 (#2 Seed, #4 Seed)");
  const all = (rs) => pos(rs.flatMap((r) => [1, 2, 3, 4].map((k) => [r, k])));
  assert.equal(sideLabel(all([1, 2, 3, 4])), "Regions 1–4 (Any Seed)");
  assert.equal(sideLabel(all([5, 6])), "Region 5 or 6 (Any Seed)");
  assert.equal(sideLabel([...all([1]), ...pos([[2, 1], [2, 2]])]), "Region 1 (Any Seed), Region 2 (#1 Seed, #2 Seed)");
});

test("occupants follow the odds mode and sort likeliest first", () => {
  assert.deepEqual(occupants(QF.side_a, "projected").map((o) => [o.team, o.p]), [["Taylorsville", 0.7], ["Mize", 0.3]]);
  assert.deepEqual(occupants(QF.side_a, "tossup").map((o) => o.p), [0.6, 0.4]);
  // No Projected odds: fall back to Toss-up rather than showing nothing.
  const noW = { occupants: [occ("A", 0.5, null), occ("B", 0.5, null)] };
  assert.deepEqual(occupants(noW, "projected").map((o) => o.p), [0.5, 0.5]);
});

test("game states: played, determined, partial, projected", () => {
  const lockedSide = (t) => ({ feeders: [], occupants: [occ(t, 1, 1, true)] });
  assert.equal(gameState(QF, null), "projected");
  assert.equal(gameState({ ...QF, side_a: lockedSide("A") }, null), "partial");
  assert.equal(gameState({ ...QF, side_a: lockedSide("A"), side_b: lockedSide("B") }, null), "determined");
  assert.equal(gameState(QF, { winner: "A" }), "played");
  assert.equal(lockedTeam(lockedSide("A")), "A");
});

test("a seed a small region can't fill is a bye, whichever side it's on", () => {
  const bye = { feeders: [{ region: 1, seed: 4 }], occupants: [], bye: true };
  const lockedSide = { feeders: [{ region: 3, seed: 1 }], occupants: [occ("Calhoun City", 1, 1, true)] };
  assert.equal(byeSide({ side_a: lockedSide, side_b: bye }), "b");
  assert.equal(byeSide({ side_a: bye, side_b: QF.side_b }), "a");
  assert.equal(byeSide(QF), null);
  assert.equal(gameState({ side_a: lockedSide, side_b: bye }, null), "bye");
});

test("hosting labels come straight from the API's odds", () => {
  assert.deepEqual(hosting(null), { host: "neutral", p: null });
  assert.deepEqual(hosting(1), { host: "a", p: 1 });
  assert.deepEqual(hosting(0), { host: "b", p: 0 });
  assert.deepEqual(hosting(0.4), { host: "split", p: 0.4 });
});

test("a side hosts only when that's certain: anything short of it is a split with its chance", () => {
  assert.deepEqual(hosting(0.9999), { host: "split", p: 0.9999 });
  assert.deepEqual(hosting(0.001), { host: "split", p: 0.001 });
  assert.deepEqual(hosting(1 - 1e-12), { host: "a", p: 1 }); // float noise on a certainty is still certain
});

test("matchups in the odds mode, likeliest first", () => {
  assert.deepEqual(matchups(QF, "projected").map((m) => `${m.a}-${m.b}`).slice(0, 2), ["Taylorsville-Bay Springs", "Taylorsville-Richton"]);
});

test("a picked team's opponents are conditional on it getting there, with who hosts from its side", () => {
  const opp = opponentsFor(QF, "Taylorsville", "projected");
  assert.deepEqual(opp.map((o) => [o.opponent, o.p, o.hosts]), [
    ["Bay Springs", 0.5, "team"],
    ["Richton", 0.5, "split"],
  ]);
  assert.equal(opp[1].pTeamHosts, 0.25);
  // From side B, side A's hosting odds flip.
  const fromB = opponentsFor(QF, "Bay Springs", "tossup");
  assert.deepEqual(fromB.map((o) => [o.opponent, o.hosts]), [["Taylorsville", "opponent"], ["Mize", "team"]]);
  assert.equal(fromB.reduce((s, o) => s + o.p, 0), 1);
  assert.deepEqual(opponentsFor(QF, "Nobody", "tossup"), []);
  assert.deepEqual(teamInGame(QF, "Mize", "projected"), { sides: ["a"], p: 0.3, locked: false });
});

test("a team's path is every game it can still play in", () => {
  const other = { ...QF, id: "S-2-0", side_a: { feeders: [], occupants: [occ("X", 1)] }, side_b: { feeders: [], occupants: [occ("Y", 1)] } };
  assert.deepEqual([...pathGames([QF, other], "Mize", "tossup")], ["N-2-0"]);
});

test("results from the layout are keyed like the matchup games", () => {
  const p = (school) => ({ region: 1, seed: 1, school });
  const layout = {
    halves: { N: [[{ result: { winner: p("A"), loser: p("B"), winner_score: 21, loser_score: 7 } }, { result: null }], [{}]] },
    championship: { result: { winner: p("A"), loser: p("Z"), winner_score: 14, loser_score: 10 } },
  };
  assert.deepEqual(layoutResults(layout), {
    "N-0-0": { winner: "A", loser: "B", winnerScore: 21, loserScore: 7 },
    final: { winner: "A", loser: "Z", winnerScore: 14, loserScore: 10 },
  });
});

test("structure comes from the ids, whatever the round count", () => {
  const g = (id, round) => ({ id, round });
  const s = bracketStructure([g("N-0-0", "First Round"), g("N-0-1", "First Round"), g("N-1-0", "Semifinals"), g("S-0-0", "First Round"), g("final", "Championship Game")]);
  assert.deepEqual(s.halves.map((h) => [h.half, h.rounds.map((r) => [r.name, r.games.length])]), [
    ["N", [["First Round", 2], ["Semifinals", 1]]],
    ["S", [["First Round", 1]]],
  ]);
  assert.equal(s.final.id, "final");
});

test("tree columns: halves stacked per round, then the final fed by every semifinal", () => {
  const g = (id) => ({ id });
  const structure = {
    halves: [
      { half: "N", rounds: [{ name: "First Round", games: [g("N-0-0"), g("N-0-1"), g("N-0-2"), g("N-0-3")] }, { name: "Quarterfinals", games: [g("N-1-0"), g("N-1-1")] }, { name: "Semifinals", games: [g("N-2-0")] }] },
      { half: "S", rounds: [{ name: "First Round", games: [g("S-0-0"), g("S-0-1"), g("S-0-2"), g("S-0-3")] }, { name: "Quarterfinals", games: [g("S-1-0"), g("S-1-1")] }, { name: "Semifinals", games: [g("S-2-0")] }] },
    ],
    final: { id: "final", round: "Championship Game" },
  };
  const both = treeColumns(structure, ["N", "S"]);
  assert.deepEqual(both.map((c) => c.name), ["First Round", "Quarterfinals", "Semifinals", "Championship Game"]);
  assert.deepEqual(both[1].games.map((x) => [x.game.id, x.feeders]), [["N-1-0", [0, 1]], ["N-1-1", [2, 3]], ["S-1-0", [4, 5]], ["S-1-1", [6, 7]]]);
  assert.deepEqual(both[2].games.map((x) => x.feeders), [[0, 1], [2, 3]]);
  assert.deepEqual(both[3].games[0].feeders, [0, 1]);
  const south = treeColumns(structure, ["S"]);
  assert.deepEqual(south[0].games.map((x) => x.game.id), ["S-0-0", "S-0-1", "S-0-2", "S-0-3"]);
  assert.deepEqual(south[1].games.map((x) => x.feeders), [[0, 1], [2, 3]]);
  assert.deepEqual(south[3].games[0].feeders, [0]);
});

test("tree layout: focus column stacks, later columns center between feeders, and swiping blends", () => {
  const cols = [
    { games: [0, 1, 2, 3].map(() => ({ feeders: [] })) },
    { games: [{ feeders: [0, 1] }, { feeders: [2, 3] }] },
    { games: [{ feeders: [0, 1] }] },
  ];
  const at0 = treeLayout(cols, 0, 100, 80);
  assert.deepEqual(at0.centers, [[40, 140, 240, 340], [90, 290], [190]]);
  assert.equal(at0.height, 380);
  const at1 = treeLayout(cols, 1, 100, 80);
  assert.deepEqual(at1.centers.slice(1), [[40, 140], [90]]);
  assert.equal(at1.height, 180); // the first column is off to the left and doesn't count
  const mid = treeLayout(cols, 0.5, 100, 80);
  assert.deepEqual(mid.centers[1], [65, 215]); // halfway between [90, 290] and [40, 140]
  assert.deepEqual(treeLayout(cols, 9, 100, 80).centers[2], [40]); // focus is clamped
});

test("a team that can reach either side: chances add, and opponents from both orientations combine", () => {
  const side = (occ) => ({ feeders: [], occupants: occ.map(([team, p]) => ({ team, p_reach: p, p_reach_weighted: null, is_locked: false })) });
  const game = {
    id: "N-1-0",
    side_a: side([["Indy", 0.2], ["Winona", 0.5], ["Raleigh", 0.3]]),
    side_b: side([["Indy", 0.1], ["Winona", 0.4], ["Magee", 0.5]]),
    matchups: [
      { team_a: "Indy", team_b: "Winona", p_matchup: 0.08, p_matchup_weighted: null, p_host_a: 1, p_host_a_weighted: null },
      { team_a: "Indy", team_b: "Magee", p_matchup: 0.12, p_matchup_weighted: null, p_host_a: 1, p_host_a_weighted: null },
      { team_a: "Winona", team_b: "Indy", p_matchup: 0.04, p_matchup_weighted: null, p_host_a: 0, p_host_a_weighted: null },
      { team_a: "Raleigh", team_b: "Indy", p_matchup: 0.06, p_matchup_weighted: null, p_host_a: 0.5, p_host_a_weighted: null },
    ],
  };
  const here = teamInGame(game, "Indy", "tossup");
  assert.deepEqual(here.sides, ["a", "b"]);
  assert.ok(Math.abs(here.p - 0.3) < 1e-9);
  const opp = opponentsFor(game, "Indy", "tossup");
  assert.deepEqual(opp.map((o) => o.opponent), ["Magee", "Winona", "Raleigh"]);
  const w = opp.find((o) => o.opponent === "Winona");
  assert.ok(Math.abs(w.pMatchup - 0.12) < 1e-9); // 0.08 as side A + 0.04 as side B
  assert.ok(Math.abs(w.p - 0.4) < 1e-9); // 0.12 / 0.3
  assert.equal(w.hosts, "team"); // hosts in both orientations
  const r = opp.find((o) => o.opponent === "Raleigh");
  assert.equal(r.hosts, "split");
  assert.ok(Math.abs(r.pTeamHosts - 0.5) < 1e-9);
  assert.ok(Math.abs(opp.reduce((s, o) => s + o.p, 0) - 1) < 1e-9);
});

// First-round sides for one region's four seeds (6-3A, Oct 16, Projected): Magee is about as likely
// #1 as #2, so it would otherwise show in both.
const seedSide = (seed, occs) => ({ feeders: [{ region: 6, seed }], occupants: occs });
const r1 = (id, a, b) => ({ game: { id, side_a: a, side_b: b } });
const REGION_6 = {
  games: [
    r1("N-0-0", seedSide(1, [occ("Magee", 0.48), occ("Seminary", 0.47), occ("Raleigh", 0.05)]), seedSide(4, [occ("McLaurin", 0.47), occ("Jefferson Davis County", 0.469)])),
    r1("N-0-1", seedSide(2, [occ("Magee", 0.479), occ("Raleigh", 0.27), occ("Seminary", 0.25)]), seedSide(3, [occ("Raleigh", 0.62), occ("Seminary", 0.28), occ("Magee", 0.04)])),
  ],
};

test("a round shows each team in one slot: its likeliest, the next likeliest elsewhere", () => {
  const picks = roundPicks(REGION_6, "projected");
  assert.equal(picks.get("N-0-0:a"), "Magee"); // #1: Magee's likeliest slot
  assert.equal(picks.get("N-0-1:b"), "Raleigh"); // #3: 62%, not #2's 27%
  assert.equal(picks.get("N-0-1:a"), "Seminary"); // #2: Magee and Raleigh are shown elsewhere
  assert.equal(picks.get("N-0-0:b"), "McLaurin");
  assert.equal(new Set(picks.values()).size, picks.size);
});

test("a tie goes to the better seed, and locked or played teams count as placed", () => {
  const tied = { games: [r1("N-0-0", seedSide(2, [occ("A", 0.5), occ("B", 0.5)]), seedSide(1, [occ("A", 0.5), occ("C", 0.5)]))] };
  const picks = roundPicks(tied, "tossup");
  assert.equal(picks.get("N-0-0:b"), "A"); // #1 beats #2 on a tie
  assert.equal(picks.get("N-0-0:a"), "B");
  const locked = { games: [
    r1("N-0-0", { feeders: [], occupants: [occ("A", 1, 1, true)] }, seedSide(3, [occ("C", 0.2)])),
    r1("N-0-1", seedSide(2, [occ("A", 0.9), occ("B", 0.1)]), seedSide(4, [occ("D", 0.3)])),
  ] };
  assert.equal(roundPicks(locked, "tossup").get("N-0-1:a"), "B");
});

test("in Toss-up a tie goes to the better Projected chance, before the seed; the Toss-up odds shown don't change", () => {
  // A later round: each side's teams all 50% in Toss-up; Projected has B and D ahead.
  const side = (teams) => ({ feeders: [{ seed: 1 }, { seed: 2 }], occupants: teams });
  const sf = { games: [{ game: { id: "N-1-0", side_a: side([occ("A", 0.5, 0.3), occ("B", 0.5, 0.7)]), side_b: side([occ("C", 0.5, 0.6), occ("D", 0.5000000001, 0.4)]) } }] };
  const picks = roundPicks(sf, "tossup");
  assert.equal(picks.get("N-1-0:a"), "B");
  assert.equal(picks.get("N-1-0:b"), "C"); // 0.5000000001 is 0.5: the tie goes by Projected
  assert.deepEqual(occupants(sf.games[0].game.side_a, "tossup").map((o) => [o.team, o.p]), [["A", 0.5], ["B", 0.5]]); // the list still by name
  assert.equal(shownFirst(occupants(sf.games[0].game.side_a, "tossup")).team, "B");
  // Without Projected odds the tie goes by name, as before.
  const none = { feeders: [{ seed: 1 }, { seed: 2 }], occupants: [{ team: "B", p_reach: 0.5 }, { team: "A", p_reach: 0.5 }] };
  assert.equal(shownFirst(occupants(none, "tossup")).team, "A");
});

test("a side whose every team is likelier elsewhere still shows its likeliest", () => {
  const only = { games: [r1("N-0-0", seedSide(1, [occ("A", 0.9)]), seedSide(2, [occ("A", 0.1)]))] };
  const picks = roundPicks(only, "tossup");
  assert.equal(picks.get("N-0-0:a"), "A");
  assert.equal(picks.has("N-0-0:b"), false); // the tree falls back to the side's likeliest, A
});

test("a team's way to a later game: each seed that leads there, and each playoff game to win", () => {
  const f = (region, seed) => ({ region, seed });
  const side = (feeders, occ = [], extra = {}) => ({ feeders, occupants: occ, ...extra });
  const T = (p, locked = false) => occ("T", p, p, locked);
  // First round: R1#1 vs R2#4, R2#2 vs R1#3; then a quarterfinal and a semifinal side over all four.
  const g0 = { id: "N-0-0", round: "First Round", side_a: side([f(1, 1)], [T(0.6)]), side_b: side([f(2, 4)], [occ("D", 1)]) };
  const g1 = { id: "N-0-1", round: "First Round", side_a: side([f(2, 2)], [occ("B", 1)]), side_b: side([f(1, 3)], [T(0.4)]) };
  const qf = { id: "N-1-0", round: "Quarterfinals", side_a: side([f(1, 1), f(2, 4)], [T(0.5)]), side_b: side([f(2, 2), f(1, 3)], [T(0.2)]) };
  const sf = { id: "N-2-0", round: "Semifinals", side_a: side([f(1, 1), f(2, 4), f(2, 2), f(1, 3)], [T(0.4)]), side_b: side([f(9, 1)]) };
  const games = [g0, g1, qf, sf];
  const short = (ways) => ways.map((w) => [positionName(w.feeder), w.seedLocked, w.wins.map((x) => `${x.round}${x.opponent ? ` vs ${x.opponent}` : ""}`)]);

  // One seed leads to the quarterfinal's side A: win the first-round game against its position.
  assert.deepEqual(short(pathTo(games, {}, qf, "a", "T", "tossup")), [["Region 1 #1 Seed", false, ["First Round vs Region 2 #4 Seed"]]]);
  // Two seeds lead to the semifinal: either way, two games; the quarterfinal opponent isn't known yet.
  assert.deepEqual(short(pathTo(games, {}, sf, "a", "T", "tossup")), [
    ["Region 1 #1 Seed", false, ["First Round vs Region 2 #4 Seed", "Quarterfinals"]],
    ["Region 1 #3 Seed", false, ["First Round vs Region 2 #2 Seed", "Quarterfinals"]],
  ]);
  // Won its first-round game: only the quarterfinal is left that way. Lost it: that way is gone.
  assert.deepEqual(short(pathTo(games, { "N-0-0": { winner: "T" } }, sf, "a", "T", "tossup"))[0], ["Region 1 #1 Seed", false, ["Quarterfinals"]]);
  assert.deepEqual(short(pathTo(games, { "N-0-0": { winner: "D" } }, sf, "a", "T", "tossup")).map((w) => w[0]), ["Region 1 #3 Seed"]);
  // A bye needs no win; a locked seed needs no conditions; a locked opponent is named.
  const bye = [{ ...g0, side_a: side([f(1, 1)], [T(1, true)]), side_b: side([f(2, 4)], [], { bye: true }) }, g1, qf, sf];
  assert.deepEqual(short(pathTo(bye, {}, qf, "a", "T", "tossup")), [["Region 1 #1 Seed", true, []]]);
  const named = pathTo(games, {}, qf, "a", "T", "tossup")[0].wins[0];
  assert.equal(named.byPosition, true);
  assert.equal(pathTo([{ ...g0, side_b: side([f(2, 4)], [occ("D", 1, 1, true)]) }, g1, qf, sf], {}, qf, "a", "T", "tossup")[0].wins[0].opponent, "D");
  // A team that can't take any seed on that side has no way there.
  assert.deepEqual(pathTo(games, {}, qf, "a", "Z", "tossup"), []);
});

test("a later matchup's ways each say who hosts; a 1A-4A quarterfinal splits by second-round opponent when that decides it", () => {
  const f = (region, seed) => ({ region, seed });
  const side = (feeders, occ = []) => ({ feeders, occupants: occ });
  const fr = (id, a, b, ta, tb) => ({ id, round: "First Round", half: "N", side_a: side([a], [occ(ta, 1)]), side_b: side([b], [occ(tb, 1)]) });
  // Two first-round games feed each second-round game; two second-round games feed the quarterfinal.
  const g = [
    fr("N-0-0", f(1, 1), f(2, 4), "A", "B"), fr("N-0-1", f(2, 2), f(1, 3), "C", "D"),
    fr("N-0-2", f(2, 1), f(1, 4), "E", "F"), fr("N-0-3", f(1, 2), f(2, 3), "G", "H"),
  ];
  const r2a = { id: "N-1-0", round: "Second Round", half: "N", side_a: side([f(1, 1), f(2, 4)], [occ("A", 1)]), side_b: side([f(2, 2), f(1, 3)], [occ("C", 0.5), occ("D", 0.5)]) };
  const r2b = { id: "N-1-1", round: "Second Round", half: "N", side_a: side([f(2, 1), f(1, 4)], [occ("E", 1)]), side_b: side([f(1, 2), f(2, 3)], [occ("G", 1)]) };
  const qf = { id: "N-2-0", round: "Quarterfinals", half: "N", side_a: side([...r2a.side_a.feeders, ...r2a.side_b.feeders], [occ("A", 1)]), side_b: side([...r2b.side_a.feeders, ...r2b.side_b.feeders], [occ("E", 1)]) };
  const games = [...g, r2a, r2b, qf];
  // Second round: the better seed hosts (A as the #1 seed over C or D).
  assert.deepEqual(matchupWays(games, {}, r2a, "A", "C", "tossup", 2026).map((w) => w.host), ["a"]);
  // Quarterfinal, A (Region 1 #1, home in round 1) vs E (Region 2 #1, home in round 1). Both #1 seeds hosted their
  // second-round games too (A over C/D, E over G), so it's equal home games and equal seeds: even years, the higher
  // region hosts (E); odd years the lower (A). One way each, no split.
  assert.deepEqual(matchupWays(games, {}, qf, "A", "E", "tossup", 2026).map((w) => w.host), ["b"]);
  assert.deepEqual(matchupWays(games, {}, qf, "A", "E", "tossup", 2025).map((w) => w.host), ["a"]);
  // Same region: the better seed hosts whatever happened in round 2 (D, Region 1 #3, over F, Region 1 #4).
  assert.deepEqual(matchupWays(games, {}, qf, "D", "F", "tossup", 2026).map((w) => w.host), ["a"]);
  // D (Region 1 #3) vs H (Region 2 #3), equal seeds, both away in round 1. Round 2 gives D a home game only
  // against Region 2 #4 (against Region 1 #1 the #1 hosts), and H one only against Region 1 #4. Fewer home
  // games hosts; level, 2026 (even) goes to the higher region, H. So the pairing splits four ways, each naming
  // both second-round opponents, and D hosts only when it played at Region 1 #1 and H hosted Region 1 #4.
  const split = matchupWays(games, {}, qf, "D", "H", "tossup", 2026).map((w) => [
    w.host, w.a.wins.find((x) => x.round === "Second Round").opponent, w.b.wins.find((x) => x.round === "Second Round").opponent,
  ]);
  assert.deepEqual(split, [
    ["b", "Region 1 #1 Seed", "Region 2 #1 Seed"],
    ["a", "Region 1 #1 Seed", "Region 1 #4 Seed"],
    ["b", "Region 2 #4 Seed", "Region 2 #1 Seed"],
    ["b", "Region 2 #4 Seed", "Region 1 #4 Seed"],
  ]);
  // Semifinal-style rule, by seed alone.
  const sf = { ...qf, id: "N-3-0", round: "Semifinals" };
  assert.deepEqual(matchupWays([...games.slice(0, 6), sf], {}, sf, "A", "E", "tossup", 2025).map((w) => w.host), ["a"]);
});


test("championOdds and projectedChampion: the championship game's chance to win it all", () => {
  const champ = (team, p, pw) => ({ ...occ(team, 0.5), p_champion: p, p_champion_weighted: pw });
  const final = {
    id: "final",
    side_a: { feeders: [], occupants: [champ("Winona", 0.25, 0.22), champ("Kossuth", 0.25, 0.3)] },
    side_b: { feeders: [], occupants: [champ("Raleigh", 0.25, 0.4), champ("Seminary", 0.25, 0.08)] },
  };
  assert.deepEqual(championOdds(final, "projected").map((o) => o.team), ["Raleigh", "Kossuth", "Winona", "Seminary"]);
  assert.deepEqual(championOdds(final, "tossup")[0], { team: "Kossuth", p: 0.25 });
  assert.deepEqual(projectedChampion(final, null), { team: "Raleigh", p: 0.4 });
  // Played, a tie at the top, no Projected odds, or another game: none.
  assert.equal(projectedChampion(final, { winner: "Raleigh" }), null);
  const tied = { ...final, side_b: { feeders: [], occupants: [champ("Raleigh", 0.25, 0.3)] } };
  assert.equal(projectedChampion(tied, null), null);
  const noProjected = { ...final, side_a: { feeders: [], occupants: [champ("Winona", 1, null)] }, side_b: { feeders: [], occupants: [] } };
  assert.equal(projectedChampion(noProjected, null), null);
  assert.deepEqual(championOdds({ ...final, id: "N-3-0" }, "projected"), []);
});

import { hostRule, hostReason, secondRoundHost, quarterfinalHost, semifinalHost } from "../html/static/js/bracket.js";

test("hostRule picks the same host as the round's hosting rule, every way they can differ", () => {
  const positions = [];
  for (let region = 1; region <= 4; region += 1) for (let seed = 1; seed <= 4; seed += 1) positions.push({ region, seed });
  for (const season of [2025, 2026]) {
    for (const x of positions) {
      for (const y of positions) {
        if (x.region === y.region && x.seed === y.seed) continue;
        assert.equal(hostRule("Second Round", x, y, season).host, secondRoundHost(x, y, season));
        assert.equal(hostRule("Semifinals", x, y, season).host, semifinalHost(x, y, season));
        for (const hx of [0, 1, 2]) for (const hy of [0, 1, 2]) {
          assert.equal(hostRule("Quarterfinals", x, y, season, hx, hy).host, quarterfinalHost(x, hx, y, hy, season));
        }
      }
    }
  }
});

test("hostReason says which rule decided it, with its numbers", () => {
  const p = (region, seed) => ({ region, seed });
  const say = (round, x, y, season, hx, hy, played) => hostReason(hostRule(round, x, y, season, hx, hy), x, y, "X", "Y", season, played);
  assert.equal(say("First Round", p(1, 1), p(2, 4), 2025), "X hosts; in the first round, the #1 and #2 seeds host.");
  assert.equal(say("Second Round", p(3, 2), p(1, 1), 2025), "Y hosts as the higher seed: Region 1 #1 over Region 3 #2.");
  assert.equal(say("Semifinals", p(6, 4), p(6, 1), 2025), "Y hosts; when two teams from the same region meet, the higher seed hosts (#1 over #4).");
  assert.equal(say("Semifinals", p(3, 1), p(4, 1), 2025), "X hosts; both are #1 seeds, and in odd years the lower-numbered region hosts (Region 3 over Region 4).");
  assert.equal(say("Semifinals", p(3, 1), p(4, 1), 2026), "Y hosts; both are #1 seeds, and in even years the higher-numbered region hosts (Region 4 over Region 3).");
  // Quarterfinals: fewer home games, then the higher seed, then the region and year; the count's tense by whether it's behind them.
  assert.equal(say("Quarterfinals", p(3, 3), p(1, 1), 2025, 1, 2), "X hosts; it will have played 1 home playoff game to Y’s 2, and the team with fewer hosts the quarterfinal.");
  assert.equal(say("Quarterfinals", p(3, 3), p(1, 1), 2025, 1, 2, "set"), "X hosts; it has played 1 home playoff game to Y’s 2, and the team with fewer hosts the quarterfinal.");
  assert.equal(say("Quarterfinals", p(3, 3), p(1, 1), 2025, 1, 2, "past"), "X hosted; it had played 1 home playoff game to Y’s 2, and the team with fewer hosts the quarterfinal.");
  assert.equal(say("Quarterfinals", p(3, 1), p(4, 2), 2025, 1, 1, "set"), "X hosts; both have played 1 home playoff game, so the higher seed hosts (Region 3 #1 over Region 4 #2).");
  assert.equal(say("Quarterfinals", p(3, 1), p(4, 1), 2025, 2, 2), "X hosts; both will have played 2 home playoff games, both are #1 seeds, and in odd years the lower-numbered region hosts (Region 3 over Region 4).");
  assert.equal(say("Quarterfinals", p(2, 1), p(2, 2), 2025, 2, 0), "X hosts; when two teams from the same region meet, the higher seed hosts (#1 over #2).");
});

import { homeGamesCanDecide, homesBefore } from "../html/static/js/bracket.js";

test("fewer home games is stated only where the bracket lets it decide a quarterfinal", () => {
  const f = (region, seed) => ({ region, seed });
  const side = (feeders, occ = []) => ({ feeders, occupants: occ });
  const fr = (id, a, b, ta, tb) => ({ id, round: "First Round", half: "N", side_a: side([a], [occ(ta, 1, 1, true)]), side_b: side([b], [occ(tb, 1, 1, true)]) });
  // No second round: the first round feeds the quarterfinal. A #1 or #2 seed hosted one game, a #3 or #4 none, and
  // the quarterfinal pairs top seeds with top seeds across regions, so home games are always level there.
  const r1 = [fr("N-0-0", f(1, 1), f(2, 4), "A", "B"), fr("N-0-1", f(2, 2), f(1, 3), "C", "D")];
  const qf = { id: "N-1-0", round: "Quarterfinals", half: "N", side_a: side([f(1, 1), f(2, 4)], [occ("A", 1)]), side_b: side([f(2, 2), f(1, 3)], [occ("C", 1)]) };
  const games = [...r1, qf];
  assert.deepEqual([...homesBefore(games, f(1, 1), 2026)], [1]);
  assert.deepEqual([...homesBefore(games, f(1, 3), 2026)], [0]);
  assert.equal(homeGamesCanDecide(games, qf, 2026), false);
  const [way] = matchupWays(games, {}, qf, "A", "C", "tossup", 2026);
  assert.equal(hostReason(way.why, way.a.feeder, way.b.feeder, "A", "C", 2026), "A hosts as the higher seed: Region 1 #1 over Region 2 #2.");
  // With a second round before it (the 1A-4A shape), a #3 seed can reach the quarterfinal having hosted 0 or 1 games
  // and a #1 seed 2, so the rule can decide it, and a level count is worth saying.
  const g2 = [
    fr("N-0-0", f(1, 1), f(2, 4), "A", "B"), fr("N-0-1", f(2, 2), f(1, 3), "C", "D"),
    fr("N-0-2", f(2, 1), f(1, 4), "E", "F"), fr("N-0-3", f(1, 2), f(2, 3), "G", "H"),
  ];
  const r2a = { id: "N-1-0", round: "Second Round", half: "N", side_a: side([f(1, 1), f(2, 4)]), side_b: side([f(2, 2), f(1, 3)]) };
  const r2b = { id: "N-1-1", round: "Second Round", half: "N", side_a: side([f(2, 1), f(1, 4)]), side_b: side([f(1, 2), f(2, 3)]) };
  const qf2 = { id: "N-2-0", round: "Quarterfinals", half: "N", side_a: side([...r2a.side_a.feeders, ...r2a.side_b.feeders]), side_b: side([...r2b.side_a.feeders, ...r2b.side_b.feeders]) };
  const four = [...g2, r2a, r2b, qf2];
  assert.deepEqual([...homesBefore(four, f(1, 3), 2026)].sort(), [0, 1]);
  assert.equal(homeGamesCanDecide(four, qf2, 2026), true);
  assert.equal(homeGamesCanDecide(four, r2a, 2026), false); // only a quarterfinal counts home games
});

import { championshipHome } from "../html/static/js/bracket.js";

test("the championship's designated home team: the North's in even years, the South's in odd years", () => {
  assert.equal(championshipHome(2026), "a"); // side A is the North half's team
  assert.equal(championshipHome(2025), "b");
  assert.equal(championshipHome(2024), "a");
});

import { gameHelmets, teamInGameHelmet } from "../html/static/js/bracket.js";

test("a helmet set for one game wins over the team's usual one, in that game only", () => {
  const teams = { Raleigh: { school: "Raleigh", helmet_url: "maroon-r", helmet_left_url: "maroon-l", helmet_right_url: "maroon-r" } };
  const helmets = gameHelmets([
    { school: "Raleigh", opponent: "Presbyterian Christian", helmet_url: "white-r", helmet_left_url: "white-l", helmet_right_url: "white-r" },
  ]);
  const inGame = teamInGameHelmet(teams, helmets, "Raleigh", "Presbyterian Christian");
  assert.equal(inGame.helmet_left_url, "white-l");
  assert.equal(inGame.school, "Raleigh"); // the rest of the team (its colors) kept
  assert.equal(teamInGameHelmet(teams, helmets, "Raleigh", "Taylorsville"), teams.Raleigh);
  assert.equal(teamInGameHelmet(teams, helmets, "Raleigh", null), teams.Raleigh); // opponent not known yet
  assert.equal(gameHelmets(undefined).size, 0);
});
