import pytest

from legal_chat.corpus.parse import CorpusError, cdc_articles_cited, parse_norm, parse_sumula
from legal_chat.corpus.sources import Norm

NORM = Norm(key="lei", name="Lei X", title="Lei X", path="x.md", planalto_url="https://example/x")

LAW = """---
titulo: "Lei X"
revogada: false
---
# Lei X

Preamble that is not an article.

### TÍTULO I — DOS DIREITOS

#### CAPÍTULO I — DISPOSIÇÕES GERAIS

**Art. 1º** Primeiro artigo. *(Redação dada pela Lei nº 9.008, de 21/3/1995)*

**Parágrafo único.** Um parágrafo.

**Art. 2º** (VETADO).

#### CAPÍTULO II — DA OFERTA

##### Seção I — Da Publicidade

**Art. 10.** Caput com incisos:

I - primeiro;

II - (VETADO);

III - *(VETADO na Lei nº 14.368, de 14/6/2022)*

**§ 1°** Parágrafo com grau.

**Art. 10-A.** Artigo acrescido. *(Artigo acrescido pela Lei nº 14.181, de 1º/7/2021)*

Brasília, 11 de setembro de 1990.

FULANO
"""


def test_splits_articles_and_tracks_hierarchy():
    chunks, report = parse_norm(LAW, NORM, "sha")
    assert [c.id for c in chunks] == ["lei:art-1", "lei:art-10", "lei:art-10-a"]
    assert report.articles_seen == 4
    assert report.skipped == ["lei:art-2"]
    assert chunks[0].hierarchy == ("Título I — Dos direitos", "Capítulo I — Disposições gerais")
    assert chunks[1].hierarchy[-1] == "Seção I — Da Publicidade"


def test_amendment_notes_go_to_metadata():
    chunks, _ = parse_norm(LAW, NORM, "sha")
    first = chunks[0]
    assert first.text == "Primeiro artigo.\nParágrafo único. Um parágrafo."
    assert first.notes == ("Redação dada pela Lei nº 9.008, de 21/3/1995",)


def test_vetoed_items_are_dropped_and_degree_sign_normalized():
    chunks, _ = parse_norm(LAW, NORM, "sha")
    text = chunks[1].text
    assert "VETADO" not in text
    assert text.splitlines() == ["Caput com incisos:", "I - primeiro;", "§ 1º Parágrafo com grau."]


def test_labels_and_stop_at_signature():
    chunks, _ = parse_norm(LAW, NORM, "sha")
    assert [c.label for c in chunks] == ["Lei X, art. 1º", "Lei X, art. 10", "Lei X, art. 10-A"]
    assert "FULANO" not in chunks[-1].text
    assert chunks[-1].context_text.startswith("Lei X, art. 10-A › Título I")


def test_strikethrough_fails_the_build():
    with pytest.raises(CorpusError, match="struck-through"):
        parse_norm(LAW.replace("Primeiro artigo.", "~~Primeiro~~ artigo."), NORM, "sha")


def test_revoked_norm_fails_the_build():
    with pytest.raises(CorpusError, match="revoked"):
        parse_norm(LAW.replace("revogada: false", "revogada: true"), NORM, "sha")


SUMULA = """---
titulo: "Súmula nº 297 do STJ"
numero: "297"
revogada: false
fonte: "https://www.stj.jus.br/docs_internet/SumulasSTJ.pdf"
---
# Súmula nº 297 do STJ

Súmula 297

{area}

Enunciado
O Código de Defesa do Consumidor é aplicável às
instituições financeiras.

Órgão Julgador
SEGUNDA SEÇÃO

Referências Legislativas
LEG:FED LEI:008078 ANO:1990
***** CDC-90 CÓDIGO DE DEFESA DO CONSUMIDOR
ART:00003 PAR:00002
LEG:FED LEI:010406 ANO:2002
***** CC-02 CÓDIGO CIVIL 2002
ART:00927
"""


def test_consumer_sumula_is_kept_with_cdc_links_only():
    chunk = parse_sumula(SUMULA.format(area="DIREITO DO CONSUMIDOR - BANCOS"), "sha")
    assert chunk is not None
    assert chunk.id == "stj:sumula-297"
    assert chunk.text == "O Código de Defesa do Consumidor é aplicável às instituições financeiras."
    assert chunk.references == ("cdc:art-3",)
    assert chunk.area == "DIREITO DO CONSUMIDOR - BANCOS"


def test_sumula_citing_the_cdc_is_kept_even_in_another_area():
    assert parse_sumula(SUMULA.format(area="DIREITO CIVIL - CONTRATOS"), "sha") is not None


def test_out_of_niche_or_cancelled_sumula_is_dropped():
    other = SUMULA.format(area="DIREITO PENAL").replace("LEI:008078", "LEI:002848")
    assert parse_sumula(other, "sha") is None
    cancelled = SUMULA.format(area="DIREITO DO CONSUMIDOR").replace(
        "revogada: false", "revogada: true"
    )
    assert parse_sumula(cancelled, "sha") is None


def test_cdc_articles_cited_ignores_other_laws():
    lines = [
        "LEG:FED LEI:008078 ANO:1990",
        "ART:00042 PAR:ÚNICO",
        "ART:00006 INC:00008",
        "LEG:FED LEI:010406 ANO:2002",
        "ART:00186",
    ]
    assert cdc_articles_cited(lines) == [42, 6]


def test_revoked_by_court_note_is_dropped():
    revoked = SUMULA.format(area="DIREITO DO CONSUMIDOR").replace(
        "instituições financeiras.",
        "instituições financeiras. Julgando o REsp 1.074.799-MG, na sessão de 27/05/2009, "
        "a Primeira Seção deliberou pela REVOGAÇÃO da súmula 297.",
    )
    assert parse_sumula(revoked, "sha") is None


def test_amended_sumula_keeps_current_wording():
    amended = SUMULA.format(area="DIREITO DO CONSUMIDOR").replace(
        "instituições financeiras.",
        "instituições financeiras. A Segunda Seção, na sessão ordinária de 25 de novembro de "
        "2009, deliberou pela ALTERAÇÃO do enunciado. REDAÇÃO ANTERIOR: texto antigo.",
    )
    chunk = parse_sumula(amended, "sha")
    assert chunk is not None
    assert chunk.text == "O Código de Defesa do Consumidor é aplicável às instituições financeiras."
    assert chunk.notes[0].startswith("A Segunda Seção")


def test_misplaced_and_editorial_italics():
    law = LAW.replace(
        "**Art. 2º** (VETADO).",
        "**Art. 2º** São legitimados concorrentemente*: (Caput com redação dada pela Lei Y)*\n\n"
        "I - o Ministério Público, nos termos do *caput*;\n\n"
        "XI - *Dispositivo acrescido pela* *Medida Provisória nº 1*, "
        "*transformado em inciso XIII*\n\n"
        "XIII - aplicar índice diverso*. (Inciso acrescido pela Lei Z)*",
    )
    chunks, _ = parse_norm(law, NORM, "sha")
    art2 = next(c for c in chunks if c.id == "lei:art-2")
    assert art2.text.splitlines() == [
        "São legitimados concorrentemente:",
        "I - o Ministério Público, nos termos do caput;",
        "XIII - aplicar índice diverso.",
    ]
    assert art2.notes == (
        "Caput com redação dada pela Lei Y",
        "Dispositivo acrescido pela Medida Provisória nº 1, transformado em inciso XIII",
        "Inciso acrescido pela Lei Z",
    )
