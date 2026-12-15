# Interview coverage

Run the offline replay from the repository root. Point it at a private directory with `criteria-schema.json` and `profiles/*.json`. The report numbers profiles in filename order. Keep it local.

```sh
timeout 60 uv run --project backend --locked python scripts/interview_eval.py "$PRIVATE_DIR" --questions --complete
```

## What the counts mean

The baseline calls the original `onboarding.questions` and `onboarding.answer` functions for a fresh user without a résumé. It counts the 11 first-run questions in `web/app/interview/queue.ts`, including skips. It excludes optional stories and application controls. The score gives credit for exact role titles and a single tier of places. A flat list loses the boundaries between tiers. A yes or no about authorization cannot identify a person's citizenship or visa category.

The new replay sends grouped text through `interview_text.extract`. Each reply combines common phrases or uses the option names on the chips. The replay accepts the documented defaults for how to read ranges, posting age, skipped jobs, company history, and company exclusions. The reported turn count measures scripted replies. It does not measure speech recognition accuracy or predict the number of clarifications a person will need.

Each criterion counts once. A list counts as one correct answer only if every item and its position match. The optional per-family ceiling counts when the reference supplies it. The replay validates the assembled profile against the external schema. It checks the display name, summary, externally assigned ID, and initial version separately. The optional `$schema` URI points to a local file and carries no candidate information.

With `--complete`, the replay uses a temporary store per person. It sends seven replies through the intake API, follows the first pending field as the UI does, confirms once, and reloads the saved profile. This run combines roles and levels in one answer. It supplements every person with the same fictional contact details, experience note, application answers, and pace of 100 jobs per week. The extra answers let the test finish without guessing any real person's details.

## Application questions

The `--questions` report lists 20 common questions per person. Seven ask about US citizenship and eligibility, sponsorship, degree, clearance held and willingness to obtain it, and relevant experience. The other 13 come from `backend/onboarding_questions.json` and require details outside the criteria contract. The report treats a visa category alone as insufficient evidence for a citizenship or job authorization answer.

A separate check measures the drafter on the repository's nine Ashby, Greenhouse, and Lever captures under `backend/tests/fixtures/ats`. It calls `normalize_form` and `draft_form` with the posting country. It groups alternatives such as résumé upload and pasted text, excludes hidden fields, and counts an answer only when it needs no review. Use `--questions` for each person's full list of required questions marked `ready` or `ask`.

The profile-only check supplies US sponsorship and unambiguous US authorization. Visa holders still need to confirm authorization for the job. The check provides no résumé, personal contact information, saved answers, or consent. With `--complete`, the replay runs the same forms again with the saved application profile. Neither run attaches a résumé.

| Common question | What the criteria support |
| --- | --- |
| Do you need US sponsorship? | Explicit sponsorship setting for the combined question. Confirm separate time frames or visa details. |
| Are you authorized to work here? | Use unambiguous status for a US job. Confirm visa conditions, other countries, and questions tied to an unselected country. |
| What degree or clearance do you hold? | The criteria record the level. Ask for the school, subject, dates, or supporting details. |
| Where do you live? Would you relocate or commute on specific days? | Ask. Acceptable job locations and modes do not establish residence or a commitment to move. |
| What is your expected salary? | Ask. The minimum search salary is private. |
| How many years in this exact role, after graduation or with a particular tool? | Ask for evidence. The search profile records relevant years and a separate stretch allowance. |
| What are your legal name, contact details, links, employer, title, and work history? | Ask or import a résumé. A display name is insufficient. |
| When can you start? What notice or restrictive agreements apply? | Ask for application answers. |
| Why this employer? Have you worked here before? Do you agree to the terms? | Ask about the specific job, employer history, and consent. |
| What should we report for voluntary disclosures? | Ask for the person's preferences. |

The same limits apply to the additional Workday questions in `backend/onboarding_questions.json`. Address, postal code, prior employers, education dates, referral source, and disclosure choices need separate evidence.

## Adversarial replay

Use a private directory outside this repository. Put one UTF-8 file per speaker in `transcripts/*.txt`, one reply per line. In `keys/<same stem>.json`, put the explicitly supplied field values in `expected` and the names of corrected fields in `corrections`. Freeze both directories before comparing versions.

```sh
umask 077
timeout 60 uv run --project backend --locked python scripts/adversarial_eval.py "$PRIVATE_DIR" --report "$PRIVATE_DIR/results.json"
```

Each speaker gets a new temporary workspace. The replay posts replies in order and reloads the intake before scoring. It reads keys only after all replays finish. Compare the printed SHA-256 across runs. Reports contain private values.

