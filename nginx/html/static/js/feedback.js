// The feedback form's data: subjects, validation, request bodies, and what
// to tell someone when a submission fails. No DOM, so it runs under
// `node --test`. Reports go to the API's moderation queue:
//   POST /api/v1/submissions/scores    a specific game's final score, or a correction to it
//   POST /api/v1/submissions/dates     the right date for a specific game
//   POST /api/v1/submissions/playoff-scores  a settled bracket game's final score
//   POST /api/v1/submissions/feedback  anything else (category: score, odds, other), and a region
//                                      game's location (category other; a moderator fixes it by hand)

export const CATEGORIES = [
  { value: "score", label: "A score", subject: "Score report" },
  { value: "odds", label: "Odds or scenarios", subject: "Odds or scenarios" },
  { value: "other", label: "Something else", subject: "Feedback" },
];

// The API's limits on the same fields (backend/api/models/requests.py; copy_settings_test checks them).
export const SUBJECT_MAX = 200;
export const MESSAGE_MAX = 2000;
export const NOTE_MAX = 1000;
// A form is never sent sooner than this after it opens: a send before then
// waits out the rest (showing "Sending…"), so a quick real correction still
// arrives while an instant scripted one is slowed.
export const MIN_FILL_MS = 2500;

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

/** "Odds or scenarios · Region 6-3A · Raleigh", at most SUBJECT_MAX characters (the API's limit). */
export function feedbackSubject(category, context) {
  const base = (CATEGORIES.find((c) => c.value === category) ?? CATEGORIES[2]).subject;
  return (context ? `${base} · ${context}` : base).slice(0, SUBJECT_MAX);
}

/** A problem with a general report's fields, as a sentence for the form, or null. */
export function feedbackProblem({ message, email }) {
  const text = (message ?? "").trim();
  if (!text) return "Please tell us what’s wrong.";
  if (text.length > MESSAGE_MAX) return `Please keep it to ${MESSAGE_MAX.toLocaleString("en-US")} characters or fewer.`;
  if (email && !EMAIL.test(email.trim())) return "That email address doesn’t look right. It’s optional, so you can leave it blank.";
  return null;
}

/** Request body for /submissions/feedback. */
export function feedbackBody({ category, context, message, email, page, website }) {
  const body = {
    subject: feedbackSubject(category, context),
    message: message.trim(),
    category,
    page,
  };
  if (email?.trim()) body.email = email.trim();
  if (website) body.website = website;
  return body;
}

const score = (v) => (/^\d{1,3}$/.test(String(v ?? "").trim()) ? Number(v) : null);

/** A problem with a score report (a correction, or a final score for a game with none yet), as a sentence for the form, or null. */
export function scoreProblem(game, { awayScore, homeScore }) {
  const away = score(awayScore);
  const home = score(homeScore);
  if (away == null || home == null) return "Enter both teams’ final scores.";
  if (away > 200 || home > 200) return "Scores over 200 aren’t accepted. Please check the score.";
  if (game.awayScore != null && away === game.awayScore && home === game.homeScore) return "That’s the score we have. Change it to the correct final score.";
  return null;
}

/**
 * Request body for /submissions/scores. The API takes one school's side of
 * the game (points_for is that school's), so the visiting team's is sent.
 */
