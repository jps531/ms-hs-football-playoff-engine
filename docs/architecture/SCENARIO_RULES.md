# MHSAA Region Tiebreaker Procedure

The site cites the region tiebreaker procedure in the [2026–27 MHSAA Handbook](https://www.misshsaa.com/wp-content/uploads/2026/10/2026-27-MHSAA-Handbook-Final-V7.pdf#page=65) (V7, p. 65). There are six steps, applied in order until the tie is broken:

1. Head-to-head results among the tied teams (combined records when three or more are tied).
2. Results against the highest-finishing teams in the region, working down.
3. Point differential in region games among the tied teams, capped at 12 points per game.
4. Point differential, capped at 12 per game, in region games against the highest-finishing teams, working down.
5. Fewest points allowed in all region games (no cap).
6. A coin flip.

A forfeit (`game_status` `final_forfeit`) counts as a 12–0 win for the team awarded it in steps 3, 4 and 5, whatever the score on the field; the game's stored score stays as played (`FORFEIT_MARGIN` in `backend/helpers/data_helpers.py`). The handbook's note: "Forfeitures will receive the same maximum points as used to determine a tiebreaker. (Ex: Football – 12 points)".

When a step separates some but not all of three or more tied teams, the teams still tied start over at step 1. Steps 2 and 4 go down the teams outside the tie one at a time, so they stop at the first one where the tied teams differ: teams still level there start over at step 1, not at the next team down (the handbook's note: when a team is eliminated from the tiebreaker and two remain tied, "the tiebreaker will revert to the first step").

## Raw rule text

The text below was transcribed from an earlier edition of the handbook and checked against V7 in October 2026: the tiebreaker rules didn't change. Its list markers read as seven steps because of the page-break artifact noted below: markers 2 and 3 are one step. This is the policy the tiebreaker engine implements; see [SCENARIO_COMPUTATION.md](SCENARIO_COMPUTATION.md) for how it's computed and stored, and [PLAYOFF_HOME_RULES.md](PLAYOFF_HOME_RULES.md) for the related playoff home-site rules.

<!-- Steps 2-3 below carry a likely page-break/OCR artifact from the source
     document: "designated" is immediately followed by a "3." list marker and
     then "games." on its own line, mirroring the "designated region games"
     phrasing used in steps 1 and 4. Left as originally transcribed rather
     than silently rewritten; the October 2026 check against V7 confirmed
     it's one step. -->

1.	Head-to-head competition in the designated region games between the tied teams: three or more teams this will be combined records of the teams involved in the tie.
2.	How the tied teams did against the highest ranked or seeded teams in the designated
3.	games.
a.	Example: Kentucky 9-3 Arkansas 9-3
b.	Records: Kentucky 9-3 Arkansas 9-3 MS State 8-4 Florida 7-5 Alabama 6-6
c.	The tie would be broken by how Kentucky and Arkansas came out against MS State, then Florida, and then Alabama. Ties for first place should be broken first.
4.	Points differential in ONLY the designated region games involving the tied teams, with a maximum point differential of 12 per game.
a.	For example, if New Albany beat Lumberton by 4, Lumberton beat Winona by 17 (capped at 12), and Winona beat New Albany by 5, New Albany would have -1 points, Lumberton would have 8 points, and Winona would have -7 points. This means Lumberton would be first, New Albany would be second, and Winona would be third.
b.	NOTE: When more than two teams are tied and a team(s) is eliminated from the tiebreaker and two teams remain tied with identical score differences, the tiebreaker will revert to the first step.
i.	For example, if Germantown beat Starkville by 7, Starkville beat Taylorsville by 4, and Taylorsville beat Germantown by 1, Germantown would have 6 points, Starkville would have -3 points, and Taylorsville would have -3 points. This means Germantown would be first, and Taylorsville and Starkville would revert back to the first step (head to head competition)
5.	Point differential (maximum of 12) allowed in the region games involving the highest ranked or seeded teams.
6.	Fewest points allowed in all region games – (No Maximum Points)
7.	The two schools flip a coin
