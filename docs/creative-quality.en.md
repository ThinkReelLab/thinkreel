# Script craft and watchability

This guide describes improvements based on saved scripts, storyboards, measured narration and production code. Text and timeline evidence does not establish audience ratings, and an unviewed generated film is not a verified creative result.

## Findings and corrections

| Cause | Evidence in saved examples | Production response |
| --- | --- | --- |
| Exposition delays the event | A two-minute historical comedy explains songwriting before the wrong note and status reversal occur | Open with an event; reveal background through action; escalation changes tactics and stakes |
| Long shots lack meaningful changes | Several ten-second shots have about five seconds of measured narration followed by a freeze | Give the remaining time action, discovery or reaction; retain intentional suspense and slow observation |
| Storyboards contradict execution | One shot asks for a boardroom, sports field, split screen and readable news strips while execution requires continuous filming | Apply the same continuous-shot constraint to writing, review, repair and prompt compilation; allocate cuts to neighboring shots |
| References begin at the final state | Seated characters, completed goals and frozen poses leave no room for performance | Separate stable identity from action progress; reach the ending state near the shot's end |
| Writing assumes unavailable sound | A single-narrator project still contains multiple speaking characters and singing | Write against the selected sound capabilities; descriptions of music or performance do not implement those features |
| Review failures are reported as complete | Earlier reviews could retain `passed=false` after two rounds while marking optimization complete | Check each issue against current evidence; retain an unaccepted draft and its reasons |
| Missing review results are treated as acceptance | Unknown or malformed review responses previously allowed candidates to be released | Save readable content with `optimization=deferred`; protect the original request and report the actual failure |
| Specific failures become generic messages | A provider balance error was replaced by a retry message | Preserve actionable balance guidance; keep raw diagnostic codes in internal records |

Measured five-second narration is evidence about audio duration. `speech_beats` remains an estimated plan, not word recognition. Low word count alone does not make a pause defective.

## Shared creation and acceptance

```mermaid
flowchart LR
  A["Requirements and sound plan"] --> B["Script: event, attempt, payoff"]
  B --> J["Independent review and bounded revisions"]
  J -->|accepted| C["References: stable identity and action start"]
  J -->|unresolved or unknown| I["Readable draft and specific reasons"]
  C --> D["Storyboard: continuous action and reactions"]
  D --> E["Review and local revisions"]
  E --> F["Measured narration and technical checks"]
  F --> G["Executable prompt"]
  G --> H["Video and existing composition timeline"]
```

`app/prompt/production/directing.md` is shared by scripting, storyboarding and execution conversion. Technical repairs must preserve continuous filming and natural movement instead of reintroducing scene changes or long freezes.

Visual direction starts with one question: what new information can the audience see with the sound off? The script sets up a point of comparison, a change and a visible payoff; the storyboard decides the distance, direction and timing. A science-fiction transformation can use a fixed landmark and continuous framing. A thriller can use a lateral move triggered by an action to uncover a clue. A documentary can hold a medium shot long enough to observe a real reaction. The standard is what the audience can read, regardless of how often the camera moves.

Storyboard review receives the main image or variant actually assigned to the shot and distinguishes its planned appearance from observed issues. If the ending frame crops the only evidence or repeated push-ins delay a reveal, the reviewer identifies the shot, explains the effect and proposes an actionable alternative within the existing revision rounds. Purposeful fixed shots and differences in taste do not block production. Execution preserves the chosen viewpoint, reason for moving and ending frame.

Try this in the studio chat: “Remake only episode 1, shot 3. Show the elephant rising onto two legs, its trunk shortening and forming a small grasping appendage, then picking up a leaf. Stay in the same space with no hard cuts. Match the approved humanoid face at the end and keep the duration and existing voiceover.” When a shot binds one unambiguous approved terminal form, the studio uses that design to guide generation and compares the ending against the main reference for head and face, body proportions, and distinctive structures. It also looks for long holds, possible cuts, and the visible result of each action. Candidates with clear mismatches remain available for comparison but cannot be adopted. Play the candidate to resolve uncertain motion or transitions; frames alone cannot prove fluidity. An explicit still montage still uses the montage route.

After initial review, scripts allow up to three revision-and-review rounds: a full correction, issue-by-issue follow-up and a final focused repair with a complete read-through. Initial review is not one of those three rounds. Acceptance ends the process early. A round without actual changes stops further rewriting; a completed call does not prove that a defect disappeared.