export function scoreBody(game, { awayScore, homeScore, note, page, website }) {
  const body = {
    school: game.away,
    date: game.date,
    points_for: Number(awayScore),
    points_against: Number(homeScore),
    page,
  };
  if (note?.trim()) body.note = note.trim().slice(0, NOTE_MAX);
  if (website) body.website = website;
  return body;
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

/** A problem with a date report (`newDate` from a date input, ISO), as a sentence for the form, or null. */
export function dateProblem(game, { newDate }) {
  const value = String(newDate ?? "").trim();
  if (!ISO_DATE.test(value)) return "Choose the date the game is (or was) played.";
  if (value === game.date) return "That’s the date we have. Change it to the right date.";
  if (value.slice(0, 4) !== game.date.slice(0, 4)) return "The new date has to be in the same season as the game.";
  return null;
}

/** Request body for /submissions/dates: the game as the visiting team's, on the date it's shown on. */
export function dateBody(game, { newDate, note, page, website }) {
  const body = { school: game.away, date: game.date, new_date: String(newDate).trim(), page };
  if (note?.trim()) body.note = note.trim().slice(0, NOTE_MAX);
  if (website) body.website = website;
  return body;
}

/**
 * Where a region game can be reported as played, leaving out where it's shown: at the visitor's
 * field, at the home team's, or at a neutral site. A game shown "vs" is shown at a neutral site.
 */
export function locationChoices(game) {
  const neutral = game.joiner === "vs";
  return [
    { value: "away", label: `At ${game.away}` },
    ...(neutral ? [{ value: "home", label: `At ${game.home}` }] : []),
    ...(neutral ? [] : [{ value: "neutral", label: "At a neutral site" }]),
  ];
}

/** A problem with a location report, as a sentence for the form, or null. */
export function locationProblem(game, { where }) {
  return locationChoices(game).some((c) => c.value === where) ? null : "Choose where the game was played.";
}

/**
 * Request body for /submissions/feedback reporting a region game's location: the subject names
 * the game, and the message says where it's shown and where it was reported.
 */
export function locationBody(game, { where, note, context, page, website }) {
  const place = (w) => (w === "neutral" ? "at a neutral site" : `at ${w === "away" ? game.away : game.home}`);
  const shown = game.joiner === "vs" ? "neutral" : "home";
  const lines = [
    `${game.away} ${game.joiner} ${game.home}, ${game.date}: shown ${place(shown)}; reported ${place(where)}.`,
  ];
  if (note?.trim()) lines.push(note.trim().slice(0, NOTE_MAX));
  const about = `${game.away} ${game.joiner} ${game.home}, ${game.date}`;
  const body = {
    subject: `Wrong location · ${context ? `${context} · ` : ""}${about}`.slice(0, SUBJECT_MAX),
    message: lines.join("\n\n"),
    category: "other",
    page,
  };
  if (website) body.website = website;
  return body;
}

/** A problem with a playoff score report (date ISO from a date input; `today` ISO), as a sentence, or null. */
export function playoffScoreProblem(game, { date, pointsA, pointsB, today }) {
  if (!ISO_DATE.test(String(date ?? ""))) return "Choose the date the game was played.";
  if (date > today) return "That date hasn’t come yet. Report the score once the game is played.";
  if (date.slice(0, 4) !== String(game.season)) return "The date has to be in the game’s season.";
  const a = score(pointsA);
  const b = score(pointsB);
  if (a == null || b == null) return "Enter both teams’ final scores.";
  if (a > 200 || b > 200) return "Scores over 200 aren’t accepted. Please check the score.";
  return null;
}

/** Request body for /submissions/playoff-scores: the bracket game, its sides' teams and points. */
export function playoffScoreBody(game, { date, pointsA, pointsB, note, page, website }) {
  const body = {
    season: game.season,
    class_: game.clazz,
    game: game.id,
    team_a: game.teamA,
    team_b: game.teamB,
    date,
    points_a: Number(pointsA),
    points_b: Number(pointsB),
    page,
  };
  if (note?.trim()) body.note = note.trim().slice(0, NOTE_MAX);
  if (website) body.website = website;
  return body;
}

/** What to say when a submission fails, from the HTTP status (0 for no response) and the API's detail. */
export function submissionError(status, detail) {
  if (status === 403) return typeof detail === "string" ? detail : "The spam check didn’t pass. Please try again.";
  if (status === 429) return "You’ve sent a lot of reports in a short time. Please try again later.";
  if (status === 503) return typeof detail === "string" ? detail : "We’re getting more reports than usual. Please try again in a little while.";
  if (status === 404) return "We couldn’t find that game to correct. Please send it as general feedback instead.";
  if (status === 422) return typeof detail === "string" ? detail : "Something in the form wasn’t accepted. Please check it and try again.";
  if (status === 0) return "Couldn’t send. Check your connection and try again.";
  return "Something went wrong on our end. Please try again in a moment.";
}
