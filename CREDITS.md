# Credits

All text and code here are original. Ideas came from these MIT-licensed projects, credited with thanks:

- **ratacat/ratacats-skills, `no-process-porn`** (MIT): the consumer test (an artifact nobody reads isn't worth making); an explicit "no distinct finding" verdict, so a reviewer isn't rewarded for inventing objections; keeping safety controls (auth, money, migrations) out of the "ceremony" bucket.
- **steingran/skills, `delivery-discipline`** (MIT): suggesting costs one line while building costs a gate, which became "mention follow-ups briefly instead of building them".
- **DocumentDrivenDX/helix, `no-process-porn`** (MIT or Apache-2.0): grouping the failure modes into gaming the checks, ceremony, and avoiding the real work.
- **garrytan/gstack, gate integrity** (MIT): a deterministic inventory of the diff that tags evidence and leaves the judgment to someone else, plus "a green run of zero tests" as its own signal. gstack says its pattern names are adapted from a paid catalog. We used none of those names or texts; our signals come from the public research below.
- **joshuaswarren/remnic** and **tkersey/dotfiles** AGENTS.md files (MIT): treating gates the repo mandates as exempt from "cut the process".

No text was taken from Jeffrey Emanuel's paid `just-say-no-to-process-porn-and-ceremony` skill, or from repositories under his "MIT with OpenAI/Anthropic rider" license.

## Research the design leans on

- Anthropic: *Unhobbling agent harnesses* (2026-12-08), on rituals, boosters and per-step reviewers that cost tokens without adding accuracy. *The political economy of multi-agent governance* (2026-12-09), on rule accumulation. *Training a misaligned reward seeker* (2026-08), on announced monitoring and sanctioned stop paths. The Claude prompting guides for Opus 5 and Fable 5.2.
- OpenAI: the GPT-5.6 system card (2026-07-09), on summaries that underreport cheating and on persistence pressure. The GPT-5.6 and GPT-6 Astra prompting guidance.
- ImpossibleBench (2025), on how an explicit abort option cuts cheating. CircumEval (2026-06), on locks being routed around. Self-attribution bias and cross-context review (2026-03), on why same-context self-review stays lenient.
- Vercel (2026-01): always-loaded instructions outperform model-invoked skills.