Stable `direction_id` values identify issues. Resolved issues remain available for regression checks. Closing an issue requires quotations from the current text, synopsis or opening. Missing checks, duplicate checks, invented quotations and generic claims of resolution are insufficient. Newer tasks share one additional per-episode acceptance call among evidence completion, truncated-response recovery and retained-draft checking; see [delivery quality](quality-delivery.en.md) for current accounting.

Unknown submissions retain their request identity and ledger; they are not automatically sent again. Initial creation and user-requested revisions use the same acceptance path. A failed user revision leaves the original candidate available. Historical completed candidates are not automatically rewritten, and older paid responses are reused without being misrepresented as current issue-closing evidence.

For a ten-second continuous shot in which someone reaches for a missing lunchbox, the first two seconds can reveal the absence, followed by checking its former location, shifting gaze and weight, and deciding to turn back. End as the turn begins so the next shot can continue it. Freezing for eight seconds or cutting among a carriage, station and home within that shot defeats the intended action. Timing must also fit approved lines and measured narration.

## Genre and artistic expression

`app/prompt/production/genres.md` provides mechanisms beyond genre labels. The existing creation request chooses one primary audience expectation and at most two causally connected supporting mechanisms from the brief, source and selected direction. There is no additional classifier request or questionnaire.

| Genre | Craft emphasis | Evidence to seek |
| --- | --- | --- |
| Action / martial arts | Clear geography and objectives, resistance, tactical change, earned ability and cost | How combat or pursuit changes the situation; earlier setup for techniques and props |
| Comedy and its subgenres | Desire, flaws, status, expectation, escalation, payoff and reaction | Specific actions or lines that change expectations, with real consequences |
| Romance | Approach and retreat, concrete care, boundaries, mutual choice and subtext | Actions that change the relationship and prepare emotional payoffs |
| Science fiction / fantasy | Rules, limits, costs and human choices; room for wonder in soft magic | Established mechanisms rather than a new rule invented at the ending |
| Horror / thriller | Erosion of safety or tightening known danger, waiting and consequences | Threat signs, information gaps, constrained choices and reactions |
| Mystery / crime | Fair clues, plausible misdirection, elimination, motives, means and traces | A revelation that reinterprets existing evidence |
| War / historical biography | Mission, geography, resources, survival and trauma | Human cost and a clear boundary between history and reconstruction |
| Adventure / road / Western | Discovery, changing relationships, space, order and moral choice | Each stop changes the next action |
| Family / youth / sports / disaster | Belonging, growth, rules, opponents, developing danger and rescue choices | Causal decisions and results rather than sermons or unexplained miracles |
| Documentary | Observation, evidence checking or an explicit essayistic viewpoint | No invented interviews or data; distinguish reconstructions from field evidence |
| Musical / music drama | Musical passages express desire, advance plot or change relationships | Preserve the narrative promise while respecting actual audio capabilities |
| Drama / animation | Theme through choice; animation may use transformation and personification | A story mechanism and motivations beyond the medium label |

Mixed genres work on one causal chain: a science-fiction limit changes an intimate choice; crime traces drive deduction; one threat creates both danger and comic expectation. Changes of tone follow action, consequence or viewpoint.

Artistic tools are optional means, not a checklist. Viewpoint and dramatic irony control knowledge; subtext creates tension between speech and action; repeated objects, colors and framing gain changed meanings. Ellipsis retains inferable clues. Parallel action and contrast can occupy adjacent shots. Long takes, close-ups and pauses serve discovery or emotion. Episodic films resolve a local question before introducing its next causal consequence; feature-film beat sheets are inspiration, not mandatory timestamps.

```mermaid
flowchart LR
  A["Brief, source and selected direction"] --> B["Genre mechanisms in the same request"]
  G["Shared genre and craft guide"] --> B
  B --> C["Script: expectation, causality and payoff"]
  C --> D["References: clues, props and action starts"]
  D --> E["Storyboard: visible results and audiovisual order"]
  G --> D
  G --> E
  E --> F["Existing review and local repair"]
  G --> F
  F --> H["Execution preserves approved commitments"]
  H --> I["Preflight, generation and composition"]
```

The guide reaches creation, asset discovery, reviews, revisions and shot repairs through existing templates. Identity, approved dialogue, durations and shot IDs remain protected by services. Input text increases, but there is no separate genre call. Known complete guide blocks are stripped only when looking up compatible historical caches: ready results are reused, invalid responses are locally reparsed and `submitting` requests remain protected even after output-limit changes.

## Research and original examples