Only extracted fields count. The score ignores profile metadata and free-form summaries, treats unordered selections as sets, preserves location tiers, and compares phone digits. A wrong value loses one point and a missing value earns zero. Extra fields lose one point each. A correction counts only when the final value matches and has no open issue.

Turns count fixed user replies. Repetitions count reuse of the first unresolved field before a reply, even if the surrounding prompt changed. Neither metric measures time to completion. Check readiness separately. A speaker who skips a required answer should still have an incomplete profile.

### Results on 21 private synthetic speakers

The baseline used the backend from `7acc40f`. The final replay used `c21e771`. Input digests matched across revisions. Development included inspecting errors on the first 16 speakers. A separate author froze five more speakers for the blind check. The extractor never receives the keys.

| Speakers | Correct before → after | Wrong | Missing | User replies | Resolved corrections | Repeated focus |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 12 mixed | 204 → 245 | 8 → 0 | 35 → 2 | 56 | 1 → 14 of 14 | 34 → 0 |
| 4 unpunctuated | 32 → 69 | 2 → 0 | 42 → 7 | 15 | 1 → 3 of 4 | 7 → 0 |
| 5 blind | 83 → 96 | 3 → 1 | 12 → 1 | 23 | 2 → 4 of 5 | 11 → 0 |
| Total | 319 → 410 | 13 → 1 | 89 → 10 | 94 | 4 → 21 of 23 | 52 → 0 |

Both revisions produced zero unsupported extras under this scoring rule. The blind replay misread one location ranking and missed willingness to obtain clearance. Review these chips before confirming. Each transcript omitted some required details. None finished unaided. Deferring a passed-over question can reduce repetitions in a short replay even when it still needs an answer later.

## Application readiness

Run the public synthetic replay against all nine captures.

```sh
timeout 60 uv run --project backend --locked python scripts/application_readiness.py
```

| Evidence available | Required groups ready out of 96 |
| --- | ---: |
| Round 1 fact set | 37 |
| Expanded reusable answers | 49 |
| Reusable answers and PDF | 55 |
| Reusable answers and 23 opening-specific responses, without attaching the PDF | 74 |
| All answers and PDF | 80 |

The expanded replay adds location details, job title, LinkedIn URL, work history, education and an explicit disclosure preference. The runner imports a synthetic résumé PDF. It makes the nine normalized forms available as outstanding cards, then answers questions through the interview and confirms them. The last two rows require known openings. A truthful answer that disqualifies the candidate still counts as fillable. The test checks the same 23 replies on fresh and refreshed review cards. A fresh card must also pass the deck's confirmation check.

| Capture | Remaining groups | Why the interview leaves them open |
| --- | ---: | --- |
| Airbnb | 3 | Review the application terms and AI usage attestation personally. Confirm the gender disclosure choice even when declining. |
| Reddit | 1 | Review the employer's privacy agreement. |
| Stripe | 1 | Decide whether to opt into WhatsApp messages. |
| Palantir | 9 | Five controls have empty labels. Four are labeled only “No”. The capture cannot identify the questions reliably. |
| OpenAI | 2 | Review arbitration and personally certify the application. |

## Dry runs

```sh
timeout 120 uv run --project backend --locked python scripts/interview_journey.py "$PRIVATE_DIR"/journeys/*.json
```

Use a private JSON file per case. Supply `messages` and `followups` as separate lists of replies, a `board` of `airbnb`, `spotify` or `openai`, and two synthetic `jobs` with company, title, location, description and salary. The first job uses the replica's form. The second should fail the saved rules. Supply `review` as a map of control IDs to explicit answers and `resume` as synthetic text. Screenshots go beside each input.

The runner confirms the profile, ranks both fixtures with the saved Finder rules, saves the top job, prepares and accepts its review card, then calls the browser dry run on loopback. The replicas contain selected controls from archived forms. The browser uses placeholder attachments and verifies readback. No external provider or submission is needed.

All three interviews used five initial replies. The career changer needed another reply about experience, levels and travel. The visa holder needed contact, experience and availability details. The student needed two more replies, including a firm pay floor and start date. Each run kept one job and dropped the other. All cards needed a résumé. Airbnb also needed motivation and postgraduate experience. Spotify needed product ownership and an example. The browser verified 7, 5 and 5 controls respectively on Airbnb, Spotify and OpenAI.

## Local speech replay

Use Python 3.12 and eSpeak NG 1.52. Install the optional speech dependencies in a separate environment. Download the public model once. The replay runs with local files only and needs no API credentials. Keep both directories outside the checkout and use synthetic speakers only.

