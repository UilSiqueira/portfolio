# Legal chat: the corpus checked against the Planalto

- **Date:** 2026-12-11 · **Prepared by:** Claude Code · **Author review:** pending
- **Corpus:** snapshot commit `c9f21b4` (fetched 2026-12-04), `build/chunks.jsonl`.
- **Reference:** the Planalto's compiled pages, the ones the chat links to. The site does
  not answer from the development machine, so the CDC page was read from the Internet
  Archive's capture of 2026-12-09 (original HTML, `id_` form). The decree was read on the
  live site.
- **Script:** `projects/legal-chat/scripts/crosscheck_planalto.py <saved page>`.

This is an engineering comparison of two published texts, not a legal review. Neither
source is the Diário Oficial; where they differ, which wording is official is a question
for the lawyer.

## CDC (Lei 8.078/1990): 118 articles

Formatting is ignored (ordinals, "n.º", punctuation, case, amendment notes, struck-through
old wording). **107 articles match word for word. 11 lines in 11 articles differ:**

| Article | Our text | Planalto | Reading |
|---|---|---|---|
| 90 | "…naquilo que não contrariar suas disposições. civil, naquilo que não contrariar suas disposições." | the sentence once | **Defect in our source file:** the end of the sentence is repeated |
| 115 | "a a associação autora" | "a associação autora" | **Defect in our source file:** doubled article |
| 18 | "com as indicações" | "com a indicações" | Planalto typo |
| 78 | "o disposto" | "odisposto" | Planalto typo |
| 99 | "nº 7.347" | "nº7.347" | Planalto spacing |
| 104 | "incisos I e II do parágrafo único" | "incisos I e II e do parágrafo único" | Planalto typo |
| 51, II | "seu objeto ou o equilíbrio contratual" | "seu objeto ou equilíbrio contratual" | Wording differs; meaning unchanged |
| 54, § 2º | "desde que alternativa" | "desde que a alternativa" | Wording differs; meaning unchanged |
| 75 | "incide nas penas" | "incide as penas" | Wording differs; meaning unchanged |
| 79, a) | "reduzida até a metade de seu valor mínimo" | "…do seu valor mínimo" | Wording differs; meaning unchanged |
| 102 | "a determinar alteração" | "a determinar a alteração" | Wording differs; meaning unchanged |

Also checked: the most recent change on the page, **Medida Provisória 1.393/2026** (art.
57, § 1º reworded and § 2º added, fines up to R$ 500 million), is already in our corpus.

## Decreto 7.962/2013

Read on the live Planalto page on 2026-12-11: no amendment, inclusion or revocation note
on any article; 9 articles, as in our corpus. Its art. 8 amends another decree (5.903/2006).

## Citation links

The compiled CDC page has **no per-article anchors**: no `name` or `id` on any article
(the only `name` in the page is the HTML generator tag). Links to other Planalto pages
use fragments such as `#art7`, but the CDC page defines none, so a link cannot jump to an
article. Today's links open the law's page; that stays.

**Done (2026-12-11):** CDC links carry a text fragment with the article's heading
(`…l8078compilado.htm#:~:text=Art.%2049.`, `corpus.sources.article_url`). Browsers that
support text fragments (Chrome, Edge, Safari, recent Firefox) scroll to the first match;
others ignore it and open the page. The heading includes its final mark ("Art. 48.",
"Art. 4º"): without it, 3 of 118 would land on a reference in another article (art. 48
is cited in art. 1). The script checks that every fragment's first match on the page,
struck-through text included, is its own article's heading, in order: 118 of 118. The
decrees keep page-level links (not checked).

## Done and open

1. **Done (2026-12-11):** arts. 90 and 115 corrected at build time (`CORRECTIONS` in
   `corpus/build.py`), each tied to the exact text it replaces: a refreshed source that
   already fixed it fails the build, so a correction is never applied twice. Both chunks
   embedded again for all seven cached models; the retrieval and gate evals are
   unchanged. The script now reports 9 lines: the Planalto's four typos and the five
   wording differences.
2. **Open:** the five wording differences: keep the source's wording or follow the
   Planalto's. Lawyer review.
