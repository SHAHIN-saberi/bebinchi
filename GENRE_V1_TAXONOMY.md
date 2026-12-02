# V1 Genre Taxonomy — User-Approved Design

**Status:** The user approved this high-resolution, project-controlled taxonomy design on 2026-10-26. The 18 broad genres and the controlled subgenre bank below are the V1 vocabulary basis. Optional cross-cutting labels remain distinct from the core genre layer. Age rating/age suitability is confirmed as a separate model-training feature (C-053); preserve source-native ratings/provenance and map them to a shared internal scale (C-054), represented by a numeric minimum age plus a derived ordered band (C-055). That numeric age means recommended suitability, not legal access age (C-057); C-084 excludes legal/accompaniment rules from storage and use. Internal ordered bands are approved as 0+, 6+, 12+, 16+, and 18+ (C-058). The latest WIPO Lex Law on Cinema text found (amended through 2020) lists the same categories; later changes were not checked. The cited version is approved only as a mapping reference under C-067, not verified as current Tajik law. MPA/CARA is separately approved under C-066 for U.S. film ratings. C-059 sets floor grouping by numeric age: 0–5 → 0+, 6–11 → 6+, 12–15 → 12+, 16–17 → 16+, and 18+ → 18+, retaining the numeric value separately. C-060 requires a project-controlled crosswalk table covering only separately approved sources; C-061 sets the remaining row fields; C-084 removes the legal/accompaniment-rule field and limits source-definition summaries to content-only wording. C-062 sets a provisional 12+ band-only fallback for an observed unmapped label; C-063 applies the same default to missing/absent and explicit Not Rated cases. Numeric age remains unknown. C-068 requires one per-title `fallback/provisional` flag and preserves raw source label/status/provenance where available, with no separate normalized reason statuses. C-069 sends only band=12+ to the model, not the flag. C-070 initially required an explicit internal/provisional UI label; C-071 amends that copy to “ممکن است رده‌بندی سنی دقیق نباشد”; C-072 shows the sentence only on the detail page and uses a distinct color for fallback 12+ in list views; C-073 selects amber/gold; C-074 names the Boolean flag `age_rating_is_fallback`; C-075 places it inside each normalized per-title age-rating record beside the band/internal age. C-076 initially selected separate raw-source display, but C-077 supersedes it: details show only internal 12+ plus the C-071 warning, not source-native label/status or source/region; preserve raw values/provenance in project data. The fallback remains project-internal and must not be attributed to a source. C-078 adds a small warning icon without text in list views; C-079 specifies a triangle with an exclamation mark; C-080 uses a neutral badge fill with an amber/gold outline and icon; C-081 selects `#CA8A04` (Gold 600); C-082 defers contrast review, and C-083 leaves the exact neutral fill for the UI prototype. The broader per-title schema, exact fill, contrast, outline weight, and icon size/styling remain open. C-064's combined proposal for Tajikistan, MPA, BBFC, Australian Classification, and EIRIN is in [`AGE_RATING_CROSSWALK_PROPOSAL.md`](./AGE_RATING_CROSSWALK_PROPOSAL.md). C-065 approves its internal mapping values and derived bands as shown. C-066 approves MPA/CARA, and C-067 approves Tajikistan, BBFC, Australian Classification, and EIRIN, as mapping authorities for their table scopes. Actual import from all five awaits version/currentness and terms/rights checks. The broader per-title age-record schema beyond C-075's placement of C-074's `age_rating_is_fallback` field, contrast and outline weight for C-081's `#CA8A04` on the final neutral fill, exact size/styling of the C-079 triangle warning icon, and model encoding remain open; C-069 uses band=12+ without the flag as the age feature. C-070's explicit internal/provisional UI qualifier was amended by C-071 to “ممکن است رده‌بندی سنی دقیق نباشد”; C-072 shows that sentence only on the detail page and distinguishes list-view fallback 12+ by color, and C-073 selects amber/gold. The fallback must not be attributed to a source. Raw source status is preserved without separate normalized reason statuses. Mood/atmosphere vocabulary and definitions, content-advisory categories/severity/encoding, exact source mappings, annotation procedures, coverage thresholds, parent/subgenre scoring, and storage remain open.

