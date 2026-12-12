# Blueprint critic rubric

Score creative quality from 1 to 10 by assigning 0, 1, or 2 points for each criterion. Use 0 for missing or contradictory, 1 for present but weak or inconsistent, and 2 for specific and consistent across the sequence. Report 1 if all criteria score zero.

| Criterion | Full credit |
| --- | --- |
| Photographic realism | Every prompt uses a candid subject, plausible natural light, real film and lens, and restrained imperfections. |
| Visual continuity | Color, film treatment, and locations carry through the sequence. Central-left space supports each overlay. |
| Concrete Vietnamese copy | Every overlay uses natural Vietnamese and a recognizable detail that matches the image. |
| Retention | The first beat opens a question, the middle adds information, and the last delivers the payoff. |
| Production readiness | Scenes fit their beats, remain distinct, and preserve the supplied slot indices and order. |

Scores of 9–10 are ready to render. Scores of 7–8 need targeted edits. Scores of 1–6 need substantial revision. During a correction, use these criteria to strengthen each flagged field while keeping its original intent.

A missing visual prompt, banned terms in a prompt, a hook with no words, and a hook over 12 words are hard failures at any score. The runtime checks both fields across all scenes and logs the share of fields that pass on a 1–10 scale. It also verifies that the blueprint matches the supplied slots. This automated check covers the hard rules. Use the creative criteria above to judge composition and story quality.

Make one targeted correction pass for flagged scenes. Return exactly those slot indices. For each, fix only the flagged fields and preserve the theme, timing, and sequence. The runtime rechecks the result before rendering.
