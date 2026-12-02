# Genre Taxonomy Survey — Decision Aid

> **STATUS: HISTORICAL RESEARCH NOTES — NOT NORMATIVE (updated 2026-12-02).**
> The V1 vocabulary is **closed**: 18 broad genres plus the controlled subgenre bank in [`GENRE_V1_TAXONOMY.md`](./GENRE_V1_TAXONOMY.md) (C-051), the assignment procedure and intensity anchors are fixed in `PROJECT_SPEC.md` §16.6 (C-469/C-470), and mood, advisories and age are separate closed layers (§16.6–16.8). Every "still to decide" sentence below is superseded and kept only as the research trail. Do not implement from this file.

**Purpose:** collect representative source labels and examples for taxonomy research. The user-approved V1 taxonomy is documented in [`GENRE_V1_TAXONOMY.md`](./GENRE_V1_TAXONOMY.md). This file remains a source-attributed research inventory, not an instruction to import every label directly.

## Important limitation

There is no universal, exhaustive list of film/TV genres. Sources differ in scope and mix narrative genres with medium, format, audience, subject, tone, and program type. One educational taxonomy explicitly notes that there is no official total and uses 12 practical genre families as a teaching aid rather than a universal standard [25](https://vfs.edu/news/movie-genres). Wikidata is also open-ended rather than a finite controlled vocabulary.

The inventory below covers the full explicit lists from the project-relevant MovieLens 25M and TVmaze pages, plus representative Wikidata and educational-taxonomy examples. It should be treated as a broad discovery set—not literally every label used on the internet.

## 1. Explicit source lists

### MovieLens 25M — film labels

The MovieLens 25M README lists these 18 genre labels [6](https://files.grouplens.org/datasets/movielens/ml-25m-README.html):

- Action
- Adventure
- Animation
- Children's
- Comedy
- Crime
- Documentary
- Drama
- Fantasy
- Film-Noir
- Horror
- Musical
- Mystery
- Romance
- Sci-Fi
- Thriller
- War
- Western

It also uses `(no genres listed)` as a missing/sentinel label, not as a genre. The README's use conditions apply; this list is not approved for automatic adoption or public redistribution.

### TVmaze — television labels

TVmaze's genre-definition page lists 28 labels [1](https://www.tvmaze.com/faq/32/genre-definitions):

- Action
- Adult
- Adventure
- Anime
- Children
- Comedy
- Crime
- DIY
- Drama
- Espionage
- Family
- Fantasy
- Food
- History
- Horror
- Legal
- Medical
- Music
- Mystery
- Nature
- Romance
- Science-Fiction
- Sports
- Supernatural
- Thriller
- Travel
- War
- Western

These are TVmaze's raw source labels and definitions, not the project's approved vocabulary. In particular, the raw label `Anime` remains provenance-only under the project decision; it must not be shown as project category/genre text. The project's term is `animation`.

### Wikidata — open-ended film values

Wikidata does not provide one closed genre list. Its Movies project statistics show frequently used values including drama film, documentary film, comedy film, silent film, action film, romance film, horror film, thriller film, crime film, newsreel, musical film, and adventure film [7](https://www.wikidata.org/wiki/Wikidata:WikiProject_Movies/Numbers). The same page illustrates why a direct copy is risky: some values, such as silent film and newsreel, describe form or historical presentation as much as narrative genre.

### Practical teaching taxonomy

A Vancouver Film School guide offers 12 practical genre families—Action/Adventure, Comedy, Crime, Drama, Fantasy, Horror, Musical, Mystery, Romance, Science Fiction, Thriller, and Western—and gives illustrative subgenres [22](https://vfs.edu/news/movie-subgenres), [25](https://vfs.edu/news/movie-genres). It is a teaching framework, not an official industry standard.

## 2. Deduplicated discovery pool

The following is the union of recurring narrative-genre candidates across the sources above, normalized into common English names. This is **not** the final V1 list:

**Core narrative-genre candidates:**

- Action
- Adventure
- Comedy
- Crime
- Documentary / nonfiction
- Drama
- Fantasy
- Horror
- Mystery
- Romance
- Science fiction
- Thriller / suspense
- War
- Western
- Musical
- Film noir
- Supernatural
- Espionage / spy

**Additional topic, audience, or TV-program labels that need a deliberate decision:**

- Biography / biographical
- History / historical
- Family
- Children
- Adult
- Sports
- Legal / courtroom
- Medical
- Music
- Nature
- Food / cooking
- Travel
- DIY
- News / newsreel
- Reality
- Talk show
- Game show

These labels are not all the same kind of thing. For example, Children/Adult often describe intended audience or rating; Food, Travel, Medical, and Legal may describe a topic or setting; News, Reality, Talk Show, Game Show, and DIY may describe program formats. Some catalogs still place them in their genre field, so source-to-project mapping will need an explicit rule.

**Form or presentation labels that should not silently become narrative genres:**

- Animation (the project separately approved it as a top-level type; using the same word as a genre is permitted but not automatically implied by type)
- Silent film
- Short film / feature film
- Newsreel

`Documentary` is also classified differently by different taxonomies—as a genre, nonfiction form, or both—so the project's chosen meaning should be explicit.

## 3. Subgenre examples for a small V1 vocabulary

These examples are drawn from the educational taxonomy [22](https://vfs.edu/news/movie-subgenres), [25](https://vfs.edu/news/movie-genres). **Superseded:** the controlled subgenre bank in `GENRE_V1_TAXONOMY.md` §B is approved (C-051); this section is background.

| Broad genre | Possible limited subgenres |
| --- | --- |
| Action / Adventure | martial arts, superhero, disaster, survival adventure, swashbuckler |
| Comedy | satire, slapstick, dark comedy, screwball |
| Crime | heist, gangster, police procedural |
| Drama | legal/courtroom, medical, family, political |
| Fantasy | high/epic fantasy, urban fantasy, dark fantasy |
| Horror | folk horror, body horror, slasher, found-footage |
| Mystery | detective mystery, whodunit, locked-room |
| Romance | romantic comedy, romantic drama, historical romance |
| Science fiction | space opera, cyberpunk, time-travel, dystopian |
| Thriller | psychological, political, legal, espionage, techno-thriller |
| Western | spaghetti Western, revisionist Western |
| Musical | backstage musical, jukebox musical |

## 4. Practical direction for this project

The user's already-approved design choices are:

- Keep the V1 vocabulary small and project-controlled; do not automatically adopt MovieLens's list.
- Include broad genres and a limited number of subgenres for selected genres.
- Allow multiple genre labels per title, with a separate intensity and confidence for each label.
- Keep mood/tone separate from genre, with its own intensity and confidence.
- Keep the animation category separate from film and series; the word `animation` may also appear as a genre label, but that does not automatically assign it to every animation-type item.
- Never use TVmaze's raw `Anime` label as project taxonomy or user-facing text; keep it only as source provenance.

**Decided (see `GENRE_V1_TAXONOMY.md` and `PROJECT_SPEC.md` §16.6):** the 18 broad labels; the subgenre bank; `History`/`Family`/`Children`/`Sports` placement (Family-centered story and Historical/period are optional discovery facets, Children is an audience value, Sports is a broad genre); the `animation`-as-genre rule (C-040 closed: only when independently marked, never from media type); the source-label mappings (C-467/C-468/C-469); and the intermediate 1–9 intensity rubric (C-470). **The half-sentence below was the open question at review time and is retained only for provenance:** *which broad labels to include; which subgenres to keep; whether topic/audience labels such as History, Family, Children, and Sports belong in genre or separate fields; whether/when to assign `animation` as a genre; source-label mappings; and the intermediate 1–9 intensity rubric.

## 5. Expanded anime and cross-media inventory

### Why the earlier list looked too small

The earlier pool was mainly a short set of broad, cross-media genres. That is useful as a starting level, but it leaves out many anime-specific subgenres and many distinct descriptors needed for discovery.

A peer-reviewed facet-analysis study collected 1,597 terms from 36 English-language anime databases and sites; after cleaning and organizing them, it proposed nine facets and 153 focus terms. The study explicitly says it was not trying to publish an exhaustive, permanent list: anime labels keep changing, and sources disagree about what counts as a genre [5](https://gamer.ischool.uw.edu/files/2019/09/Facet-analysis-of-anime-genres-the-challenges-of-defining-genre-information-for-popular-cultural-objects.pdf).

### Research facets and examples

The study's 153 terms are **not 153 genres**. They are descriptors across different dimensions:

| Facet | Term count | Examples from the study | Project treatment to consider |
| --- | ---: | --- | --- |
| Audience | 6 | Kodomo, Family, Shōnen, Shōjo, Seinen, Josei | Separate audience/editorial facet; not narrative genre by default |
| Setting | 15 | Historical, Cyberpunk, Steampunk, Dystopia, Isekai, Space, School, Afterlife | Setting or subgenre, depending on the term and use |
| Mood | 7 | Tragedy, Comedy, Horror, Suspense, Psychological, Iyashikei | Keep mood/tone distinct from genre as already decided |
| Character | 32 | Detectives, police, students, idols, pirates, androids, robots/mecha, vampires | Character/cast tags, not top-level genres |
| Plot / narrative | 21 | Slice of Life, Coming-of-Age, Adventure, Mystery, Absurd, Romance, Harem | Genre/subgenre or plot-pattern labels |
| Subjects | 47 | Cooking, time travel, magic, virtual reality, politics, work life, crime, sports | Topic/theme or activity facet; some can be subgenres |
| Association with other works | 5 | Parody, novel, comics, manga, documentary | Adaptation/relationship or form labels; clarify project meaning |
| Feature | 7 | Action scenes, fan service, power suits, transformation, swordplay, gunfights | Content/style features; usually not broad genres |
| Production | 13 | CG animation, chibi, ONA, OVA, special, short, movie, series, dubbed | Production format/technique, not narrative genre |

The paper also cautions that anime is a medium that spans genres, and that classifications such as Shōnen or Seinen are often used inconsistently as audience labels, genre labels, or mature-content shorthand [5](https://gamer.ischool.uw.edu/files/2019/09/Facet-analysis-of-anime-genres-the-challenges-of-defining-genre-information-for-popular-cultural-objects.pdf).

### Larger anime-specific candidate bank

Examples recurring in anime databases and discovery systems include:

- **Broad story genres:** Action, Adventure, Comedy, Drama, Fantasy, Horror, Mystery, Romance, Science Fiction, Slice of Life, Sports, Supernatural, Suspense/Thriller, Music, Gourmet/Food, Girls' Love, Boys' Love, Ecchi, and Award-Winning (the last is a discovery attribute, not a genre).
- **Anime-associated subgenres or story frameworks:** Isekai, reverse isekai, Mecha (including Real Robot and Super Robot), Mahō Shōjo / Magical Girl, Iyashikei, CGDCT / Kūki-kei, Harem, Reverse Harem, Battle Royale, tournament, reincarnation, time loop/time travel, magical school, idol, martial arts, samurai, yōkai/folklore, and Jidaigeki (historical period drama).
- **Themes, subjects, or settings often mislabeled as genres:** School, workplace, military, historical, mythology, politics, organized crime, cooking, games/video games, space, rural life, sports disciplines, robots, vampires, demons, and supernatural beings.
- **Audience/editorial labels:** Kodomo/Kodomomuke, Shōnen, Shōjo, Seinen, and Josei. These describe publishing/audience traditions, not the story's central narrative genre; a single title can have any of these audience labels plus several actual genres.
- **Formats/production labels:** TV, short, movie, special, OVA, ONA, music video, CGI, stop motion, and dubbed/subtitled. These belong in format/production metadata.

AniDB maintains separate genre and theme pages with many labels such as Action, Comedy, Fantasy, Romance, Slice of Life, Sports, School, Mecha, Isekai, Military, Iyashikei, and Idols [2](https://anidb.app/genres), [2](https://anidb.app/themes). AniList's API likewise models `genres` separately from detailed `tags`, and separately exposes a collection of genres [1](https://docs.anilist.co/reference/object/media), [6](https://docs.anilist.co/guide/graphql/pagination). These are examples of source taxonomies, not approved project vocabularies.

### Broader film/TV subgenre bank

To avoid making the vocabulary animation-only, additional cross-media subgenre candidates include:

- **Action/adventure:** martial arts, superhero, spy action, disaster, survival, swashbuckler, quest/expedition.
- **Comedy:** satire, parody, slapstick, screwball, dark comedy, mockumentary, romantic comedy.
- **Crime/mystery:** gangster, heist, police procedural, detective, whodunit, locked-room, prison.
- **Drama:** family, courtroom/legal, medical, political, social, psychological, sports, historical, coming-of-age.
- **Fantasy/science fiction:** high/epic fantasy, urban fantasy, dark fantasy, fairy tale, space opera, cyberpunk, dystopian, post-apocalyptic, time travel, science fantasy.
- **Horror:** folk, gothic, supernatural, psychological, body, slasher, found-footage, monster/creature, zombie, cosmic.
- **Romance:** romantic comedy, romantic drama, period romance, tragic romance.
- **Thriller:** psychological, political, legal, espionage, conspiracy, techno-thriller, action thriller.
- **Western/noir/documentary:** spaghetti or revisionist Western; noir/neo-noir; investigative, observational, biographical documentary, docudrama, and docufiction. Some of these are styles or nonfiction forms rather than story genres.

This expanded bank is for review only. It should not be added wholesale as top-level genres. A practical design can retain a manageable broad-genre layer while allowing a larger, carefully selected set of subgenres and keeping audience, setting, theme, mood, format, and production descriptors in separate facets.

## Sources

- MovieLens 25M README: [6](https://files.grouplens.org/datasets/movielens/ml-25m-README.html)
- TVmaze genre definitions: [1](https://www.tvmaze.com/faq/32/genre-definitions)
- Wikidata WikiProject Movies statistics: [7](https://www.wikidata.org/wiki/Wikidata:WikiProject_Movies/Numbers)
- Vancouver Film School, practical genre families and subgenres: [22](https://vfs.edu/news/movie-subgenres), [25](https://vfs.edu/news/movie-genres)
- Cho et al., “Facet Analysis of Anime Genres” (peer-reviewed research article; public PDF): [5](https://gamer.ischool.uw.edu/files/2019/09/Facet-analysis-of-anime-genres-the-challenges-of-defining-genre-information-for-popular-cultural-objects.pdf)
- AniDB genre and theme pages: [2](https://anidb.app/genres), [2](https://anidb.app/themes)
- AniList API media fields and genre collection: [1](https://docs.anilist.co/reference/object/media), [6](https://docs.anilist.co/guide/graphql/pagination)