The following public references were consulted on **2026-11-24** to study creative mechanisms, not current rankings or predicted popularity:

| Reference | Application |
| --- | --- |
| [StudioBinder genre list](https://www.studiobinder.com/blog/movie-genres-list/) | Primary expectations, subgenres and combinations |
| [Producible short-film ideas](https://www.studiobinder.com/blog/short-film-ideas-you-can-actually-produce/) | Focused scale and filmable actions |
| [Save the Cat beat sheet](https://www.studiobinder.com/blog/save-the-cat-beat-sheet) | Setup, escalation, choice and payoff without mandatory short-video timestamps |
| [Yale Hitchcock curriculum](https://teachers.yale.edu/curriculum/units/2015/4/1/6) | Suspense, viewpoint and information gaps |
| [BFI Art of Action](https://canolfanffilmcymru.org/en/bfi-announces-art-of-action/) | Choreography, physical expression and action traditions |
| [Coco screenplay analysis](https://www.studiobinder.com/blog/coco-script-screenplay-pdf-download/) | Music, family and fantasy on one causal chain |
| [Sanderson's first law](https://www.brandonsanderson.com/blogs/blog/sandersons-first-law), [second law](https://www.brandonsanderson.com/blogs/blog/sandersons-second-law), [lecture notes](https://www.brandonsanderson.com/blogs/blog/guide-to-sandersons-laws-of-magic-lecture-notes) | Established rules, limitations and costs |
| [Documentary ethics](https://www.documentary.org/feature/what-do-about-documentary-distortion-toward-code-ethics), [accountable practice](https://documentary.org/feature/practicing-what-you-preach-examples-accountable-documentary-filmmaking) | Distinguishing evidence, reenactment and authorial perspective |
| [BFI NETWORK 2025 projects](https://www.bfi.org.uk/get-funding-support/bfi-network/funded-bfi-network/short-film-fund-projects-selected-2025) | Variety of genres and media |

`examples/genre-briefs.json` contains twelve original Chinese-language inputs, including action, martial arts, science-fiction romance, crime mystery, documentary and music drama. They are runnable briefs, not generated or validated films. The documentary uses supplied observation notes and labels illustrative reconstructions; the war example does not claim a real battle.

```bash
# Inspect the creation prompt offline without creating a project.
.venv/bin/python -m scripts.preview_genre_prompt --example scifi-romance
# Print a project-creation JSON body.
.venv/bin/python -m scripts.preview_genre_prompt --example crime-mystery --brief-only
.venv/bin/python -m scripts.verify_speech_plan_regression \
  --only verify_genre_creation --only verify_directing_quality \
  --only verify_confirmation_interaction --only verify_text_response_recovery
```

## First-view comprehension and natural props

An abnormal neck-hung wrench in a space-elevator project originated in the character description and invariants, then propagated through image generation. Before saving newly generated character definitions, a conservative local correction moves an explicitly neck-hung wrench, pliers or hammer to a waist tool pouch, synchronizes visual prompts and invariants, and preserves the original sentence and correction record. Explicit surreal user requests, negations and existing user assets are excluded.

Shared prompts adopt a first-time viewer's perspective: preserve one core clue, make dreams, memories and age changes legible, and avoid making a hand or the back of a neck the only identity evidence. Props need an origin, contact method and destination. Footprints should be shallow surface traces, not physical foot-shaped objects used as metaphors. Short shots favor one main action with a result or reaction, without forcing reflective or landscape work into conflict drama.

These standards use existing bounded reviews. Actual image and sampled-film review has separate status in [delivery quality](quality-delivery.en.md#audible-narration-subtitle-coverage-and-visual-review).

## Verification and limits

```bash
.venv/bin/python -m scripts.verify_directing_quality
.venv/bin/python -m scripts.verify_creative_quality
.venv/bin/python -m scripts.verify_script_acceptance
.venv/bin/python -m scripts.verify_creative_pipeline
.venv/bin/python -m scripts.verify_quality_review_resilience
.venv/bin/python -m scripts.verify_media_continuity
.venv/bin/python -m scripts.verify_quality_auto_continuation
.venv/bin/python -m scripts.verify_confirmation_interaction
npm --prefix frontend run check
```

Offline checks verify constraints, retained drafts, recovery and actual FFmpeg timelines. Real performance, emotional impact and transitions still require viewing new films. Shots retain fixed `shot_seconds` and approved total duration. These improvements do not implement variable-length editing, generated scores or character singing. Completed media is not regenerated by a prompt update; clone a project for a complete new interpretation.