```sh
umask 077
speech=$(mktemp -d)
uv venv --python 3.12 "$speech/env"
python="$speech/env/bin/python"
timeout 180 uv pip install --python "$python" faster-whisper==1.2.1 av==16.1.0 ctranslate2==4.9.3
timeout 300 "$python" -c 'from faster_whisper.utils import download_model; download_model("small.en")'
timeout 1200 "$python" scripts/interview_audio.py "$PRIVATE_DIR" "$speech/replay"
ln -s "$(realpath "$PRIVATE_DIR/keys")" "$speech/replay/keys"
timeout 90 uv run --project backend --locked python scripts/adversarial_eval.py "$speech/replay" --report "$speech/audio.json"
timeout 90 uv run --project backend --locked python scripts/adversarial_eval.py "$PRIVATE_DIR" --report "$speech/clean.json"
```

Run once per directory. The three groups contain 12, 4 and 5 speakers. Each group starts the voice rotation again. The last five speakers were blind in the prior round. Their errors informed this revision, so these are regression results. All 21 speakers and 94 reply lines count once.

The renderer expands phone digits, email punctuation and salary shorthand. It keeps the original fillers and corrections. It cycles through three eSpeak voices at 150, 165 and 180 words per minute. Whisper small.en transcribes each WAV independently on CPU with float32, greedy decoding and temperature zero. An empty result counts as an inaudible turn. No prompts or answer keys go to Whisper. Reuse the same transcripts and check the scorer hashes across extractor revisions.

| Input | Extractor | Correct / 421 | Wrong | Missing | Extras | Corrections / 23 | Repeated focus |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Text | bae1dd2 | 410 | 1 | 10 | 0 | 21 | 0 |
| Text | Round 3 | 412 | 0 | 9 | 0 | 22 | 0 |
| Speech | bae1dd2 | 343 | 20 | 58 | 0 | 17 | 27 |
| Speech | Round 3 | 362 | 10 | 49 | 0 | 21 | 0 |

The five-speaker subset improved from 96 to 98 of 98 on text and from 84 to 89 on speech. Missing or substituted names, digits and email separators still require review. This measures field recovery on synthetic speech in quiet conditions. Browser microphone quality, background noise and human accents remain unmeasured.

## Live voice checks

Run these paid checks from the repository root with synthetic inputs only. Keep the provider key in your shell. Both checks need `uv` and `ffmpeg`.

### Gemini 4 Live

Set `GEMINI_API_KEY`. Install Piper and a local voice outside the checkout. The short eSpeak sample can fail to trigger Gemini's speech detector.

```sh
speech=$(mktemp -d)
uv venv --python 3.12 "$speech/env"
uv pip install --python "$speech/env/bin/python" piper-tts==1.9.1
"$speech/env/bin/python" -m piper.download_voices --download-dir "$speech" en_US-lessac-medium
export PATH="$speech/env/bin:$PATH"
export PIPER_MODEL="$speech/en_US-lessac-medium.onnx"
uv run --project backend --with websockets python scripts/check_gemini_live.py
```

The smoke check uses the browser's one-use credential, recruiter instructions and opening signal. It streams 16 kHz mono PCM at microphone speed, saves tool calls to a temporary profile, returns guidance and waits for spoken output. If Gemini transcribes speech and ends the turn with zero output tokens, both clients send the quoted caption back to the same session once to request a response. The smoke check compares actual experience and stretch separately.

For a full call, put one spoken reply per line in a private text file. Put the expected field IDs and values under `expected` in a matching JSON file in the sibling `keys` directory. Gemini receives synthesized replies and interview guidance. The answer key stays local. Keep both files outside the repository.

```sh
uv run --project backend --with websockets python scripts/check_gemini_live.py "$PRIVATE_DIR/transcripts/rambler.txt"
```

Timing starts after synthesis and includes connection, speech and response playback time. The script estimates USD from [Gemini Live token rates](https://aistudio.google.com/docs/pricing#gemini-4-live) and reported usage. Interrupted calls can incur additional charges. The script rejects unexpected edits except exact copies of name, summary and home city in their companion fields. It checks required fields and conflicts, confirms the temporary draft and reads the values back. It ignores case, surrounding whitespace, phone formatting, order within sets, a final period on the summary and equivalent number words in notice periods.

### OpenAI

Set `OPENAI_API_KEY` and install `espeak-ng`.

```sh
uv run --project backend --with websockets python scripts/check_openai_live.py
```

The OpenAI check sends four isolated spoken replies over WebSocket. It checks a range, a pay correction, a rambling reply, and an unfamiliar job title. It compares the recorded fields with known answers and the old intake parser. A separate text model compares the two follow-ups in random order without provider labels. The command reports mismatches and estimated charges from token usage. It exits unsuccessfully on a mismatch, tie, or loss.

The OpenAI probe sets explicit turn boundaries and omits captions. Test interruption, thinking pauses, and background noise separately with a microphone. The older text evaluations above exercise the legacy parser.