## Status note (2026-12-02)

This file is the approved **vocabulary** (18 broad genres, the subgenre bank, optional discovery facets). The **operational rules** that used to be missing are now fixed in `PROJECT_SPEC.md` §16.6 and are normative there: the source crosswalks (C-469), the intensity anchors 1–9 with the two-annotator 10% sample and no parent roll-up (C-470), the audience facet routing (C-469), and the rule that `Animation` as a genre is assigned only when independently marked, never from the medium (C-468/C-505). The age-suitability paragraphs below are superseded on three points only: the badge colour is `#A16207` on `#F3F4F6` with `#78350F` text (C-495, measured 4.47:1 and 8.15:1, replacing `#CA8A04` at 2.94:1), the per-title age record fields and record precedence are in §16.8 (C-494), and the model receives the band only (C-496, consistent with C-069). Everything else in this file — the labels, their definitions, and the separation of the three descriptive layers — remains as approved.

## Recommendation in one sentence

Use a manageable shared layer of about **18 broad story genres**, a substantially richer but controlled bank of **selected subgenres**, and separate facets for age rating/suitability, audience, setting, topic, subjective mood/atmosphere, content advisories, style, format, and production. This gives more recommendation signal without calling every content descriptor a genre.

## Why not one huge flat list?

More discriminative labels can improve retrieval and personalization, but only when titles are labeled consistently and enough titles/users provide evidence for them. Hundreds of rare, ambiguous, flat labels can instead create sparse and noisy signals. A peer-reviewed anime taxonomy study collected 1,597 terms from 36 English-language sources, cleaned them to 643 terms, then organized 153 focus terms under nine different facets. Those 153 are **not all genres**; they include audience, setting, mood, characters, plot, subjects, relationships to other works, features, and production [5](https://gamer.ischool.uw.edu/files/2019/09/Facet-analysis-of-anime-genres-the-challenges-of-defining-genre-information-for-popular-cultural-objects.pdf).

AniList's API also exposes genres separately from detailed tags [1](https://docs.anilist.co/reference/object/media), [6](https://docs.anilist.co/guide/graphql/pagination). AniDB similarly maintains genre and theme lists separately [2](https://anidb.app/genres), [2](https://anidb.app/themes).

## A. Approved shared broad-genre layer

These 18 project-controlled broad labels apply across films, series, and animation. A title may carry multiple labels. The user's preference is for useful variety and separability, not an unmanageably flat list.

1. **Action** — physical conflict, combat, pursuit, or escape is central.
2. **Adventure** — exploration, a quest, expedition, or unfamiliar journey is central.
3. **Comedy** — comic perspective and humorous consequences organize the work.
4. **Crime** — criminal activity, criminal systems, or law-enforcement consequences organize the story.
5. **Documentary / nonfiction** — the work presents real people, events, or subjects; keep documentary modes as subtypes.
6. **Drama** — serious interpersonal, social, or moral conflict is central.
7. **Fantasy** — magic, myth, or impossible supernatural rules shape the story world.
8. **Horror** — fear, dread, violation, or a threatening presence is the dominant promise.
9. **Mystery** — a concealed truth or puzzle drives the story.
10. **Romance** — a romantic relationship is central to the main arc.
11. **Science fiction** — speculative science, technology, or future/social systems materially shape the story.
12. **Thriller** — escalating danger, suspense, or an attempt to prevent a threat drives the story.
13. **Supernatural** — spirits, paranormal forces, or supernatural beings are central; keep distinct from fantasy when useful.
14. **Psychological** — psychological conflict, perception, identity, or manipulation is central; it may also be a modifier under drama, horror, or thriller.
15. **Sports** — competition, training, or a sporting world is central.
16. **Musical** — songs, music, or dance carry narrative/emotional work, not merely a soundtrack.
17. **War** — war or armed conflict and its consequences organize the story.
18. **Western** — frontier conventions or their deliberate reinterpretation organize the story.

### High-value optional broad/discovery labels

These are approved as optional discovery labels/facets, not automatically promoted to the 18-item core genre layer or assigned to every title. They may be represented as subgenres or separate facets depending on their meaning:

- **Historical / period story** — often a setting facet; can be a top-level browse category if desired.
- **Biographical / true story** — subject or nonfiction/story basis; can be useful for discovery.
- **Family-centered story** — a story focus; do not confuse with “family-friendly” suitability.
- **Animation** — permitted as a genre label under the existing project decision, but must be assessed independently; do not automatically assign it merely because the mutually exclusive content type is Animation.
- **Noir / neo-noir** — often a style/movement rather than a narrative genre.
- **Music-centered / concert** — a topic or nonfiction/program category; distinct from the Musical genre.
- **Avant-garde / experimental** — style/form rather than a standard narrative genre.

## B. Approved controlled subgenre bank

This bank is approved as the initial V1 subgenre vocabulary basis. It is deliberately richer than the earlier short inventory. Apply a subgenre only when it is discernible and useful for discovery; approval of the bank does not mean every title must receive every label.

### Action and adventure

- Martial arts
- Superhero
- Spy action
- Disaster
- Chase / escape
- Action-comedy
- Quest / expedition
- Exploration
- Survival adventure
- Swashbuckler

### Comedy

- Satire
- Parody / spoof
- Slapstick
- Screwball
- Dark / black comedy
- Absurdist comedy
- Romantic comedy
- Workplace comedy
- Mockumentary

### Crime and mystery

- Heist / caper
- Gangster / organized crime
- Police procedural
- Detective story
- Prison story
- Courtroom / legal crime
- Whodunit
- Locked-room mystery
- Puzzle mystery
- Conspiracy mystery

### Drama

- Family drama
- Social drama
- Political drama
- Legal / courtroom drama
- Medical drama
- Psychological drama
- Coming-of-age
- Workplace drama
- Sports drama
- Historical / period drama
- Biographical drama

### Fantasy and supernatural

- High / epic fantasy
- Urban fantasy
- Dark fantasy
- Fairy-tale fantasy
- Mythological / folkloric fantasy
- Sword and sorcery
- Science fantasy
- Ghost / spirit story
- Demon / occult story
- Witchcraft
- Yokai / folklore story

### Horror

- Supernatural horror
- Psychological horror
- Folk horror
- Gothic horror
- Slasher
- Body horror
- Found-footage horror
- Creature / monster feature
- Zombie horror
- Vampire horror
- Cosmic horror

### Romance

- Romantic comedy
- Romantic drama
- Period / historical romance
- Tragic romance
- Boys' Love relationship focus (optional)
- Girls' Love relationship focus (optional)

### Science fiction

- Space opera
- Cyberpunk
- Dystopian science fiction
- Post-apocalyptic science fiction
- Time travel / time loop
- Alien contact / first contact
- Hard science fiction
- Military science fiction
- Mecha (also used across anime genres)

### Thriller

- Psychological thriller
- Political thriller
- Legal thriller
- Espionage thriller
- Conspiracy thriller
- Techno-thriller
- Survival thriller
- Action thriller

### Sports, war, western, and musical

- Sports: team sport; individual sport; combat sport; racing; tournament / training arc
- War: anti-war; military campaign; resistance / occupation; battlefield story
- Western: classic frontier; spaghetti Western; revisionist Western; neo-Western
- Musical: backstage musical; jukebox musical; dance musical; rock / pop musical

### Documentary / nonfiction modes

- Investigative
- Observational
- Biographical
- Historical
- Nature / science
- True crime
- Travel
- Concert / music performance
- Docudrama / reenactment

These may be forms or nonfiction approaches rather than story genres; the project can still use them as useful controlled discovery labels if their layer is named accurately.

## C. Anime-specific subgenres and descriptors

The user-approved controlled bank includes these anime-relevant subgenres, story frameworks, or tags where they materially help recommendation. Do **not** add the raw TVmaze value `Anime` as a project genre or user-facing category.

- Isekai
- Reverse isekai
- Mecha: Real Robot; Super Robot
- Mahō Shōjo / Magical Girl
- Slice of Life
- Iyashikei / healing (cross-cutting candidate; its placement is unresolved and it may describe a mood/experience rather than a subgenre, so do not classify it automatically)
- CGDCT / Kūki-kei
- Idol / performance
- Harem; Reverse Harem
- Reincarnation
- Time loop
- School-life story
- Tournament / battle-competition story
- Martial-arts story
- Samurai / Jidaigeki
- Yokai / Japanese folklore
- Gourmet / cooking
- Game / virtual-world story

### Keep audience/editorial labels separate

- Kodomo / Kodomomuke
- Shōnen
- Shōjo
- Seinen
- Josei

These are audience or publishing-tradition labels, not reliable substitutes for story genre. Do not infer them just from a title's cast, tone, or subject. The research literature notes that different databases apply these terms inconsistently [5](https://gamer.ischool.uw.edu/files/2019/09/Facet-analysis-of-anime-genres-the-challenges-of-defining-genre-information-for-popular-cultural-objects.pdf).

## D. Separate descriptive layers and facets

For recommendation and user choice, keep three descriptive layers distinct:

- **Genre / subgenre:** what kind of story or content convention it is; see the approved layers above.
- **Mood / atmosphere:** the subjective emotional or visceral experience the work creates. Keep it separate from genre and use the already-approved per-label 0–10 intensity, blank-as-unknown semantics, and separate low/medium/high annotator confidence. The exact vocabulary and annotation rules, including the meaning and assignment of intermediate 1–9 intensity values, remain open. Useful candidate examples include tense, unsettling, disturbing, grotesque/visceral, and repulsive/disgusting.
- **Content advisories:** what is depicted, not what the viewer feels. Candidate examples include graphic violence, blood/gore, and bodily transformation/mutilation. Keep these separate from both genre and mood/atmosphere. Their final categories, severity scale, confidence/provenance rules, storage, display, and model use remain open; do not reuse the mood-intensity scale for advisories unless approved.

Other useful but separate facets remain:

- **Setting:** historical period, school, workplace, city, rural, space, alternate world, apocalypse, etc.
- **Topic / subject:** politics, military, medicine, law, cooking, music, mythology, ecology, games, crime, etc.
- **Age rating / suitability:** a separate audience-suitability attribute, distinct from content advisories; its use as a model-training feature is confirmed (C-053). Preserve the source-native rating and its authority/region, then map it to a shared project-internal scale for training (C-054); represent that scale with both a numeric minimum age and a derived ordered band (C-055). The numeric age means recommended suitability, not a legal entry restriction (C-057); under C-084, legal/access and accompaniment rules are not stored or used anywhere in the project. The approved internal bands are 0+, 6+, 12+, 16+, and 18+ (C-058); the latest WIPO Lex Law on Cinema text found (amended through 2020) lists them too, but later changes were not checked; the cited version is approved only as a mapping reference under C-067 and not verified as current Tajik law. MPA/CARA is separately approved under C-066 for U.S. film ratings. Derive the band by floor grouping from the numeric age (C-059): 0–5 → 0+, 6–11 → 6+, 12–15 → 12+, 16–17 → 16+, and 18+ → 18+, while retaining the numeric age separately. C-060 requires a project-controlled crosswalk table covering only separately approved sources; C-061 defines the remaining table fields; C-084 removes the legal/accompaniment-rule column and limits any source-definition summary to content-only wording. C-062 sets a provisional 12+ band-only fallback for an observed but unmapped label; C-063 applies the same default to missing/absent and explicit Not Rated cases. Numeric age remains unknown and native provenance is retained when present. C-065 approves the candidate mapping values in [`AGE_RATING_CROSSWALK_PROPOSAL.md`](./AGE_RATING_CROSSWALK_PROPOSAL.md). C-066/C-067 approve all five systems in the proposal as mapping authorities for their stated scopes; actual import awaits version/currentness and terms/rights checks. Additional sources or labels outside the proposal, broader per-title age-record schema beyond C-075's placement of the C-074 Boolean field `age_rating_is_fallback`, exact neutral fill (deferred to the UI prototype under C-083), then contrast and outline weight for C-081’s `#CA8A04` against it under C-082, plus exact size/styling of the C-079 triangle warning icon, incomparable-value handling, per-title storage, other UI behavior, and model encoding remain open; C-069 passes only band=12+ to the age feature, not the flag. C-070's explicit internal/provisional UI qualifier was amended by C-071 to “ممکن است رده‌بندی سنی دقیق نباشد”; C-072 shows this sentence only on the detail page and distinguishes list-view fallback by color, and C-073 selects amber/gold; C-074 names the Boolean flag `age_rating_is_fallback`; C-075 places it inside the normalized age-rating record beside the band/internal age. C-076 initially selected separate raw-source display, but C-077 supersedes it: details show only internal 12+ plus the C-071 warning and omit raw source values/identity; preserve raw values/provenance in project data. C-078 selects a small warning icon without text alongside amber/gold for list-view fallback 12+; C-079 specifies a triangle with an exclamation mark; C-080 uses a neutral fill with amber/gold outline and icon; C-081 selects `#CA8A04` (Gold 600); C-082 defers contrast review and C-083 leaves the exact fill for the UI prototype. Exact fill, contrast, outline weight, and icon size/styling remain open. The fallback must not be attributed to a source. Keep raw source-native statuses without separate normalized fallback-reason categories. If target-audience labels are also used, keep them distinct from formal age ratings.
- **Style / movement:** noir, neo-noir, avant-garde, experimental, mockumentary style.
- **Format / production:** film, series, animation subtype, short, TV special, OVA/ONA, reality, news, talk show, game show, etc. The project’s top-level types remain film, series, and animation; animation is not an additional overlapping medium flag.

### Illustrative example: *The Substance* (2024)

This illustration uses only the user's supplied title, genre, and content description; it is not a completed catalog annotation or an approval of the full mood/advisory vocabulary.

| Layer | Illustrative labels |
| --- | --- |
| Genre / subgenre | Psychological horror; body horror; science fiction |
| Mood / atmosphere | Disturbing; unsettling; tense; grotesque/visceral; repulsive/disgusting |
| Content advisories | Graphic violence; blood/gore; bodily transformation/mutilation |

No intensity or advisory-severity scores are assigned here. The existing 0–10/blank and confidence rules apply to mood/atmosphere labels; a separate advisory-severity scheme is still to be decided.

## E. Approved annotation principles and open technical choices

- Keep the already-approved multi-label model: a title may have more than one broad genre and more than one subgenre.
- Preserve the existing 0–10 intensity anchors and separate low/medium/high confidence for each assigned genre and mood/atmosphere label; blank remains unknown/not assessed, not zero. The content-advisory severity/presence scheme is separate and still open; do not assume it uses these same scales.
- Do not assign every possible tag to every title. Add a subgenre only when it is discernible and useful for discovery.
- Do not confuse a source's vocabulary with the project's canonical labels. Store source terms as provenance/mappings, especially TVmaze's raw `Anime` label.
- For modeling, avoid counting a parent genre and its child subgenre as two fully independent signals without an explicit rule. The taxonomy can support parent-level browsing while preserving the more specific leaf label; aggregation and scoring remain open.
- Start with the core labels and the most useful subgenres, then expand only where catalog coverage and user feedback justify it. This reduces sparsity and annotation burden while retaining a path to greater detail.

## Sources reviewed

- MovieLens 25M genre vocabulary (reference only; do not adopt automatically): [6](https://files.grouplens.org/datasets/movielens/ml-25m-README.html)
- TVmaze genre definitions: [1](https://www.tvmaze.com/faq/32/genre-definitions)
- Vancouver Film School practical genre families and examples: [22](https://vfs.edu/news/movie-subgenres), [25](https://vfs.edu/news/movie-genres)
- Cho et al., “Facet Analysis of Anime Genres” (peer-reviewed study): [5](https://gamer.ischool.uw.edu/files/2019/09/Facet-analysis-of-anime-genres-the-challenges-of-defining-genre-information-for-popular-cultural-objects.pdf)
- AniDB genre and theme collections: [2](https://anidb.app/genres), [2](https://anidb.app/themes)
- AniList API separates genres from tags: [1](https://docs.anilist.co/reference/object/media), [6](https://docs.anilist.co/guide/graphql/pagination)
