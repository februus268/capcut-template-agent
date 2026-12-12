# Blueprint critic rubric

Score creative quality from 1 to 10 by assigning 0, 1, or 2 points for each criterion. Use 0 for missing or contradictory, 1 for present but weak or inconsistent, and 2 for specific and consistent across the sequence. Report 1 if all criteria score zero.

| Criterion | Full credit |
| --- | --- |
| Photographic realism | Every prompt uses a candid subject, plausible natural light, real film and lens, and restrained imperfections. |
| Visual continuity | Color, film treatment, and locations carry through the sequence. Central-left space supports each overlay. |
| Concrete Vietnamese copy | Each written overlay sounds like spoken Vietnamese Gen-Z copy, fits the chosen voice, and uses a recognizable detail from the shot. |
| Retention | The first beat opens a question, the middle adds information, and the last delivers the payoff. |
| Production readiness | Scenes fit their beats, remain distinct, and preserve the supplied slot indices and order. |

Scores of 9–10 are ready to render. Scores of 7–8 need targeted edits. Scores of 1–6 need substantial revision. During a correction, use these criteria to strengthen each flagged field while keeping its original intent.

A missing visual prompt, banned terms in a prompt, and banned Vietnamese clichés are hard failures at any score. Apply the selected archetype's pacing. For `hook_only`, require a first-slide hook of at most eight words and preserve all later blanks. For `lyric_vibe`, keep emotional lines brief and preserve the text-free slots. For transformation, motion, and pure beat sync, preserve the text-free layout. Legacy sequences retain the opening and payoff requirement. The runtime logs the rule score and verifies scene order.

Read every written hook aloud in your head, even when the rules found no issues. Reject translated English word order, stiff AI prose, poetic summaries, self-help language, and forced slang. Rewrite the line in natural, witty Vietnamese that fits the selected archetype. For a slow track, a quiet observation or a dry admission can carry the line. For example, “Tìm lại chính mình qua từng khoảnh khắc” could become “Ủa, nay mình cười nhiều ghê” in a scene that actually shows someone laughing.

Return the scenes that need edits in one pass. Use null for an unchanged field, keep intentional blank middle hooks, and preserve the theme, timing, and sequence. The runtime rechecks the hard rules before rendering.
